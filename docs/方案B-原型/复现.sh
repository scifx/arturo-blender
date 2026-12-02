#!/usr/bin/env bash
#
# ⚠️ 历史快照（0.4.0 之前）。这个脚本是当初做「要不要上 pyart」调研时写的，
#    它引用的 core/codegen.py 和 lib/bridge.art 已经随方案 A 一起退役，
#    现在存放在 docs/归档-方案A-JSONRPC/。直接跑会失败 —— 那是预期的。
#    留着它是为了让当时那份调研的结论可追溯，不是给日常用的。
# 复现《方案 B · 嵌入式运行时（pyart）》里的全部测量。
#
#   bash 复现.sh                     # 拉 pyart 到 /tmp，跑全部
#   PYART=~/code/pyart bash 复现.sh  # 用本地已有的 pyart
#
# 需要：python3、ARTURO_BIN（官方二进制，做差分对照）
# 可选：BLENDER_BIN（有就跑「真 Blender 里驱动 bpy」那一项）

set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
PYART="${PYART:-/tmp/pyart}"
ARTURO_BIN="${ARTURO_BIN:-$HOME/.tools/skill/bin/arturo}"
[ -f "$ARTURO_BIN" ] && [ ! -x "$ARTURO_BIN" ] && chmod +x "$ARTURO_BIN" 2>/dev/null
BLENDER_BIN="${BLENDER_BIN:-}"
[ -n "$BLENDER_BIN" ] && [ -f "$BLENDER_BIN" ] && [ ! -x "$BLENDER_BIN" ] && chmod +x "$BLENDER_BIN" 2>/dev/null
BRANCH="${PYART_BRANCH:-arena/89fc1122-pyart}"

line() { printf '\n──── %s ────\n' "$1"; }

if [ ! -d "$PYART/arturo" ]; then
  line "拉取 pyart ($BRANCH)"
  rm -rf "$PYART"
  git clone --depth 1 -b "$BRANCH" https://github.com/scifx/pyart.git "$PYART" \
    || { echo "克隆失败"; exit 1; }
fi
export PYART

line "1. 95 个 op 注册成原生词 + 跑项目示例（替身 bpy）"
for ex in 01-建模 02-点线面 03-修改器与材质 04-动画与渲染 05-事件触发 06-workflow.en; do
  f="$ROOT/examples/$ex.art"
  [ -f "$f" ] || continue
  printf '  %-26s ' "$ex"
  if out=$(cd "$HERE" && timeout 120 python3 backend_shim.py "$f" 2>&1); then
    echo "✓"
  else
    echo "✗ $(echo "$out" | tail -1 | cut -c1-60)"
  fi
done
echo "  （03–06 预期失败：原型没实现事件词/环境变量，不是 pyart 的问题）"

line "2. 原生词调用开销 vs 现在的 RPC 往返"
cd "$HERE" && python3 - <<'PY'
import os, sys, time
sys.path.insert(0, os.environ["PYART"])
from arturo import Interpreter
from arturo import values as V
ip = Interpreter()
ip.library.register("noop", 1, lambda ev, a: V.NULL)
N = 20000
t = time.perf_counter(); ip.exec("loop 1..%d 'i [ noop 1 ]" % N)
dt = (time.perf_counter() - t) * 1000
print(f"  pyart 原生词: {dt/N*1000:.1f} µs/次   （现方案 RPC 往返: 1000–1400 µs/次）")
PY

line "3. 纯计算：pyart vs 官方二进制"
cat > /tmp/_b1.art <<'ART'
t: 0
loop 1..200000 'i [ t: t + (i % 7) ]
print t
ART
cat > /tmp/_b2.art <<'ART'
fib: function [n][ if n < 2 -> return n, return (fib n-1) + (fib n-2) ]
print fib 24
ART
python3 - "$ARTURO_BIN" <<'PY'
import subprocess, sys, time, os
A = sys.argv[1]
def t(cmd, cwd=None, n=2):
    best = 1e9
    for _ in range(n):
        a = time.perf_counter(); subprocess.run(cmd, capture_output=True, cwd=cwd)
        best = min(best, time.perf_counter() - a)
    return best
for lbl, f in [("算术循环 20万次", "/tmp/_b1.art"), ("递归 fib 24", "/tmp/_b2.art")]:
    if not os.path.exists(A):
        print(f"  {lbl}: 跳过（没有 ARTURO_BIN）"); continue
    ta = t([A, f]); tp = t(["python3", "-m", "arturo", f], cwd=os.environ["PYART"])
    print(f"  {lbl:18} arturo {ta:6.2f}s   pyart {tp:6.2f}s   → 慢 {tp/ta:.0f}x")
PY

line "4. 差分：pyart 与官方二进制输出是否一致"
cat > /tmp/_d.art <<'ART'
f: function [a][ print ["收到 .tag =" attr 'tag] ]
f 1 .tag: "尾随"
f .tag: "前置" 1
b: [-1 -1 2]
print [size b map b => [type &]]
ART
if [ -x "$ARTURO_BIN" ]; then
  a=$("$ARTURO_BIN" /tmp/_d.art 2>&1)
  p=$(cd "$PYART" && python3 -m arturo /tmp/_d.art 2>&1)
  [ "$a" = "$p" ] && echo "  ✓ 逐字节一致" || { echo "  ✗ 有差异"; diff <(echo "$a") <(echo "$p"); }
else
  echo "  跳过（没有 ARTURO_BIN）"
fi

line "5. 项目用到的内置词 vs pyart 的桩"
cd "$ROOT" && python3 - <<'PY'
import glob, os, re, sys
sys.path.insert(0, os.environ["PYART"])
sys.path.insert(0, "tests/fakebpy"); sys.path.insert(0, "addon")
from arturo_blender.core import codegen
texts = []
for loc in ("zh-Hans", "en", "pt-BR"):
    texts += [codegen.generate_module(loc), codegen.generate_events(loc)]
texts += [open(f, encoding="utf-8").read() for f in glob.glob("examples/*.art")]
texts.append(open("addon/arturo_blender/lib/bridge.art", encoding="utf-8").read())
words = set()
for t in texts:
    t = re.sub(r";[^\n]*", "", t)
    words |= {m.group(1) for m in re.finditer(r"(?<![\w\\.])([a-z][a-zA-Z0-9?]*)", t)}
from arturo import Interpreter
import arturo.signatures as S
ip = Interpreter()
used = sorted(w for w in words if w in set(S.SIGNATURES))
stubs = [w for w in used
         if getattr(getattr(ip.library.lookup(w), "impl", None),
                    "__name__", "").startswith("stub")]
print(f"  项目用到 {len(used)} 个内置词，其中 pyart 仍是桩的 {len(stubs)} 个: {stubs}")
print("  （这些事件词在嵌入方案里本来就由我们注册覆盖，不是阻塞项）")
PY

if [ -n "$BLENDER_BIN" ] && [ -x "$BLENDER_BIN" ]; then
  line "6. 在真 Blender 里驱动 bpy"
  "$BLENDER_BIN" -b --factory-startup --python "$HERE/in_blender.py" 2>&1 \
    | grep -Ev "^(Blender [0-9]|Read prefs|Writing|Saved)" | grep -vi warning | head -12
else
  line "6. 在真 Blender 里驱动 bpy —— 跳过（设 BLENDER_BIN 可启用）"
fi

echo
echo "完整分析见 ../方案B-嵌入式运行时-pyart.md"

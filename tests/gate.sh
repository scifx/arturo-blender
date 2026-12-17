#!/usr/bin/env bash
# 一条命令跑完所有关卡。
#
#   eval "$(tests/blender_bin.sh --env)"
#   bash tests/gate.sh               # 验收：真机 14 关 + 静态 4 关
#   bash tests/gate.sh --static      # 只跑不需要 Blender 的 4 关（冒烟，不算验收）
#
# **真机是唯一标准。** 仓库里不再有替身 bpy：0.2.0 修掉的三个 bug 全是
# 「替身全绿、一上真机就炸」，那套东西留下的只有假绿灯。凡是需要 bpy 的关卡，
# 一律在真 Blender 里跑；没有 BLENDER_BIN 时这个脚本**拒绝报「通过」**（退出码 2）。
#
# 想快速自检只有一条路：装 PyPI 上的 bpy 包，直接用 python3 跑那些脚本
# （例如 `python3 tools/check_vocab.py`）。那是**开发时的提示**，不是验收；
# 验收只认 `bash tests/gate.sh` 这一条。
#
# 真机关卡只认 Blender 5.3（项目唯一的宿主目标）。4.x 不再纳入门禁：
# 为了让老版本也绿，得在代码里留一堆版本判断，收益抵不上代价。

set -u
cd "$(dirname "$0")/.."
FAILED=0
LOG=.testout-gate.log
: > "$LOG"

STATIC_ONLY=0
for arg in "$@"; do
  case "$arg" in
    --static) STATIC_ONLY=1 ;;
    -h|--help)
      awk 'NR>1 && /^#/ { sub(/^# ?/, ""); print; next } NR>1 { exit }' "$0"
      exit 0 ;;
    *)
      echo "未知参数：$arg（只认 --static / --help）"
      exit 64 ;;
  esac
done

BIN="${BLENDER_BIN:-}"
VER=""
if [ -z "$BIN" ] || [ ! -x "$BIN" ]; then
  if [ "$STATIC_ONLY" -eq 0 ]; then
    echo "✗ 真机是唯一标准：BLENDER_BIN 没设或不可执行（现在：${BIN:-（空）}）。"
    echo "  一个关卡都没跑 —— 这次结论不算数。"
    echo "  跑验收：eval \"\$(tests/blender_bin.sh --env)\" && bash tests/gate.sh"
    echo "  只跑静态 4 关（不看 Blender）：bash tests/gate.sh --static"
    exit 2
  fi
fi

# 1~2GB 的小机器上页缓存会把内存顶到 OOM（无显卡时 EEVEE 走软件渲染，
# 峰值 1.6GB+）。每关之间让系统喘口气。
relax() {
  sync
  sudo -n sh -c 'echo 3 > /proc/sys/vm/drop_caches' 2>/dev/null || true
  sleep 2
}

# 需要 bpy 的关卡一律塞进真 Blender 跑。
# `--python-exit-code 3` 是关键：没有它，脚本抛异常 Blender 照样退出 0 ——
# 假绿灯的老来源。`tests/in_blender.py` 负责把 sys.argv 收拾干净再跑脚本，
# 不然带 argparse 的工具（比如 audit_batch）一上来就崩在 blender 的参数上。
bpy_run() {       # bpy_run <脚本> [参数...]
  "$BIN" -b --factory-startup --python-exit-code 3 \
      --python tests/in_blender.py -- "$@"
}

run() {           # run <标题> <命令...>
  local title="$1"; shift
  local one; one=$(mktemp)
  printf '%-46s' "$title"
  local rc=0
  "$@" >"$one" 2>&1 || rc=$?
  # ⚠ 光看退出码是不够的：`blender -b --python x.py` 里脚本抛了异常，
  # Blender 自己照样**正常退出返回 0**，于是那一关一行都没验证却报绿。
  # 真出过这事 —— run_blender_mesh_data.py 用着改过名的旧参数，
  # 在第 105 行就崩了，gate 连着好几轮都显示 ✓。
  # 所以退出码之外，再看一眼输出里有没有 Python 的 Traceback。
  local crashed=0
  grep -q "Traceback (most recent call last)" "$one" && crashed=1
  if [ "$rc" -ne 0 ]; then
    echo "✗  见 $LOG"
    FAILED=$((FAILED+1))
  elif [ "$crashed" -eq 1 ]; then
    echo "✗  退出码 0 但输出里有 Traceback —— 这一关其实没跑完，见 $LOG"
    FAILED=$((FAILED+1))
  else
    echo "✓  $(grep -E "^(通过|问题|覆盖率)" "$one" | tail -1)"
  fi
  cat "$one" >>"$LOG"; rm -f "$one"
  relax
}

echo "════════════════════════════════════════════════════════════════════"
echo " arturo-blender 全部关卡"
echo "════════════════════════════════════════════════════════════════════"

# ── 静态 4 关：完全不需要 Blender（纯几何、纯文本、纯 pyart）
run "网格内核（纯几何）"            python3 tests/check_meshkernel.py
run "属性语义一致性"               bash tests/arturo/run_attr_parity.sh
run "ensure 断言可靠性"          bash tests/arturo/ensure_parity.sh
run "Arturo 方言自查"             python3 tests/check_arturo_dialect.py

if [ "$STATIC_ONLY" -eq 1 ]; then
  echo "──── --static：只跑了静态 4 关，**这不是验收** ────"
  if [ "$FAILED" -eq 0 ]; then
    echo "静态关卡通过（不含任何 Blender 关卡）"
  else
    echo "有 $FAILED 个关卡没过 ✗   完整输出：$LOG"
  fi
  exit "$FAILED"
fi

VER=$("$BIN" -b --factory-startup --python-expr \
      "import bpy;print('V='+bpy.app.version_string)" 2>/dev/null \
      | grep -oP '(?<=V=)[0-9.]+.*' | head -1)
echo "──── 真机 Blender ${VER:-?}：凡是需要 bpy 的关卡都在这里面跑 ────"

# ── 词表与文档（要 import 注册表，所以必须真 bpy）
run "  词表体检"          bpy_run tools/check_vocab.py
run "  词表与文档一致性"  bpy_run tests/check_dup_keys.py
run "  签名与属性说明审计" bpy_run tests/check_vocab_docs.py
run "  文档例子体检"      bpy_run tests/check_examples.py
run "  批量矩阵与提案同步" bpy_run tools/audit_batch.py --verify docs/提案-原语统一.md

# ── 真机行为
run "  示例端到端"    "$BIN" -b --factory-startup --python-exit-code 3 --python tests/run_blender.py
run "  词汇示例执行"  "$BIN" -b --factory-startup --python-exit-code 3 --python tests/run_vocab_examples.py
run "  逐操作覆盖"    "$BIN" -b --factory-startup --python-exit-code 3 --python tests/run_blender_ops.py
# 文档里的 ```arturo 代码块按篇首尾相接真跑一遍。语法体检看不出「词用错、
# 物体不存在、参数形状不对」，这些只有真跑才暴露。
run "  文档代码块执行"  "$BIN" -b --factory-startup --python-exit-code 3 --python tests/run_docs.py
run "  网格数据保全"  "$BIN" -b --factory-startup --python-exit-code 3 --python tests/run_blender_mesh_data.py
run "  运行时行为"    "$BIN" -b --factory-startup --python-exit-code 3 --python tests/run_embedded.py
run "  插件安装/卸载" "$BIN" -b --factory-startup --python-exit-code 3 --python tests/run_blender_addon.py
# 断言写了不等于拦得住：把「整批只改第一个」「局部坐标系算一次用到底」
# 这类实现错误一条条打进去，每一条都必须让 15 号示例变红。
# 脚本自己备份 + finally 还原，跑完源码回到原样。
BLENDER_BIN="$BIN" run "  变异测试（整批与层级）" python3 tools/mutate_batch.py
# 界面关卡：后台模式走的是阻塞分支，模态/信息面板那条路一行都跑不到。
# 没有显示器就用 Xvfb；都没有就跳过（并说清楚跳过了什么）。
if [ -n "${DISPLAY:-}" ]; then
  run "  界面与信息面板" "$BIN" --factory-startup -noaudio --python tests/run_blender_ui.py
elif command -v xvfb-run >/dev/null 2>&1; then
  run "  界面与信息面板(Xvfb)" xvfb-run -a -s "-screen 0 1600x1000x24" \
      "$BIN" --factory-startup -noaudio --python tests/run_blender_ui.py
else
  echo "  界面与信息面板                              －  跳过（无显示器也没有 xvfb-run）"
fi

echo "════════════════════════════════════════════════════════════════════"
if [ "$FAILED" -eq 0 ]; then
  echo "全部通过 ✓   真机 Blender ${VER:-?}"
else
  echo "有 $FAILED 个关卡没过 ✗   完整输出：$LOG"
fi

# 留一份机器可读的记录：谁问「这轮到底跑没跑真机」，看这个文件。
printf '{"mode":"real","blender":"%s","failed":%s,"when":"%s"}\n' \
  "${VER:-}" "$FAILED" "$(date -Iseconds)" > .testout-gate.json

exit "$FAILED"

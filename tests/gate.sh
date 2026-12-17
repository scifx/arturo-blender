#!/usr/bin/env bash
# 一条命令跑完所有关卡。
#
#   BLENDER_BIN=/path/to/blender tests/gate.sh
#   BLENDER_BIN=... BLENDER_BIN2=/path/to/other/blender tests/gate.sh   # 跨版本
#
# 没有 BLENDER_BIN 时只跑离线关卡（替身 bpy），CI 里也能用。
# 解释器随插件分发，所以不需要任何外部可执行文件。

set -u
cd "$(dirname "$0")/.."
FAILED=0
LOG=.testout-gate.log
: > "$LOG"

# 两个 Blender 轮流跑，1~2GB 的小机器上页缓存会把内存顶到 OOM
# （无显卡时 EEVEE 走软件渲染，峰值 1.6GB+）。每关之间让系统喘口气。
relax() {
  sync
  sudo -n sh -c 'echo 3 > /proc/sys/vm/drop_caches' 2>/dev/null || true
  sleep 2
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

run "网格内核（纯几何）"            python3 tests/check_meshkernel.py
run "离线端到端（替身 bpy）"        python3 tests/run_offline.py
run "运行时行为（替身 bpy）"        python3 tests/run_embedded.py
run "词表体检"                     python3 tools/check_vocab.py
run "属性语义一致性"               bash tests/arturo/run_attr_parity.sh
run "ensure 断言可靠性"          bash tests/arturo/ensure_parity.sh
run "词表与文档一致性"           python3 tests/check_dup_keys.py
run "签名与属性说明审计"         python3 tests/check_vocab_docs.py
run "文档例子体检"               python3 tests/check_examples.py
run "Arturo 方言自查"             python3 tests/check_arturo_dialect.py
run "pyart 一致性（对基准）"      python3 tools/audit_pyart_parity.py
run "批量矩阵与提案同步"          python3 tools/audit_batch.py --verify docs/提案-原语统一.md

for BIN in "${BLENDER_BIN:-}" "${BLENDER_BIN2:-}"; do
  [ -z "$BIN" ] && continue
  [ -x "$BIN" ] || { echo "跳过（找不到）: $BIN"; continue; }
  VER=$("$BIN" -b --factory-startup --python-expr \
        "import bpy;print('V='+bpy.app.version_string)" 2>/dev/null \
        | grep -oP '(?<=V=)[0-9.]+.*' | head -1)
  echo "──── 真机 Blender ${VER:-?} ────"
  run "  示例端到端"    "$BIN" -b --factory-startup --python tests/run_blender.py
  run "  词汇示例执行"  "$BIN" -b --factory-startup --python tests/run_vocab_examples.py
  run "  逐操作覆盖"    "$BIN" -b --factory-startup --python tests/run_blender_ops.py
  # 文档里的 ```arturo 代码块按篇首尾相接真跑一遍。语法体检看不出「词用错、
  # 物体不存在、参数形状不对」，这些只有真跑才暴露。
  run "  文档代码块执行"  "$BIN" -b --factory-startup --python tests/run_docs.py
  run "  网格数据保全"  "$BIN" -b --factory-startup --python tests/run_blender_mesh_data.py
  run "  运行时行为"    "$BIN" -b --factory-startup --python tests/run_embedded.py
  run "  插件安装/卸载" "$BIN" -b --factory-startup --python tests/run_blender_addon.py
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
done

echo "════════════════════════════════════════════════════════════════════"
if [ "$FAILED" -eq 0 ]; then
  echo "全部通过 ✓"
else
  echo "有 $FAILED 个关卡没过 ✗   完整输出：$LOG"
fi
exit "$FAILED"

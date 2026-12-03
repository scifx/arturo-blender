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
  if "$@" >"$one" 2>&1; then
    echo "✓  $(grep -E "^(通过|问题|覆盖率)" "$one" | tail -1)"
  else
    echo "✗  见 $LOG"
    FAILED=$((FAILED+1))
  fi
  cat "$one" >>"$LOG"; rm -f "$one"
  relax
}

echo "════════════════════════════════════════════════════════════════════"
echo " arturo-blender 全部关卡"
echo "════════════════════════════════════════════════════════════════════"

run "离线端到端（替身 bpy）"        python3 tests/run_offline.py
run "运行时行为（替身 bpy）"        python3 tests/run_embedded.py
run "词表体检"                     python3 tools/check_vocab.py
run "属性语义一致性"               bash tests/arturo/run_attr_parity.sh
run "ensure 断言可靠性"          bash tests/arturo/ensure_parity.sh

for BIN in "${BLENDER_BIN:-}" "${BLENDER_BIN2:-}"; do
  [ -z "$BIN" ] && continue
  [ -x "$BIN" ] || { echo "跳过（找不到）: $BIN"; continue; }
  VER=$("$BIN" -b --factory-startup --python-expr \
        "import bpy;print('V='+bpy.app.version_string)" 2>/dev/null \
        | grep -oP '(?<=V=)[0-9.]+.*' | head -1)
  echo "──── 真机 Blender ${VER:-?} ────"
  run "  示例端到端"    "$BIN" -b --factory-startup --python tests/run_blender.py
  run "  逐操作覆盖"    "$BIN" -b --factory-startup --python tests/run_blender_ops.py
  run "  网格数据保全"  "$BIN" -b --factory-startup --python tests/run_blender_mesh_data.py
  run "  运行时行为"    "$BIN" -b --factory-startup --python tests/run_embedded.py
  run "  插件安装/卸载" "$BIN" -b --factory-startup --python tests/run_blender_addon.py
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

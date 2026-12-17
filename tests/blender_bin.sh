#!/usr/bin/env bash
# 把 scifx/blender_bin 的安装目录包成 gate.sh 能用的「一个可执行文件」。
#
#   export BLENDER_BIN=$PWD/tests/blender_bin.sh
#   bash tests/gate.sh
#
# 也可以直接当 blender 用：
#
#   tests/blender_bin.sh -b --factory-startup --python tests/run_blender.py
#
# 界面关卡要用 bundle 自带的 Xvfb，那是**门禁那个 shell** 的 PATH 决定的，
# 而这个脚本只在自己的进程里设 PATH —— 所以多给一个 --env，把该导的一次吐出来：
#
#   eval "$(tests/blender_bin.sh --env)" && bash tests/gate.sh
#
# 它做三件事，都是踩出来的：
#   1. 清掉调用者环境里的 BLENDER_BIN —— run-blender.sh 自己也读这个变量当可执行文件，
#      不清就会 exec 自己，一路递归到 Argument list too long；
#   2. 把仓库自带的两组库（.blender-runtime / .blender-gui-runtime）塞进
#      LD_LIBRARY_PATH，并把自带的 Xvfb / xvfb-run 放进 PATH；
#   3. 无 GPU 时打开 Mesa llvmpipe 软件渲染（GALLIUM_DRIVER / LIBGL_ALWAYS_SOFTWARE …），
#      否则界面关卡一开窗口就崩，EEVEE 直接出空图。
#
# 位置可改：BLENDER_BIN_DIR=/path/to/blender_bin
# 有真显示器却想强制走 Xvfb：BLENDER_FORCE_XVFB=1

set -Eeuo pipefail

ROOT="${BLENDER_BIN_DIR:-$HOME/blender_bin}"
SELF="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/$(basename -- "${BASH_SOURCE[0]}")"
WRAPPER="$ROOT/run-blender.sh"
REAL_DIR="$ROOT/.blender"

die() { echo "$1" >&2; shift; for line in "$@"; do echo "  $line" >&2; done; exit 127; }

[ -x "$WRAPPER" ] || die "找不到 $WRAPPER" \
  "git clone https://github.com/scifx/blender_bin.git \"$ROOT\"" \
  "(cd \"$ROOT\" && ./setup.sh --gui-smoke)"
[ -d "$REAL_DIR" ] || die "Blender 还没解包：$REAL_DIR 不存在" \
  "先跑 (cd \"$ROOT\" && ./setup.sh --gui-smoke)"

G="$ROOT/.blender-gui-runtime"
R="$ROOT/.blender-runtime"

# 该导出的东西收集成一组 KEY=VALUE，--env 和 exec 两条路共用同一份。
ENV_LINES=()
LD_PARTS=()

if [ -d "$R/usr/lib/x86_64-linux-gnu" ]; then
  LD_PARTS+=("$R/usr/lib/x86_64-linux-gnu" "$R/lib/x86_64-linux-gnu")
fi

if [ -d "$G/usr/lib/x86_64-linux-gnu" ]; then
  ENV_LINES+=("PATH=$G/binxxx:$G/usr/bin:$PATH")
  LD_PARTS+=("$G/usr/lib/x86_64-linux-gnu" "$G/lib/x86_64-linux-gnu")
  ENV_LINES+=("LIBGL_DRIVERS_PATH=$G/usr/lib/x86_64-linux-gnu/dri")
  if [ -f "$G/usr/share/glvnd/egl_vendor.d/50_mesa.json" ]; then
    ENV_LINES+=("__EGL_VENDOR_LIBRARY_FILENAMES=$G/usr/share/glvnd/egl_vendor.d/50_mesa.json")
  fi
  ENV_LINES+=("GALLIUM_DRIVER=${GALLIUM_DRIVER:-llvmpipe}")
  ENV_LINES+=("LIBGL_ALWAYS_SOFTWARE=1")
fi

if [ ${#LD_PARTS[@]} -gt 0 ]; then
  LD_JOINED=$(IFS=:; echo "${LD_PARTS[*]}")
  ENV_LINES+=("LD_LIBRARY_PATH=$LD_JOINED${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}")
fi

for pair in "${ENV_LINES[@]}"; do export "$pair"; done

if [ -n "${BLENDER_FORCE_XVFB:-}" ]; then
  unset DISPLAY
fi

# 第 1 条规矩：run-blender.sh 用自己的 BLENDER_BIN 找可执行文件，必须清掉。
unset BLENDER_BIN

if [ "${1:-}" = "--env" ]; then
  for pair in "BLENDER_BIN=$SELF" "${ENV_LINES[@]}"; do
    printf "export %s='%s'\n" "${pair%%=*}" "${pair#*=}"
  done
  # 安装位置不是默认的 ~/blender_bin 时，把这个也带上，否则下次调用又找不到。
  if [ -n "${BLENDER_BIN_DIR:-}" ]; then
    printf "export BLENDER_BIN_DIR='%s'\n" "$ROOT"
  fi
  if [ -n "${BLENDER_FORCE_XVFB:-}" ]; then
    echo "unset DISPLAY"
  fi
  exit 0
fi

exec "$WRAPPER" "$@"

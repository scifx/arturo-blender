#!/usr/bin/env bash
# 把真机测试需要的东西准备好：Blender + 无显示器跑界面测试用的 Xvfb/GL。
#
#   tests/provision.sh                 # 装 Blender 5.3（项目唯一的宿主目标）
#   BL_VERSIONS="5.3.2" tests/provision.sh   # 5.3 系列里换个小版本
#   BL_DIR=~/blender tests/provision.sh
#
# 装完会打印 gate.sh 要用的环境变量。
#
# 下不动 download.blender.org 的机器（离网沙箱、某些 CI）请用现成的包：
#   https://github.com/scifx/blender_bin —— 分片归档 + 系统库 + Xvfb/Mesa，解包即用。
#   配好之后：eval "$(tests/blender_bin.sh --env)" && bash tests/gate.sh

set -u
BL_DIR="${BL_DIR:-$HOME/.cache/bl}"
BL_VERSIONS="${BL_VERSIONS:-5.3.0}"
mkdir -p "$BL_DIR"

# ---- 界面测试要的系统库（没有 sudo 就跳过，只是跑不了界面那一关） ----
if command -v apt-get >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
  echo "· 安装运行库与 Xvfb …"
  sudo -n apt-get -qq update >/dev/null 2>&1
  sudo -n apt-get -qq install -y --no-install-recommends \
    libx11-6 libxext6 libxrender1 libxi6 libxxf86vm1 libxfixes3 libsm6 libice6 \
    libgl1 libegl1 libxkbcommon0 libdbus-1-3 libgomp1 libxcb1 \
    xvfb libgl1-mesa-dri libglx-mesa0 libxrandr2 libxinerama1 libxcursor1 \
    >/dev/null 2>&1 && echo "  ✓ 系统库就绪" || echo "  ! 系统库没装全，界面关卡可能跑不了"
else
  echo "· 跳过系统库（没有 apt 或没有免密 sudo）"
fi

# ---- Blender ----
for V in $BL_VERSIONS; do
  SERIES="${V%.*}"
  DIR="$BL_DIR/blender-$V-linux-x64"
  if [ -x "$DIR/blender" ]; then
    echo "· Blender $V 已就位"
    continue
  fi
  echo "· 下载 Blender $V …"
  TARBALL="blender-$V-linux-x64.tar.xz"
  if curl -fsS -o "$BL_DIR/$TARBALL" \
       "https://download.blender.org/release/Blender$SERIES/$TARBALL"; then
    tar xf "$BL_DIR/$TARBALL" -C "$BL_DIR" && rm -f "$BL_DIR/$TARBALL"
    echo "  ✓ $DIR"
  else
    echo "  ✗ 下载失败：$V"
    echo "    —— 取不到 download.blender.org？这台机器的出网白名单里没有它。"
    echo "       换个能直连的机器跑这句，或把官方 tar.xz 手工解到 $BL_DIR。"
  fi
done

echo
echo "接下来："
for V in $BL_VERSIONS; do
  D="$BL_DIR/blender-$V-linux-x64/blender"
  [ -x "$D" ] || continue
  echo "  export BLENDER_BIN=$D"
  break
done
echo "  bash tests/gate.sh"

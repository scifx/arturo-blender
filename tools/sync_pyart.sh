#!/usr/bin/env bash
# 把 vendor/pyart 同步到上游的某个提交，并更新 PROVENANCE.md。
#
#   bash tools/sync_pyart.sh
#   PYART_REF=main PYART_REPO=https://github.com/scifx/pyart.git bash tools/sync_pyart.sh
set -eu
REPO="${PYART_REPO:-https://github.com/scifx/pyart.git}"
REF="${PYART_REF:-arena/89fc1122-pyart}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$ROOT/addon/arturo_blender/vendor/pyart"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "· 拉取 $REPO @ $REF"
git clone --depth 1 -b "$REF" "$REPO" "$TMP/pyart" >/dev/null 2>&1
SHA="$(cd "$TMP/pyart" && git rev-parse HEAD)"
DATE="$(cd "$TMP/pyart" && git log -1 --format=%cd --date=short)"

echo "· 替换 $DEST"
rm -rf "$DEST"; mkdir -p "$DEST"
cp -r "$TMP/pyart/arturo" "$DEST/"
find "$DEST" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true


P="$ROOT/addon/arturo_blender/vendor/PROVENANCE.md"
python3 - "$P" "$REF" "$SHA" "$DATE" <<'PY'
import re, sys
path, ref, sha, date = sys.argv[1:5]
s = open(path, encoding="utf-8").read()
s = re.sub(r"(\| 分支 \| )`[^`]*`", lambda m: m.group(1) + f"`{ref}`", s)
s = re.sub(r"(\| 提交 \| )`[^`]*`（[^）]*）",
           lambda m: m.group(1) + f"`{sha}`（{date}）", s)
open(path, "w", encoding="utf-8").write(s)
PY
echo "· 已更新到 $SHA ($DATE)"
echo "  记得跑：bash tests/gate.sh"

#!/usr/bin/env bash
# ensure 的双引擎边界对拍。
#
# 为什么要有这一关：示例 09-12 把物理结论压在 `ensure` 上。
# 一个会静默放行的断言，比没有断言更糟 —— 它会给出假绿灯。
#
# 实测结论（2026-12-02，原生 0.10.1-dev+43 对 pyart）：
#
#   写法                      原生        pyart
#   ensure -> true            通过        通过      ← 契约
#   ensure -> false           失败        失败      ← 契约
#   ensure -> null            **通过**    失败      ← 分叉
#   ensure -> 0               **通过**    失败      ← 分叉
#   ensure -> ""              **通过**    失败      ← 分叉
#   ensure -> <返回nothing>   **挂死**    **通过**  ← 两边都危险
#
# 原生只认显式 false，其它一概放行；pyart 更严，但源码里
# `if value is not V.VOID and not V.is_true(value)` 对 VOID 直接放行。
#
# 所以示例里一律写成 `ensure -> 条件 = true`：
# 不管条件是 null、0、还是 nothing，和 true 一比都是 false，两边都会红。
#
# 另：官方属性是 `.that`（signatures.py 里也是 that），
# 但 pyart 的实现读的是 `.message` —— 别在脚本里用 ensure 的属性。
#
# 用法：ARTURO_BIN=/path/to/arturo bash tests/arturo/ensure_parity.sh
set -u

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
PYART="$ROOT/addon/arturo_blender/vendor/pyart"
NATIVE="${ARTURO_BIN:-}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

PASS=0
FAIL=0
HAVE_NATIVE=0
[ -n "$NATIVE" ] && [ -x "$NATIVE" ] && HAVE_NATIVE=1

run_pyart() {
  ( cd "$PYART" && timeout 20 python3 -m arturo "$TMP/c.art" ) >/dev/null 2>&1
  echo $?
}
run_native() {
  timeout 20 "$NATIVE" "$TMP/c.art" >/dev/null 2>&1
  echo $?
}

# 契约用例：两边必须都符合期望，且彼此一致。示例就靠这些写法。
contract() {
  local name="$1" code="$2" want="$3"
  printf '%s\n' "$code" > "$TMP/c.art"
  local pe ne note=""
  pe=$(run_pyart)
  [ "$pe" != "$want" ] && note="pyart 退出码 $pe，期望 $want"
  if [ "$HAVE_NATIVE" = 1 ]; then
    ne=$(run_native)
    [ -z "$note" ] && [ "$ne" != "$want" ] && note="原生退出码 $ne，期望 $want"
  fi
  if [ -z "$note" ]; then
    PASS=$((PASS + 1)); printf '  ✓ %-28s\n' "$name"
  else
    FAIL=$((FAIL + 1)); printf '  ✗ %-28s %s\n' "$name" "$note"
  fi
}

# 已知分叉：记录当前真实行为，变了就报出来（但不是契约，不该拿来写脚本）。
divergence() {
  local name="$1" code="$2" want_native="$3" want_pyart="$4"
  printf '%s\n' "$code" > "$TMP/c.art"
  local pe ne note=""
  pe=$(run_pyart)
  [ "$pe" != "$want_pyart" ] && note="pyart 变了：$pe（记录值 $want_pyart）"
  if [ "$HAVE_NATIVE" = 1 ]; then
    ne=$(run_native)
    [ -z "$note" ] && [ "$ne" != "$want_native" ] && note="原生变了：$ne（记录值 $want_native）"
  fi
  if [ -z "$note" ]; then
    PASS=$((PASS + 1)); printf '  ✓ %-28s 已知分叉，行为未变\n' "$name"
  else
    FAIL=$((FAIL + 1)); printf '  ✗ %-28s %s\n' "$name" "$note"
  fi
}

echo "ensure 边界对拍"
[ "$HAVE_NATIVE" = 1 ] || echo "  · 没有原生 arturo，只验 pyart"

echo "— 契约（示例只准用这些写法）—"
contract "真"                'ensure -> true'                     0
contract "假"                'ensure -> false'                    1
contract "比较式为假"        'ensure -> 1 = 2'                    1
contract "块形式 真"         'ensure [ 2 > 1 ]'                   0
contract "块形式 假"         'ensure [ 2 < 1 ]'                   1
contract "不吞后续断言"      'ensure -> true
ensure -> true
ensure -> false'                                                  1
# 下面三条是示例实际采用的守卫写法：和 true 显式比，堵住 null/0/VOID
contract "守卫 真 = true"    'ensure -> true = true'              0
contract "守卫 null = true"  'ensure -> null = true'              1
contract "守卫 VOID = true"  'f: $[x][ ]
ensure -> (f 1) = true'                                           1

echo "— 已知分叉（别拿来写脚本）—"
divergence "裸 null"   'ensure -> null' 0 1
divergence "裸 0"      'ensure -> 0'    0 1
divergence "裸 空串"   'ensure -> ""'   0 1

echo "通过 $PASS 项，失败 $FAIL 项"
[ "$FAIL" -eq 0 ]

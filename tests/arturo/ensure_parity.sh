#!/usr/bin/env bash
# ensure 的双引擎边界对拍。
#
# 为什么要有这一关：示例 09-12 把物理结论压在 `ensure` 上。
# 一个会静默放行的断言，比没有断言更糟 —— 它会给出假绿灯。
#
# 实测结论（2026-12-03，原生 0.10.1-dev+43 对 pyart master 0831545）：
#
#   写法                      原生      pyart     说明
#   ensure -> true            通过      通过
#   ensure -> false           失败      失败      只有显式 false 才算失败
#   ensure -> null            通过      通过      ← 注意：放行
#   ensure -> 0               通过      通过      ← 注意：放行
#   ensure -> ""              通过      通过      ← 注意：放行
#   ensure -> <返回nothing>   失败      失败
#
# **两边现在完全一致**（pyart 升级到 master 之后；此前 pyart 对 null/0/""
# 判失败、对 nothing 放行，和原生正好相反，那三条分叉已经消失）。
#
# 但一致不等于安全：`ensure -> null` 是**放行**的。条件表达式万一拼错名字、
# 或者取到一个不存在的字段，结果就是 null —— 断言等于没写。
#
# 所以示例里一律写成 `ensure -> 条件 = true`：
# null / 0 / "" / nothing 和 true 一比都是 false，一定会红。
#
# 另：ensure 的属性是 `.that`（上游已对齐，早先 pyart 错读成 `.message`）。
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

# 这三条两边都**放行** —— 正因为放行，才必须用上面的 `= true` 守卫。
# 行为变了就报出来：它直接决定示例里的断言靠不靠谱。
echo "— 放行用例（所以才需要 = true 守卫）—"
contract "裸 null 放行"   'ensure -> null' 0
contract "裸 0 放行"      'ensure -> 0'    0
contract "裸 空串 放行"   'ensure -> ""'   0
# 属性名：上游是 .that
contract "ensure.that 消息" 'ensure.that: "自定义说明" -> false' 1

echo "通过 $PASS 项，失败 $FAIL 项"
[ "$FAIL" -eq 0 ]

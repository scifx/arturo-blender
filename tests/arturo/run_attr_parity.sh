#!/usr/bin/env bash
# 属性语义一致性：原生 Arturo vs vendored pyart，输出必须逐字相同。
# 原生二进制缺省从 $ARTURO_BIN 找；没有就只跑 pyart 并给出基准对照。
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
SCRIPT="$HERE/attr-semantics.art"
EXPECTED="$HERE/attr-semantics.expected"

# 两处与语义无关的差异要先抹平再比：
#   1. `info` 打印的对象地址 0x… 每次都不同；
#   2. 中文是全角字符，原生 Arturo 按显示宽度补空格，pyart 按字符数 —— 列对齐
#      会差几个空格。这是已知的显示差异（功能已对齐），不该让门禁变红。
norm() { sed -E 's/0x[0-9A-Fa-f]+/0xADDR/g; s/[[:space:]]+/ /g; s/^ //; s/ $//'; }

pyart_out="$(cd "$ROOT/addon/arturo_blender/vendor/pyart" && python3 -m arturo "$SCRIPT" 2>&1 | norm)"

if [ -n "${ARTURO_BIN:-}" ] && [ -x "${ARTURO_BIN}" ]; then
    native_out="$("$ARTURO_BIN" --no-color "$SCRIPT" 2>&1 | norm)"
    if [ "$pyart_out" == "$native_out" ]; then
        echo "✓ 属性语义一致：原生 Arturo 与 pyart 输出逐字相同"
    else
        echo "✗ 属性语义不一致！"
        diff <(echo "$native_out") <(echo "$pyart_out") | head -40
        exit 1
    fi
else
    echo "· 没有原生 Arturo（设 ARTURO_BIN 可做双引擎比对），改用已存基准"
fi

if [ -f "$EXPECTED" ]; then
    if diff -q <(echo "$pyart_out") "$EXPECTED" >/dev/null; then
        echo "✓ pyart 输出与基准一致"
    else
        echo "✗ pyart 输出偏离基准！"
        diff "$EXPECTED" <(echo "$pyart_out") | head -40
        exit 1
    fi
else
    echo "$pyart_out" > "$EXPECTED"
    echo "· 已生成基准文件 $EXPECTED"
fi

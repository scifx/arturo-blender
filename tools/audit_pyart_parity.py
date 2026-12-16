#!/usr/bin/env python3
"""pyart 与原生 Arturo 的语法/语义一致性审计。

同一份语料（`tests/arturo/parity/*.art`）分别交给两个引擎跑一遍：

    原生 Arturo   （$ARTURO_BIN，官方二进制 —— 它是**基准**）
    vendored pyart（addon/arturo_blender/vendor/pyart —— 用户实际用的）

有原生二进制时实时比对；没有时退化成「pyart 对本仓库存的基准」
（`tests/arturo/parity.expected`，由原生跑出来，不是 pyart 自己写的）。

**已知差异**记在 `tests/arturo/parity.known-diffs`：一行一条，
`用例名<TAB>结论`。它们照样会被打印出来，但不算失败 —— 差异必须是
「有人看过、写清楚了」的，不能是「红了就加进白名单」。

用法::

    ARTURO_BIN=/path/to/arturo python3 tools/audit_pyart_parity.py
    ARTURO_BIN=/path/to/arturo python3 tools/audit_pyart_parity.py -v
    ARTURO_BIN=/path/to/arturo python3 tools/audit_pyart_parity.py --write-expected
    python3 tools/audit_pyart_parity.py            # 只对基准（门禁用这条）

退出码：全部一致（或只剩已知差异）0；出现新差异 1；基准缺失 2。
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CASES = os.path.join(ROOT, "tests", "arturo", "parity")
PYART_DIR = os.path.join(ROOT, "addon", "arturo_blender", "vendor", "pyart")
EXPECTED = os.path.join(ROOT, "tests", "arturo", "parity.expected")
KNOWN = os.path.join(ROOT, "tests", "arturo", "parity.known-diffs")

TIMEOUT = 20

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
#: 和语言行为无关的噪声，比对前抹平：
#: 路径、行号、对象地址、错误框里的源码行、Hint 建议词。
_NOISE = [
    (re.compile(r"0x[0-9A-Fa-f]+"), "0xADDR"),
    (re.compile(r"(?m)^\s*[┃║│].*$"), ""),
    (re.compile(r"(?m)^\s*\d+\s*║.*$"), ""),
    (re.compile(r"/[^\s:]*/parity/[^\s:]+"), "<case>"),
    (re.compile(r"(?i)line[: ]+\d+"), "line N"),
    (re.compile(r"(?s)\s*Hint:.*$"), ""),
    (re.compile(r"\s+"), " "),
]


def normalize(text: str) -> str:
    text = _ANSI.sub("", text)
    for pattern, repl in _NOISE:
        text = pattern.sub(repl, text)
    return text.strip()


def run(cmd: list[str], cwd: str | None = None) -> tuple[int, str]:
    try:
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                              timeout=TIMEOUT, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return 124, "<timeout>"
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    return proc.returncode, normalize(out + "\n" + err if err else out)


def kind_of(status: int) -> str:
    if status == 124:
        return "timeout"
    return "ok" if status == 0 else "error"


def same(kind_a: str, out_a: str, kind_b: str, out_b: str) -> bool:
    """两边怎么算一致。

    正常跑完：逐字比 stdout（抹平噪声之后）。
    **都报错：只比「是否报错」**，不比文案 —— 错误措辞本来就不该逐字相同
    （原生带建议词、pyart 不带）。一边报错一边不报，那才是真差异。
    """
    if kind_a in ("error", "timeout") or kind_b in ("error", "timeout"):
        return kind_a == kind_b
    return out_a == out_b


def load_baseline() -> dict[str, tuple[str, str]]:
    rows: dict[str, tuple[str, str]] = {}
    if not os.path.exists(EXPECTED):
        return rows
    for line in open(EXPECTED, encoding="utf-8"):
        line = line.rstrip("\n")
        if "\t" not in line or line.startswith("#"):
            continue
        name, rest = line.split("\t", 1)
        kind, _, output = rest.partition("\t")
        rows[name] = (kind, output)
    return rows


def load_known() -> dict[str, str]:
    rows: dict[str, str] = {}
    if not os.path.exists(KNOWN):
        return rows
    for line in open(KNOWN, encoding="utf-8"):
        line = line.rstrip("\n")
        if not line or line.startswith("#"):
            continue
        name, _, why = line.partition("\t")
        rows[name.strip()] = why.strip()
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-v", "--verbose", action="store_true", help="逐条打印两边输出")
    ap.add_argument("--write-expected", action="store_true",
                    help="用原生 Arturo 重写基准（没有原生就别写）")
    ap.add_argument("--only", default="", help="只跑文件名含这个串的用例")
    args = ap.parse_args()

    binary = os.environ.get("ARTURO_BIN", "")
    have_native = bool(binary) and os.access(binary, os.X_OK)

    cases = sorted(f for f in os.listdir(CASES) if f.endswith(".art"))
    if args.only:
        cases = [c for c in cases if args.only in c]
    if not cases:
        print("没找到用例 —— tests/arturo/parity/ 是空的？")
        return 2

    baseline = load_baseline()
    known = load_known()

    if args.write_expected:
        if not have_native:
            print("✗ 没有原生 Arturo（设 ARTURO_BIN）：基准必须由原生跑出来，"
                  "拿 pyart 自己当基准等于没基准。")
            return 2
        lines = ["# pyart 一致性基准：由原生 Arturo 跑出来，别手改。",
                 "# 格式：用例名<TAB>ok|error<TAB>归一化输出"]
        for name in cases:
            rc, out = run([binary, "--no-color", os.path.join(CASES, name)])
            lines.append(f"{name}\t{kind_of(rc)}\t{out}")
            print(f"  · {name}  {kind_of(rc)}")
        open(EXPECTED, "w", encoding="utf-8").write("\n".join(lines) + "\n")
        print(f"\n· 基准已写入 {os.path.relpath(EXPECTED, ROOT)}（{len(cases)} 条）")
        return 0

    if not have_native and not baseline:
        print("✗ 既没有原生 Arturo，也没有基准文件。先跑一次 --write-expected。")
        return 2

    engine = "原生 Arturo" if have_native else "基准(原生跑出来的)"
    print(f"pyart 一致性：{len(cases)} 条用例，基准来自 {engine}"
          + (f"；已知差异 {len(known)} 条" if known else ""))

    bad, known_hit, missing = [], [], []
    for name in cases:
        path = os.path.join(CASES, name)
        rc_p, out_p = run([sys.executable, "-m", "arturo", "--no-color", path],
                          cwd=PYART_DIR)
        kind_p = kind_of(rc_p)

        if have_native:
            rc_n, out_n = run([binary, "--no-color", path])
            kind_n, ref = kind_of(rc_n), out_n
        elif name in baseline:
            kind_n, ref = baseline[name]
        else:
            missing.append(name)
            continue

        ok = same(kind_p, out_p, kind_n, ref)
        if ok:
            tag = "✓"
        elif name in known:
            tag = "≈"
            known_hit.append(name)
        else:
            tag = "✗"
            bad.append(name)
        print(f"  {tag} {name:32s} {kind_p:8s}")
        if args.verbose or tag == "✗" or (tag == "≈" and args.verbose):
            print(f"      pyart   : {out_p[:300]!r}")
            print(f"      {engine[:6]:<7s} : {ref[:300]!r}")

    if missing:
        print(f"\n⚠ 基准缺 {len(missing)} 条：{', '.join(missing[:6])}"
              f"{' …' if len(missing) > 6 else ''}（--write-expected 补）")

    if known_hit and not args.verbose:
        print(f"  ≈ 已知差异 {len(known_hit)} 条（见 tests/arturo/parity.known-diffs）")

    total = len(cases) - len(missing)
    print(f"\n问题 {len(bad)} 项（{total} 条用例：一致 "
          f"{total - len(known_hit) - len(bad)}，已知差异 {len(known_hit)}）")
    if bad:
        print("新差异：" + "、".join(bad))
        return 1
    return 0 if not missing else 2


if __name__ == "__main__":
    raise SystemExit(main())

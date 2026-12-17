#!/usr/bin/env python3
"""Arturo 方言检查：把「能通过 pyart、但在原生 Arturo 里站不住」的写法揪出来。

**边界先说清楚**：语法与解析器归 pyart 与原生 Arturo，本仓库不实现、
也不替它们判定语法。这份脚本只做一件事 —— 扫**我们自己**写的那几个 `.art`
与文档代码块，把「曾经真让人卡过」的写法列出来提醒。

规则分两档：`error` 是会让原生 Arturo 跑不起来的硬事实（这一类拦下来值得）；
`hint` 只是「读起来容易误判」的提醒，**不改退出码**。用一条正则去判语法，
本来就是越界的事，所以越界的那些只能当提示。

为什么单独一关：`tests/check_examples.py` 只保证「pyart 读得懂」，
而用户拿到的文档最终是要在**原生 Arturo** 上也说得通的。两者之间有一小撮
差异（`try?`、`(…)\\字段`、`<=`、负数实参…），每一条都真让人卡过。
这份清单与 `docs/arturo-语法差异报告.md` 一一对应。

扫描范围：仓库里所有 `.art` 文件 + Markdown 里标了 `arturo` 的代码块。
`tests/arturo/parity/` 跳过 —— 那里的语料**故意**包含这些写法。

    python3 tests/check_arturo_dialect.py
    python3 tests/check_arturo_dialect.py -v      # 打印每条命中的上下文
"""

from __future__ import annotations

import argparse
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP_DIRS = {".git", ".testout", ".testout-blender", "__pycache__", "build", "dist"}
SKIP_PATHS = {os.path.join("tests", "arturo", "parity")}

#: 规则分成两档：
#:
#: * ``error`` —— 会让**原生 Arturo 跑不起来**的写法（语法/按键的硬事实）。
#: * ``hint``  —— 只是「读起来容易误判」的提醒，**不判定语义**。
#:
#: 为什么要有 hint 这一档：语法归 pyart 与原生 Arturo 管，本仓库只做自己
#: 那几个 `.art` 与文档代码块的自查。把提醒写成硬失败，等于让一个
#: 正则去接管解析器的判断 —— 那不是它该干的事。
#:
#: 规则表：(编号, 正则, 说明, 正确写法, 严重级别)
RULES = [
    ("D1", re.compile(r"\btry\?"),
     "`try?` 是 pyart 方言，原生 Arturo 只有 `try`",
     "改用 `try [ ... ]` / `try -> ...`", "error"),
    ("D2", re.compile(r"(?<![<>=])\s<=\s"),
     "小于等于写作 `=<`，`<=` 不是词（报错还会岔到 Identifier not found）",
     "改成 `=<`", "error"),
    ("D3", re.compile(r"=>"),
     "隐式参数 `=>` 在 Arturo 0.10 已不支持（原生静默吐 `&`，pyart 直接报错）",
     "改用 `'x -> x * 2` 或 `[x][ ... ]`", "error"),
    ("D4", re.compile(r"\)\s*\\"),
     "括号调用后面不能直接接路径（两个引擎都报 Identifier not found: this）",
     "先把结果绑到变量，再 `变量\\字段`", "error"),
    ("D5", re.compile(r"\b\d+\.\.\d+\\\d"),
     "对范围字面量取下标两边都不可靠（原生不输出、pyart 输出整个范围）",
     "先绑定变量再取下标", "error"),
    ("D6", re.compile(r"(?<![\w\u4e00-\u9fff.])[A-Za-z_][A-Za-z0-9_]*[ \t]+-\d"),
     "`f -1` 在原生里会被当成减法，静默丢输出（负数实参要加括号）",
     "写成 `f (-1)`；真要做减法就写 `f - 1`", "error"),
    # D7 只查「赋值左边」：`名字: 值` 里名字出现空格，就是两个词。
    # Arturo 全靠空格切词，中文可以当名字，但名字本身不能断开 ——
    # `点 们: 读取顶点 …` 会被读成「调用 点，参数是 们: 读取顶点 …」。
    ("D7", re.compile(r"^[ \t]*([^\s:：、，。；\"()\[\]{}|.]+[ \t]+[^\s:：、，。；\"()\[\]{}|.]+)[ \t]*[:：](?=\s)"),
     "变量名里不能有空格 —— Arturo 用空格切词，`甲 乙:` 是两个词不是一个名字",
     "名字写成连着的：`甲乙: 值`（中文可以，空格不行）", "hint"),
]

_STRING = re.compile(r'"(?:[^"\\]|\\.)*"')


def mask_dicts(line: str) -> str:
    """把 `#[ … ]` 字典字面量整段抹成空格。

    D7 只看「赋值左边」，而字典里 `#[宽: 1 高: 2]` 的 `1 高:` 长得跟
    「名字带空格」一模一样。字面量里的键本来就不是变量，先抹掉再判。
    """
    out = list(line)
    depth = 0
    i = 0
    while i < len(line) - 1:
        if line[i] == "#" and line[i + 1] == "[":
            depth += 1
            i += 2
            continue
        if depth and line[i] == "[":
            depth += 1
        elif depth and line[i] == "]":
            depth -= 1
        if depth:
            out[i] = " "
        i += 1
    return "".join(out)


def strip_noise(line: str) -> str:
    """去掉注释和字符串，免得在注释 / 文案里误报。"""
    out = []
    quoted = False
    prev = ""
    for ch in line:
        if ch == '"' and prev != "\\":
            quoted = not quoted
            out.append(" " if quoted else '"')
            prev = ch
            continue
        if ch == ";" and not quoted:
            break
        out.append(" " if quoted else ch)
        prev = ch
    return "".join(out)


def md_arturo_blocks(path: str):
    """Markdown 里 ```arturo 代码块的 (起始行号, [行])。"""
    blocks, cur, start = [], None, 0
    fence = re.compile(r"^```([A-Za-z0-9_+-]*)\s*$")
    with open(path, encoding="utf-8") as fh:
        for number, line in enumerate(fh, start=1):
            line = line.rstrip("\n")
            if cur is None:
                m = fence.match(line)
                if m:
                    cur = [] if m.group(1).lower() == "arturo" else None
                    start = number + 1
                continue
            if line.strip() == "```":
                blocks.append((start, cur))
                cur = None
                continue
            cur.append(line)
    return blocks


def walk():
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        rel_dir = os.path.relpath(dirpath, ROOT)
        if any(rel_dir == p or rel_dir.startswith(p + os.sep) for p in SKIP_PATHS):
            continue
        for name in sorted(filenames):
            if name.endswith((".art", ".md")):
                yield os.path.join(dirpath, name)


def scan_text(lines, first_line: int, where: str):
    hits = []
    for offset, raw in enumerate(lines):
        code = mask_dicts(strip_noise(raw))
        for rid, pattern, why, fix, level in RULES:
            if pattern.search(code):
                hits.append((where, first_line + offset, rid, raw.strip(), why, fix, level))
    return hits


def self_test() -> int:
    """拿语料反向验规则：规则一条都不命中，说明它已经失效了。

    `tests/arturo/parity/` 里本来就放着这些坏写法（那是差异语料），
    所以用它当**阳性样本**：每条规则都必须在里面命中至少一次。
    """
    corpus = os.path.join(ROOT, "tests", "arturo", "parity")
    seen: set[str] = set()
    for name in sorted(os.listdir(corpus)):
        if not name.endswith(".art"):
            continue
        with open(os.path.join(corpus, name), encoding="utf-8") as fh:
            hits = scan_text(fh.read().splitlines(), 1, name)
        seen.update(h[2] for h in hits)
    missing = [rid for rid, *_ in RULES if rid not in seen]
    for rid in sorted(seen):
        print(f"  ✓ {rid} 在语料里命中")
    if missing:
        print(f"  ✗ 这些规则在语料里一条都没命中，可能是写错了：{', '.join(missing)}")
        return 1
    print("方言规则自检：全部规则都能真的命中")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--self-test", action="store_true",
                    help="用差异语料反验规则是否还有效")
    args = ap.parse_args()

    if args.self_test:
        return self_test()

    hits = []
    files = 0
    for path in walk():
        rel = os.path.relpath(path, ROOT)
        files += 1
        if path.endswith(".art"):
            with open(path, encoding="utf-8") as fh:
                hits += scan_text(fh.read().splitlines(), 1, rel)
        else:
            for start, lines in md_arturo_blocks(path):
                hits += scan_text(lines, start, rel)

    errors = [h for h in hits if h[6] == "error"]
    hints = [h for h in hits if h[6] != "error"]

    for where, line, rid, snippet, why, fix, _level in errors:
        print(f"  ✗ {where}:{line}  [{rid}] {snippet[:70]}")
        print(f"      {why}")
        print(f"      改法：{fix}")
    for where, line, rid, snippet, why, fix, _level in hints:
        print(f"  · {where}:{line}  [{rid}] {snippet[:70]}")
        print(f"      提醒：{why}（语法本身由 pyart / 原生 Arturo 判，这里只是提示）")

    summary = f"问题 {len(errors)} 项"
    if hints:
        summary += f"，提示 {len(hints)} 项"
    summary += f"（扫描 {files} 个文件）"
    if not hits:
        summary += " —— 全部写法都能被原生 Arturo 接受"
    print("\n" + summary)
    if hits and args.verbose:
        print("对照表见 docs/arturo-语法差异报告.md")
    # 提示不改退出码 —— 判定语法不是这份脚本的职责。
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())

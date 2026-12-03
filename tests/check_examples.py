#!/usr/bin/env python3
"""把 `@op(examples=...)` 里的每一条例子都过一遍 attrlint。

为什么要有这一关：例子是用户第一眼会抄的东西。而属性写错位置
（写在最后一个位置参数之后）**不报错、只是静默失效** —— 抄过去的人
会以为自己写对了，查半天查不出来。

真事：`刚体开关 平台 false .由动画驱动` 就是这么混进文档的，
生成词典的时候才看出来。

第二件真事：`docs/配方.md` 里写过一个 `循环`（真名是 `loop`），
十三关门禁一关都没拦住 —— 因为这关当时只看 `@op(examples=)`，
手写的 Markdown 代码块没人管。所以现在连配方一起扫：
凡是出现在代码块里、却既不是已知词也不是局部变量的词，一律报出来。

    python3 tests/check_examples.py
"""
from __future__ import annotations

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "addon"))
sys.path.insert(0, os.path.join(ROOT, "tests", "fakebpy"))

from arturo_blender.core import artwords, attrlint  # noqa: E402
from arturo_blender.core.registry import REGISTRY  # noqa: E402


def build_interp(locale: str):
    """搭一个只用来做静态检查的解释器：注册了全部词，但不跑任何东西。"""
    pyart = artwords.load_pyart()
    interp = pyart.Interpreter()

    def never(_op_id, _args, _opts):
        # 只做静态检查，一个 op 都不会真跑到
        raise AssertionError("静态检查不该调用任何 op")

    artwords.register_ops(interp, locale, never)
    return pyart, interp


def md_blocks(path: str):
    """抠出 Markdown 里的 ``` 代码块（连同起始行号，方便定位）。"""
    out, buf, start = [], None, 0
    for i, line in enumerate(open(path, encoding="utf-8"), 1):
        if line.startswith("```"):
            if buf is None:
                buf, start = [], i + 1
            else:
                out.append((start, "".join(buf)))
                buf = None
        elif buf is not None:
            buf.append(line)
    return out


def stdlib_words() -> set[str]:
    """`stdlib/*.art` 里用 Arturo 写的成品词 —— 它们不在 REGISTRY 里，
    但照样是合法的词（哲学二：Python 写原子，Arturo 写成品词）。"""
    out = set()
    d = os.path.join(ROOT, "addon", "arturo_blender", "stdlib")
    for fn in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if fn.endswith(".art"):
            src = open(os.path.join(d, fn), encoding="utf-8").read()
            out |= set(re.findall(r"^([^\s:;]+):\s*function", src, re.M))
    return out


def declared_names(code: str) -> set[str]:
    """这段代码里「自己造出来」的名字：变量、块参数、函数形参。"""
    out = set(re.findall(r"^\s*([^\s:;|]+):", code, re.M))
    out |= set(re.findall(r"'([^\s\[\]]+)", code))
    # function [ 形参 :类型 ... ][ 函数体 ]  —— 第一个方括号里是形参
    for block in re.findall(r"function(?:\.\w+)*\s*\[(.*?)\]", code, re.S):
        out |= set(re.findall(r"^\s*([^\s:]+)\s+:", block, re.M))
    return out


def unknown_words(code: str, parse, known, known_local) -> list[str]:
    """找出「摆在动词位置、却谁也不认识」的头词。

    只看每一行的**头词**（`变量:` 赋值和行首 `|` 后面也算头词位置）——
    词只会出现在那儿。字符串、注释、`\字段` 取值一律先剥掉，
    免得把 "~/输出" 或 o\名称 里的字当成词。
    """
    local = known_local
    bad = []
    for line in code.splitlines():
        line = line.split(";")[0]                       # 去注释
        line = re.sub(r'~?"[^"]*"', " ", line)          # 去字符串
        line = re.sub(r"\\[^\s\\|\])（]+", " ", line)      # 去 \字段
        line = line.lstrip()
        line = re.sub(r"^\|\s*", "", line)               # 行首管道
        # 变量赋值才剥；`倒角.名称:` 是「词 + 属性」，剥了就把词弄丢了
        line = re.sub(r"^[^\s:.]+:\s+", "", line)
        line = re.sub(r"^[\[\]()]+\s*", "", line)
        m = re.match(r"([^\s.:(\[]+)", line)
        if not m:
            continue
        w = m.group(1)
        if (w in local or w in known or w in bad
                or not re.search(r"[A-Za-z\u4e00-\u9fff]", w)
                or re.fullmatch(r"[-+]?[\d.]+", w)):
            continue
        bad.append(w)
    return bad


def main() -> int:
    pyart, interp = build_interp("zh-Hans")
    known = attrlint.known_words(interp)
    extra = stdlib_words()      # Arturo 写的成品词，attrlint 不认识
    parse = pyart.parser.parse

    n_ex = 0
    problems = []
    for op_id in sorted(REGISTRY):
        for ex in REGISTRY[op_id].examples or ():
            n_ex += 1
            try:
                found = attrlint.check(ex, parse, known)
            except Exception as exc:  # noqa: BLE001
                problems.append((op_id, ex, f"解析不了：{exc}"))
                continue
            for item in found:
                problems.append((op_id, ex, "；".join(attrlint.describe([item]))))

    # ---- 手写的 Markdown 代码块 ----
    n_md = 0
    for rel in ("docs/配方.md",):
        path = os.path.join(ROOT, rel)
        if not os.path.exists(path):
            continue
        blocks = md_blocks(path)
        # 变量是**整篇**攒的：配方里常常上一段定义、下一段接着用
        doc_local = set()
        for _, code in blocks:
            doc_local |= declared_names(code)
        for lineno, code in blocks:
            if not code.strip():
                continue
            n_md += 1
            where = f"{rel}:{lineno}"
            try:
                found = attrlint.check(code, parse, known)
            except Exception as exc:  # noqa: BLE001
                problems.append((where, code.strip()[:60], f"解析不了：{exc}"))
                continue
            for item in found:
                problems.append((where, code.strip()[:60],
                                 "；".join(attrlint.describe([item]))))
            for w in unknown_words(code, parse, known, doc_local | extra):
                problems.append((where, code.strip()[:60],
                                 f"不认识的词：{w}"))

    print("=" * 72)
    print(f" 文档例子体检 —— {n_ex} 条例子（{len(REGISTRY)} 个词）"
          f" + {n_md} 段配方代码")
    print("=" * 72)
    total = n_ex + n_md
    if not problems:
        print(f"通过 {total} 项，失败 0 项")
        return 0
    for op_id, ex, why in problems:
        print(f"  ✗ {op_id}")
        print(f"      例子：{ex}")
        print(f"      {why.strip()}")
    print(f"通过 {total - len(problems)} 项，失败 {len(problems)} 项")
    return 1


if __name__ == "__main__":
    sys.exit(main())

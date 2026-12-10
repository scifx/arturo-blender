#!/usr/bin/env python3
"""词表字典的重复键 + 文档属性名与运行时是否一致。

两件事放一关，因为它们是同一类毛病：**错了不报错，只是悄悄没效果**。

为什么单独设一关：Python 的字典字面量里写重了同一个键**不报错**，
后面那个悄悄把前面的覆盖掉。词表文件几百行、按模块分块写，
在第 30 行和第 210 行各写一次 `"edges"` 是太容易发生的事。

真实事故：给 `倒角.边` 加选项时在前面补了 `"edges": "边"`，而文件后面
早就有 `"edges": "边表"`。结果新选项名字没生效，更糟的是同一轮里
`"objects"` 把既有的 `物体数` 覆盖成了 `物体表`，让一个**毫不相干**的
物理示例在运行时报 `Key not found` —— 从报错现场完全看不出是词表的锅。
"""

from __future__ import annotations

import ast
import collections
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
TARGETS = ("tools/authoring/zh.py", "tools/authoring/en.py")


def dup_keys(path: pathlib.Path):
    """返回 [(字典名, 键, [出现行号], [各处的值])]"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict)):
            continue
        name = getattr(node.targets[0], "id", None)
        if not name or not name.isupper():
            continue
        seen = collections.defaultdict(list)
        for k, v in zip(node.value.keys, node.value.values):
            if isinstance(k, ast.Constant) and isinstance(k.value, str):
                val = v.value if isinstance(v, ast.Constant) else "<非常量>"
                seen[k.value].append((k.lineno, val))
        for key, hits in seen.items():
            if len(hits) > 1:
                found.append((name, key, hits))
    return found


def doc_names_match_runtime() -> list:
    """词典里印的属性名，必须跟运行时真认的那个一致。

    属性名写错在 Arturo 里是**静默失效**：不报错，就是没反应。
    按 op 的文档小节逐项比较；布尔开关没有冒号，且同名参数在不同 op
    可以有不同译名，不能拿整份文档的全局字符串互相误判。
    """
    import json

    sys.path.insert(0, str(ROOT / "addon"))
    sys.path.insert(0, str(ROOT / "tests" / "fakebpy"))
    from arturo_blender.core import vocab          # noqa: PLC0415
    from arturo_blender.core.registry import REGISTRY  # noqa: PLC0415

    pack = json.loads((ROOT / "addon/arturo_blender/vocab/zh-Hans.json")
                      .read_text(encoding="utf-8"))
    sections = {}
    for path in (ROOT / "docs/词典").glob("*.md"):
        parts = re.split(r"(?m)^## ", path.read_text(encoding="utf-8"))
        for part in parts[1:]:
            match = re.search(r"<sub>.*?id `([^`]+)`</sub>", part, re.S)
            if match:
                sections[match.group(1)] = part

    bad = []
    for op_id, op in REGISTRY.items():
        word = pack["ops"].get(op_id, {}).get("word")
        section = sections.get(op_id)
        if not word or not section:
            continue
        for option in op.opts:
            real = vocab.param_word("zh-Hans", op_id, option.name)
            glob = (pack.get("paramWords") or {}).get(option.name, option.name)
            if real == glob:
                continue
            if option.type == "bool":
                boundary = r"(?![\w\u4e00-\u9fff])"
                has_wrong = re.search(r"\." + re.escape(glob) + boundary, section)
                has_right = re.search(r"\." + re.escape(real) + boundary, section)
            else:
                has_wrong = f".{glob}:" in section
                has_right = f".{real}:" in section
            if has_wrong and not has_right:
                bad.append((word, option.name, real, glob, option.type))
    return bad


def main() -> int:
    bad = 0
    for rel in TARGETS:
        path = ROOT / rel
        if not path.exists():
            continue
        for name, key, hits in dup_keys(path):
            bad += 1
            where = "、".join(f"第 {ln} 行 = {val!r}" for ln, val in hits)
            winner = hits[-1][1]
            same = len({v for _, v in hits}) == 1
            tag = "值相同，但仍该删掉多余的" if same else "★ 值不同，前面的被悄悄覆盖了"
            print(f"  ✗ {rel} 的 {name}['{key}'] 写了 {len(hits)} 次：{where}")
            print(f"      {tag}；实际生效的是 {winner!r}")
    for word, canon, real, wrong, opt_type in doc_names_match_runtime():
        bad += 1
        suffix = "" if opt_type == "bool" else ":"
        print(f"  ✗ 词典里「{word}」的 {canon} 印成了 .{wrong}{suffix}，"
              f"运行时真认的是 .{real}{suffix}")
        print("      属性名写错是静默失效，照文档抄的人只会觉得这个选项没用")
    if bad:
        print(f"\n问题 {bad} 处。重复键：字典字面量写重不会报错，只会静默取最后一个；"
              "\n文档名不符：属性名写错不报错，只是没反应。两类都靠人眼发现不了。")
        return 1
    print("  ✓ 词表字典没有重复键")
    return 0


if __name__ == "__main__":
    sys.exit(main())

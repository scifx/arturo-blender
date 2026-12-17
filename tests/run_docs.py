#!/usr/bin/env python3
"""文档执行体检：把 Markdown 里的 ```arturo 代码块拼起来真跑一遍。

语法体检（`tests/check_examples.py`）只能证明「解释器读得懂」；文档里更常见的
毛病是**词用错、物体不存在、参数形状不对** —— 这些只有真跑才暴露。

每篇文档的代码块按出现顺序首尾相接成一段脚本，在一个干净场景里执行一次：
文档本来就是「从头读到尾」写的，前一段建好的东西后一段直接用。

    blender -b --factory-startup --python tests/run_docs.py
    blender -b --factory-startup --python tests/run_docs.py -- --only 配方
    python tests/run_docs.py --list          # 不用 Blender，列一下抓到了哪些块
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# 按顺序体检的文档。加文档就往这里加一行。
# README 不在名单里：它是介绍页，代码块里有「别这样写」的反例，跑不通是故意的。
DOCS = [
    "docs/矢量与矩阵.md",
    "docs/配方.md",
    "docs/节点流分类.md",
    # 拓扑手术那篇：中间那条链就是「三个新词接得进流」的实物证据
    "docs/提案-断开与封口.md",
]

FENCE = re.compile(r"^```([A-Za-z0-9_+-]*)\s*$")


def blocks(path: str) -> list[list[str]]:
    """抓出文件里所有 ```arturo 代码块，丢掉空的。"""
    out, cur, kind = [], None, None
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if cur is None:
                m = FENCE.match(line)
                if m:
                    kind = m.group(1).lower()
                    cur = []
                continue
            if line.strip() == "```":
                if kind == "arturo" and any(x.strip() for x in cur):
                    out.append(cur)
                cur, kind = None, None
                continue
            cur.append(line)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="", help="只跑文件名里带这个字符串的文档")
    ap.add_argument("--list", action="store_true", help="只列代码块数量，不进 Blender")
    ap.add_argument("--verbose", action="store_true")
    # Blender 跑脚本时 sys.argv[0] 是 blender 自己，还有一堆 --factory-startup：
    # 参数只认 `--` 后面的；直接用 python3 跑（--list）时才从 argv[1:] 取。
    if "--" in sys.argv:
        argv = sys.argv[sys.argv.index("--") + 1:]
    elif sys.argv and sys.argv[0].endswith("run_docs.py"):
        argv = sys.argv[1:]
    else:
        argv = []
    args = ap.parse_args(argv)

    wanted = [d for d in DOCS if not args.only or args.only in d]
    picked = []
    for rel in wanted:
        path = os.path.join(ROOT, rel)
        if not os.path.exists(path):
            print(f"  ! 找不到 {rel}", flush=True)
            continue
        picked.append((rel, blocks(path)))
    total = sum(len(b) for _, b in picked)
    print(f"文档执行体检：{len(picked)} 篇 / {total} 个代码块", flush=True)
    for rel, bs in picked:
        print(f"  {rel}: {len(bs)} 块", flush=True)
    if args.list:
        return 0
    if not total:
        print("没有抓到任何 ```arturo 代码块 —— 围栏是不是漏了语言标记？", flush=True)
        return 1

    import bpy  # 真的 bpy，只在真正执行时才需要

    sys.path.insert(0, os.path.join(ROOT, "addon"))
    from arturo_blender.core.dispatch import DISPATCHER  # noqa: E402
    from arturo_blender.core.events import BUS  # noqa: E402
    from arturo_blender.core.service import SERVICE  # noqa: E402
    from arturo_blender.ops import _bl  # noqa: E402

    if not SERVICE.running:
        SERVICE.start("zh-Hans")

    def reset_scene():
        BUS.clear()
        _bl._SELECTION.clear()
        _bl._LAST_KIND.clear()
        bpy.ops.wm.read_factory_settings(use_empty=True)

    def run_source(source: str, name: str, timeout: float = 300.0):
        run = SERVICE.run_source(source, locale="zh-Hans", name=name)
        t0 = time.time()
        while run.running and (time.time() - t0) < timeout:
            if DISPATCHER.pump() == 0:
                time.sleep(0.003)
        DISPATCHER.pump()
        rc = run.wait(15)
        return rc, run.lines

    bad = []
    for rel, bs in picked:
        if not bs:
            continue
        source = "\n".join(
            f"; ---- {rel} 第 {i + 1} 块 ----\n" + "\n".join(b)
            for i, b in enumerate(bs)
        )
        reset_scene()
        rc, lines = run_source(source, f"docs:{rel}")
        errors = [l for l in lines if "Error" in l or "error" in l.lower()]
        if rc == 0 and not errors:
            print(f"  ✓ {rel}（{len(bs)} 块全跑通）", flush=True)
            if args.verbose:
                for l in lines:
                    print(f"      {l}", flush=True)
        else:
            bad.append(rel)
            print(f"  ✗ {rel}（rc={rc}）", flush=True)
            for l in lines[-25:]:
                print(f"      {l}", flush=True)
            # 合起来跑挂了，再按「前 i 块」逐次重跑，定位第一处失败。
            # 必须是累积的：文档后一段用的变量是前一段建的。
            for i in range(1, len(bs) + 1):
                reset_scene()
                rc1, lines1 = run_source("\n".join("\n".join(b) for b in bs[:i]),
                                         f"{rel}#1-{i}")
                if rc1 != 0:
                    print(f"      ↑ 第一处失败：第 {i} 块", flush=True)
                    for l in lines1[-12:]:
                        print(f"        {l}", flush=True)
                    break

    print(f"\n通过 {len(picked) - len(bad)} 篇，失败 {len(bad)} 篇", flush=True)
    if bad:
        for rel in bad:
            print(f"  - {rel}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    code = main()
    if "bpy" in sys.modules:
        # 在 Blender 里：别让交互命令行挂住
        sys.exit(code)
    raise SystemExit(code)

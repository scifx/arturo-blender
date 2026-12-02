#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""差分关卡：同一份脚本，两个后端，输出必须逐字节一样。

    方案 A（rpc）      官方 arturo 可执行文件 + 本机 HTTP/JSON
    方案 B（embedded） 随插件分发的 pyart，在进程内直接跑

这是嵌入式后端唯一的安全带。pyart 任何行为回归、我们值转换层的任何偏差，
都会在这里变成一条 diff —— 而不是等用户在真项目里撞上。

    python3 tests/run_differential.py                 # 替身 bpy，不需要 Blender
    blender -b --factory-startup --python tests/run_differential.py  # 真机
    python3 tests/run_differential.py --only 03

需要 ARTURO_BIN（或 PATH 上有 arturo）；没有就只能跑嵌入式那一侧，
此时脚本会明确跳过并说明原因，而不是假装通过。
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests", "fakebpy"))
sys.path.insert(0, os.path.join(ROOT, "addon"))

import bpy  # type: ignore # noqa: E402

#: 替身 bpy 也 import 得进来，所以靠它独有的 reset() 来区分真假。
REAL = not hasattr(bpy, "reset")

import time  # noqa: E402

from arturo_blender.core.dispatch import DISPATCHER  # noqa: E402
from arturo_blender.core.events import BUS  # noqa: E402
from arturo_blender.core.service import SERVICE  # noqa: E402
from arturo_blender.ops import _bl  # noqa: E402
from arturo_blender.ops import *  # noqa: F401,F403,E402


def reset_scene() -> None:
    """两个后端必须从**同一个**空场景出发，否则比的是残留不是行为。"""
    BUS.clear()
    _bl._SELECTION.clear()
    getattr(_bl, "_LAST_KIND", {}).clear()
    if REAL:
        bpy.ops.wm.read_factory_settings(use_empty=True)
    else:
        bpy.reset()

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"  {'✓' if ok else '✗'} {name}" + ("" if ok else f" — {detail}"))


# 这些东西每次跑都不一样，比对前先抹掉
SCRUB = [
    (re.compile(r"/tmp/[^\s'\"]*"), "<路径>"),
    (re.compile(r"\d{2}:\d{2}:\d{2}"), "<时间>"),
    (re.compile(r"0x[0-9a-fA-F]+"), "<地址>"),
]


def normalize(lines: list[str]) -> list[str]:
    out = []
    for line in lines:
        line = line.rstrip()
        if not line:
            continue
        for pat, rep in SCRUB:
            line = pat.sub(rep, line)
        out.append(line)
    return out


def run_on(backend: str, source: str, name: str, locale: str,
           binary: str, timeout: float = 300.0) -> tuple[int, list[str]]:
    SERVICE.stop()
    SERVICE.backend = backend
    reset_scene()
    SERVICE.start(locale=locale, locales=[locale], backend=backend)
    run = SERVICE.run_source(source, binary=binary, locale=locale, name=name)
    # 两个后端都要主线程来泵 bpy 调用队列：
    # rpc 的活儿来自 HTTP 线程，embedded 的来自脚本线程。
    t0 = time.time()
    while run.running and (time.time() - t0) < timeout:
        if DISPATCHER.pump() == 0:
            time.sleep(0.003)
    DISPATCHER.pump()
    code = run.wait(10)
    lines = list(run.lines)
    SERVICE.stop()
    return code, lines


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--binary", default=os.environ.get("ARTURO_BIN", "arturo"))
    # blender -b … --python x.py -- --only 03   ⇒ 只认 `--` 之后的部分；
    # 直接 python3 x.py --only 03                ⇒ 认全部。
    if "--" in sys.argv:
        argv = sys.argv[sys.argv.index("--") + 1:]
    elif REAL:
        argv = []          # 在 Blender 里但没给 --，剩下的都是 Blender 的参数
    else:
        argv = sys.argv[1:]
    args = ap.parse_args(argv)

    binary = args.binary
    have_rpc = bool(shutil.which(binary)) or (os.path.isfile(binary)
                                              and os.access(binary, os.X_OK))

    print("=" * 72)
    print(f" 差分：嵌入式 pyart ←→ 外部 arturo    （{'真机 Blender' if REAL else '替身 bpy'}）")
    print("=" * 72)
    if not have_rpc:
        print(f"  ! 找不到可执行的 arturo（{binary}），没法差分。")
        print("    装好后用 --binary 或 ARTURO_BIN 指定。")
        return 2

    ex_dir = os.path.join(ROOT, "examples")
    names = sorted(f for f in os.listdir(ex_dir) if f.endswith(".art"))
    if args.only:
        names = [f for f in names if args.only in f]

    for fname in names:
        # 事件示例要等 3 秒真实时间，两边都等，但没必要在差分里重复
        if "事件" in fname:
            print(f"\n{fname}：跳过（内含 3 秒事件循环，时序本身就不可比）")
            continue
        locale = "en" if ".en." in fname else "zh-Hans"
        with open(os.path.join(ex_dir, fname), encoding="utf-8") as fh:
            source = fh.read()
        print(f"\n{fname}（{locale}）")

        rc_e, out_e = run_on("embedded", source, fname, locale, binary)
        rc_r, out_r = run_on("rpc", source, fname, locale, binary)
        ne, nr = normalize(out_e), normalize(out_r)

        check(f"{fname}: 退出码一致（{rc_e} / {rc_r}）", rc_e == rc_r)
        check(f"{fname}: 两边都成功", rc_e == 0 and rc_r == 0,
              f"embedded={rc_e} rpc={rc_r}")
        same = ne == nr
        detail = ""
        if not same:
            import difflib
            diff = list(difflib.unified_diff(nr, ne, "外部 arturo", "嵌入式 pyart",
                                             lineterm="", n=1))
            detail = "\n      " + "\n      ".join(diff[:24])
        check(f"{fname}: 输出逐行一致（{len(ne)} 行）", same, detail)

    print("\n" + "=" * 72)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    for f in FAIL:
        print(f"  ✗ {f}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())

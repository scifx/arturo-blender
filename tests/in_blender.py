#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""在**真 Blender** 里跑一个普通 Python 脚本，并且把它的命令行参数原样递过去。

为什么需要它：`blender -b --python x.py` 不会替 `x.py` 收拾 `sys.argv` ——
里面的 `argv[0]` 是 blender 自己，`-b`、`--factory-startup` 全在里面，
带 argparse 的脚本当场就崩。而 `blender ... --python x.py -- 参数` 里那些参数
又排在 blender 自己的参数后面。

所以这个壳做一件事：

    blender -b --factory-startup --python-exit-code 3 \\
        --python tests/in_blender.py -- tools/check_vocab.py

它把 `--` 之后的第一个参数当脚本，其余当参数，重排好 `sys.argv` 再跑，
退出码原样传回去（`--python-exit-code 3` 负责「脚本抛异常 → 非 0」这一半）。

**只许用来跑真 Blender。** 仓库里没有替身 bpy 了：替身会让真 bug 逃过门禁，
0.2.0 修掉的三个 bug 全是那样漏掉的。
"""

from __future__ import annotations

import os
import runpy
import sys


def main() -> int:
    if "--" not in sys.argv:
        print("用法：blender -b --factory-startup --python tests/in_blender.py -- <脚本> [参数...]")
        return 64
    rest = sys.argv[sys.argv.index("--") + 1:]
    if not rest:
        print("缺脚本路径")
        return 64
    target = rest[0]
    if not os.path.exists(target):
        print(f"找不到脚本：{target}")
        return 64
    sys.argv = rest                       # argv[0] = 脚本本体，其余是它自己的参数
    runpy.run_path(target, run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

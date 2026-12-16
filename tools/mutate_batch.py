#!/usr/bin/env python3
"""变异测试：把代码故意改坏，看 15-整批与层级 的断言拦不拦得住。

断言写了不等于拦得住。这个脚本一条一条把实现改错 —— 「整批只处理第一个」
「局部坐标系算一次用到底」「严格和非严格搞反」—— 然后跑一遍示例，
**每一条都必须让测试变红**。有哪条改坏了测试还全绿，就说明那条路上
没有真正的断言，得去补。

用法::

    python3 tools/mutate_batch.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OPS = os.path.join(ROOT, "addon", "arturo_blender", "ops")
BLENDER = os.environ.get(
    "BLENDER_BIN",
    os.path.expanduser("~/.cache/bl/blender-5.3.0-linux-x64/blender"))

#: (说明, 文件名, 原文, 改坏成什么)
MUTATIONS = [
    ("整批只处理第一个物体", "_bl.py",
     "    return shaped(ref, [work(ob) for ob in obs])",
     "    return shaped(ref, [work(obs[0])])"),

    ("不管给一个还是一批，一律还列表", "_bl.py",
     "    return results[0] if results else {}",
     "    return results"),

    ("局部坐标系按第一个物体算一次，所有物体共用", "meshedit_ops.py",
     '                    delta = (target if space == "WORLD"\n'
     '                             else _object_local_direction_to_world(ob, target))',
     '                    delta = (target if space == "WORLD"\n'
     '                             else _object_local_direction_to_world(obs[0], target))'),

    ("挤出：所有物体都拿第一个物体的选区", "meshedit_ops.py",
     '        selected = _bl.get_selection(ob, kind)\n'
     '        before = (len(verts_), len(edges_), len(faces_))',
     '        selected = _bl.get_selection(_bl.resolve_objects(objects)[0], kind)\n'
     '        before = (len(verts_), len(edges_), len(faces_))'),

    ("内插：所有物体都拿第一个物体的选区", "meshedit_ops.py",
     '        verts, edges, faces = _bl.read_mesh(ob)\n'
     '        sel = _bl.get_selection(ob, "faces")\n'
     '        prov: dict = {}\n'
     '        verts, faces, inner = mk.inset_faces(',
     '        verts, edges, faces = _bl.read_mesh(ob)\n'
     '        sel = _bl.get_selection(_bl.resolve_objects(objects)[0], "faces")\n'
     '        prov: dict = {}\n'
     '        verts, faces, inner = mk.inset_faces('),

    ("转换层级：严格和非严格搞反", "meshedit_ops.py",
     "        hit = (lambda els: all(v in vset for v in els)) if whole \\\n"
     "            else (lambda els: any(v in vset for v in els))",
     "        hit = (lambda els: any(v in vset for v in els)) if whole \\\n"
     "            else (lambda els: all(v in vset for v in els))"),

    ("转换层级 物体档：不筛，全留", "meshedit_ops.py",
     "            if vset and hit(range(len(verts))):",
     "            if True:"),

    ("转换层级：往粗走时漏掉「元素」整座岛，只还种子面", "meshedit_ops.py",
     "            for group in _islands(faces):\n"
     "                if hit({v for fi in group for v in faces[fi]}):\n"
     "                    chosen |= group",
     "            for group in _islands(faces):\n"
     "                if hit({v for fi in group for v in faces[fi]}):\n"
     "                    chosen |= {min(group)}"),
]


def clear_cache() -> None:
    for base, dirs, _ in os.walk(os.path.join(ROOT, "addon")):
        for d in list(dirs):
            if d == "__pycache__":
                shutil.rmtree(os.path.join(base, d), ignore_errors=True)


def run_example() -> tuple[bool, str]:
    """跑 15 号，返回 (是否全绿, 摘要行)。"""
    clear_cache()
    proc = subprocess.run(
        [BLENDER, "-b", "--factory-startup", "-noaudio",
         "--python", os.path.join(ROOT, "tests", "run_blender.py"),
         "--", "--only", "15"],
        capture_output=True, text=True, cwd=ROOT, timeout=600)
    line = ""
    for ln in proc.stdout.splitlines():
        if ln.startswith("通过 "):
            line = ln.strip()
    if not line:
        return False, "（跑崩了，没有结果行）"
    return "失败 0 项" in line, line


def main() -> int:
    if not os.path.exists(BLENDER):
        print(f"找不到 Blender：{BLENDER}")
        return 2

    backup = tempfile.mkdtemp(prefix="arturo-mut-")
    names = {m[1] for m in MUTATIONS}
    for n in names:
        shutil.copy2(os.path.join(OPS, n), os.path.join(backup, n))

    def restore():
        for n in names:
            shutil.copy2(os.path.join(backup, n), os.path.join(OPS, n))
        clear_cache()

    try:
        print("─" * 70)
        ok, line = run_example()
        print(f"基线（不动任何代码）   {line}")
        if not ok:
            print("基线就不是全绿，先把它修好再谈变异。")
            return 1

        print("─" * 70)
        bad = []
        for i, (label, fname, old, new) in enumerate(MUTATIONS, 1):
            restore()
            path = os.path.join(OPS, fname)
            src = open(path, encoding="utf-8").read()
            if old not in src:
                print(f"  ✗✗ {i}. {label}\n        —— 锚点没匹配上，这条变异没打进去")
                bad.append(label)
                continue
            open(path, "w", encoding="utf-8").write(src.replace(old, new, 1))

            green, line = run_example()
            if green:
                print(f"  ✗✗ {i}. {label}\n        —— 改坏了测试还是全绿：{line}")
                bad.append(label)
            else:
                print(f"  ✓  {i}. {label}\n        {line}")

        restore()
        print("─" * 70)
        ok, line = run_example()
        print(f"还原后复查             {line}")
        if not ok:
            print("还原之后没回到全绿，说明备份/还原本身有问题。")
            return 1

        print("═" * 70)
        if bad:
            print(f"{len(bad)} 条变异没被抓住：")
            for b in bad:
                print(f"  · {b}")
            return 1
        print(f"全部 {len(MUTATIONS)} 条变异都被抓住 ✓")
        return 0
    finally:
        restore()
        shutil.rmtree(backup, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())

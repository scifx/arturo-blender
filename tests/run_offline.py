#!/usr/bin/env python3
"""离线端到端测试：不需要 Blender，也不需要显卡。

它用 ``tests/fakebpy/bpy.py`` 这个替身顶替 bpy，把整条链路跑通：

    .art 示例脚本  →  内置 pyart 解释器  →  ops（真实代码）
    →  主线程调度  →  替身 bpy  →  断言场景结果

什么都不用装：解释器随插件分发，bpy 用替身顶替。

用法::

    python3 tests/run_offline.py
    python3 tests/run_offline.py --only 02      # 只跑某个示例
"""

from __future__ import annotations

import argparse
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(HERE, "fakebpy"))
sys.path.insert(0, os.path.join(ROOT, "addon"))

import bpy  # noqa: E402  —— 替身

from arturo_blender.core.dispatch import DISPATCHER  # noqa: E402
from arturo_blender.core.events import BUS  # noqa: E402
from arturo_blender.core.service import SERVICE  # noqa: E402
from arturo_blender.ops import _bl  # noqa: E402

OUT_DIR = os.path.join(ROOT, ".testout")
PASS, FAIL = [], []


def check(label: str, cond: bool, detail: str = "") -> bool:
    (PASS if cond else FAIL).append(label)
    mark = "  ✓" if cond else "  ✗"
    print(f"{mark} {label}{(' — ' + detail) if detail and not cond else ''}")
    return cond


def reset_scene():
    BUS.clear()
    _bl._SELECTION.clear()
    bpy.reset()


def run_example(path: str, locale: str, timeout: float = 90.0):
    """启动脚本并在主线程上泵主线程队列，直到脚本结束。"""
    run = SERVICE.run_script(path, locale=locale)

    t0 = time.time()
    while run.running and (time.time() - t0) < timeout:
        if DISPATCHER.pump() == 0:
            time.sleep(0.003)
    DISPATCHER.pump()
    rc = run.wait(10)
    return rc, run.lines


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    args = ap.parse_args()

    os.makedirs(OUT_DIR, exist_ok=True)
    os.environ["ARTURO_BLENDER_OUT"] = OUT_DIR

    print("=" * 72)
    run_suite(args)


    print("=" * 72)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    for f in FAIL:
        print(f"  ✗ {f}")
    SERVICE.stop()
    return 1 if FAIL else 0


def run_suite(args) -> None:
    tag = ""
    SERVICE.stop()
    SERVICE.start(locale="zh-Hans")
    check("内置解释器就绪", SERVICE.running, SERVICE.describe())
    print(f"  解释器: {SERVICE.describe()}")

    examples = [
        ("01-建模.art", "zh-Hans"),
        ("02-点线面.art", "zh-Hans"),
        ("03-修改器与材质.art", "zh-Hans"),
        ("04-动画与渲染.art", "zh-Hans"),
        ("05-事件触发.art", "zh-Hans"),
        ("06-workflow.en.art", "en"),
        ("07-批量.art", "zh-Hans"),
        ("08-物理.art", "zh-Hans"),
        ("13-点线面进阶.art", "zh-Hans"),
        ("14-节点流.art", "zh-Hans"),
        ("15-整批与层级.art", "zh-Hans"),
        # 09-12 靠 Blender 真解算刚体（逐帧 frame_set 后读 matrix_world），
        # 替身 bpy 没有物理引擎，跑了也只能得出全 false —— 放真机那关。
    ]

    for name, locale in examples:
        if args.only and args.only not in name:
            continue
        path = os.path.join(ROOT, "examples", name)
        print("-" * 72)
        print(f"▶ {name}   [{locale}]")
        reset_scene()
        rc, lines = run_example(path, locale)
        for ln in lines:
            print(f"    │ {ln}")
        ok = check(f"{tag}{name} 退出码为 0", rc == 0, f"rc={rc}")
        if not ok:
            continue
        verify(name, tag)


    print("=" * 72)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    for f in FAIL:
        print(f"  ✗ {f}")
    SERVICE.stop()
    return 0 if not FAIL else 1


def verify(name: str, tag: str = "") -> None:
    """跑完脚本后，直接检查替身 bpy 里的场景状态。

    只看退出码会放过真 bug（0.3.0 的事件示例就是退出码 0 但功能全坏），
    所以这里直接翻场景。
    """
    d = bpy.data
    if name.startswith("01"):
        check(f"{tag}01 · 生成了 8 个物体", len(d.objects) == 8, str(len(d.objects)))
        cyl = [o for o in d.objects if o.name.startswith("Cylinder")]
        check(f"{tag}01 · 5 根柱子都在", len(cyl) == 5, str(len(cyl)))
        check(f"{tag}01 · 柱子是平滑着色的",
              all(p.use_smooth for p in cyl[0].data.polygons) if cyl else False)
        check(f"{tag}01 · 柱子上了色", all(len(c.data.materials) == 1 for c in cyl))
        cube = d.objects.get("Cube")
        check(f"{tag}01 · 主柱加了倒角修改器",
              cube is not None and [m.type for m in cube.modifiers] == ["BEVEL"])
        copies = [o for o in d.objects if o.name.startswith("Cube.")]
        check(f"{tag}01 · 副本独立于原网格",
              bool(copies) and copies[0].data is not cube.data)
    elif name.startswith("02"):
        grids = [o for o in d.objects if o.name.startswith("Grid")]
        ob = grids[-1] if grids else None
        check(f"{tag}02 · 栅格存在", ob is not None)
        if ob:
            check(f"{tag}02 · 挤出+细分后面数显著增加", len(ob.data.polygons) > 60,
                  str(len(ob.data.polygons)))
            zs = [v.co[2] for v in ob.data.vertices]
            check(f"{tag}02 · 顶部被抬高到 1.4 以上", max(zs) > 1.4, f"max z={max(zs):.3f}")
    elif name.startswith("03"):
        ob = [o for o in d.objects if o.name.startswith("Cylinder")][0]
        types = [m.type for m in ob.modifiers]
        check(f"{tag}03 · 栈里剩 Solidify + Bevel（Subsurf 已删）",
              types == ["SOLIDIFY", "BEVEL"], str(types))
        check(f"{tag}03 · solidify 厚度改成了 0.09",
              abs(ob.modifiers.get("Solidify").thickness - 0.09) < 1e-6)
        check(f"{tag}03 · 两个材质都在", len(d.materials) == 2, str(len(d.materials)))
        check(f"{tag}03 · 柱子挂了 2 个材质槽", len(ob.data.materials) == 2)
        idx = {p.material_index for p in ob.data.polygons}
        check(f"{tag}03 · 部分面用了第二个材质槽", 1 in idx, str(idx))
    elif name.startswith("04"):
        ob = [o for o in d.objects if o.name.startswith("Sphere")][0]
        ad = ob.animation_data
        check(f"{tag}04 · 生成了位置动画曲线", ad is not None and len(ad.action.fcurves) == 3)
        if ad:
            frames = sorted({kp.co[0] for fc in ad.action.fcurves
                             for kp in fc.keyframe_points})
            check(f"{tag}04 · 关键帧落在 1 / 12 / 24", frames == [1.0, 12.0, 24.0], str(frames))
            check(f"{tag}04 · 插值已设为 LINEAR",
                  all(kp.interpolation == "LINEAR" for fc in ad.action.fcurves
                      for kp in fc.keyframe_points))
        lights = [o for o in d.objects if o.type == "LIGHT"]
        check(f"{tag}04 · 相机与灯光都已创建",
              d.objects.get("Camera") is not None and len(lights) == 1)
        check(f"{tag}04 · 时间线标记已打", len(bpy.context.scene.timeline_markers) == 1)
        check(f"{tag}04 · 渲染文件已写盘", os.path.isfile(os.path.join(OUT_DIR, "预览.png")))
    elif name.startswith("05"):
        ob = d.objects.get("指示器")
        check(f"{tag}05 · 帧事件驱动了物体位置", ob is not None and ob.location[2] > 1.4,
              str(ob.location if ob else None))
        check(f"{tag}05 · 帧事件被挂上了 bpy.app.handlers",
              len(bpy.app.handlers.frame_change_post) == 1)
    elif name.startswith("06"):
        check(f"{tag}06 · 英文词汇包同样能建出 4 根柱子",
              all(d.objects.get(f"Pillar-{i}") is not None for i in range(1, 5)))
        p1 = d.objects.get("Pillar-1")
        check(f"{tag}06 · 柱子被挤出过（面数 > 50）",
              p1 is not None and len(p1.data.polygons) > 50,
              str(len(p1.data.polygons)) if p1 else "-")
        check(f"{tag}06 · 英文脚本也上了色", bool(p1) and len(p1.data.materials) == 1)


if __name__ == "__main__":
    sys.exit(main())

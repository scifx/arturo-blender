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
import math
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


def run_source(source: str, name: str, locale: str = "zh-Hans", timeout: float = 90.0):
    """跑一段内联 Arturo 源码，供语言边界回归测试使用。"""
    run = SERVICE.run_source(source, locale=locale, name=name)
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
        # 矢量 / 矩阵那一组是纯算术，替身 bpy 也能算 —— 值得在离线关里锁住。
        ("19-矢量与矩阵.art", "zh-Hans"),
        ("20-批量数学驱动网格.art", "zh-Hans"),
        # 09-12 靠 Blender 真解算刚体（逐帧 frame_set 后读 matrix_world），
        # 替身 bpy 没有物理引擎，跑了也只能得出全 false —— 放真机那关。
    ]

    for name, locale in examples:
        if args.only and args.only not in name:
            continue
        # This advanced example now includes per-component bevel arrays, which
        # bake topology with Blender's BMesh module; the fake bpy cannot emulate it.
        if name.startswith("13-"):
            print(f"  · 跳过 {name}（替身 bpy 不含 BMesh；真机示例关卡会执行）")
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

    if not args.only:
        print("-" * 72)
        print("▶ 物体中点管道回归（精确验收式）")
        reset_scene()
        source = ('创建立方体 0 [0 0 1] | 物体中点 [0 0 0] '
                  '| 旋转 [0 45 0]')
        rc, lines = run_source(source, "origin-pipe-acceptance.art")
        target = bpy.data.objects.get("Cube")
        location = tuple(float(c) for c in target.location) if target else ()
        rotation = tuple(float(c) for c in target.rotation_euler) if target else ()
        check("精确管道：建模 → 物体中点 → 旋转，结果继续流到下游",
              rc == 0 and target is not None
              and all(abs(c) < 1e-5 for c in location)
              and abs(rotation[1] - math.radians(45)) < 1e-5,
              f"rc={rc}; logs={lines}; location={location}; rotation={rotation}")

        print("-" * 72)
        print("▶ 镜像轴属性 .x / .y / .z")
        reset_scene()
        source = (
            '创建立方体.名称: "MirrorX" 1 [1 0 0] | 镜像.x [0 0 0]\n'
            '创建立方体.名称: "MirrorY" 1 [0 1 0] | 镜像.y [0 0 0]\n'
            '创建立方体.名称: "MirrorZ" 1 [0 0 1] | 镜像.z [0 0 0]\n')
        rc, lines = run_source(source, "mirror-axis-attributes.art")
        axes_ok = True
        for name, expected in (("MirrorX", [True, False, False]),
                               ("MirrorY", [False, True, False]),
                               ("MirrorZ", [False, False, True])):
            ob = bpy.data.objects.get(name)
            mod = ob.modifiers[0] if ob and len(ob.modifiers) else None
            axes_ok = (axes_ok and mod is not None
                       and list(mod.use_axis) == expected
                       and mod.mirror_object is not None
                       and tuple(mod.mirror_object.location) == (0.0, 0.0, 0.0))
        check("镜像 .x/.y/.z 在 Arturo 管道中分别设置 Blender 轴和世界坐标",
              rc == 0 and axes_ok, f"rc={rc}; logs={lines}")

        print("-" * 72)
        print("▶ 网格数据里的负坐标")
        reset_scene()
        rc, lines = run_source(
            '按数据建网格.名称: "NegativeData" '
            '[[0 0 0][0 -1 0][1 0 0]] [[0 1 2]] [0 0 0]\n',
            "negative-mesh-data.art")
        ob = bpy.data.objects.get("NegativeData")
        actual = ([[float(c) for c in v.co] for v in ob.data.vertices]
                  if ob is not None else [])
        check("按数据建网格保留 `[0 -1 0]` 中的负坐标",
              rc == 0 and actual == [[0.0, 0.0, 0.0], [0.0, -1.0, 0.0],
                                     [1.0, 0.0, 0.0]],
              f"rc={rc}; logs={lines}; verts={actual}")

        reset_scene()
        rc, lines = run_source(
            '截面放样.名称: "NegativeLoft" '
            '[[[-1 -1 0][-1 1 0][1 1 0][1 -1 0]] '
            '[[-0.5 -0.5 2][-0.5 0.5 2][0.5 0.5 2][0.5 -0.5 2]]] [0 0 0]\n',
            "negative-loft.art")
        ob = bpy.data.objects.get("NegativeLoft")
        first = tuple(ob.data.vertices[0].co) if ob is not None else ()
        check("截面放样也能读回负坐标",
              rc == 0 and first == (-1.0, -1.0, 0.0),
              f"rc={rc}; logs={lines}; first={first}")

        reset_scene()
        rc, lines = run_source(
            '创建立方体.名称: "ApplyAll" 1 [0 0 0]\n'
            '倒角.名称: "First" "ApplyAll" 0.02 2\n'
            '细分曲面.名称: "Second" "ApplyAll" 1\n'
            '应用修改器.名称: "First" "ApplyAll"\n',
            "modifier-apply-one.art")
        ob = bpy.data.objects.get("ApplyAll")
        remaining = [m.name for m in ob.modifiers] if ob is not None else []
        check("应用修改器.名称 只塌陷指定项",
              rc == 0 and remaining == ["Second"],
              f"rc={rc}; logs={lines}; remaining={remaining}")
        rc, lines = run_source('应用修改器 "ApplyAll"\n', "modifier-apply-all.art")
        remaining = [m.name for m in ob.modifiers] if ob is not None else []
        check("应用修改器不指定名称时塌陷全部",
              rc == 0 and not remaining,
              f"rc={rc}; logs={lines}; remaining={remaining}")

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
        mirror_sample = d.objects.get("镜像样件")
        mirror_mod = mirror_sample.modifiers.get("Mirror") if mirror_sample else None
        helper = mirror_mod.mirror_object if mirror_mod else None
        check(f"{tag}03 · 镜像 .x 使用指定世界坐标的隐藏参考平面",
              mirror_mod is not None and list(mirror_mod.use_axis) == [True, False, False]
              and helper is not None and helper.hide_get()
              and all(abs(float(helper.location[i])) < 1e-6 for i in range(3)))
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
        check(f"{tag}05 · 限时监听结束后帧回调已从 bpy.app.handlers 移除",
              len(bpy.app.handlers.frame_change_post) == 0)
        check(f"{tag}05 · 限时监听结束后事件总线无残留侦听",
              not BUS.installed(), str(BUS.installed()))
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

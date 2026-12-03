#!/usr/bin/env python3
"""真机端到端测试：在**真实 Blender**里跑完整条链路。

    .art 示例 → 内置 pyart 解释器 → 主线程调度 → ops（真实代码）
    → 真 bpy → 断言真实场景

和 ``run_offline.py`` 的唯一区别是：bpy 不是替身。断言因此更严格——
真 Blender 会拒绝 `bpy.ops` 的错误上下文、会校验枚举值、会真的去渲染。

用法::

    blender -b --factory-startup --python tests/run_blender.py
    blender -b --factory-startup --python tests/run_blender.py -- --only 04

后台模式下 Blender 没有事件循环，`bpy.app.timers` 不会被触发，
所以这里由主线程显式泵调度队列——和插件里定时器干的事情完全一样。
"""

from __future__ import annotations

import argparse
import os
import sys
import time

import bpy  # 真的 bpy

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if os.path.join(ROOT, "addon") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "addon"))

from arturo_blender.core.dispatch import DISPATCHER  # noqa: E402
from arturo_blender.core.events import BUS  # noqa: E402
from arturo_blender.core.service import SERVICE  # noqa: E402
from arturo_blender.ops import _bl  # noqa: E402

OUT_DIR = os.path.join(ROOT, ".testout-blender")
PASS, FAIL = [], []
TIMING: list[tuple[str, float]] = []


def check(label: str, cond: bool, detail: str = "") -> bool:
    (PASS if cond else FAIL).append(label)
    mark = "  ✓" if cond else "  ✗"
    print(f"{mark} {label}{(' — ' + detail) if detail and not cond else ''}", flush=True)
    return cond


def reset_scene():
    """真·重置：清空文件，顺带清掉插件侧的选择集与事件注册。"""
    BUS.clear()
    _bl._SELECTION.clear()
    _bl._LAST_KIND.clear()
    bpy.ops.wm.read_factory_settings(use_empty=True)


def run_example(path: str, locale: str, timeout: float = 300.0):
    run = SERVICE.run_script(path, locale=locale)
    t0 = time.time()
    while run.running and (time.time() - t0) < timeout:
        if DISPATCHER.pump() == 0:
            time.sleep(0.003)
    DISPATCHER.pump()
    rc = run.wait(15)
    return rc, run.lines, time.time() - t0


def main() -> int:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    args = ap.parse_args(argv)

    os.makedirs(OUT_DIR, exist_ok=True)
    os.environ["ARTURO_BLENDER_OUT"] = OUT_DIR

    print("=" * 72)
    print(f"Blender {bpy.app.version_string} · Python {sys.version.split()[0]} · 后台模式")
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
        # 09-12 要真的解算物理，替身 bpy 跑不了，只在真机这一关出现
        ("09-落体.art", "zh-Hans"),
        ("10-斜坡.art", "zh-Hans"),
        ("11-约束.art", "zh-Hans"),
        ("12-免碰撞.art", "zh-Hans"),
    ]

    for name, locale in examples:
        if args.only and args.only not in name:
            continue
        path = os.path.join(ROOT, "examples", name)
        print("-" * 72)
        print(f"▶ {name}   [{locale}]", flush=True)
        reset_scene()
        rc, lines, secs = run_example(path, locale)
        TIMING.append((name, secs))
        for ln in lines:
            print(f"    │ {ln}")
        if not check(f"{name} 退出码为 0", rc == 0, f"rc={rc}"):
            continue
        print(f"    ({secs:.1f}s)")
        verify(name)

    print("=" * 72)
    for name, secs in TIMING:
        print(f"  {secs:7.1f}s  {name}")
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    for f in FAIL:
        print(f"  ✗ {f}")
    SERVICE.stop()
    return 0 if not FAIL else 1


def verify(name: str) -> None:
    """直接检查真实 Blender 场景。"""
    d = bpy.data
    if name.startswith("01"):
        meshes = [o for o in d.objects if o.type == "MESH"]
        check("01 · 生成了 8 个物体", len(meshes) == 8, str(len(meshes)))
        cyl = [o for o in d.objects if o.name.startswith("Cylinder")]
        check("01 · 5 根柱子都在", len(cyl) == 5, str(len(cyl)))
        check("01 · 柱子是平滑着色的",
              all(p.use_smooth for p in cyl[0].data.polygons) if cyl else False)
        check("01 · 柱子上了色", all(len(c.data.materials) == 1 for c in cyl))
        cube = d.objects.get("Cube")
        check("01 · 主柱加了倒角修改器",
              cube is not None and [m.type for m in cube.modifiers] == ["BEVEL"])
        copies = [o for o in d.objects if o.name.startswith("Cube.")]
        check("01 · 副本独立于原网格",
              bool(copies) and copies[0].data is not cube.data)
    elif name.startswith("02"):
        grids = [o for o in d.objects if o.name.startswith("Grid")]
        ob = grids[-1] if grids else None
        check("02 · 栅格存在", ob is not None)
        if ob:
            check("02 · 挤出+细分后面数显著增加", len(ob.data.polygons) > 60,
                  str(len(ob.data.polygons)))
            zs = [v.co[2] for v in ob.data.vertices]
            check("02 · 顶部被抬高到 1.4 以上", max(zs) > 1.4, f"max z={max(zs):.3f}")
            check("02 · 网格通过 Blender 自校验", ob.data.validate() is False,
                  "validate() 修复了非法几何")
    elif name.startswith("03"):
        ob = [o for o in d.objects if o.name.startswith("Cylinder")][0]
        types = [m.type for m in ob.modifiers]
        check("03 · 栈里剩 Solidify + Bevel（Subsurf 已删）",
              types == ["SOLIDIFY", "BEVEL"], str(types))
        check("03 · solidify 厚度改成了 0.09",
              abs(ob.modifiers.get("Solidify").thickness - 0.09) < 1e-6)
        check("03 · 两个材质都在", len(d.materials) == 2, str(len(d.materials)))
        check("03 · 柱子挂了 2 个材质槽", len(ob.data.materials) == 2)
        idx = {p.material_index for p in ob.data.polygons}
        check("03 · 部分面用了第二个材质槽", 1 in idx, str(idx))
        mat = ob.data.materials[0]
        check("03 · 材质确实建了节点树", mat.use_nodes and mat.node_tree is not None)
    elif name.startswith("04"):
        ob = [o for o in d.objects if o.name.startswith("Sphere")][0]
        fcurves = _bl.action_fcurves(ob)   # 4.4+ 的 slotted action 走通道包
        check("04 · 生成了位置动画曲线", len(fcurves) == 3, str(len(fcurves)))
        if fcurves:
            frames = sorted({kp.co[0] for fc in fcurves for kp in fc.keyframe_points})
            check("04 · 关键帧落在 1 / 12 / 24", frames == [1.0, 12.0, 24.0], str(frames))
            check("04 · 插值已设为 LINEAR",
                  all(kp.interpolation == "LINEAR" for fc in fcurves
                      for kp in fc.keyframe_points))
        lights = [o for o in d.objects if o.type == "LIGHT"]
        check("04 · 相机与灯光都已创建",
              d.objects.get("Camera") is not None and len(lights) == 1)
        check("04 · 时间线标记已打", len(bpy.context.scene.timeline_markers) == 1)
        png = os.path.join(OUT_DIR, "预览.png")
        ok = os.path.isfile(png)
        check("04 · 渲染文件已写盘", ok, png)
        if ok:
            check("04 · 渲染结果不是空文件", os.path.getsize(png) > 2000,
                  f"{os.path.getsize(png)} bytes")
    elif name.startswith("05"):
        ob = d.objects.get("指示器")
        check("05 · 帧事件驱动了物体位置", ob is not None and ob.location[2] > 1.4,
              str(tuple(ob.location) if ob else None))
        check("05 · 帧事件被挂上了 bpy.app.handlers",
              len(bpy.app.handlers.frame_change_post) == 1,
              str(bpy.app.handlers.frame_change_post))
    elif name.startswith("06"):
        check("06 · 英文词汇包同样能建出 4 根柱子",
              all(d.objects.get(f"Pillar-{i}") is not None for i in range(1, 5)))
        p1 = d.objects.get("Pillar-1")
        check("06 · 柱子被挤出过（面数 > 50）",
              p1 is not None and len(p1.data.polygons) > 50,
              str(len(p1.data.polygons)) if p1 else "-")
        check("06 · 英文脚本也上了色", bool(p1) and len(p1.data.materials) == 1)


if __name__ == "__main__":
    sys.exit(main())

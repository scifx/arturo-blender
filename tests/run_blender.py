#!/usr/bin/env python3
"""真机端到端测试：在**真实 Blender**里跑完整条链路。

    .art 示例 → 内置 pyart 解释器 → 主线程调度 → ops（真实代码）
    → 真 bpy → 断言真实场景

这是**唯一**的端到端关卡：仓库里没有替身 bpy 了。断言贴着真 Blender 走——
真机会拒绝 `bpy.ops` 的错误上下文、会校验枚举值、会真的去渲染，
这三点替身都模拟不出来，之前也正因此漏过 bug。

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

import math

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


def run_source(source: str, name: str, timeout: float = 90.0):
    """在当前 Blender 场景里执行一段内联 Arturo 源码。"""
    run = SERVICE.run_source(source, locale="zh-Hans", name=name)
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
        # 09-12 要真的解算物理：这一关是唯一跑它们的地方
        ("09-落体.art", "zh-Hans"),
        ("10-斜坡.art", "zh-Hans"),
        ("11-约束.art", "zh-Hans"),
        ("12-免碰撞.art", "zh-Hans"),
        ("13-点线面进阶.art", "zh-Hans"),
        ("14-节点流.art", "zh-Hans"),
        ("15-整批与层级.art", "zh-Hans"),
        ("16-实机对账.art", "zh-Hans"),
        ("17-火箭闭环.art", "zh-Hans"),
        ("18-海巡搜救直升机.art", "zh-Hans"),
        ("19-矢量与矩阵.art", "zh-Hans"),
        ("20-批量数学驱动网格.art", "zh-Hans"),
        ("21-断开口再封口.art", "zh-Hans"),
        # 22 号要真的复制出带修改器 / 刚体的副本：这一关是唯一跑它的地方
        ("22-复制与实例.art", "zh-Hans"),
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

    if not args.only or "origin-pipe" in args.only:
        print("-" * 72)
        print("▶ 物体中点管道回归（用户给定的精确写法）", flush=True)
        reset_scene()
        source = ('创建立方体 0 [0 0 1] | 物体中点 [0 0 0] '
                  '| 旋转 [0 45 0]')
        rc, lines, secs = run_source(source, "origin-pipe-acceptance.art")
        target = bpy.data.objects.get("Cube")
        bpy.context.view_layer.update()
        location = tuple(float(c) for c in target.location) if target else ()
        rotation = tuple(float(c) for c in target.rotation_euler) if target else ()
        ok = (rc == 0 and target is not None
              and all(abs(c) < 1e-5 for c in location)
              and abs(rotation[1] - math.radians(45)) < 1e-5)
        check("精确管道：建模 → 物体中点 → 旋转，结果继续流到下游",
              ok, f"rc={rc}; logs={lines}; location={location}; rotation={rotation}")
        TIMING.append(("origin-pipe-acceptance", secs))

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
    if name.startswith("21"):
        # 断开 → 封口 → 分离 → 挤出的闭环：场景里该有两块东西，
        # 一块是补好的立方体（6 面 8 点），一块是加了厚的薄片（5 面 8 点）。
        cube = d.objects.get("片_001")
        slab = d.objects.get("片_002")
        check("21 · 分离出两块：补好的立方体 + 取下来的那块面",
              cube is not None and slab is not None,
              f"{[o.name for o in d.objects]}")
        if cube is not None and slab is not None:
            cube_shape = (len(cube.data.vertices), len(cube.data.polygons))
            slab_shape = (len(slab.data.vertices), len(slab.data.polygons))
            check("21 · 立方体被补回 6 面 8 点（洞补上了，块面没重复补）",
                  cube_shape == (8, 6), str(cube_shape))
            check("21 · 薄片挤成一块板：8 点 5 面", slab_shape == (8, 5),
                  str(slab_shape))
            check("21 · 薄片被挪到了立方体上方",
                  slab.location.z > 0.5, f"z={slab.location.z:.3f}")
            check("21 · 两块网格都通过 Blender 自校验",
                  cube.data.validate() is False and slab.data.validate() is False)

    if name.startswith("22"):
        # 复制 / 实例 / 三个开关：场上一共四件东西，
        # 「实例」与样件共用一份网格，「独立」与「空壳」各自一份。
        src = d.objects.get("样件")
        twin = d.objects.get("实例")
        solo = d.objects.get("独立")
        shell = d.objects.get("空壳")
        check("22 · 四件东西都在场上：样件 / 独立 / 实例 / 空壳",
              all(o is not None for o in (src, twin, solo, shell)),
              f"{[o.name for o in d.objects]}")
        if all(o is not None for o in (src, twin, solo, shell)):
            check("22 · 实例与样件共用同一份网格数据",
                  twin.data is src.data, f"{twin.data.name} / {src.data.name}")
            check("22 · 独立与样件各是各的网格",
                  solo.data is not src.data,
                  f"{solo.data.name} / {src.data.name}")
            faces = (len(src.data.polygons), len(twin.data.polygons),
                     len(solo.data.polygons))
            check("22 · 挤出面只长在共享数据上：样件与实例 10 面、独立 6 面",
                  faces == (10, 10, 6), str(faces))
            check("22 · 独立带走了修改器与刚体",
                  [m.type for m in solo.modifiers] == ["BEVEL"]
                  and solo.rigid_body is not None
                  and abs(solo.rigid_body.mass - 2.0) < 1e-6,
                  f"{[m.type for m in solo.modifiers]} / {solo.rigid_body}")
            check("22 · 空壳什么也没带（修改器清空、没有刚体）",
                  len(shell.modifiers) == 0 and shell.rigid_body is None,
                  f"{[m.type for m in shell.modifiers]} / {shell.rigid_body}")
            check("22 · 副本不带父级（三件都是自由物体）",
                  all(o.parent is None for o in (twin, solo, shell)))

    if name.startswith("18"):
        body = d.objects.get("SAR_Fuselage")
        check("18 · 放样机身与主相机都在场上",
              body is not None and d.objects.get("海鸥_产品相机") is not None)
        if body:
            shape = (len(body.data.vertices), len(body.data.polygons))
            check("18 · 8 截面闭合放样为 64 点、58 面",
                  shape == (64, 58), str(shape))
            check("18 · 机身网格通过 Blender 自校验",
                  body.data.validate() is False)
            check("18 · 机身装有二级细分曲面修改器",
                  any(m.type == "SUBSURF" and m.levels == 2
                      for m in body.modifiers))
        main_blades = [o for o in d.objects if o.name.startswith("SAR_MainBlade_")]
        blade_dark = False
        if main_blades:
            materials = list(main_blades[0].data.materials)
            shader = (materials[0].node_tree.nodes.get("Principled BSDF")
                      if materials and materials[0].node_tree else None)
            assigned = (len(materials) == 1 and all(
                p.material_index == 0 for p in main_blades[0].data.polygons))
            if shader:
                base_color = shader.inputs["Base Color"].default_value
                blade_dark = (max(float(c) for c in base_color[:3]) < 0.14
                              and assigned
                              and float(shader.inputs["Metallic"].default_value) < 0.35)
        check("18 · 主旋翼各面均分配深色碳纤维材质", blade_dark)
        tail_blades = [o for o in d.objects if o.name.startswith("SAR_TailBlade_")]
        windows = [o for o in d.objects if o.name.startswith("SAR_Window_")]
        glass = d.objects.get("SAR_Windshield_Glass")
        glass_ok = (glass is not None and len(glass.data.vertices) == 6
                    and len(glass.data.polygons) == 2
                    and any(m.name == "蓝黑驾驶舱玻璃" for m in glass.data.materials))
        check("18 · 驾驶舱采用双片异形曲面蓝黑挡风玻璃", glass_ok)
        children = [o for o in d.objects if o.parent is body] if body else []
        check("18 · 4 片主旋翼、4 片涵道尾桨、6 扇客舱窗",
              len(main_blades) == 4 and len(tail_blades) == 4 and len(windows) == 6,
              f"主旋翼={len(main_blades)} 尾桨={len(tail_blades)} 舷窗={len(windows)}")
        check("18 · 所有 SAR 零件都挂在机身层级下",
              len(children) > 30 and all(o.name.startswith("SAR_") for o in children),
              f"子件数={len(children)}")
        image = os.path.join(OUT_DIR, "18-海巡搜救直升机.png")
        check("18 · 直升机产品渲染 PNG 写盘",
              os.path.isfile(image) and os.path.getsize(image) > 50000,
              f"{image} ({os.path.getsize(image) if os.path.isfile(image) else 0} bytes)")

    if name.startswith("17"):
        bpy.context.view_layer.update()
        body = d.objects.get("火箭_机身")
        head = d.objects.get("火箭_头锥")
        nozzle = d.objects.get("火箭_喷口")
        coll = d.collections.get("火箭装配")
        check("17 · 火箭机身/头锥/喷口和装配集合都在",
              body is not None and head is not None and nozzle is not None
              and coll is not None)
        if body:
            shape = (len(body.data.vertices), len(body.data.edges),
                     len(body.data.polygons))
            check("17 · 16 段圆柱真环切两刀：64 点、50 面",
                  shape[0] == 64 and shape[2] == 50, str(shape))
        if body and head and nozzle and coll:
            children = [o for o in coll.objects if o.parent is body]
            check("17 · 层级变换后 6 个子件仍挂在机身下",
                  len(children) == 6, str([o.name for o in children]))
            check("17 · 头锥跟随机身平移/旋转/缩放到世界 x>1",
                  head.parent is body and head.matrix_world.translation.x > 1.0,
                  str(tuple(head.matrix_world.translation)))
            body_z = [(body.matrix_world @ v.co).z for v in body.data.vertices]
            head_z = [(head.matrix_world @ v.co).z for v in head.data.vertices]
            nozzle_z = [(nozzle.matrix_world @ v.co).z for v in nozzle.data.vertices]
            seams_ok = (abs(min(head_z) - max(body_z)) < 1e-4
                        and abs(max(nozzle_z) - min(body_z)) < 1e-4)
            check("17 · 保持世界变换后鼻锥/喷口与机身接缝对齐",
                  seams_ok,
                  f"机身Z=[{min(body_z):.4f}, {max(body_z):.4f}]，"
                  f"头锥底={min(head_z):.4f}，喷口顶={max(nozzle_z):.4f}")
            wings = [o for o in coll.objects if o.name.startswith("火箭_翼_回环_")]
            check("17 · 网格字典合并→分离回 4 片翼",
                  len(wings) == 4
                  and all(len(o.data.vertices) == 6 and len(o.data.polygons) == 5
                          for o in wings),
                  str([(o.name, len(o.data.vertices), len(o.data.polygons))
                       for o in wings]))
        image = os.path.join(OUT_DIR, "17-火箭闭环.png")
        check("17 · 火箭渲染 PNG 写盘", os.path.isfile(image)
              and os.path.getsize(image) > 0,
              f"{image} ({os.path.getsize(image) if os.path.isfile(image) else 0} bytes)")

    if name.startswith("16"):
        # 示例把过程流出来了，这里核对**终态**：逐步改完之后的网格形状，
        # 以及刚体解算真的落到了 bpy 的世界矩阵上。
        work = d.objects.get("工件")
        check("16 · 工件在场上", work is not None)
        if work:
            got = (len(work.data.vertices), len(work.data.edges),
                   len(work.data.polygons))
            # 2.0 的立方体 → 选朝上 1 面 → 挤出 → 内插 → 再挤出 → 细分 1 刀。
            # 整串钉死：少做一步、或某一步没真的改到网格，都会对不上。
            check("16 · 逐步编完是 25 点 48 边 21 面", got == (25, 48, 21),
                  str(got))
            # 最后一步 转换层级 → 点，整座岛 25 个点应该都亮着
            lit = sum(1 for v in work.data.vertices if v.select)
            check("16 · 最后一步「转换层级 → 点」亮了全部 25 个点",
                  lit == 25, str(lit))

        block = d.objects.get("铁块")
        floor = d.objects.get("地板")
        check("16 · 铁块和地板都在场上",
              block is not None and floor is not None)
        if block and floor:
            # 刚体解算不回写 location，只有世界矩阵是真的
            z = block.matrix_world.translation.z
            check("16 · 刚体真的落到了地板上（0.25 半边 + 0.04 余量 ≈ 0.29）",
                  abs(z - 0.29) < 0.01, f"z={z:.4f}")
            check("16 · 场景停在最后一帧（90）",
                  bpy.context.scene.frame_current == 90,
                  str(bpy.context.scene.frame_current))
            check("16 · 被动刚体地板纹丝不动",
                  abs(floor.matrix_world.translation.z) < 1e-9,
                  f"z={floor.matrix_world.translation.z}")
            check("16 · 两个都挂上了刚体",
                  block.rigid_body is not None and floor.rigid_body is not None
                  and block.rigid_body.type == "ACTIVE"
                  and floor.rigid_body.type == "PASSIVE",
                  f"{getattr(block.rigid_body, 'type', None)} / "
                  f"{getattr(floor.rigid_body, 'type', None)}")

    if name.startswith("15"):
        # 示例自己已经 ensure 过一轮，这里是**从 Blender 侧**再读一遍：
        # 上面那轮读的是 op 的返回值，这轮读的是 bpy 的真实数据结构。
        blocks = [d.objects.get(n) for n in ("块甲", "块乙", "块丙")]
        check("15 · 三个块都在场上", all(b is not None for b in blocks))
        if all(blocks):
            # 整批平移/缩放/旋转：逐个物体核对，只改到第一个会被抓出来
            check("15 · 整批平移：三个 z 都是 2（块甲后来又单独 +0.5）",
                  [round(b.location.z, 4) for b in blocks] == [2.5, 2.0, 2.0],
                  str([round(b.location.z, 4) for b in blocks]))
            check("15 · 整批平移没把 x 搅在一起",
                  [round(b.location.x, 4) for b in blocks] == [0.0, 3.0, 6.0],
                  str([round(b.location.x, 4) for b in blocks]))
            check("15 · 整批缩放：三个 scale.z 都是 2",
                  [round(b.scale.z, 4) for b in blocks] == [2.0, 2.0, 2.0],
                  str([round(b.scale.z, 4) for b in blocks]))
            check("15 · 整批旋转：三个都转了 30°",
                  all(abs(math.degrees(b.rotation_euler.z) - 30) < 1e-3
                      for b in blocks),
                  str([round(math.degrees(b.rotation_euler.z), 3)
                       for b in blocks]))
            # 整批挤出 + 内插：三个物体选区不同（6 / 1 / 2 个面），
            # 所以结果必须互不相同。拿第一个物体的选区套给所有物体的话，
            # 三个会变成一样的 30 —— 钉死具体数字就是为了抓这个。
            faces = [len(b.data.polygons) for b in blocks]
            check("15 · 整批挤出+内插：三个各挤各的选区（6/1/2 面 → 30/14/22）",
                  faces == [30, 14, 22], str(faces))

        # 父子层级建模：零件按世界坐标创建并挂到根架；根架再做平移、旋转、缩放。
        # 直接从 Blender 的 matrix_world 核对传播后的坐标和父子指针。
        bpy.context.view_layer.update()
        root = d.objects.get("层级_根架")
        arm = d.objects.get("层级_横臂")
        tip = d.objects.get("层级_端点")
        check("15 · 根架和两个子件都在场上",
              root is not None and arm is not None and tip is not None)
        if root and arm and tip:
            check("15 · 两个子件真实挂在根架下",
                  arm.parent is root and tip.parent is root,
                  str([arm.parent.name if arm.parent else None,
                       tip.parent.name if tip.parent else None]))
            positions = [tuple(round(c, 3) for c in o.matrix_world.translation)
                         for o in (root, arm, tip)]
            check("15 · 父级平移/旋转/缩放后世界坐标正确",
                  positions == [(4.0, 10.0, 1.0),
                                (4.0, 10.0, 2.8),
                                (4.0, 11.8, 2.8)],
                  str(positions))

        # 整批 + 局部坐标系：每个物体按**自己的**朝向算，不是算一次用到底。
        # 省事的写法会让三个朝同一个方向走，下面这条就是专抓那个的。
        dirs = [d.objects.get(n) for n in ("向甲", "向乙", "向丙")]
        check("15 · 局部坐标系整批移动：三个各走各的朝向",
              all(v is not None for v in dirs)
              and [tuple(round(c, 3) for c in v.location) for v in dirs]
              == [(1.0, -5.0, 0.0), (3.0, -4.0, 0.0), (5.0, -5.0, 0.0)],
              str([tuple(round(c, 3) for c in v.location)
                   for v in dirs if v]))

        # 转换层级：选区是插件侧的状态，但会同步到网格元素的 select 标志，
        # 所以这里读的是 bpy 里真实的 .select —— 用户在界面上看到的那份。
        box = d.objects.get("盒")
        check("15 · 盒在场上", box is not None)
        if box:
            picked = [v.index for v in box.data.vertices if v.select]
            check("15 · 最后一次「全选面 → 转点」落到了网格上（8 个点亮着）",
                  len(picked) == 8, str(picked))

        kept = d.objects.get("有选区")
        dropped = d.objects.get("没选区")
        check("15 · 转换层级 \"物体\" 筛出来的那个被挪走了",
              kept is not None and abs(kept.location.z - 4.0) < 1e-5,
              f"z={kept.location.z if kept else None}")
        check("15 · 没被筛中的那个纹丝不动",
              dropped is not None and abs(dropped.location.z) < 1e-9,
              f"z={dropped.location.z if dropped else None}")
    if name.startswith("14"):
        tower = d.objects.get("塔")
        check("14 · 长链终点「塔」在场上", tower is not None)
        if tower:
            # 三轮「挤出 + 内插」把 1 个面变成 288 个；只验数量会被
            # 「少挤一轮」蒙混过去，所以连点数一起钉死。
            check("14 · 塔身挤了三轮（306 点 288 面）",
                  (len(tower.data.vertices), len(tower.data.polygons))
                  == (306, 288),
                  f"{len(tower.data.vertices)} 点 {len(tower.data.polygons)} 面")
            # 倒角 + 细分来自长链；加厚来自第三段「读取 | 加厚」——
            # 顺序本身就证明了三段都接上了，所以整串钉死。
            check("14 · 三段各自加的修改器都在，顺序也对",
                  [m.type for m in tower.modifiers]
                  == ["BEVEL", "SUBSURF", "SOLIDIFY"],
                  str([m.type for m in tower.modifiers]))
            # 物体层那一跳：整体抬 0.4
            check("14 · 物体层平移生效", abs(tower.location.z - 0.4) < 1e-5,
                  f"z={tower.location.z}")
            # 第二段：塔尖 64 个点被压到正好 3.0
            top = [v for v in tower.data.vertices if v.co.z > 2.99]
            check("14 · 塔尖 64 个点压平到 3.0",
                  len(top) == 64 and all(abs(v.co.z - 3.0) < 1e-5 for v in top),
                  f"{len(top)} 个，最高 {max((v.co.z for v in top), default=0)}")
            check("14 · 设置父子：塔挂在底座下",
                  tower.parent is not None and tower.parent.name == "底座",
                  str(tower.parent.name if tower.parent else None))
        base = d.objects.get("底座")
        check("14 · 分叉两头都生效（底座倒角 + 下沉）",
              base is not None and [m.type for m in base.modifiers] == ["BEVEL"]
              and abs(base.location.z - (-0.5)) < 1e-5,
              f"z={base.location.z if base else None}")
        lamps = [o for o in d.objects if o.name.startswith("灯笼")]
        check("14 · 整批链：2 个灯都倒角 + 加厚 + 改名",
              len(lamps) == 2
              and all([m.type for m in o.modifiers] == ["BEVEL", "SOLIDIFY"]
                      for o in lamps),
              str([(o.name, [m.type for m in o.modifiers]) for o in lamps]))
        check("14 · loop 补的平移生效",
              all(abs(o.location.z - 1.2) < 1e-5 for o in lamps),
              str([o.location.z for o in lamps]))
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
        mirror_sample = d.objects.get("镜像样件")
        mirror_mod = mirror_sample.modifiers.get("Mirror") if mirror_sample else None
        helper = mirror_mod.mirror_object if mirror_mod else None
        check("03 · 镜像 .x 使用指定世界坐标的隐藏参考平面",
              mirror_mod is not None and list(mirror_mod.use_axis) == [True, False, False]
              and helper is not None and helper.hide_get()
              and all(abs(float(helper.location[i])) < 1e-6 for i in range(3)))
        check("03 · 柱子挂了 2 个材质槽", len(ob.data.materials) == 2)
        idx = {p.material_index for p in ob.data.polygons}
        check("03 · 部分面用了第二个材质槽", 1 in idx, str(idx))
        mat = ob.data.materials[0]
        # 不读 mat.use_nodes —— Blender 6.0 要移除它，读一次就是一条
        # DeprecationWarning。节点树在不在，看 node_tree 本身就够了。
        check("03 · 材质确实建了节点树", mat.node_tree is not None)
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
        check("05 · 限时监听结束后帧回调已从 bpy.app.handlers 移除",
              len(bpy.app.handlers.frame_change_post) == 0,
              str(bpy.app.handlers.frame_change_post))
        check("05 · 限时监听结束后事件总线无残留侦听",
              not BUS.installed(), str(BUS.installed()))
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

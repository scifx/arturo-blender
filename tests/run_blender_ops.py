#!/usr/bin/env python3
"""真机逐操作覆盖测试：把**全部 95 个 op** 在真实 Blender 上调一遍。

示例脚本只会走到一部分 op；没走到的那些，替身 bpy 一直在替它们打掩护。
这里绕过 HTTP（那条路示例已经验证过了），直接走 ``registry.invoke``——
和 RPC 服务端调用的是同一个入口，同样经过参数校验与类型转换。

每个 op 都检查三件事：
  1. 不抛异常；
  2. 返回值能 json 序列化（否则上不了线）；
  3. 关键 op 另有针对性断言。

最后还会做**覆盖率闸门**：注册表里有、这里没测到的 op，直接判失败。

用法::

    blender -b --factory-startup --python tests/run_blender_ops.py -- [--verbose]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if os.path.join(ROOT, "addon") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "addon"))

from arturo_blender.core.registry import REGISTRY, invoke  # noqa: E402
from arturo_blender.ops import _bl  # noqa: E402  —— 导入即注册全部 op

OUT = os.path.join(ROOT, ".testout-blender", "ops")
PASS: list[str] = []
FAIL: list[tuple[str, str]] = []
CALLED: set[str] = set()
VERBOSE = False


# --------------------------------------------------------------- 断言小工具
def has(name: str) -> bool:
    return bpy.data.objects.get(name) is not None


def mods(name: str) -> list[str]:
    ob = bpy.data.objects.get(name)
    return [m.name for m in ob.modifiers] if ob else []


def faces(name: str) -> int:
    ob = bpy.data.objects.get(name)
    return len(ob.data.polygons) if ob and ob.data else -1


# --------------------------------------------------------------- 用例表
# 每条： (op_id, params, opts, checker)
# params/opts 可以是 dict，也可以是 lambda（需要运行期才知道的值，比如修改器名）
CASES: list[tuple] = [
    # ---------------------------------------------------------- 系统
    ("sys.ping", {}, {}, lambda r: r.get("service") == "arturo-blender"),
    ("sys.ops", {}, {"domain": "mesh"}, lambda r: len(r) > 10),
    ("sys.vocab", {}, {}, lambda r: bool(r)),
    ("sys.log", {"message": "真机覆盖测试"}, {"level": "info"}, None),
    ("sys.undoPush", {"label": "测试检查点"}, {}, None),
    # ---------------------------------------------------------- 场景
    ("scene.info", {}, {}, lambda r: "frame_start" in r or "engine" in r),
    ("scene.objects", {}, {"type": "MESH"}, lambda r: isinstance(r, list)),
    # ---------------------------------------------------------- 建模
    ("mesh.cube", {"size": 2, "location": [0, 0, 1]}, {"name": "Box"},
     lambda r: has("Box")),
    ("mesh.sphere", {"radius": 1, "location": [3, 0, 1]},
     {"name": "Ball", "smooth": True, "segments": 16, "rings": 8},
     lambda r: has("Ball")),
    ("mesh.cylinder", {"radius": 0.5, "depth": 2, "location": [-3, 0, 1]},
     {"name": "Rod", "segments": 16}, lambda r: has("Rod")),
    ("mesh.cone", {"radius": 0.6, "depth": 1.5, "location": [0, 3, 0]},
     {"name": "Cone", "segments": 12}, lambda r: has("Cone")),
    ("mesh.torus", {"major": 1.0, "minor": 0.25, "location": [3, 3, 0]},
     {"name": "Ring", "segments": 16, "rings": 8}, lambda r: has("Ring")),
    ("mesh.grid", {"size": 4, "segments": 4, "location": [0, -4, 0]},
     {"name": "Pad"}, lambda r: has("Pad") and faces("Pad") == 16),
    ("mesh.plane", {"size": 2, "location": [-3, -4, 0]}, {"name": "Slab"},
     lambda r: has("Slab")),
    ("mesh.circle", {"radius": 1, "location": [3, -4, 0]},
     {"name": "Disc", "segments": 12, "fill": True}, lambda r: has("Disc")),
    ("mesh.fromData",
     {"verts": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
      "faces": [[0, 1, 2, 3]], "location": [6, 0, 0]},
     {"name": "Quad"}, lambda r: has("Quad") and faces("Quad") == 1),
    # ---------------------------------------------------------- 网格读取
    ("mesh.data", {"object": "Quad"}, {},
     lambda r: len(r.get("verts", [])) == 4),
    ("mesh.stats", {"object": "Box"}, {}, lambda r: r.get("faces") == 6),
    ("mesh.vertex", {"object": "Box", "index": 0}, {}, lambda r: "position" in r or "co" in r),
    ("mesh.face", {"object": "Box", "index": 0}, {}, lambda r: bool(r)),
    # ---------------------------------------------------------- 着色
    ("mesh.smooth", {"object": "Ball"}, {},
     lambda r: all(p.use_smooth for p in bpy.data.objects["Ball"].data.polygons)),
    ("mesh.flat", {"object": "Ball"}, {},
     lambda r: not any(p.use_smooth for p in bpy.data.objects["Ball"].data.polygons)),
    ("mesh.recalcNormals", {"object": "Quad"}, {"inside": False}, None),
    # ---------------------------------------------------------- 选择
    ("mesh.selectAll", {"object": "Pad"}, {"kind": "faces"},
     lambda r: r.get("count") == 16),
    ("mesh.selectNone", {"object": "Pad"}, {"kind": "faces"},
     lambda r: r.get("count") == 0),
    ("mesh.selectInvert", {"object": "Pad"}, {"kind": "faces"},
     lambda r: r.get("count") == 16),
    ("mesh.selectIndices", {"object": "Pad", "indices": [0, 1, 2]},
     {"kind": "faces"}, lambda r: r.get("count") == 3),
    ("mesh.selectFacing", {"object": "Box", "direction": [0, 0, 1]},
     {"tolerance": 30}, lambda r: r.get("count") == 1),
    ("mesh.selectBoxVerts", {"object": "Pad", "min": [-3, -7, -1], "max": [3, -1, 1]},
     {}, lambda r: r.get("count", 0) > 0),
    ("mesh.selectBoxFaces", {"object": "Pad", "min": [-3, -7, -1], "max": [3, -1, 1]},
     {}, lambda r: r.get("count", 0) > 0),
    ("mesh.selected", {"object": "Pad"}, {"kind": "faces"},
     lambda r: isinstance(r.get("indices", r.get("selected")), list)),
    # ---------------------------------------------------------- 点线面编辑
    ("mesh.extrude", {"object": "Box", "offset": 0.5}, {"keepSelection": True},
     lambda r: faces("Box") > 6),
    ("mesh.inset", {"object": "Box", "thickness": 0.1}, {"keepSelection": True},
     lambda r: faces("Box") > 9),
    ("mesh.subdivide", {"object": "Box", "cuts": 1}, {"all": True},
     lambda r: faces("Box") > 20),
    ("mesh.move", {"object": "Box", "offset": [0, 0, 0.2]}, {}, None),
    ("mesh.scale", {"object": "Box", "factor": [1.1, 1.1, 1.0]}, {}, None),
    ("mesh.rotate", {"object": "Box", "angle": 15.0}, {"axis": [0, 0, 1]}, None),
    ("mesh.addVertex", {"object": "Quad", "position": [0.5, 0.5, 1]}, {},
     lambda r: len(bpy.data.objects["Quad"].data.vertices) == 5),
    ("mesh.addEdge", {"object": "Quad", "indices": [0, 4]}, {}, None),
    ("mesh.addFace", {"object": "Quad", "indices": [0, 1, 4]}, {},
     lambda r: faces("Quad") == 2),
    ("mesh.setVertex", {"object": "Quad", "index": 4, "position": [0.5, 0.5, 1.2]},
     {"relative": False},
     lambda r: abs(bpy.data.objects["Quad"].data.vertices[4].co[2] - 1.2) < 1e-5),
    ("mesh.merge", {"object": "Quad"}, {"distance": 0.001}, None),
    ("mesh.selectIndices", {"object": "Ring", "indices": [0, 1]}, {"kind": "faces"}, None),
    ("mesh.delete", {"object": "Ring"}, {"kind": "faces"},
     lambda r: faces("Ring") < 128),
    # ---------------------------------------------------------- 物体
    ("object.get", {"object": "Box"}, {}, lambda r: r.get("name") == "Box"),
    ("object.rename", {"objects": "Cone", "name": "Spike"}, {},
     lambda r: has("Spike") and not has("Cone")),
    ("object.moveTo", {"object": "Spike", "location": [0, 3, 0.5]}, {},
     lambda r: abs(bpy.data.objects["Spike"].location[2] - 0.5) < 1e-5),
    ("object.move", {"object": "Spike", "offset": [0, 0, 0.1]}, {},
     lambda r: abs(bpy.data.objects["Spike"].location[2] - 0.6) < 1e-5),
    ("object.rotate", {"object": "Spike", "rotation": [0, 0, 30]}, {"relative": True},
     lambda r: bpy.data.objects["Spike"].rotation_euler[2] > 0.5),
    # 输入是度，读回来也必须是度。曾经读回来的是弧度，
    # 于是「取出角度再转回去」这种最自然的写法会得到垃圾。
    ("object.rotate", {"object": "Spike", "rotation": [90, 0, 0]}, {"relative": False},
     lambda r: abs(r["rotation"][0] - 90.0) < 1e-3),
    ("object.get", {"object": "Spike"}, {},
     lambda r: abs(r["rotation"][0] - 90.0) < 1e-3),
    ("object.scale", {"object": "Spike", "factor": [1, 1, 1.2]}, {"relative": False},
     lambda r: abs(bpy.data.objects["Spike"].scale[2] - 1.2) < 1e-5),
    ("object.duplicate", {"object": "Spike", "location": [1, 3, 0]},
     {"name": "Spike-copy", "linked": False}, lambda r: has("Spike-copy")),
    ("object.parent", {"child": "Spike-copy", "parent": "Box"}, {"keepTransform": True},
     lambda r: bpy.data.objects["Spike-copy"].parent is bpy.data.objects["Box"]),
    ("object.select", {"objects": "Box"}, {"mode": "set", "active": True},
     lambda r: bpy.context.view_layer.objects.active is bpy.data.objects["Box"]),
    ("object.delete", {"objects": "Slab"}, {}, lambda r: not has("Slab")),
    # ---------------------------------------------------------- 集合
    ("collection.create", {"name": "道具"}, {},
     lambda r: bpy.data.collections.get("道具") is not None),
    ("collection.link", {"objects": "Disc", "collection": "道具"}, {"move": True},
     lambda r: "Disc" in [o.name for o in bpy.data.collections["道具"].objects]),
    # ---------------------------------------------------------- 修改器
    ("modifier.subsurf", {"objects": "Rod", "levels": 2}, {}, lambda r: mods("Rod")),
    ("modifier.solidify", {"objects": "Rod", "thickness": 0.05}, {}, None),
    ("modifier.bevel", {"objects": "Rod", "width": 0.02, "segments": 2}, {}, None),
    ("modifier.array", {"objects": "Rod", "count": 3, "offset": [1, 0, 0]}, {}, None),
    ("modifier.mirror", {"objects": "Rod", "axis": "x"}, {}, lambda r: len(mods("Rod")) == 5),
    ("modifier.add", {"objects": "Rod", "type": "TRIANGULATE", "settings": {}},
     {"name": "三角化"}, lambda r: "三角化" in mods("Rod")),
    ("modifier.list", {"object": "Rod"}, {}, lambda r: len(r) == 6),
    ("modifier.set", {"object": "Rod", "name": "Solidify",
                      "settings": {"thickness": 0.09}}, {},
     lambda r: abs(bpy.data.objects["Rod"].modifiers["Solidify"].thickness - 0.09) < 1e-6),
    ("modifier.move", {"object": "Rod", "name": "Bevel", "index": 0}, {},
     lambda r: mods("Rod")[0] == "Bevel"),
    ("modifier.remove", {"object": "Rod", "name": "Array"}, {},
     lambda r: "Array" not in mods("Rod")),
    ("modifier.apply", lambda: {"object": "Rod", "name": mods("Rod")[0]}, {},
     lambda r: len(mods("Rod")) == 4),
    # ------------------------------------------------- 批量查找 / 可见性
    ("object.find", {"pattern": "R*"}, {"type": "MESH"},
     lambda r: isinstance(r, list) and any(o["name"] == "Rod" for o in r)),
    ("object.selected", {}, {}, lambda r: isinstance(r, list)),
    ("collection.objects", {"collection": "道具"}, {"recursive": False},
     lambda r: isinstance(r, list) and len(r) >= 1),
    ("object.hide", {"objects": "Ring"}, {"render": True, "select": True},
     lambda r: bpy.data.objects["Ring"].hide_render is True),
    ("object.show", {"objects": "Ring"}, {"render": True, "select": True},
     lambda r: bpy.data.objects["Ring"].hide_render is False),
    # ------------------------------------------------- 网格选择（新增两种）
    ("mesh.selectByArea", {"object": "Pad"}, {"min": 0.0, "max": 99.0},
     lambda r: isinstance(r, dict)),
    ("mesh.selectLinked", {"object": "Pad"}, {},
     lambda r: isinstance(r, dict)),
    # ------------------------------------------------- 约束
    ("constraint.add", {"objects": "Spike", "type": "TRACK_TO"},
     {"target": "Box", "influence": 0.8},
     lambda r: len(bpy.data.objects["Spike"].constraints) == 1),
    ("constraint.list", {"objects": "Spike"}, {},
     lambda r: isinstance(r, (list, dict))),
    ("object.pairNearby", {"objects": ["Box", "Ball", "Rod"], "radius": 99.0},
     {}, lambda r: isinstance(r, list) and len(r) >= 1),
    ("constraint.clear", {"objects": "Spike"}, {},
     lambda r: len(bpy.data.objects["Spike"].constraints) == 0),
    # ------------------------------------------------- 刚体
    ("rigidbody.set", {"objects": ["Box", "Ball"]},
     {"mass": 2.0, "shape": "凸包"},
     lambda r: bpy.data.objects["Box"].rigid_body is not None),
    # disableCollisions 显式传 False 必须真的落到 bpy 上。
    # bpy 那个属性默认是 True，所以 `if disableCollisions:` 式的写法
    # 「没传」和「传 False」会落进同一条不写的分支 —— 选项看着有，其实关不掉。
    ("rigidbody.constrain",
     {"pairs": [["Box", "Ball"]]}, {"breaking": 20.0, "disableCollisions": False},
     lambda r: isinstance(r, (list, dict)) and all(
         bpy.data.objects[c["name"]].rigid_body_constraint.disable_collisions is False
         for c in (r if isinstance(r, list) else [r]))),
    ("rigidbody.world", {}, {},
     lambda r: isinstance(r, dict) and r.get("objects", 0) >= 2
     and r.get("constraints", 0) >= 1),
    ("rigidbody.clear", {"objects": ["Box", "Ball"]}, {},
     lambda r: bpy.data.objects["Box"].rigid_body is None),
    # ------------------------------------------------- 布尔
    ("modifier.boolean", {"objects": "Rod", "cutter": "Disc"},
     {"mode": "差集", "hide": True},
     lambda r: any("布尔" in m for m in mods("Rod"))),
    # ---------------------------------------------------------- 材质
    ("material.create", {"name": "钢", "color": "#8899AA"},
     {"metallic": 0.9, "roughness": 0.3},
     lambda r: bpy.data.materials.get("钢") is not None),
    ("material.set", {"name": "钢", "color": [0.5, 0.5, 0.6]},
     {"roughness": 0.25, "alpha": 1.0, "ior": 1.45,
      "emission": "#101010", "emissionStrength": 0.1}, None),
    ("material.paint", {"object": "Ball", "color": "#C0392B"},
     {"name": "红漆", "roughness": 0.4},
     lambda r: len(bpy.data.objects["Ball"].data.materials) == 1),
    ("material.assign", {"object": "Box", "material": "钢"}, {"faces": [0, 1]},
     lambda r: len(bpy.data.objects["Box"].data.materials) >= 1),
    ("material.list", {}, {}, lambda r: len(r) >= 2),
    ("material.remove", {"name": "红漆"}, {},
     lambda r: bpy.data.materials.get("红漆") is None),
    # ---------------------------------------------------------- 动画
    ("anim.range", {"start": 1, "end": 24}, {"fps": 25},
     lambda r: bpy.context.scene.frame_end == 24),
    ("anim.frame", {"frame": 5}, {}, lambda r: bpy.context.scene.frame_current == 5),
    ("anim.keyLocation", {"object": "Ball", "frame": 1, "location": [3, 0, 1]}, {}, None),
    ("anim.keyLocation", {"object": "Ball", "frame": 24, "location": [3, 0, 3]}, {},
     lambda r: len(_bl.action_fcurves(bpy.data.objects["Ball"])) == 3),
    ("anim.keyRotation", {"object": "Ball", "frame": 12, "rotation": [0, 0, 180]}, {}, None),
    ("anim.keyScale", {"object": "Ball", "frame": 12, "scale": [1, 1, 2]}, {}, None),
    ("anim.key", {"object": "Ball", "frame": 6, "path": "hide_viewport", "value": False},
     {}, None),
    ("anim.keys", {"object": "Ball"}, {}, lambda r: len(r) >= 9),
    ("anim.interpolation", {"object": "Ball", "type": "LINEAR"}, {"path": "location"},
     lambda r: r.get("changed", 0) > 0),
    ("anim.marker", {"name": "交付", "frame": 12}, {},
     lambda r: len(bpy.context.scene.timeline_markers) == 1),
    ("anim.clear", {"object": "Ball"}, {"path": "scale"},
     lambda r: r.get("cleared") == 3),
    ("anim.clear", {"object": "Ball"}, {},
     lambda r: bpy.data.objects["Ball"].animation_data is None),
    # ---------------------------------------------------------- 渲染
    ("render.engine", {"engine": "eevee", "samples": 4}, {},
     lambda r: "EEVEE" in bpy.context.scene.render.engine),
    ("render.resolution", {"width": 160, "height": 120}, {"percentage": 50},
     lambda r: bpy.context.scene.render.resolution_x == 160),
    ("render.output", {"path": os.path.join(OUT, "帧")}, {"format": "PNG", "transparent": False},
     None),
    ("render.camera", {"location": [8, -8, 5], "target": [0, 0, 1]},
     {"lens": 40, "name": "主相机", "active": True},
     lambda r: bpy.context.scene.camera is not None),
    ("render.light", {"type": "area", "location": [4, -4, 6], "energy": 800},
     {"color": "#FFFFFF", "size": 2, "name": "主光"},
     lambda r: any(o.type == "LIGHT" for o in bpy.data.objects)),
    # 不光看 world 建出来了没，还要看 transparent 这个选项**真的落到了**
    # scene.render.film_transparent 上 —— 这个 op 曾经把它收下就扔了。
    ("render.world", {"color": [0.02, 0.03, 0.05], "strength": 0.8},
     {"transparent": True},
     lambda r: bpy.context.scene.world is not None
     and bpy.context.scene.render.film_transparent is True),
    ("render.world", {"color": [0.02, 0.03, 0.05], "strength": 0.8},
     {"transparent": False},
     lambda r: bpy.context.scene.render.film_transparent is False),
    ("render.still", {"path": os.path.join(OUT, "真机静帧.png")}, {"write": True},
     lambda r: os.path.isfile(os.path.join(OUT, "真机静帧.png"))),
    # 动画用 workbench：无显卡的机器上 EEVEE 软件路径很吃内存（4.5 LTS 上实测会把
    # 2GB 的容器打到 OOM），而这条用例要验的是 op 本身，不是画质。
    ("render.engine", {"engine": "workbench", "samples": 1}, {},
     lambda r: bpy.context.scene.render.engine == "BLENDER_WORKBENCH"),
    ("render.animation", {"path": os.path.join(OUT, "seq", "f")}, {"start": 1, "end": 2},
     lambda r: len([f for f in os.listdir(os.path.join(OUT, "seq"))]) >= 2),
    # ---------------------------------------------------------- 事件
    ("event.on", {"name": "frame"}, {"interval": 0.5},
     lambda r: len(bpy.app.handlers.frame_change_post) == 1),
    ("event.list", {}, {}, lambda r: "available" in r),
    ("event.emit", {"name": "质检", "data": {"object": "Box"}}, {},
     lambda r: r.get("seq", 0) >= 0),
    ("event.off", {"name": "frame"}, {},
     lambda r: len(bpy.app.handlers.frame_change_post) == 0),
    ("event.clear", {}, {}, None),
]


def run_case(idx: int, op_id: str, params, opts, checker) -> None:
    CALLED.add(op_id)
    label = f"{op_id}"
    try:
        p = params() if callable(params) else dict(params)
        o = opts() if callable(opts) else dict(opts)
        result = invoke(op_id, p, o)
        json.dumps(result)                      # 必须能上线（可序列化）
        if checker is not None and not checker(result):
            FAIL.append((label, f"断言不通过，返回值={str(result)[:160]}"))
            print(f"  ✗ {label} — 断言不通过  {str(result)[:120]}", flush=True)
            return
        PASS.append(label)
        if VERBOSE:
            print(f"  ✓ {label}  →  {str(result)[:100]}", flush=True)
        else:
            print(f"  ✓ {label}", flush=True)
    except Exception as exc:  # noqa: BLE001
        detail = f"{type(exc).__name__}: {exc}"
        FAIL.append((label, detail))
        print(f"  ✗ {label} — {detail}", flush=True)
        if VERBOSE:
            traceback.print_exc()


def main() -> int:
    global VERBOSE
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)
    VERBOSE = args.verbose

    os.makedirs(os.path.join(OUT, "seq"), exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _bl._SELECTION.clear()
    _bl._LAST_KIND.clear()

    print("=" * 72)
    print(f"逐操作覆盖测试 · Blender {bpy.app.version_string} · {len(REGISTRY)} 个 op")
    print("=" * 72)
    for i, case in enumerate(CASES):
        run_case(i, *case)

    print("=" * 72)
    missing = sorted(set(REGISTRY) - CALLED)
    if missing:
        print(f"覆盖率闸门：有 {len(missing)} 个 op 没被测到")
        for m in missing:
            print(f"  ✗ 未覆盖 {m}")
            FAIL.append((f"未覆盖 {m}", "注册表里有，用例表里没有"))
    else:
        print(f"覆盖率闸门：{len(CALLED)}/{len(REGISTRY)} 个 op 全部测到 ✓")

    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    for label, detail in FAIL:
        print(f"  ✗ {label} — {detail}")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())

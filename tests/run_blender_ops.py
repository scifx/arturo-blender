#!/usr/bin/env python3
"""真机逐操作覆盖测试：把**注册表里的全部 op** 在真实 Blender 上调一遍。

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
import math
import os
import sys
import traceback

import bpy
from mathutils import Vector

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if os.path.join(ROOT, "addon") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "addon"))

from arturo_blender.core.registry import REGISTRY, OpError, invoke
from arturo_blender.ops import _bl  # noqa: E402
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


def _check_mesh_loft_rejects_invalid_inputs() -> None:
    """放样参数错误要早报错，不能把畸形/非有限坐标送进 Blender 网格。"""
    cases = [
        ("unequal rings", [[[0, 0, 0], [1, 0, 0], [0, 1, 0]],
                            [[0, 0, 1], [1, 0, 1]]]),
        ("non-3d point", [[[0, 0], [1, 0, 0], [0, 1, 0]],
                          [[0, 0, 1], [1, 0, 1], [0, 1, 1]]]),
        ("non-finite coordinate", [[[0, 0, 0], [1, 0, 0], [0, 1, 0]],
                                   [[0, 0, 1], [1, 0, 1], [0, math.nan, 1]]]),
    ]
    for label, sections in cases:
        try:
            invoke("mesh.loft", {"sections": sections, "location": [0, 0, 0]},
                   {"name": "InvalidLoft"})
        except OpError as exc:
            if exc.code != "bad_type":
                raise AssertionError(f"{label}: expected bad_type, got {exc.code}") from exc
        else:
            raise AssertionError(f"mesh.loft accepted {label}")
    if has("InvalidLoft"):
        raise AssertionError("invalid mesh.loft inputs created an object")
    print("  ✓ mesh.loft rejects unequal rings, non-3D points, and non-finite coordinates",
          flush=True)


BASE: dict = {}   # 夹具创建时记下的原始量，用来验「平移不改尺寸」


def _mid_ok(name: str, row) -> bool:
    """中点真的在两个端点正中间"""
    vs = bpy.data.objects[name].data.vertices
    a, b = (vs[row["verts"][0]].co, vs[row["verts"][1]].co)
    return all(abs(row["center"][i] - (a[i] + b[i]) / 2) < 1e-5 for i in range(3))


def _mod_of(name: str):
    return bpy.data.objects[name].modifiers[0]


def _eval_faces(name: str) -> int:
    """带修改器算完之后有几个面 —— 倒角是修改器，不烘就看不出效果"""
    ob = bpy.data.objects[name]
    dg = bpy.context.evaluated_depsgraph_get()
    ev = ob.evaluated_get(dg)
    me = ev.to_mesh()
    n = len(me.polygons)
    ev.to_mesh_clear()
    return n


def _edge_len(name: str, i: int) -> float:
    me = bpy.data.objects[name].data
    a, b = (me.vertices[v].co for v in me.edges[i].vertices)
    return (b - a).length


def _camera_points_at(name: str, target) -> bool:
    bpy.context.view_layer.update()
    cam = bpy.data.objects.get(name)
    if cam is None:
        return False
    direction = (Vector(target) - cam.matrix_world.translation).normalized()
    forward = cam.matrix_world.to_quaternion() @ Vector((0, 0, -1))
    return forward.dot(direction) > 0.999


def _loop_seed_params() -> dict:
    """返回圆柱侧面任意一条轴向边，作为真实 BMesh 环切种子。"""
    me = bpy.data.objects["Loop"].data
    for edge in me.edges:
        a, b = (me.vertices[i].co for i in edge.vertices)
        if (abs(a.x - b.x) < 1e-6 and abs(a.y - b.y) < 1e-6
                and abs(a.z - b.z) > 1.9):
            return {"object": "Loop", "indices": [edge.index]}
    raise AssertionError("Loop 夹具里没有轴向边")


def _join_parent_batch_params() -> dict:
    """记录父级切换前的两个世界坐标，再一次把它们挂到同一根节点下。"""
    bpy.context.view_layer.update()
    names = ("JoinA", "JoinB")
    BASE["Join_pre_parent"] = {
        name: tuple(bpy.data.objects[name].matrix_world.translation) for name in names
    }
    return {"child": list(names), "parent": "JoinRoot"}


def _capture_join_world() -> None:
    bpy.context.view_layer.update()
    for name in ("JoinA", "JoinB"):
        BASE[f"{name}_world"] = tuple(bpy.data.objects[name].matrix_world.translation)


def _join_data_params() -> dict:
    """把两个网格读成字典流，并故意改一个点，验证合并真的消费了数据。"""
    bpy.context.view_layer.update()
    a = invoke("mesh.data", {"object": "JoinA"}, {})
    b = invoke("mesh.data", {"object": "JoinB"}, {})
    b["verts"][0][2] += 0.25
    return {"objects": [a, b]}


def _mesh_world_center(name: str) -> tuple[float, float, float]:
    ob = bpy.data.objects[name]
    if not ob.data.vertices:
        return (0.0, 0.0, 0.0)
    points = [_bl.apply_matrix(ob.matrix_world, v.co) for v in ob.data.vertices]
    return tuple(sum(p[i] for p in points) / len(points) for i in range(3))


def _bevel_weighted(name: str) -> int:
    """有几条边被刷上了倒角权重"""
    me = bpy.data.objects[name].data
    layer = me.attributes.get("bevel_weight_edge")
    return 0 if layer is None else sum(1 for d in layer.data if d.value > 0.5)


def _aligned_with_big_face(row) -> bool:
    """顶点法线该偏向**面积大**的那个面。

    不按面积加权的话，大面和小面一人一票，法线会歪到两者中间。
    这个夹具里两个面的面积差了 28 倍，加权与不加权的夹角差得足够大，
    0.98 这个阈值刚好卡在中间：加权 ≈0.999，不加权 ≈0.92。
    """
    big = bpy.data.objects["Weighted"].data.polygons[0].normal
    d = sum(row["normal"][i] * big[i] for i in range(3))
    return abs(d) > 0.98


def snap_grid_z() -> None:
    BASE["gridz"] = [v.co.z for v in bpy.data.objects["Grid"].data.vertices]


def mark_selection() -> None:
    """导出前摆一个确定的选择集，并记下来。

    基准必须在**紧挨着**被测操作之前取：中间隔了几十条用例的话，
    比的其实是「这几十条有没有动过选择」，而不是「导出有没有动过选择」。
    """
    bpy.ops.object.select_all(action="DESELECT")
    for nm in ("Grid", "Probe"):
        bpy.data.objects[nm].select_set(True)
    BASE["sel"] = {o.name for o in bpy.context.scene.objects if o.select_get()}


def _selection_intact() -> bool:
    now = {o.name for o in bpy.context.scene.objects if o.select_get()}
    return now == BASE["sel"]


def make_fixtures() -> None:
    """给这一轮新词准备专用物体，免得被前面的用例改过的状态干扰。"""
    bpy.ops.mesh.primitive_grid_add(size=2, x_subdivisions=3, y_subdivisions=3,
                                    location=(0, 6, 0))
    bpy.context.object.name = "Grid"
    # 原点故意留在原地、网格整体偏到 x=5，这样「挪原点到几何中心」才有东西可验
    bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 9, 0))
    off = bpy.context.object
    off.name = "Off"
    for v in off.data.vertices:
        v.co.x += 5.0
    bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, 0))
    t = bpy.context.object
    t.name = "Turned"
    t.rotation_euler = (0, 0, math.radians(90))
    t.location = (0, 0, 0)
    for nm, y in (("BevA", 12), ("BevB", 15), ("BevC", 18)):
        bpy.ops.mesh.primitive_cube_add(size=1, location=(0, y, 0))
        bpy.context.object.name = nm
    # BevB 是对照组：整个物体都倒，用来跟「只倒 3 条边」比面数
    b = bpy.data.objects["BevB"].modifiers.new("全倒", "BEVEL")
    b.width, b.segments, b.limit_method = 0.1, 2, "NONE"
    # Turned2 故意**不**在这里转角度：要让「转」和「挪」紧挨着由 op 完成，
    # 中间不插任何会顺带刷新依赖图的东西，否则测不出 matrix_world 读到旧值。
    bpy.ops.mesh.primitive_grid_add(size=2, x_subdivisions=2, y_subdivisions=2,
                                    location=(0, 30, 0))
    bpy.context.object.name = "NormTest"
    # 八边柱侧壁全是四边面，轴向边能遍历成一整圈水平环。
    bpy.ops.mesh.primitive_cylinder_add(vertices=8, radius=1, depth=2,
                                        location=(24, 30, 0))
    bpy.context.object.name = "Loop"

    bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, 0))
    bpy.context.object.name = "Turned2"

    # 两个共用 0 号顶点的三角面，面积差 28 倍
    me = bpy.data.meshes.new("Weighted")
    me.from_pydata([(0, 0, 0), (0, 1, 0), (-4, 0.5, 0), (0.1, 0.5, 0.1)],
                   [], [(0, 1, 2), (1, 0, 3)])
    me.update()
    bpy.context.scene.collection.objects.link(
        bpy.data.objects.new("Weighted", me))

    bpy.context.view_layer.update()

    bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 21, 0))
    cube = bpy.context.object
    cube.name = "Probe"
    # 挪面的用例要独占一个物体：挪边会把 Probe 的面 0 拉变形，
    # 再拿它去验「挪面不改面积」就是拿错了基准。
    bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 24, 0))
    bpy.context.object.name = "ProbeF"
    e0 = cube.data.edges[0].vertices
    co = cube.data.vertices
    BASE["edge_len0"] = (co[e0[1]].co - co[e0[0]].co).length
    BASE["face_area0"] = bpy.data.objects["ProbeF"].data.polygons[0].area

    bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 40, 0))
    bpy.context.object.name = "Bisect"
    bpy.ops.mesh.primitive_cube_add(size=2, location=(5, 40, 0))
    smooth = bpy.context.object
    smooth.name = "Smooth"
    BASE["smooth_v0"] = tuple(smooth.data.vertices[0].co)
    bpy.ops.mesh.primitive_grid_add(size=4, x_subdivisions=9, y_subdivisions=9,
                                    location=(30, 8, 0))
    bpy.context.object.name = "Unsub"
    bpy.ops.mesh.primitive_cube_add(size=1, location=(10, 40, 0))
    bpy.context.object.name = "JoinA"
    bpy.ops.mesh.primitive_cube_add(size=1, location=(14, 40, 0))
    bpy.context.object.name = "JoinB"
    root = bpy.data.objects.new("JoinRoot", None)
    bpy.context.scene.collection.objects.link(root)
    root.location = (10, 40, 0)
    bpy.context.view_layer.update()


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
    # 秒数是算出来的：帧 ÷（fps / fps_base）
    ("scene.now", {}, {},
     lambda r: isinstance(r, dict) and r["fps"] > 0
     and abs(r["seconds"] - r["frame"] / r["fps"]) < 1e-6),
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
    ("mesh.loft",
     {"sections": [[[-1, -1, 0], [-1, 1, 0], [1, 1, 0], [1, -1, 0]],
                    [[-0.5, -0.5, 2], [-0.5, 0.5, 2],
                     [0.5, 0.5, 2], [0.5, -0.5, 2]]],
      "location": [8, 0, 0]},
     {"name": "LoftTest"},
     lambda r: has("LoftTest") and len(bpy.data.objects["LoftTest"].data.vertices) == 8
     and faces("LoftTest") == 6),
    ("mesh.loft",
     {"sections": [[[0, 0, 0], [0, 1, 0], [1, 1, 0]],
                    [[0, 0, 1], [0, 1, 1], [1, 1, 1]]],
      "location": [10, 0, 0]},
     {"name": "LoftOpen", "caps": False},
     lambda r: has("LoftOpen") and faces("LoftOpen") == 3),
    (None, _check_mesh_loft_rejects_invalid_inputs, None, None),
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
    ("mesh.extrude", {"objects": "Box", "offset": 0.5}, {"keepSelection": True},
     lambda r: faces("Box") > 6),
    ("mesh.inset", {"objects": "Box", "thickness": 0.1}, {"keepSelection": True},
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
    ("object.move", {"objects": "Spike", "offset": [0, 0, 0.1]}, {},
     lambda r: abs(bpy.data.objects["Spike"].location[2] - 0.6) < 1e-5),
    ("object.rotate", {"objects": "Spike", "rotation": [0, 0, 30]}, {"relative": True},
     lambda r: bpy.data.objects["Spike"].rotation_euler[2] > 0.5),
    # 输入是度，读回来也必须是度。曾经读回来的是弧度，
    # 于是「取出角度再转回去」这种最自然的写法会得到垃圾。
    ("object.rotate", {"objects": "Spike", "rotation": [90, 0, 0]}, {"relative": False},
     lambda r: abs(r["rotation"][0] - 90.0) < 1e-3),
    ("object.get", {"object": "Spike"}, {},
     lambda r: abs(r["rotation"][0] - 90.0) < 1e-3),
    ("object.scale", {"objects": "Spike", "factor": [1, 1, 1.2]}, {"relative": False},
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
    ("mesh.toLevel", {"objects": "Pad", "level": "边"}, {"source": "faces"},
     lambda r: r["kind"] == "edges" and r["count"] > 0),
    ("mesh.toLevel", {"objects": "Pad", "level": "点"}, {"source": "edges"},
     lambda r: r["kind"] == "verts" and r["count"] > 0),
    ("mesh.toLevel", {"objects": "Pad", "level": "面"}, {"source": "verts",
                                                        "whole": True},
     lambda r: r["kind"] == "faces"),
    ("mesh.toLevel", {"objects": "Pad", "level": "物体"}, {},
     lambda r: r["kind"] == "object" and r["name"] == "Pad"),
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
    # 关掉动力学之后，刚体设置（质量/形状）必须原样留着 ——
    # 这正是它和「去刚体」的区别。
    ("rigidbody.enable", {"objects": ["Box", "Ball"], "state": False}, {},
     lambda r: bpy.data.objects["Box"].rigid_body.enabled is False
     and bpy.data.objects["Box"].rigid_body.mass > 0),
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
    ("material.paint", {"objects": "Ball", "color": "#C0392B"},
     {"name": "红漆", "roughness": 0.4},
     lambda r: isinstance(r, dict) and r.get("name") == "Ball"
     and r.get("material") == "红漆"
     and len(bpy.data.objects["Ball"].data.materials) == 1),
    ("material.paint", {"objects": ["Ball", "Box"], "color": "#F4A261"},
     {"name": "批量橙"},
     lambda r: isinstance(r, list) and [x.get("name") for x in r] == ["Ball", "Box"]
     and all(x.get("material") == "批量橙" for x in r)
     and all(any(m and m.name == "批量橙" for m in bpy.data.objects[n].data.materials)
             for n in ("Ball", "Box"))),
    ("material.paint", {"objects": [], "color": "#00FF00"},
     {"name": "空数组不应建材质"},
     lambda r: r == [] and bpy.data.materials.get("空数组不应建材质") is None),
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
     lambda r: bpy.context.scene.camera is not None
     and _camera_points_at("主相机", [0, 0, 1])),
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
    (None, make_fixtures, None, None),   # ← 先摆好夹具
    # 新建后立刻挂父级：依赖图尚未刷新的 matrix_world 不能被误缓存；
    # 再动根级并读取子级世界位置，核对保持变换和传播都真正生效。
    ("mesh.cube", {"size": 1, "location": [40, 48, 1]},
     {"name": "FreshParent"}, lambda r: has("FreshParent")),
    ("mesh.cube", {"size": 0.5, "location": [41, 48, 1]},
     {"name": "FreshChild"}, lambda r: has("FreshChild")),
    ("object.parent", {"child": "FreshChild", "parent": "FreshParent"},
     {"keepTransform": True}, lambda r: r.get("parent") == "FreshParent"),
    ("object.move", {"objects": "FreshParent", "offset": [0, 2, 0]}, {},
     lambda r: abs(r["location"][1] - 50.0) < 1e-5),
    ("object.get", {"object": "FreshChild"}, {},
     lambda r: r.get("parent") == "FreshParent"
     and all(abs(r["worldLocation"][i] - expected) < 1e-5
             for i, expected in enumerate((41.0, 50.0, 1.0)))),
    # 平面切割和环切必须是两条不同路径；这里核对立方体的手算数值。
    ("mesh.bisect", {"objects": "Bisect", "point": [0, 0, 0]},
     {"normal": [0, 0, 1]},
     lambda r: r["cut"] == 4 and len(bpy.data.objects["Bisect"].data.vertices) == 12
     and faces("Bisect") == 10),
    ("mesh.smoothVerts", {"objects": "Smooth", "iterations": 1}, {},
     lambda r: r["smoothed"] == 8
     and sum((bpy.data.objects["Smooth"].data.vertices[0].co[i]
              - BASE["smooth_v0"][i]) ** 2 for i in range(3)) > 1e-6),
    ("mesh.unsubdivide", {"objects": "Unsub", "level": 1}, {},
     lambda r: r["removed"] > 0 and faces("Unsub") < 64),
    # 真环切：选圆柱侧壁的一条轴向种子边，BMesh 沿八张四边面插入两圈。
    ("mesh.selectIndices", _loop_seed_params, {"kind": "edges"},
     lambda r: r.get("kind") == "edges" and r.get("count") == 1),
    ("mesh.loopCut", {"object": "Loop"}, {"cuts": 2},
     lambda r: r.get("ringEdges") == 8 and r.get("cuts") == 2
     and r.get("addedVerts") == 16 and r.get("addedFaces") == 16
     and faces("Loop") == 26),
    # 层级变换：两个子物体跟着父级平移、旋转，世界位置各自算对。
    ("object.parent", _join_parent_batch_params, {"keepTransform": True},
     lambda r: isinstance(r, list) and [x.get("name") for x in r] == ["JoinA", "JoinB"]
     and all(x.get("parent") == "JoinRoot"
             and all(abs(x["worldLocation"][i]
                         - BASE["Join_pre_parent"][x["name"]][i]) < 1e-5
                     for i in range(3)) for x in r)),
    ("object.parent", {"child": [], "parent": "JoinRoot"},
     {"keepTransform": True}, lambda r: r == []),
    ("object.move", {"objects": "JoinRoot", "offset": [1, 0, 0]}, {},
     lambda r: abs(r["location"][0] - 11.0) < 1e-5),
    ("object.rotate", {"objects": "JoinRoot", "rotation": [0, 0, 30]}, {},
     lambda r: abs(r["rotation"][2] - 30.0) < 1e-5),
    (None, _capture_join_world, None, None),
    # 字典流里的点数组真的参与合并；B 件故意抬一个顶点 0.25。
    # 合并后再分离，检查父子层级和世界几何都保住。
    ("mesh.join", _join_data_params, {"name": "Joined"},
     lambda r: r["name"] == "Joined" and r["merged"] == 2
     and not has("JoinB") and len(bpy.data.objects["Joined"].data.vertices) == 16
     and faces("Joined") == 12 and r.get("parent") == "JoinRoot"
     and all(abs(r["worldLocation"][i] - BASE["JoinA_world"][i]) < 1e-5
             for i in range(3))),
    ("mesh.separate", {"object": "Joined"}, {"name": "Part_###"},
     lambda r: len(r) == 2 and has("Part_001") and has("Part_002")
     and all(faces(n) == 6 for n in ("Part_001", "Part_002"))
     and all(len(bpy.data.objects[n].data.vertices) == 8
             for n in ("Part_001", "Part_002"))
     and all(bpy.data.objects[n].parent is bpy.data.objects["JoinRoot"]
             for n in ("Part_001", "Part_002"))
     and all(abs(_mesh_world_center("Part_001")[i] - BASE["JoinA_world"][i]) < 1e-4
             for i in range(3))
     and all(abs(_mesh_world_center("Part_002")[i] - expected) < 1e-4
             for i, expected in enumerate((BASE["JoinB_world"][0],
                                           BASE["JoinB_world"][1], 0.03125)))),
    # ----------------------------------------------- 点线面：成批读写
    # 成批写：一次给 3 个编号 + 1 个坐标 → 3 个点都该挪到位，
    # 并且返回的是 3 行而不是 1 行（单个/成批的形状必须分得清）。
    # 改东西的词交出**物体**，流才能继续；改动本身去网格里核对
    ("mesh.setVertex", {"object": "Grid", "index": [0, 1, 2],
                        "position": [0, 0, 5]}, {},
     lambda r: r["name"] == "Grid" and all(
         abs(bpy.data.objects["Grid"].data.vertices[i].co.z - 5.0) < 1e-6
         for i in (0, 1, 2))),
    # 交出的物体字典必须能直接喂给下一个节点（resolve_object 收得下）
    ("mesh.setVertex", {"object": "Grid", "index": 0,
                        "position": [0, 0, 1]}, {},
     lambda r: _bl.resolve_object(r).name == "Grid"
     and abs(bpy.data.objects["Grid"].data.vertices[0].co.z - 1.0) < 1e-6),
    # 相对偏移 + null（= 全部点）：每个点都该在**自己原来**的高度上 +2，
    # 而不是被拍平到同一个高度（只数行数的断言抓不住这个）
    (None, snap_grid_z, None, None),
    ("mesh.setVertex", {"object": "Grid", "index": None,
                        "position": [0, 0, 2]}, {"relative": True},
     lambda r: r["name"] == "Grid" and all(
         abs(v.co.z - (BASE["gridz"][i] + 2.0)) < 1e-5
         for i, v in enumerate(bpy.data.objects["Grid"].data.vertices))),
    # 读顶点必须带法线，而且是单位向量
    ("mesh.vertex", {"object": "Probe", "index": [0, 1]}, {},
     lambda r: isinstance(r, list) and len(r) == 2
     and all(abs(sum(c * c for c in row["normal"]) - 1.0) < 1e-5 for row in r)),
    # 读边：端点、中点、长度、法线齐活；中点必须真的在两端点中间
    ("mesh.edge", {"object": "Probe", "index": 0}, {},
     lambda r: isinstance(r, dict) and len(r["verts"]) == 2
     and r["length"] > 0 and len(r["normal"]) == 3
     and _mid_ok("Probe", r)),
    ("mesh.edge", {"object": "Probe", "index": None}, {},
     lambda r: isinstance(r, list)
     and len(r) == len(bpy.data.objects["Probe"].data.edges)),
    # 按中点挪边：边长不能变（是平移，不是拉伸）
    ("mesh.setEdge", {"object": "Probe", "index": 0, "position": [0, 0, 0.5]},
     {"relative": True},
     lambda r: r["name"] == "Probe"
     and abs(_edge_len("Probe", 0) - BASE["edge_len0"]) < 1e-5),
    # 按中心挪面：面积不能变
    ("mesh.setFace", {"object": "ProbeF", "index": 0, "position": [0, 0, 0.3]},
     {"relative": True},
     lambda r: r["name"] == "ProbeF"
     and abs(bpy.data.objects["ProbeF"].data.polygons[0].area
             - BASE["face_area0"]) < 1e-5),
    # 整网格读取：不要法线时不该多塞字段，要时两张表都得在
    ("mesh.data", {"object": "Probe"}, {},
     lambda r: "vertNormals" not in r),
    ("mesh.data", {"object": "Probe"}, {"normals": True},
     lambda r: len(r["vertNormals"]) == len(r["verts"])
     and len(r["faceNormals"]) == len(r["faces"])),
    # 自定义法线：设完再读回来，方向要对得上
    # 挑一个跟面法线明显不同的方向，否则「设了」和「没设」看起来一样。
    # 旧断言核对的是 op 自己算出来的数组 —— 那是自证，换成读回 Blender 真值。
    ("mesh.setNormal", {"object": "NormTest", "index": None,
                        "normal": [0, 0.6, 0.8]},
     {}, lambda r: r["name"] == "NormTest" and all(
         abs(v.normal[1] - 0.6) < 1e-3 and abs(v.normal[2] - 0.8) < 1e-3
         for v in bpy.data.objects["NormTest"].data.vertices)),
    # ----------------------------------------------- 物体中点
    # 把原点挪到几何中心后，原点必须落在包围盒中心附近，而不是还在老地方
    ("object.origin", {"objects": "Off"}, {"mode": "几何中心"},
     lambda r: abs(r["origin"][0] - 5.0) < 0.01),
    ("object.origin", {"objects": "Off"}, {"position": [0, 0, 0]},
     lambda r: all(abs(c) < 1e-6 for c in r["origin"])),
    # ----------------------------------------------- 平移的坐标系
    # 绕 Z 转 90° 后沿「局部 +X」走 1，世界里应该是 +Y 方向
    ("object.move", {"objects": "Turned", "offset": [1, 0, 0]},
     {"space": "局部"},
     lambda r: abs(bpy.data.objects["Turned"].location[1] - 1.0) < 1e-4
     and abs(bpy.data.objects["Turned"].location[0]) < 1e-4),
    # 「刚转完就按局部方向挪」—— matrix_world 这时还是旧的，
    # 不强制刷依赖图就会按没转之前的朝向走。两条必须紧挨着。
    ("object.rotate", {"objects": "Turned2", "rotation": [0, 0, 90]}, {}, None),
    ("object.move", {"objects": "Turned2", "offset": [1, 0, 0]}, {"space": "局部"},
     lambda r: abs(bpy.data.objects["Turned2"].location[1] - 1.0) < 1e-4),
    # 顶点法线必须按面积加权
    ("mesh.vertex", {"object": "Weighted", "index": 0}, {},
     lambda r: _aligned_with_big_face(r)),
    # 不给坐标系 = 世界，行为跟以前一模一样
    ("object.move", {"objects": "Turned", "offset": [1, 0, 0]}, {},
     lambda r: abs(bpy.data.objects["Turned"].location[0] - 1.0) < 1e-4),
    # ----------------------------------------------- 局部倒角
    # 只倒 3 条边，产生的面必须远少于整个物体都倒
    ("modifier.bevel", {"objects": "BevA", "width": 0.1, "segments": 2},
     {"edges": [0, 1, 2]},
     lambda r: _eval_faces("BevA") < _eval_faces("BevB")),
    # 再倒一次、换一条边：旧权重必须先清零，否则上一轮那 3 条还留着
    ("modifier.bevel", {"objects": "BevA", "width": 0.1, "segments": 2},
     {"edges": [5]},
     lambda r: _bevel_weighted("BevA") == 1),
    ("modifier.bevel", {"objects": "BevC", "width": 0.1, "segments": 2},
     {"angle": 60},
     lambda r: _mod_of("BevC").limit_method == "ANGLE"
     and abs(_mod_of("BevC").angle_limit - math.radians(60)) < 1e-4),
    # ----------------------------------------------- 导入导出
    ("io.formats", {}, {}, lambda r: "obj" in r["formats"]),
    # 导出交出物体，文件/格式/字节当属性挂在物体上
    ("io.export", {"objects": ["Box", "Ball"],
                   "path": os.path.join(OUT, "io", "两个.obj")}, {},
     lambda r: len(r) == 2 and r[0]["bytes"] > 0
     and r[0]["savedTo"].endswith("两个.obj")),
    # 一物一文件：两个物体该产出两个文件，各自带自己的名字
    ("io.export", {"objects": ["Box", "Ball"], "path": os.path.join(OUT, "io", "分开")},
     {"separate": True, "format": "stl"},
     lambda r: len(r) == 2 and r[0]["savedTo"] != r[1]["savedTo"]
     and os.path.isfile(os.path.join(OUT, "io", "分开", "Box.stl"))
     and os.path.isfile(os.path.join(OUT, "io", "分开", "Ball.stl"))),
    # 导出不能把用户的选择集吃掉
    (None, mark_selection, None, None),
    # 单个物体进 → 单个字典出（shaped 的老约定），且选择集原样还回
    ("io.export", {"objects": "Box", "path": os.path.join(OUT, "io", "一个.ply")}, {},
     lambda r: r["name"] == "Box" and _selection_intact()),
    # 整个文件夹导进来：两个 stl → 两个新物体
    # 导入交出物体，来源文件挂在每个物体上 —— 想按来源分组直接 select
    ("io.import", {"paths": os.path.join(OUT, "io", "分开")},
     {"collection": "外来件"},
     lambda r: len(r) == 2 and all("file" in o for o in r)
     and all(o["name"] in [x.name for x in bpy.data.collections["外来件"].objects]
             for o in r)),
]


def run_case(idx: int, op_id, params, opts, checker) -> None:
    # op_id 为 None = 这条不是用例，是在用例之间插一段准备工作（建夹具物体）。
    # 让它跟用例排在同一张表里，顺序一眼可见，不用去别处找 setup。
    if op_id is None:
        params()
        return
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

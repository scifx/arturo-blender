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


def key_value(name: str, path: str, frame: int):
    ob = bpy.data.objects.get(name)
    if ob is None:
        return None
    for curve in _bl.action_fcurves(ob):
        if curve.data_path == path:
            for point in curve.keyframe_points:
                if abs(float(point.co[0]) - frame) < 1e-4:
                    return float(point.co[1])
    return None


def _prepare_live_face_selection() -> None:
    """制造一个与插件缓存不同的真实 Edit Mode 面选区。"""
    active = bpy.context.object
    if active is not None and getattr(active, "mode", "OBJECT") != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(40.0, 0.0, 0.0))
    ob = bpy.context.object
    ob.name = "LiveFaceSelectionProbe"

    # Arturo 缓存故意留一个旧编号；只读查询应该以 Blender 当前 BMesh 为准。
    _bl.set_selection(ob.name, "faces", [5])
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.context.tool_settings.mesh_select_mode = (False, False, True)
    bpy.ops.mesh.select_all(action="DESELECT")

    import bmesh  # noqa: PLC0415
    bm = bmesh.from_edit_mesh(ob.data)
    bm.faces.ensure_lookup_table()
    bm.faces.index_update()
    expected = {1, 4}
    for face in bm.faces:
        face.select_set(face.index in expected)
    bmesh.update_edit_mesh(ob.data, loop_triangles=False, destructive=False)
    print("  ✓ seeded Blender Edit Mode faces [1, 4] with stale Arturo cache [5]",
          flush=True)


def _cleanup_live_face_selection() -> None:
    name = "LiveFaceSelectionProbe"
    ob = bpy.data.objects.get(name)
    if ob is not None:
        if getattr(ob, "mode", "OBJECT") != "OBJECT":
            bpy.context.view_layer.objects.active = ob
            bpy.ops.object.mode_set(mode="OBJECT")
        bpy.data.objects.remove(ob, do_unlink=True)
    _bl.clear_selection(name)


def _live_face_extrude_params() -> dict:
    selected = invoke("object.selected",
                      {"objects": "LiveFaceSelectionProbe"}, {"faces": True})
    if selected.get("indices") != [1, 4]:
        raise AssertionError(f"unexpected live selection payload: {selected}")
    return {"objects": selected, "offset": 0.5}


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


def _check_mirror_axis_switches() -> None:
    """.x/.y/.z 各自映射 Blender 轴，组合也能设置，平面坐标原样落到辅助 Empty。"""
    bpy.ops.mesh.primitive_cube_add(size=1, location=(20, 0, 0))
    target = bpy.context.object
    target.name = "MirrorAxesProbe"
    helpers = []
    helper_names = []
    try:
        for axis, expected in (("x", [True, False, False]),
                               ("y", [False, True, False]),
                               ("z", [False, False, True])):
            result = invoke("modifier.mirror",
                            {"objects": target.name, "position": [1, 2, 3]},
                            {axis: True, "name": f"Mirror-{axis}"})
            mod = target.modifiers[result["modifier"]]
            if list(mod.use_axis) != expected:
                raise AssertionError(f".{axis}: axes={list(mod.use_axis)}")
            if tuple(mod.mirror_object.location) != (1.0, 2.0, 3.0):
                raise AssertionError(f".{axis}: point={tuple(mod.mirror_object.location)}")
            if not mod.mirror_object.hide_get():
                raise AssertionError(f".{axis}: helper Empty is visible")
            helpers.append(mod.mirror_object)
            helper_names.append(mod.mirror_object.name)
            if axis == "x":
                bpy.context.view_layer.update()
                evaluated = target.evaluated_get(bpy.context.evaluated_depsgraph_get())
                mesh = evaluated.to_mesh()
                try:
                    world_x = [(evaluated.matrix_world @ vert.co).x
                               for vert in mesh.vertices]
                finally:
                    evaluated.to_mesh_clear()
                if not world_x or min(world_x) > -18.0:
                    raise AssertionError(f".x plane at x=1 did not reflect geometry: {world_x}")

        result = invoke("modifier.mirror",
                        {"objects": target.name, "position": [4, 5, 6]},
                        {"x": True, "z": True, "name": "Mirror-xz"})
        mod = target.modifiers[result["modifier"]]
        if list(mod.use_axis) != [True, False, True]:
            raise AssertionError(f".x .z: axes={list(mod.use_axis)}")
        helpers.append(mod.mirror_object)
        helper_names.append(mod.mirror_object.name)

        result = invoke("modifier.mirror",
                        {"objects": target.name, "position": [0, 0, 0]},
                        {"name": "Mirror-default"})
        mod = target.modifiers[result["modifier"]]
        if list(mod.use_axis) != [True, False, False]:
            raise AssertionError(f"default axis: {list(mod.use_axis)}")
        helpers.append(mod.mirror_object)
        helper_names.append(mod.mirror_object.name)

        removable_helper_name = helpers[-1].name
        invoke("modifier.remove", {"objects": target.name, "name": "Mirror-default"}, {})
        if bpy.data.objects.get(removable_helper_name) is not None:
            raise AssertionError("modifier.remove left its hidden mirror helper behind")

        apply_mod = target.modifiers["Mirror-xz"]
        apply_helper_name = apply_mod.mirror_object.name
        invoke("modifier.apply", {"objects": target.name}, {"name": "Mirror-xz"})
        if bpy.data.objects.get(apply_helper_name) is not None:
            raise AssertionError("modifier.apply left its hidden mirror helper behind")

        invoke("mesh.delete", {"objects": target.name}, {})
        target = None
        if any(bpy.data.objects.get(name) is not None for name in helper_names):
            raise AssertionError("mesh.delete left unused mirror helpers behind")
    finally:
        target_name = "MirrorAxesProbe"
        leftover_target = bpy.data.objects.get(target_name)
        if leftover_target is not None:
            bpy.data.objects.remove(leftover_target, do_unlink=True)
        for helper_name in helper_names:
            leftover = bpy.data.objects.get(helper_name)
            if leftover is not None:
                bpy.data.objects.remove(leftover, do_unlink=True)
    print("  ✓ modifier.mirror maps .x/.y/.z, supports combined axes, and uses world plane coordinates",
          flush=True)


def _check_switch_flags_reject_conflicts() -> None:
    """所有有限模式的互斥开关都拒绝同时启用两个选项。"""
    cases = [
        ("mesh.selectAll", {"objects": "Pad"}, {"verts": True, "faces": True}),
        ("mesh.move", {"objects": "Pad", "position": [0, 0, 1]},
         {"verts": True, "faces": True}),
        ("mesh.scale", {"objects": "Pad", "factor": [2, 2, 2]},
         {"verts": True, "elements": True}),
        ("mesh.toLevel", {"objects": "Pad"},
         {"targetEdges": True, "targetFaces": True}),
        ("mesh.toLevel", {"objects": "Pad"},
         {"targetFaces": True, "sourceEdges": True, "sourceVerts": True}),
        ("mesh.shade", {"objects": "Pad"}, {"smooth": True, "flat": True}),
        ("object.origin", {"objects": "Box", "position": None},
         {"mass": True, "cursor": True}),
        ("object.select", {"objects": "Box"}, {"add": True, "remove": True}),
        ("modifier.boolean", {"objects": "Rod", "cutter": "Disc"},
         {"difference": True, "union": True}),
        ("modifier.boolean", {"objects": "Rod", "cutter": "Disc"},
         {"exact": True, "fast": True}),
    ]
    for op_id, params, opts in cases:
        try:
            invoke(op_id, params, opts)
        except OpError as exc:
            if exc.code != "bad_type":
                raise AssertionError(f"{op_id}: expected bad_type, got {exc.code}") from exc
        else:
            raise AssertionError(f"{op_id} accepted conflicting mode switches")
    try:
        invoke("mesh.delete", {"objects": "Pad"}, {"notAnOption": True})
    except OpError as exc:
        if exc.code != "unknown_option":
            raise AssertionError("mesh.delete must reject unknown options") from exc
    else:
        raise AssertionError("mesh.delete accepted an unknown option")
    print("  ✓ layer switches reject conflicts; mesh.shade and mesh.delete validation works", flush=True)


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
            return {"objects": "Loop", "indices": [edge.index]}
    raise AssertionError("Loop 夹具里没有轴向边")


def _join_parent_batch_params() -> dict:
    """记录父级切换前的两个世界坐标，再一次把它们挂到同一根节点下。"""
    bpy.context.view_layer.update()
    names = ("JoinA", "JoinB")
    BASE["Join_pre_parent"] = {
        name: tuple(bpy.data.objects[name].matrix_world.translation) for name in names
    }
    return {"child": list(names), "parent": "JoinRoot"}


def _modifier_apply_first_opts() -> dict:
    name = mods("Rod")[0]
    BASE["modifier_apply_first"] = name
    return {"name": name}


def _capture_join_world() -> None:
    bpy.context.view_layer.update()
    for name in ("JoinA", "JoinB"):
        BASE[f"{name}_world"] = tuple(bpy.data.objects[name].matrix_world.translation)


def _snapshot_transform_probe() -> None:
    BASE["transform_probe_before_rotate"] = [
        tuple(vertex.co) for vertex in bpy.data.objects["TransformProbe"].data.vertices
    ]


def _prepare_parent_space_move() -> None:
    """转动 FreshParent，并记录 FreshChild 的世界 / 局部 +X 落点。"""
    parent = bpy.data.objects["FreshParent"]
    child = bpy.data.objects["FreshChild"]
    parent.rotation_euler[2] = math.radians(90)
    bpy.context.view_layer.update()
    start = child.matrix_world.translation.copy()
    world_step = tuple(start[i] + (1.0, 0.0, 0.0)[i] for i in range(3))
    local_x = child.matrix_world.to_quaternion() @ Vector((1.0, 0.0, 0.0))
    local_step = tuple(world_step[i] + local_x[i] for i in range(3))
    BASE["world_space_move_expected"] = world_step
    BASE["local_space_move_expected"] = local_step


def _join_data_params() -> dict:
    """把两个网格读成字典流，并故意改一个点，验证合并真的消费了数据。"""
    bpy.context.view_layer.update()
    a = invoke("mesh.data", {"objects": "JoinA"}, {})
    b = invoke("mesh.data", {"objects": "JoinB"}, {})
    b["verts"][0][2] += 0.25
    return {"objects": [a, b]}


def _separation_kept_world_centers() -> bool:
    """两块的世界中心应正好是原 JoinA 与 JoinB（B 抬过 0.25 的顶点）。

    原生 separate 保住了层级和 matrix_parent_inverse，才可能出现这种结果；
    以前自己重建网格时靠手抄 location/rotation，父级一旋转就会错。
    """
    want = [
        tuple(BASE["JoinA_world"][i] for i in range(3)),
        (BASE["JoinB_world"][0], BASE["JoinB_world"][1], 0.03125),
    ]
    got = [_mesh_world_center(n) for n in ("Part_001", "Part_002")]
    return all(
        any(all(abs(g[i] - w[i]) < 1e-4 for i in range(3)) for w in want)
        for g in got
    ) and all(
        any(all(abs(g[i] - w[i]) < 1e-4 for i in range(3)) for g in got)
        for w in want
    )


def _prepare_convert_probe() -> None:
    """转为网格的三件夹具：文本（FONT）、带倒角的曲线（CURVE）、带修改器的网格。"""
    bpy.ops.object.text_add(location=(0, 27, 1))
    bpy.context.object.name = "FontProbe"
    bpy.ops.curve.primitive_bezier_circle_add(location=(4, 27, 1))
    curve = bpy.context.object
    curve.name = "CurveProbe"
    curve.data.bevel_depth = 0.05
    bpy.ops.mesh.primitive_cube_add(size=1, location=(8, 27, 1))
    mesh_probe = bpy.context.object
    mesh_probe.name = "MeshProbe"
    mesh_probe.modifiers.new("Bevel", "BEVEL").width = 0.1
    # 父子层级 + 父级位移：转换后世界位置必须还在原地
    root = bpy.data.objects.new("FontRoot", None)
    bpy.context.scene.collection.objects.link(root)
    root.location = (0, 27, 1)
    bpy.ops.object.select_all(action="DESELECT")
    curve.select_set(True)
    root.select_set(True)
    bpy.context.view_layer.objects.active = root
    bpy.ops.object.parent_set(type="OBJECT", keep_transform=True)
    bpy.ops.object.select_all(action="DESELECT")
    bpy.ops.mesh.primitive_cube_add(location=(2, 3, 4))
    matrix_probe = bpy.context.object
    matrix_probe.name = "MatrixProbe"
    matrix_probe.rotation_euler = (0, 0, math.radians(90))
    bpy.context.view_layer.update()


def _check_math_batch_rejects_mismatch() -> None:
    """两批长度对不上时必须报 bad_type，而不是悄悄少算几个。"""
    for op_id, params in (
        ("vec.add", {"vector": [[1, 2, 3], [4, 5, 6]], "other": [[0, 0, 1]] * 3}),
        ("matrix.transform", {"matrix": [
            [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]] * 2,
            "point": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]}),
    ):
        try:
            invoke(op_id, params, {})
        except OpError as exc:
            if exc.code != "bad_type":
                raise AssertionError(f"{op_id}: expected bad_type, got {exc.code}") from exc
        else:
            raise AssertionError(f"{op_id} 收下了长度不一样的两批")


def _check_convert_rejects_no_mesh() -> bool:
    """空物体没有可求值的网格 —— 必须报 bad_type，而不是默默返回 FINISHED。"""
    try:
        invoke("mesh.toMesh", {"objects": "FontRoot"}, {})
    except Exception as exc:  # noqa: BLE001
        return "bad_type" in str(exc) or "曲" in str(exc)
    return False


def _check_convert_case() -> None:
    _prepare_convert_probe()
    if not _check_convert_rejects_no_mesh():
        raise AssertionError("转为网格 对空物体没有报 bad_type")


def _matrix_near(rows, want, tol=1e-6) -> bool:
    try:
        return all(abs(float(rows[r][c]) - want[r][c]) < tol
                   for r in range(4) for c in range(4))
    except (TypeError, IndexError, KeyError, ValueError):
        return False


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


def _set_bevel_edge_selection(name: str, indices: list[int]) -> None:
    ob = bpy.data.objects[name]
    _bl.set_selection(name, "edges", indices)
    _bl.sync_selection_flags(ob)


def _set_component_selection(name: str, kind: str, indices: list[int]) -> None:
    ob = bpy.data.objects[name]
    _bl.set_selection(name, kind, indices)
    _bl.sync_selection_flags(ob)


def _prepare_rip_probes() -> None:
    """断开 / 封口用的立方体：一个选面、一个选边、一个选点，外加一个批量用。"""
    active = bpy.context.object
    if active is not None and getattr(active, "mode", "OBJECT") != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    specs = (("RipFaceProbe", (60.0, 0.0, 0.0), "faces"),
             ("RipFaceProbe2", (64.0, 0.0, 0.0), "faces"),
             ("RipEdgeProbe", (68.0, 0.0, 0.0), "edges"),
             ("RipVertProbe", (72.0, 0.0, 0.0), "verts"))
    for name, at, kind in specs:
        bpy.ops.mesh.primitive_cube_add(size=2.0, location=at)
        ob = bpy.context.object
        ob.name = name
        if kind == "faces":
            _bl.set_selection(name, "faces", [0])
        elif kind == "verts":
            _bl.set_selection(name, "verts", [0])
        else:
            me = ob.data
            corner = list(me.polygons[0].vertices)
            wanted = {tuple(sorted((corner[i], corner[(i + 1) % len(corner)])))
                      for i in range(len(corner))}
            _bl.set_selection(name, "edges",
                              [i for i, e in enumerate(me.edges)
                               if tuple(sorted(e.vertices)) in wanted])
        _bl.sync_selection_flags(ob)
    print("  ✓ 备好 4 个断开用的立方体（选面 / 选面 / 选边 / 选点）", flush=True)


def _prepare_ring_select_probe() -> None:
    """Create a 4×4 quad grid with stable vertex, edge and face indices."""
    name = "RingSelectProbe"
    old = bpy.data.objects.get(name)
    if old is not None:
        bpy.data.objects.remove(old, do_unlink=True)
    verts = [(-2 + x, -2 + y, 0.0) for y in range(5) for x in range(5)]
    faces = []
    for y in range(4):
        for x in range(4):
            a = y * 5 + x
            faces.append((a, a + 1, a + 6, a + 5))
    me = bpy.data.meshes.new(name + "Mesh")
    me.from_pydata(verts, [], faces)
    me.update()
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    _bl.clear_selection(name)


def _check_ring_select_validation() -> None:
    """Reject empty/disconnected seeds and conflicting selection modes."""
    name = "RingSelectProbe"
    cases = [
        ({"objects": name, "indices": []}, {"edges": True}, "indices"),
        ({"objects": name, "indices": [0, 24]}, {"verts": True}, "indices"),
        ({"objects": name, "indices": [0, 15]}, {"faces": True}, "indices"),
        ({"objects": name, "indices": [5, 6]},
         {"verts": True, "edges": True}, "selectionKind"),
    ]
    for op_id in ("mesh.selectRing", "mesh.selectLoop"):
        for params, options, expected_param in cases:
            try:
                invoke(op_id, params, options)
            except OpError as exc:
                if exc.code != "bad_type" or exc.ctx.get("param") != expected_param:
                    FAIL.append((f"{op_id} validation",
                                 f"expected bad_type for {expected_param}, got {exc.code}: {exc.ctx}"))
                else:
                    PASS.append(f"{op_id} validation {expected_param}")
            else:
                FAIL.append((f"{op_id} validation",
                             f"invalid input was accepted: {params} / {options}"))
        if bpy.data.objects[name].mode != "OBJECT":
            FAIL.append((f"{op_id} validation", "failed operation left the mesh in Edit Mode"))


def _cleanup_ring_select_probe() -> None:
    ob = bpy.data.objects.get("RingSelectProbe")
    if ob is not None:
        bpy.data.objects.remove(ob, do_unlink=True)
    _bl.clear_selection("RingSelectProbe")


def _prepare_bevel_component_probe() -> None:
    for name, location, kind, indices in (
            ("BevPointScalar", (70, 0, 0), "verts", [0, 1]),
            ("BevFaceScalar", (73, 0, 0), "faces", [0, 1]),
            ("BevPointArray", (76, 0, 0), "verts", [2, 0, 1]),
            # Opposite faces permit different per-face values without a shared edge.
            ("BevFaceArray", (79, 0, 0), "faces", [2, 0]),
            ("BevFaceConflict", (82, 0, 0), "faces", [1, 0])):
        bpy.ops.mesh.primitive_cube_add(size=1, location=location)
        ob = bpy.context.object
        ob.name = name
        _set_component_selection(name, kind, indices)


def _check_bevel_face_array_conflict() -> None:
    """Different widths on a shared selected-face edge are ambiguous, fail atomically."""
    name = "BevFaceConflict"
    before = (len(bpy.data.objects[name].data.vertices),
              len(bpy.data.objects[name].data.edges), faces(name), mods(name))
    try:
        invoke("modifier.bevel",
               {"objects": name, "width": [0.05, 0.1], "segments": [1, 2]},
               {"faces": True})
    except OpError as exc:
        if exc.code == "bad_type" and exc.ctx.get("param") == "width":
            PASS.append("modifier.bevel shared-face-edge validation")
        else:
            FAIL.append(("modifier.bevel shared-face-edge validation",
                         f"unexpected error: {exc.code} {exc.ctx}"))
    else:
        FAIL.append(("modifier.bevel shared-face-edge validation",
                     "different values on a shared face edge were accepted"))
    after = (len(bpy.data.objects[name].data.vertices),
             len(bpy.data.objects[name].data.edges), faces(name), mods(name))
    if after != before:
        FAIL.append(("modifier.bevel shared-face-edge validation",
                     f"invalid input mutated the mesh/modifiers: {before} -> {after}"))


def _prepare_bevel_array_probe() -> None:
    for name, location, indices in (
            ("BevArray", (50, 0, 0), [11, 8, 10, 9]),
            ("BevWidthArray", (55, 0, 0), [9, 8]),
            ("BevSegmentsArray", (60, 0, 0), [9, 8])):
        bpy.ops.mesh.primitive_cube_add(size=1, location=location)
        ob = bpy.context.object
        ob.name = name
        # Deliberately reverse selection input: arrays align to ascending edge IDs.
        _set_bevel_edge_selection(ob.name, indices)


def _check_bevel_array_validation() -> None:
    """逐边数组长度必须和当前边选区一致，且 .边 只能是开关。"""
    name = "BevArray"
    before_faces = faces(name)
    before_modifiers = mods(name)
    checks = [
        ({"objects": name, "width": [0.1, 0.2], "segments": [1, 2, 3, 4]},
         {"edges": True}, "width"),
        ({"objects": name, "width": [0.1, 0.2, 0.3, 0.4],
          "segments": [1, 2, 3, 4]}, {}, "width"),
        ({"objects": name, "width": 0.1, "segments": [1, 2]},
         {"edges": True}, "segments"),
        ({"objects": name, "width": 0.1, "segments": 2},
         {"edges": [8, 9, 10, 11]}, "edges"),
    ]
    for params, options, param in checks:
        try:
            invoke("modifier.bevel", params, options)
        except OpError as exc:
            if exc.code != "bad_type" or exc.ctx.get("param") != param:
                FAIL.append(("modifier.bevel validation",
                             f"expected bad_type for {param}, got {exc.code}: {exc.ctx}"))
            else:
                PASS.append(f"modifier.bevel validation {param}")
        else:
            FAIL.append(("modifier.bevel validation",
                         f"invalid {param} input was accepted"))
    if faces(name) != before_faces or mods(name) != before_modifiers:
        FAIL.append(("modifier.bevel validation", "invalid inputs mutated the mesh or modifier stack"))


def _cleanup_bevel_array_probe() -> None:
    for name in ("BevArray", "BevWidthArray", "BevSegmentsArray"):
        ob = bpy.data.objects.get(name)
        if ob is not None:
            bpy.data.objects.remove(ob, do_unlink=True)
        _bl.clear_selection(name)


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


# ---------------------------------------------------- 读词的批量语义（R1/R6）
def _check_read_batch() -> None:
    """八个读词：一个 / 一批 / 空表 / 逐物体参数，四种形状都要守规矩。

    这几条是「原语模型」的验收标准，不是顺手加的冒烟测试：

    * R1 形状保真 —— 给一个还一个（老形状不变），给一批还一批；
    * R6 批读平铺 —— 一批物体的记录平铺成一个流，每行带 `物体`，顺序 = 输入顺序；
    * 空表进空表出 —— 读词遇到空表是「没有」，不是报错（写词才该报）。

    `当前选区` 是唯一的例外读词：它一个物体还一个字典，所以批量的结果是
    「一批字典」，同样跟着输入走。
    """
    def mk(name, verts, faces, at):
        invoke("mesh.fromData", {"verts": verts, "faces": faces, "location": at},
               {"name": name})
        return name

    a = mk("RB_A", [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], [[0, 1, 2, 3]], (0, 0, 0))
    b = mk("RB_B", [[0, 0, 0], [2, 0, 0], [2, 2, 0], [0, 2, 0]], [[0, 1, 2, 3]], (4, 0, 0))
    c = mk("RB_C", [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], [[0, 1, 2, 3]], (8, 0, 0))

    def check(label, ok, detail=""):
        (PASS if ok else FAIL).append(label if ok else (label, detail))

    batch = [a, b, c]

    # ---- 记录流三兄弟：读取顶点 / 读取边 / 读取面
    # 三个四边形：每个 4 点 / 4 边 / 1 面，断言里的数字才好核对
    for op_id, per_obj in (("mesh.vertex", 4), ("mesh.edge", 4), ("mesh.face", 1)):
        one = invoke(op_id, {"objects": a, "index": None}, {})
        check(f"{op_id} 单物体 → 一串记录",
              isinstance(one, list) and len(one) == per_obj, f"got {type(one)} {len(one) if isinstance(one, list) else one}")
        check(f"{op_id} 单物体 + 标量编号 → 一个字典",
              isinstance(invoke(op_id, {"objects": a, "index": 0}, {}), dict))

        rows = invoke(op_id, {"objects": batch, "index": None}, {})
        check(f"{op_id} 一批 → 平铺成 {per_obj * 3} 行",
              isinstance(rows, list) and len(rows) == per_obj * 3, f"got {len(rows)}")
        check(f"{op_id} 批读顺序 = 输入顺序",
              [r["object"] for r in rows] == [a] * per_obj + [b] * per_obj + [c] * per_obj,
              str([r["object"] for r in rows]))
        check(f"{op_id} 空表进空表出", invoke(op_id, {"objects": [], "index": None}, {}) == [])

    # 逐物体参数：第三批只有 1 个面/点，长度不同也必须按各自物体生效
    rows = invoke("mesh.face", {"objects": batch, "index": [[0], [0], [0]]}, {})
    check("读取面 逐物体编号 → 一物一行", [r["object"] for r in rows] == batch)
    rows = invoke("mesh.vertex", {"objects": batch, "index": [[0, 1], [2], [1, 2]]}, {})
    check("读取顶点 逐物体编号 → 各自生效",
          [r["object"] for r in rows] == [a, a, b, c, c], str([r["object"] for r in rows]))
    rows = invoke("mesh.edge", {"objects": batch, "index": 0}, {})
    check("读取边 标量编号广播给整批", [r["object"] for r in rows] == batch)

    # ---- 一物体一字典的三个：读取网格 / 网格统计 / 当前选区
    for op_id, key in (("mesh.data", "verts"), ("mesh.stats", "faces"),
                       ("mesh.selected", "indices")):
        one = invoke(op_id, {"objects": a}, {})
        check(f"{op_id} 单物体 → 一个字典", isinstance(one, dict) and key in one)
        many = invoke(op_id, {"objects": batch}, {})
        check(f"{op_id} 一批 → 一批字典（顺序不变）",
              isinstance(many, list) and [d["name"] for d in many] == batch,
              str(many)[:120])
        check(f"{op_id} 空表进空表出", invoke(op_id, {"objects": []}, {}) == [])

    # 混合形状：同一个物体写两次只算一次（R5），嵌一层列表也认
    two = invoke("mesh.stats", {"objects": [a, [a], b]}, {})
    check("网格统计 同名去重 + 嵌套列表", [d["name"] for d in two] == [a, b],
          str([d["name"] for d in two]))

    # ---- 一批一串的两个：列出修改器 / 列出关键帧
    invoke("modifier.subsurf", {"objects": [b, c], "levels": 1}, {})
    mods = invoke("modifier.list", {"objects": [a, b, c]}, {})
    check("列出修改器 一批 → 平铺", [m["object"] for m in mods] == [b, c],
          str([m.get("object") for m in mods]))
    check("列出修改器 单物体没修改器 → 空表",
          invoke("modifier.list", {"objects": a}, {}) == [])
    check("列出修改器 空表进空表出", invoke("modifier.list", {"objects": []}, {}) == [])

    invoke("anim.keyLocation", {"objects": b, "frame": 1,
                                "location": [4, 0, 0]}, {})
    keys = invoke("anim.keys", {"objects": [a, b, c]}, {})
    check("列出关键帧 一批 → 平铺且只含有关键帧的物体",
          keys and all(k["object"] == b for k in keys), str([k.get("object") for k in keys]))
    check("列出关键帧 空表进空表出", invoke("anim.keys", {"objects": []}, {}) == [])


# ------------------------------------------- 选区的批量语义（R9 不串味）
def _check_select_batch() -> None:
    """九个选区词：一批物体各自选各自的，谁也别把选区漏给下一个（R9）。

    这条比「能不能跑」重要得多：批量选区最容易出的错是「拿第一个物体的
    编号表/选区套给整批」。所以断言全部落在**逐物体的选区内容**上，
    而不是只看返回了几个字典。
    """
    def check(label, ok, detail=""):
        (PASS if ok else FAIL).append(label if ok else (label, detail))

    def quad(name, size, at):
        invoke("mesh.fromData",
               {"verts": [[0, 0, 0], [size, 0, 0], [size, size, 0], [0, size, 0]],
                "faces": [[0, 1, 2, 3]], "location": at}, {"name": name})
        return name

    a = quad("SB_A", 1.0, (0, 0, 0))
    b = quad("SB_B", 2.0, (6, 0, 0))          # 面积是 a 的 4 倍
    batch = [a, b]

    def sel(name, flag="verts"):
        opts = {flag: True}
        got = invoke("mesh.selected", {"objects": name}, opts)
        return got["indices"]

    # 1. 逐物体编号：A 选 1 个点，B 选 3 个 —— 数目不同最能暴露串味
    got = invoke("mesh.selectIndices", {"objects": batch, "indices": [[0], [1, 2, 3]]},
                 {"verts": True})
    check("按编号选 一批 → 一批字典", isinstance(got, list) and len(got) == 2)
    check("按编号选 逐物体编号各自生效", sel(a) == [0] and sel(b) == [1, 2, 3],
          f"A={sel(a)} B={sel(b)}")

    # 2. 一套编号广播给整批
    invoke("mesh.selectIndices", {"objects": batch, "indices": [2]}, {"verts": True})
    check("按编号选 广播给整批", sel(a) == [2] and sel(b) == [2])

    # 3. 朝向：一个方向、两个物体
    invoke("mesh.selectFacing", {"objects": batch, "direction": [0, 0, 1]}, {})
    check("选朝向面 一批 → 各自选中同一个朝向", sel(a, "faces") == [0] and sel(b, "faces") == [0])

    # 4. 框选：局部坐标逐物体解释，所以同一只盒子在两块板上选中的点数不同
    invoke("mesh.selectBoxVerts", {"objects": batch,
                                   "min": [0, 0, 0], "max": [1, 1, 0]}, {})
    check("框选点 同一只盒子按各自坐标系生效",
          sel(a) == [0, 1, 2, 3] and len(sel(b)) == 1, f"A={sel(a)} B={sel(b)}")

    # 5. 面积：A 面积 1、B 面积 4 —— 同一组阈值必须各算各的
    invoke("mesh.selectByArea", {"objects": batch},
           {"min": 0.5, "max": 2.0})
    check("按面积选面 各算各的", sel(a, "faces") == [0] and sel(b, "faces") == [])

    # 6. 相连：A 的种子是全部 4 个点对应的面，B 没有选区 → 退回全选
    invoke("mesh.selectIndices", {"objects": a, "indices": [0]}, {"faces": True})
    invoke("mesh.selectLinked", {"objects": batch}, {})
    check("选相连 一批 → 各自扩各自的岛",
          sel(a, "faces") == [0] and sel(b, "faces") == [0])

    # 7. 设置法线：逐物体写自定义法线，形状跟着输入走
    got = invoke("mesh.setNormal",
                 {"objects": batch, "index": None, "normal": [0, 0, 1]}, {})
    check("设置法线 一批 → 一批字典", isinstance(got, list) and len(got) == 2)
    check("设置法线.清除 也能批量",
          isinstance(invoke("mesh.setNormal",
                            {"objects": batch, "index": None, "normal": [0, 0, 1]},
                            {"clear": True}), list))

    # 8. 环状 / 并排：Blender 原生算子，一批只能逐个进编辑模式
    for op_id in ("mesh.selectRing", "mesh.selectLoop"):
        grid_a = "SG_A" if op_id.endswith("Ring") else "SL_A"
        grid_b = "SG_B" if op_id.endswith("Ring") else "SL_B"
        invoke("mesh.grid", {"size": 2, "segments": 4, "location": [0, 0, 0]},
               {"name": grid_a})
        invoke("mesh.grid", {"size": 2, "segments": 4, "location": [8, 0, 0]},
               {"name": grid_b})
        got = invoke(op_id, {"objects": [grid_a, grid_b], "indices": [0]}, {"edges": True})
        check(f"{op_id} 一批 → 一批字典",
              isinstance(got, list) and len(got) == 2 and all(g["kind"] == "edges" for g in got),
              str(got)[:120])

    # 9. 写词遇空表要报错（读词才是空进空出）
    try:
        invoke("mesh.selectIndices", {"objects": [], "indices": [0]}, {"verts": True})
    except Exception as exc:  # noqa: BLE001
        check("按编号选 空表 → 报错", getattr(exc, "code", "") == "no_object", str(exc))
    else:
        check("按编号选 空表 → 报错", False, "居然返回了结果")


def _check_write_batch() -> None:
    """十八个改词：一批进、一批出，每一件改的是自己的东西。

    断言的重点不是「跑通了」，而是三件容易出现的事：

    * **R9**：批量的写操作不能拿第一个物体算出的结果套给整批 ——
      所以每处都让两件物体**起点不同、期望也不同**；
    * **R8**：预检失败时**一个都不许动** —— 半路报错留在场景里的改动，
      比一句报错难查得多；
    * **R2/R3**：逐物体参数给一套就广播，给一套列表就逐个。
    """
    def check(label, ok, detail=""):
        (PASS if ok else FAIL).append(label if ok else (label, detail))

    def quad(name, size, at):
        invoke("mesh.fromData",
               {"verts": [[0, 0, 0], [size, 0, 0], [size, size, 0], [0, size, 0]],
                "faces": [[0, 1, 2, 3]], "location": at}, {"name": name})
        return name

    def counts(name):
        ob = bpy.data.objects[name]
        return (len(ob.data.vertices), len(ob.data.edges), len(ob.data.polygons))

    # 1. 细分：逐物体刀数，A 切 1 刀、B 切 2 刀 —— 同一个词、不同的结果
    a, b = quad("WB_SUB_A", 1.0, (0, 0, 0)), quad("WB_SUB_B", 1.0, (6, 0, 0))
    got = invoke("mesh.subdivide", {"objects": [a, b], "cuts": [1, 2]}, {"all": True})
    check("细分 一批 → 一批字典", isinstance(got, list) and len(got) == 2)
    check("细分 逐物体刀数各算各的",
          counts(a)[2] == 4 and counts(b)[2] == 16, f"A={counts(a)} B={counts(b)}")

    # 2. 合并顶点：A 有重复点、B 没有 —— 只该动 A
    dup = "WB_MERGE_A"
    invoke("mesh.fromData",
           {"verts": [[0, 0, 0], [1, 0, 0], [1, 0, 0], [0, 1, 0]],
            "faces": [[0, 1, 3], [2, 3, 0]], "location": [0, 6, 0]}, {"name": dup})
    clean = quad("WB_MERGE_B", 1.0, (6, 6, 0))
    got = invoke("mesh.merge", {"objects": [dup, clean]}, {"distance": 0.01})
    check("合并顶点 一批 → 一批字典", isinstance(got, list) and len(got) == 2)
    check("合并顶点 只吃掉重复的那个",
          got[0]["removed"] == 1 and got[1]["removed"] == 0, str(got)[:120])

    # 3. 重算法线：同一只立方体，一个法线朝外、一个整只反着 ——
    #    按**自己的**几何中心判，翻转数必须一个 0、一个 6（R9）
    cube_verts = [[-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1],
                  [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1]]
    cube_faces = [[0, 3, 2, 1], [4, 5, 6, 7], [0, 1, 5, 4],
                  [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]]
    invoke("mesh.fromData", {"verts": cube_verts, "faces": cube_faces,
                             "location": [12, 0, 0]}, {"name": "WB_NORM_A"})
    invoke("mesh.fromData",
           {"verts": cube_verts, "faces": [list(reversed(f)) for f in cube_faces],
            "location": [18, 0, 0]}, {"name": "WB_NORM_B"})
    got = invoke("mesh.recalcNormals", {"objects": ["WB_NORM_A", "WB_NORM_B"]}, {})
    check("重算法线 一批 → 一批字典", isinstance(got, list) and len(got) == 2)
    check("重算法线 各按自己的几何中心判内外",
          [g["flipped"] for g in got] == [0, 6],
          f"翻转数={[g['flipped'] for g in got]}")

    # 4. 添加点/边/面：逐物体参数；索引各自解释
    a, b = quad("WB_ADD_A", 1.0, (24, 0, 0)), quad("WB_ADD_B", 1.0, (30, 0, 0))
    got = invoke("mesh.addVertex",
                 {"objects": [a, b], "position": [[0.5, 0.5, 1], [2, 2, 2]]}, {})
    check("添加顶点 一批 → 一批索引", isinstance(got, list) and got[0]["index"] == 4
          and got[1]["index"] == 4, str(got)[:120])
    invoke("mesh.addEdge", {"objects": [a, b], "indices": [[0, 4], [1, 4]]}, {})
    check("添加边 各连各的", bpy.data.objects[a].data.edges[-1].vertices[:] == (0, 4)
          and bpy.data.objects[b].data.edges[-1].vertices[:] == (1, 4))
    invoke("mesh.addFace", {"objects": [a, b], "indices": [[0, 1, 4], [1, 2, 4]]}, {})
    check("添加面 各造各的", len(bpy.data.objects[a].data.polygons) == 2
          and len(bpy.data.objects[b].data.polygons) == 2)

    # 5. R8：两个物体里有一个的索引形状不对 —— 一个都不许动
    c = quad("WB_R8_C", 1.0, (36, 0, 0))
    d = quad("WB_R8_D", 1.0, (42, 0, 0))
    before = counts(c), counts(d)
    try:
        invoke("mesh.addEdge", {"objects": [c, d], "indices": [[0, 1], [0]]}, {})
    except Exception as exc:  # noqa: BLE001
        moved = (counts(c), counts(d)) != before
        check("添加边 第二件形状不对 → 报错", getattr(exc, "code", "") == "bad_type", str(exc))
        check("添加边 预检失败时第一件没被改", not moved, f"{before} → {(counts(c), counts(d))}")
    else:
        check("添加边 第二件形状不对 → 报错", False, "居然过了")

    # 6. 环切：种子边取各自的选区（R9），刀数也能逐个给
    ga, gb = "WB_LOOP_A", "WB_LOOP_B"
    for name, at in ((ga, (48, 0, 0)), (gb, (54, 0, 0))):
        invoke("mesh.grid", {"size": 2, "segments": 4, "location": list(at)},
               {"name": name})
    invoke("mesh.selectIndices", {"objects": [ga, gb], "indices": [[0], [5]]},
           {"edges": True})
    got = invoke("mesh.loopCut", {"objects": [ga, gb]}, {"cuts": [1, 2]})
    check("环切 一批 → 一批字典", isinstance(got, list) and len(got) == 2, str(got)[:160])
    check("环切 刀数逐物体生效",
          got[0]["cuts"] == 1 and got[1]["cuts"] == 2
          and got[1]["addedVerts"] > got[0]["addedVerts"], str(got)[:160])

    # 7. 环切 R8：第二件没有种子边 → 两件都不许被切
    for name in ("WB_LOOP_C", "WB_LOOP_D"):
        invoke("mesh.grid", {"size": 2, "segments": 4,
                             "location": [60 if name.endswith("C") else 66, 0, 0]},
               {"name": name})
    invoke("mesh.selectIndices", {"objects": "WB_LOOP_C", "indices": [0]}, {"edges": True})
    before = counts("WB_LOOP_C"), counts("WB_LOOP_D")
    try:
        invoke("mesh.loopCut", {"objects": ["WB_LOOP_C", "WB_LOOP_D"]}, {})
    except Exception as exc:  # noqa: BLE001
        check("环切 缺种子边 → 报错", getattr(exc, "code", "") == "no_selection", str(exc))
        check("环切 预检失败时前一件也没被切",
              (counts("WB_LOOP_C"), counts("WB_LOOP_D")) == before)
    else:
        check("环切 缺种子边 → 报错", False, "居然过了")

    # 8. 修改器：加/移/设/删/应用，一批物体各改各的
    rod = "WB_MOD"
    invoke("mesh.cube", {"size": 1, "location": [72, 0, 0]}, {"name": rod})
    invoke("modifier.add", {"objects": rod, "type": "BEVEL", "settings": {}},
           {"name": "Bevel"})
    invoke("modifier.add", {"objects": rod, "type": "SOLIDIFY", "settings": {}},
           {"name": "Solidify"})
    got = invoke("modifier.set", {"objects": rod, "name": "Bevel",
                                  "settings": {"width": 0.03}}, {})
    check("设置修改器 单个仍然还一个字典", isinstance(got, dict), str(got)[:80])
    got = invoke("modifier.move", {"objects": rod, "name": "Solidify", "index": 0}, {})
    check("移动修改器 改的是栈序",
          [m.name for m in bpy.data.objects[rod].modifiers][0] == "Solidify")
    got = invoke("modifier.apply", {"objects": rod}, {"name": "Bevel"})
    check("应用修改器 只塌陷指定项", got["applied"] == ["Bevel"], str(got)[:80])
    got = invoke("modifier.remove", {"objects": rod, "name": "Solidify"}, {})
    check("删除修改器 之后栈里没了", len(bpy.data.objects[rod].modifiers) == 0)

    # 9. 修改器 R8：同名修改器缺一个 → 一个都不动
    pair = ["WB_MOD_A", "WB_MOD_B"]
    for i, name in enumerate(pair):
        invoke("mesh.cube", {"size": 1, "location": [78 + 6 * i, 0, 0]}, {"name": name})
    invoke("modifier.add", {"objects": pair[0], "type": "BEVEL", "settings": {}},
           {"name": "Bevel"})
    try:
        invoke("modifier.remove", {"objects": pair, "name": "Bevel"}, {})
    except Exception as exc:  # noqa: BLE001
        check("删除修改器 缺一个 → 报错", getattr(exc, "code", "") == "no_modifier", str(exc))
        check("删除修改器 预检失败时第一件还留着它",
              len(bpy.data.objects[pair[0]].modifiers) == 1)
    else:
        check("删除修改器 缺一个 → 报错", False, "居然过了")

    # 10. 材质：一个材质、一批物体
    invoke("material.create", {"name": "WB_钢", "color": "#8899AA"}, {})
    got = invoke("material.assign", {"objects": [a, b], "material": "WB_钢"}, {})
    check("指定材质 一批 → 一批字典", isinstance(got, list) and len(got) == 2)
    check("指定材质 两块都挂上了",
          all(bpy.data.objects[n].data.materials
              and bpy.data.objects[n].data.materials[0].name == "WB_钢" for n in (a, b)))

    # 11. 关键帧：帧号与坐标都能逐个给，各打各的
    k = ["WB_KEY_A", "WB_KEY_B"]
    for i, name in enumerate(k):
        invoke("mesh.cube", {"size": 1, "location": [96 + 6 * i, 0, 0]}, {"name": name})
    got = invoke("anim.keyLocation",
                 {"objects": k, "frame": [1, 10], "location": [[0, 0, 1], [0, 0, 2]]}, {})
    check("关键帧位置 一批 → 一批字典", isinstance(got, list) and len(got) == 2)
    check("关键帧位置 帧号各是各的",
          [g["frame"] for g in got] == [1, 10]
          and tuple(bpy.data.objects[k[1]].location)[2] == 2.0, str(got)[:120])
    got = invoke("anim.keyScale", {"objects": k, "frame": 20, "scale": [2, 2, 2]}, {})
    check("关键帧缩放 广播同一帧同一值", [g["frame"] for g in got] == [20, 20])
    got = invoke("anim.interpolation", {"objects": k, "type": "LINEAR"}, {})
    check("插值方式 一批 → 曲线数一致",
          got[0]["changed"] == got[1]["changed"] and got[0]["interpolation"] == "LINEAR")
    got = invoke("anim.clear", {"objects": k}, {})
    check("清除动画 各自清空、互不影响",
          [g["cleared"] for g in got] == [6, 6]
          and not bpy.data.objects[k[0]].animation_data,
          f"清掉了 {[g['cleared'] for g in got]} 条")

    # 13. 逐项参数（D 类）：姿态与创建词也能一人给一套
    t1, t2 = "WB_POSE_A", "WB_POSE_B"
    for name, at in ((t1, (108, 0, 0)), (t2, (114, 0, 0))):
        invoke("mesh.cube", {"size": 1, "location": list(at)}, {"name": name})
    invoke("mesh.rotate", {"objects": [t1, t2], "rotation": [[0, 0, 90], [0, 0, 45]]}, {})
    spin = [round(bpy.data.objects[n].rotation_euler[2] * 57.2958) % 360
            for n in (t1, t2)]
    check("旋转 逐物体角度各是各的", spin == [90, 45], f"Z 角={spin}")
    invoke("mesh.scale", {"objects": [t1, t2], "factor": [[2, 2, 2], [3, 3, 3]]}, {})
    check("缩放 逐物体倍数各是各的",
          tuple(round(c, 2) for c in bpy.data.objects[t2].scale) == (3, 3, 3))
    invoke("modifier.array", {"objects": [t1, t2], "count": [2, 4],
                              "offset": [[1, 0, 0], [2, 0, 0]]}, {})
    arrays = [bpy.data.objects[n].modifiers[0] for n in (t1, t2)]
    check("阵列 逐物体个数与间距各是各的",
          [m.count for m in arrays] == [2, 4]
          and [list(m.constant_offset_displace)[0] for m in arrays] == [1.0, 2.0],
          str([m.count for m in arrays]))
    invoke("modifier.mirror", {"objects": [t1, t2],
                               "position": [[0, 0, 0], [0, 5, 0]]}, {"x": True})
    planes = [tuple(round(c, 2) for c in bpy.data.objects[n].modifiers[-1]
                    .mirror_object.location) for n in (t1, t2)]
    check("镜像 逐物体平面各是各的（各用各的 Empty）",
          planes == [(0, 0, 0), (0, 5, 0)] and planes[0] != planes[1], str(planes))
    invoke("object.origin", {"objects": [t1, t2],
                             "position": [[0, 0, 1], [0, 0, 2]]}, {})
    check("物体中点 逐物体落点各是各的",
          [round(bpy.data.objects[n].location[2], 2) for n in (t1, t2)] == [1, 2])
    dup = invoke("object.duplicate", {"objects": [t1, t2],
                                      "location": [[10, 0, 0], [20, 0, 0]]},
                 {"name": "WB_DUP_###"})
    check("复制物体 一批 → 一批副本", isinstance(dup, list) and len(dup) == 2
          and [d["name"] for d in dup] == ["WB_DUP_001", "WB_DUP_002"], str(dup)[:120])
    check("复制物体 每件落在自己那个位置",
          [tuple(round(c, 1) for c in bpy.data.objects[d["name"]].location[:1])
           for d in dup] == [(10.0,), (20.0,)])

    # 11-b. 复制物体的四个开关：实例 / 修改器 / 物理 / 粒子
    # t1 身上早就有阵列 + 镜像两枚修改器，正好拿来看「带不带得走」。
    src = bpy.data.objects[t1]
    made = invoke("object.duplicate", {"objects": t1, "location": [30, 0, 0]},
                  {"name": "WB_DUP_独立"})
    solo = bpy.data.objects[made["name"]]
    check("复制物体 默认：数据自己一份（改一个不影响另一个）",
          solo.data is not src.data, f"{solo.data.name} / {src.data.name}")
    check("复制物体 默认：修改器一并带过来",
          [m.type for m in solo.modifiers] == [m.type for m in src.modifiers]
          and len(solo.modifiers) == 2,
          f"{[m.type for m in solo.modifiers]}")

    made = invoke("object.duplicate", {"objects": t1, "location": [40, 0, 0]},
                  {"name": "WB_DUP_实例", "instance": True})
    inst = bpy.data.objects[made["name"]]
    check("复制物体 .实例：与原件共用同一份网格",
          inst.data is src.data, f"{inst.data.name} / {src.data.name}")
    check("复制物体 .实例：修改器仍然各是各的",
          inst.modifiers[0] is not src.modifiers[0]
          and [m.type for m in inst.modifiers] == [m.type for m in src.modifiers])

    made = invoke("object.duplicate", {"objects": t1, "location": [50, 0, 0]},
                  {"name": "WB_DUP_光身", "modifiers": False})
    bare = bpy.data.objects[made["name"]]
    check("复制物体 .修改器: false：一件修改器都不带",
          len(bare.modifiers) == 0, f"{[m.type for m in bare.modifiers]}")

    # 物理：刚体不在修改器栈里，得单独看
    invoke("rigidbody.set", {"objects": t1}, {"mass": 3.5})
    made = invoke("object.duplicate", {"objects": t1, "location": [60, 0, 0]},
                  {"name": "WB_DUP_带刚体"})
    heavy = bpy.data.objects[made["name"]]
    check("复制物体 默认：刚体也带过来（质量跟着走）",
          heavy.rigid_body is not None
          and abs(heavy.rigid_body.mass - 3.5) < 1e-6
          and heavy.rigid_body is not src.rigid_body,
          f"{heavy.rigid_body}")
    made = invoke("object.duplicate", {"objects": t1, "location": [70, 0, 0]},
                  {"name": "WB_DUP_无物理", "physics": False})
    no_phys = bpy.data.objects[made["name"]]
    check("复制物体 .物理: false：刚体不带走（原件那份还在）",
          no_phys.rigid_body is None and src.rigid_body is not None,
          f"{no_phys.rigid_body}")

    # 粒子：Blender 里它就是一枚 PARTICLE_SYSTEM 修改器，所以先按 `.粒子` 摘
    bpy.ops.object.select_all(action="DESELECT")
    src.select_set(True)
    bpy.context.view_layer.objects.active = src
    bpy.ops.object.particle_system_add()
    check("复制物体 的源上先装好一套粒子系统", len(src.particle_systems) == 1,
          f"{len(src.particle_systems)}")
    made = invoke("object.duplicate", {"objects": t1, "location": [80, 0, 0]},
                  {"name": "WB_DUP_带粒子"})
    furry = bpy.data.objects[made["name"]]
    check("复制物体 默认：粒子系统也带过来",
          len(furry.particle_systems) == 1, f"{len(furry.particle_systems)}")
    check("复制物体 的返回值里能读到粒子数", made.get("particles") == 1,
          str(made.get("particles")))
    made = invoke("object.duplicate", {"objects": t1, "location": [90, 0, 0]},
                  {"name": "WB_DUP_无粒子", "particles": False})
    bald = bpy.data.objects[made["name"]]
    check("复制物体 .粒子: false：粒子系统不带走",
          len(bald.particle_systems) == 0 and len(src.particle_systems) == 1,
          f"{len(bald.particle_systems)}")
    made = invoke("object.duplicate", {"objects": t1, "location": [100, 0, 0]},
                  {"name": "WB_DUP_只粒子", "modifiers": False})
    only_ps = bpy.data.objects[made["name"]]
    check("复制物体 .修改器: false 但 .粒子 仍开：只留粒子那一枚",
          [m.type for m in only_ps.modifiers] == ["PARTICLE_SYSTEM"],
          f"{[m.type for m in only_ps.modifiers]}")

    # 父级 / 约束 / 动画不带走：带上它们副本就跟别的物体还牵着
    invoke("object.parent", {"child": t2, "parent": t1}, {})
    bpy.data.objects[t2].constraints.new("COPY_LOCATION")
    made = invoke("object.duplicate", {"objects": t2, "location": [110, 0, 0]},
                  {"name": "WB_DUP_脱钩"})
    freed = bpy.data.objects[made["name"]]
    check("复制物体 不带走父级 / 约束（副本是自由物体）",
          freed.parent is None and len(freed.constraints) == 0,
          f"{freed.parent} / {len(freed.constraints)}")
    check("复制物体 副本落在给的位置上（不按父级坐标系算）",
          tuple(round(c, 1) for c in freed.location) == (110.0, 0.0, 0.0),
          str(tuple(round(c, 1) for c in freed.location)))
    # 清场：别把父级 / 刚体 / 粒子留在别的用例的物体上
    for con in list(bpy.data.objects[t2].constraints):
        bpy.data.objects[t2].constraints.remove(con)
    bpy.data.objects[t2].parent = None
    invoke("rigidbody.clear", {"objects": t1}, {})
    bpy.ops.object.select_all(action="DESELECT")
    src.select_set(True)
    bpy.context.view_layer.objects.active = src
    while len(src.particle_systems):
        bpy.ops.object.particle_system_remove()

    # 12. 写词空表要报错，读词才空进空出
    for op_id, params in (("mesh.subdivide", {"objects": [], "cuts": 1}),
                          ("modifier.apply", {"objects": []}),
                          ("anim.clear", {"objects": []}),
                          ("material.assign", {"objects": [], "material": "WB_钢"})):
        try:
            invoke(op_id, params, {})
        except Exception as exc:  # noqa: BLE001
            check(f"{op_id} 空表 → 报错", getattr(exc, "code", "") == "no_object", str(exc))
        else:
            check(f"{op_id} 空表 → 报错", False, "居然返回了结果")


def _check_build_batch() -> None:
    """F 类（创建）与 C 类（聚合）的批量形状。

    创建词收一批坐标 = 建一排（R1：一个位置还是一个字典）；
    聚合词的输出**不是**输入的镜像，所以形状要单独断言 ——
    分离一批物体，结果是一张平铺的表，每行带「来源」。
    """
    def check(label, ok, detail=""):
        (PASS if ok else FAIL).append(label if ok else (label, detail))

    # 1. 一批位置 → 一排物体，名字走 ### 模板
    got = invoke("mesh.cube", {"size": 0.4,
                               "location": [[0, 0, 0], [0, 0, 1], [0, 0, 2]]},
                 {"name": "WB_PILLAR_###"})
    check("创建立方体 一批位置 → 一排字典", isinstance(got, list) and len(got) == 3,
          str(got)[:100])
    names = [g["name"] for g in got]
    check("创建立方体 ### 模板依次编号",
          names == ["WB_PILLAR_001", "WB_PILLAR_002", "WB_PILLAR_003"], str(names))
    check("创建立方体 各自落在自己的位置上",
          [round(bpy.data.objects[n].location[2], 1) for n in names] == [0, 1, 2])

    # 2. R1：只给一个位置，还是一个字典（不能变成只有一个元素的表）
    single = invoke("mesh.sphere", {"radius": 0.5, "location": [4, 0, 0]},
                    {"name": "WB_ONE_BALL"})
    check("创建球 单个位置 → 还是字典", isinstance(single, dict)
          and single["name"] == "WB_ONE_BALL")

    # 3. 其它创建词同样收一批（栅格 / 灯光）
    grids = invoke("mesh.grid", {"size": 1, "segments": 2,
                                 "location": [[0, 0, 5], [2, 0, 5]]},
                   {"name": "WB_TILE_##"})
    check("创建栅格 一批位置 → 一排", isinstance(grids, list) and len(grids) == 2)
    lights = invoke("render.light", {"type": "POINT",
                                     "location": [[0, 0, 3], [2, 0, 3]],
                                     "energy": 200},
                    {"name": "WB_LAMP_###"})
    check("添加灯光 一批位置 → 一排灯", isinstance(lights, list) and len(lights) == 2
          and [l["name"] for l in lights] == ["WB_LAMP_001", "WB_LAMP_002"],
          str(lights)[:120])

    # 4. C 类：分离元素收一批，输出平铺 + 来源
    for tag, at in (("WB_ISL_A", 0), ("WB_ISL_B", 10)):
        invoke("mesh.fromData",
               {"verts": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0],
                          [3, 0, 0], [4, 0, 0], [4, 1, 0], [3, 1, 0]],
                "faces": [[0, 1, 2, 3], [4, 5, 6, 7]], "location": [at, 0, 0]},
               {"name": tag})
    parts = invoke("mesh.separate", {"objects": ["WB_ISL_A", "WB_ISL_B"]},
                   {"name": "WB_PIECE_###"})
    check("分离元素 一批 → 平铺的一张表", isinstance(parts, list) and len(parts) == 4,
          f"{len(parts) if isinstance(parts, list) else parts}")
    check("分离元素 每行都带来源",
          {p.get("source") for p in parts} == {"WB_ISL_A", "WB_ISL_B"},
          str([p.get("source") for p in parts]))
    check("分离元素 拆出来的名字互不重复",
          len({p["name"] for p in parts}) == len(parts),
          str([p["name"] for p in parts]))

    # 5. 单个物体分离：行为与以前一致（列表、原物体在最前）
    invoke("mesh.fromData",
           {"verts": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0],
                      [3, 0, 0], [4, 0, 0], [4, 1, 0], [3, 1, 0]],
            "faces": [[0, 1, 2, 3], [4, 5, 6, 7]], "location": [20, 0, 0]},
           {"name": "WB_ISL_C"})
    single_parts = invoke("mesh.separate", {"objects": "WB_ISL_C"}, {})
    check("分离元素 单个仍然还一张表", isinstance(single_parts, list)
          and len(single_parts) == 2 and "source" not in single_parts[0])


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
    ("mesh.text", {"text": "验收文字", "size": 1.25, "location": [1, 2, 3]}, {},
     lambda r: isinstance(r, dict) and has(r.get("name", ""))
     and bpy.data.objects[r["name"]].type == "FONT"
     and bpy.data.objects[r["name"]].data.body == "验收文字"
     and abs(bpy.data.objects[r["name"]].data.size - 1.25) < 1e-6
     and list(bpy.data.objects[r["name"]].location) == [1.0, 2.0, 3.0]),
    ("mesh.grid", {"size": 4, "segments": 4, "location": [0, -4, 0]},
     {"name": "Pad"}, lambda r: has("Pad") and faces("Pad") == 16),
    ("mesh.cube", {"size": 2, "location": [20, 20, 0]},
     {"name": "TransformProbe"}, lambda r: has("TransformProbe")),
    ("mesh.cube", {"size": 2, "location": [22, 20, 0]},
     {"name": "ExtrudeVertProbe"}, lambda r: has("ExtrudeVertProbe")),
    ("mesh.cube", {"size": 2, "location": [24, 20, 0]},
     {"name": "ExtrudeEdgeProbe"}, lambda r: has("ExtrudeEdgeProbe")),
    ("mesh.cube", {"size": 2, "location": [26, 20, 0]},
     {"name": "DeleteProbe"}, lambda r: has("DeleteProbe")),
    ("mesh.plane", {"size": 2, "location": [-3, -4, 0]}, {"name": "Slab"},
     lambda r: has("Slab")),
    ("mesh.circle", {"radius": 1, "location": [3, -4, 0]},
     {"name": "Disc", "segments": 12, "fill": True}, lambda r: has("Disc")),
    ("mesh.fromData",
     {"verts": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
      "faces": [[0, 1, 2, 3]], "location": [6, 0, 0]},
     {"name": "Quad"}, lambda r: has("Quad") and faces("Quad") == 1),
    ("mesh.fromData",
     {"verts": [[0, 0, 0], [0, -1, 0], [1, 0, 0]],
      "faces": [[0, 1, 2]], "location": [12, 0, 0]},
     {"name": "NegativeData"},
     lambda r: has("NegativeData")
     and tuple(bpy.data.objects["NegativeData"].data.vertices[1].co) == (0.0, -1.0, 0.0)),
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
    (None, _check_read_batch, None, None),
    (None, _check_select_batch, None, None),
    (None, _check_write_batch, None, None),
    (None, _check_build_batch, None, None),
    # ---------------------------------------------------------- 网格读取
    ("mesh.data", {"objects": "Quad"}, {},
     lambda r: len(r.get("verts", [])) == 4),
    ("mesh.stats", {"objects": "Box"}, {}, lambda r: r.get("faces") == 6),
    ("mesh.vertex", {"objects": "Box", "index": 0}, {}, lambda r: "position" in r or "co" in r),
    ("mesh.face", {"objects": "Box", "index": 0}, {}, lambda r: bool(r)),
    # ---------------------------------------------------------- 着色
    ("mesh.shade", {"objects": "Ball"}, {},
     lambda r: all(p.use_smooth for p in bpy.data.objects["Ball"].data.polygons)),
    ("mesh.shade", {"objects": "Ball"}, {"flat": True},
     lambda r: not any(p.use_smooth for p in bpy.data.objects["Ball"].data.polygons)),
    ("mesh.selectIndices", {"objects": "Ball", "indices": [0]},
     {"faces": True}, None),
    ("mesh.shade", {"objects": "Ball"}, {"face": True},
     lambda r: bpy.data.objects["Ball"].data.polygons[0].use_smooth
     and not any(p.use_smooth for p in list(bpy.data.objects["Ball"].data.polygons)[1:])),
    ("mesh.shade", {"objects": "Ball"}, {"smooth": True},
     lambda r: all(p.use_smooth for p in bpy.data.objects["Ball"].data.polygons)),
    ("mesh.recalcNormals", {"objects": "Quad"}, {"inside": False}, None),
    # ---------------------------------------------------------- 选择
    ("mesh.selectAll", {"objects": "Pad"}, {"faces": True},
     lambda r: r.get("count") == 16),
    ("mesh.selectAll", {"objects": "Pad"}, {"faces": True, "cancel": True},
     lambda r: r.get("count") == 0),
    ("mesh.selectInvert", {"objects": "Pad"}, {"faces": True},
     lambda r: r.get("count") == 16),
    ("mesh.selectIndices", {"objects": "Pad", "indices": [0, 1, 2]},
     {"faces": True}, lambda r: r.get("count") == 3),
    ("object.selected", {"objects": "Pad"}, {"faces": True},
     lambda r: r.get("kind") == "faces" and r.get("indices") == [0, 1, 2]),
    (None, _prepare_live_face_selection, None, None),
    ("object.selected", {"objects": "LiveFaceSelectionProbe"}, {"faces": True},
     lambda r: r.get("kind") == "faces" and r.get("count") == 2
     and r.get("indices") == [1, 4]),
    ("object.selected", {"objects": None}, {"faces": True},
     lambda rows: any(r.get("name") == "LiveFaceSelectionProbe"
                      and r.get("count") == 2 and r.get("indices") == [1, 4]
                      for r in rows)),
    ("mesh.extrude", _live_face_extrude_params, {"faces": True},
     lambda r: r.get("kind") == "faces" and r.get("extruded") == 2
     and r.get("addedFaces", 0) > 0 and len(r.get("indices", [])) == 2),
    (None, _cleanup_live_face_selection, None, None),
    ("mesh.selectFacing", {"objects": "Box", "direction": [0, 0, 1]},
     {"tolerance": 30}, lambda r: r.get("count") == 1),
    ("mesh.selectBoxVerts", {"objects": "Pad", "min": [-3, -7, -1], "max": [3, -1, 1]},
     {}, lambda r: r.get("count", 0) > 0),
    ("mesh.selectBoxFaces", {"objects": "Pad", "min": [-3, -7, -1], "max": [3, -1, 1]},
     {}, lambda r: r.get("count", 0) > 0),
    ("mesh.selected", {"objects": "Pad"}, {},
     lambda r: isinstance(r.get("indices", r.get("selected")), list)),
    ("mesh.selectAll", {"objects": "Pad"}, {},
     lambda r: r.get("kind") == "object" and r.get("count") == 1
     and bpy.data.objects["Pad"].select_get()),
    ("mesh.selectInvert", {"objects": "Pad"}, {},
     lambda r: r.get("kind") == "object" and r.get("count") == 0
     and not bpy.data.objects["Pad"].select_get()),
    ("mesh.selectAll", {"objects": "Pad"}, {"cancel": True},
     lambda r: r.get("kind") == "object" and not bpy.data.objects["Pad"].select_get()),
    # Native edge-ring and edge-loop selection in vertex, edge and face modes.
    # The same two horizontal edge seeds must diverge: ring = parallel rows;
    # loop = continue along the seed edge flow.
    (None, _prepare_ring_select_probe, None, None),
    ("mesh.selectRing", {"objects": "RingSelectProbe", "indices": [5, 6]},
     {"verts": True},
     lambda r: r.get("kind") == "verts" and r.get("count") == 10
     and _bl.get_selection(bpy.data.objects["RingSelectProbe"], "verts", False)
     == [0, 1, 5, 6, 10, 11, 15, 16, 20, 21]),
    ("mesh.selectRing", {"objects": "RingSelectProbe", "indices": [5, 6, 10, 11]},
     {"verts": True},
     lambda r: r.get("kind") == "verts" and r.get("count") == 16
     and _bl.get_selection(bpy.data.objects["RingSelectProbe"], "verts", False)
     == [0, 1, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 20, 21]),
    ("mesh.selectRing", {"objects": "RingSelectProbe", "indices": [3, 6]},
     {"edges": True},
     lambda r: r.get("kind") == "edges" and r.get("count") == 10
     and _bl.get_selection(bpy.data.objects["RingSelectProbe"], "edges", False)
     == [1, 3, 4, 6, 15, 17, 24, 26, 33, 35]),
    ("mesh.selectRing", {"objects": "RingSelectProbe", "indices": [5, 6]},
     {"faces": True},
     lambda r: r.get("kind") == "faces" and r.get("count") == 4
     and _bl.get_selection(bpy.data.objects["RingSelectProbe"], "faces", False)
     == [4, 5, 6, 7]),
    ("mesh.selectRing", {"objects": "RingSelectProbe", "indices": [5, 6, 9]},
     {"faces": True},
     lambda r: r.get("kind") == "faces" and r.get("count") == 7
     and _bl.get_selection(bpy.data.objects["RingSelectProbe"], "faces", False)
     == [1, 4, 5, 6, 7, 9, 13]),
    ("mesh.selectRing", {"objects": "RingSelectProbe", "indices": 6},
     {"verts": True},
     lambda r: r.get("kind") == "verts" and r.get("count") == 10
     and _bl.get_selection(bpy.data.objects["RingSelectProbe"], "verts", False)
     == [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]),
    ("mesh.selectRing", {"objects": "RingSelectProbe", "indices": 6},
     {"edges": True},
     lambda r: r.get("kind") == "edges" and r.get("count") == 5
     and _bl.get_selection(bpy.data.objects["RingSelectProbe"], "edges", False)
     == [4, 6, 17, 26, 35]),
    ("mesh.selectRing", {"objects": "RingSelectProbe", "indices": 5},
     {"faces": True},
     lambda r: r.get("kind") == "faces" and r.get("count") == 4
     and _bl.get_selection(bpy.data.objects["RingSelectProbe"], "faces", False)
     == [1, 5, 9, 13]),
    ("mesh.selectLoop", {"objects": "RingSelectProbe", "indices": [5, 6]},
     {"verts": True},
     lambda r: r.get("kind") == "verts" and r.get("count") == 5
     and _bl.get_selection(bpy.data.objects["RingSelectProbe"], "verts", False)
     == [5, 6, 7, 8, 9]),
    ("mesh.selectLoop", {"objects": "RingSelectProbe", "indices": [3, 6]},
     {"edges": True},
     lambda r: r.get("kind") == "edges" and r.get("count") == 4
     and _bl.get_selection(bpy.data.objects["RingSelectProbe"], "edges", False)
     == [3, 6, 9, 12]),
    ("mesh.selectLoop", {"objects": "RingSelectProbe", "indices": [5, 6]},
     {"faces": True},
     lambda r: r.get("kind") == "faces" and r.get("count") == 4
     and _bl.get_selection(bpy.data.objects["RingSelectProbe"], "faces", False)
     == [4, 5, 6, 7]),
    ("mesh.selectLoop", {"objects": "RingSelectProbe", "indices": 6},
     {"verts": True},
     lambda r: r.get("kind") == "verts" and r.get("count") == 5
     and _bl.get_selection(bpy.data.objects["RingSelectProbe"], "verts", False)
     == [1, 6, 11, 16, 21]),
    ("mesh.selectLoop", {"objects": "RingSelectProbe", "indices": 6},
     {"edges": True},
     lambda r: r.get("kind") == "edges" and r.get("count") == 4
     and _bl.get_selection(bpy.data.objects["RingSelectProbe"], "edges", False)
     == [3, 6, 9, 12]),
    ("mesh.selectLoop", {"objects": "RingSelectProbe", "indices": 5},
     {"faces": True},
     lambda r: r.get("kind") == "faces" and r.get("count") == 4
     and _bl.get_selection(bpy.data.objects["RingSelectProbe"], "faces", False)
     == [1, 5, 9, 13]),
    (None, _check_ring_select_validation, None, None),
    (None, _cleanup_ring_select_probe, None, None),
    # ------------------------------------------------ 断开 / 选择边界 / 封口
    (None, _prepare_rip_probes, None, None),
    # 完好的立方体是闭合的：一条边界边都没有
    ("mesh.selectBoundary", {"objects": "RipFaceProbe2"}, {"edges": True},
     lambda r: r.get("kind") == "edges" and r.get("count") == 0),
    # 断开一个面：面数不变、点 +4、分成 2 座岛
    ("mesh.rip", {"objects": "RipFaceProbe"}, {"faces": True},
     lambda r: r.get("kind") == "faces" and r.get("ripped") == 1
     and r.get("split") == 4 and r.get("islands") == 2
     and len(bpy.data.objects["RipFaceProbe"].data.vertices) == 12
     and faces("RipFaceProbe") == 6),
    # 断开处两圈边界（洞一圈 + 断下来的那面一圈）= 8 条边
    ("mesh.selectBoundary", {"objects": "RipFaceProbe"}, {"edges": True},
     lambda r: r.get("kind") == "edges" and r.get("count") == 8),
    ("mesh.selectBoundary", {"objects": "RipFaceProbe"}, {"faces": True},
     lambda r: r.get("kind") == "faces" and r.get("count") == 5),
    ("mesh.selectBoundary", {"objects": "RipFaceProbe"}, {"verts": True},
     lambda r: r.get("kind") == "verts" and r.get("count") == 8),
    ("mesh.selectBoundary", {"objects": "RipFaceProbe"}, {"edges": True, "cancel": True},
     lambda r: r.get("count") == 0),
    # 封口：洞补上，断下来的那块本来就盖着，不重复补
    ("mesh.capHoles", {"objects": "RipFaceProbe"}, {},
     lambda r: r.get("capped") == 1 and faces("RipFaceProbe") == 7),
    ("mesh.capHoles", {"objects": "RipFaceProbe"}, {},
     lambda r: r.get("capped") == 0),
    # 只限选区 / 最大边数：没选中就不补，边数超了也不补
    ("mesh.rip", {"objects": "RipFaceProbe2"}, {"faces": True}, None),
    ("mesh.capHoles", {"objects": "RipFaceProbe2"}, {"selectedOnly": True},
     lambda r: r.get("capped") == 0),
    ("mesh.capHoles", {"objects": "RipFaceProbe2"}, {"maxSides": 3},
     lambda r: r.get("capped") == 0),
    ("mesh.capHoles", {"objects": "RipFaceProbe2"}, {"maxSides": 8},
     lambda r: r.get("capped") == 1 and faces("RipFaceProbe2") == 7),
    # 断开选中的边 ≡ 断开那个面；断开一个顶点只掰开角，不散成几块
    ("mesh.rip", {"objects": "RipEdgeProbe"}, {"edges": True},
     lambda r: r.get("kind") == "edges" and r.get("split") == 4
     and r.get("islands") == 2),
    ("mesh.rip", {"objects": "RipVertProbe"}, {"verts": True},
     lambda r: r.get("kind") == "verts" and r.get("split") == 2
     and r.get("islands") == 1 and len(bpy.data.objects["RipVertProbe"].data.vertices) == 10),
    # 一批各断各的（R9）：两条记录，互不影响
    ("mesh.rip", {"objects": ["RipEdgeProbe", "RipVertProbe"]}, {"faces": False},
     lambda rows: isinstance(rows, list) and len(rows) == 2),
    # 断下来那块真能被「分离元素」拿走
    ("mesh.separate", {"objects": "RipFaceProbe"}, {"name": "RipPart_###"},
     lambda rows: isinstance(rows, list) and len(rows) == 2),

    # ---------------------------------------------------------- 点 / 边 / 面编辑
    ("mesh.extrude", {"objects": "Box", "offset": 0.5}, {"keepSelection": True},
     lambda r: faces("Box") > 6),
    ("mesh.inset", {"objects": "Box", "thickness": 0.1}, {"keepSelection": True},
     lambda r: faces("Box") > 9),
    ("mesh.subdivide", {"objects": "Box", "cuts": 1}, {"all": True},
     lambda r: faces("Box") > 20),
    ("mesh.selectIndices", {"objects": "ExtrudeVertProbe", "indices": [0]},
     {"verts": True}, None),
    ("mesh.extrude", {"objects": "ExtrudeVertProbe", "offset": 0.5},
     {"verts": True},
     lambda r: len(bpy.data.objects["ExtrudeVertProbe"].data.vertices) > 8
     and len(bpy.data.objects["ExtrudeVertProbe"].data.edges) > 12),
    ("mesh.selectIndices", {"objects": "ExtrudeEdgeProbe", "indices": [0]},
     {"edges": True}, None),
    ("mesh.extrude", {"objects": "ExtrudeEdgeProbe", "offset": 0.5},
     {"edges": True},
     lambda r: len(bpy.data.objects["ExtrudeEdgeProbe"].data.vertices) > 8
     and faces("ExtrudeEdgeProbe") > 6),
    ("mesh.move", {"objects": "Box", "position": [0, 0, 0.2]},
     {"increment": True}, None),
    ("mesh.scale", {"objects": "Box", "factor": [1.1, 1.1, 1.0]}, {}, None),
    ("mesh.rotate", {"objects": "Box", "rotation": [0, 0, 15]},
     {"increment": True}, None),
    ("mesh.selectAll", {"objects": "TransformProbe"}, {"verts": True},
     lambda r: r.get("count") == 8),
    ("mesh.scale", {"objects": "TransformProbe", "factor": [2, 1, 1]},
     {"verts": True, "increment": True, "local": True},
     lambda r: abs((max(v.co.x for v in bpy.data.objects["TransformProbe"].data.vertices)
                    - min(v.co.x for v in bpy.data.objects["TransformProbe"].data.vertices))
                   - 4.0) < 1e-5),
    ("mesh.selectAll", {"objects": "TransformProbe"}, {"elements": True},
     lambda r: r.get("count") == 1),
    ("object.selected", {"objects": "TransformProbe"}, {"elements": True},
     lambda r: r.get("kind") == "elements" and r.get("indices") == [0]),
    (None, _snapshot_transform_probe, None, None),
    ("mesh.rotate", {"objects": "TransformProbe", "rotation": [0, 0, 90]},
     {"elements": True, "increment": True, "local": True},
     lambda r: any(any(abs(v.co[i] - BASE["transform_probe_before_rotate"][j][i]) > 1e-4
                       for i in range(3))
                   for j, v in enumerate(bpy.data.objects["TransformProbe"].data.vertices))),
    ("mesh.addVertex", {"objects": "Quad", "position": [0.5, 0.5, 1]}, {},
     lambda r: len(bpy.data.objects["Quad"].data.vertices) == 5),
    ("mesh.addEdge", {"objects": "Quad", "indices": [0, 4]}, {}, None),
    ("mesh.addFace", {"objects": "Quad", "indices": [0, 1, 4]}, {},
     lambda r: faces("Quad") == 2),
    ("mesh.selectIndices", {"objects": "Quad", "indices": [4]}, {"verts": True}, None),
    ("mesh.move", {"objects": "Quad", "position": [0.5, 0.5, 1.2]},
     {"verts": True, "absolute": True, "local": True},
     lambda r: abs(bpy.data.objects["Quad"].data.vertices[4].co[2] - 1.2) < 1e-5),
    ("mesh.merge", {"objects": "Quad"}, {"distance": 0.001}, None),
    ("mesh.selectIndices", {"objects": "Ring", "indices": [0, 1]}, {"faces": True}, None),
    ("mesh.delete", {"objects": "Ring"}, {"faces": True},
     lambda r: faces("Ring") < 128),
    ("mesh.selectIndices", {"objects": "Ring", "indices": [0, 1]}, {"edges": True}, None),
    ("mesh.delete", {"objects": "Ring"}, {"edges": True},
     lambda r: len(bpy.data.objects["Ring"].data.edges) < 256),
    ("mesh.selectIndices", {"objects": "DeleteProbe", "indices": [0]},
     {"verts": True}, None),
    ("mesh.delete", {"objects": "DeleteProbe"}, {"verts": True},
     lambda r: r.get("deleted") == 1
     and len(bpy.data.objects["DeleteProbe"].data.vertices) < 8),
    ("mesh.selectAll", {"objects": "DeleteProbe"}, {"elements": True},
     lambda r: r.get("count") == 1),
    ("mesh.delete", {"objects": "DeleteProbe"}, {"elements": True},
     lambda r: r.get("deleted") == 1
     and len(bpy.data.objects["DeleteProbe"].data.vertices) == 0),
    # ---------------------------------------------------------- 物体
    ("object.selected", {"objects": "Box"}, {}, lambda r: r.get("name") == "Box"),
    ("object.rename", {"objects": "Cone", "name": "Spike"}, {},
     lambda r: has("Spike") and not has("Cone")),
    ("mesh.move", {"objects": "Spike", "position": [0, 3, 0.5]}, {"absolute": True},
     lambda r: abs(bpy.data.objects["Spike"].location[2] - 0.5) < 1e-5),
    ("mesh.move", {"objects": "Spike", "position": [0, 0, 0.1]}, {},
     lambda r: abs(bpy.data.objects["Spike"].location[2] - 0.6) < 1e-5),
    ("mesh.move", {"objects": "Spike", "position": [0, 0, 0.1]}, {"increment": True},
     lambda r: abs(bpy.data.objects["Spike"].location[2] - 0.7) < 1e-5),
    ("mesh.rotate", {"objects": "Spike", "rotation": [0, 0, 30]}, {"increment": True},
     lambda r: bpy.data.objects["Spike"].rotation_euler[2] > 0.5),
    # 输入是度，读回来也必须是度。曾经读回来的是弧度，
    # 于是「取出角度再转回去」这种最自然的写法会得到垃圾。
    ("mesh.rotate", {"objects": "Spike", "rotation": [90, 0, 0]}, {},
     lambda r: abs(r["rotation"][0] - 90.0) < 1e-3),
    ("object.selected", {"objects": "Spike"}, {},
     lambda r: abs(r["rotation"][0] - 90.0) < 1e-3),
    ("mesh.scale", {"objects": "Spike", "factor": [1, 1, 1.2]}, {},
     lambda r: abs(bpy.data.objects["Spike"].scale[2] - 1.2) < 1e-5),
    # 复制出来的数据必须自己一份（.实例 才是共享），这是「毫无关系」的定义
    ("object.duplicate", {"objects": "Spike", "location": [1, 3, 0]},
     {"name": "Spike-copy", "instance": False},
     lambda r: has("Spike-copy")
     and bpy.data.objects["Spike-copy"].data is not bpy.data.objects["Spike"].data),
    # .实例 = 共享同一份网格（Blender 的 Alt+D）
    ("object.duplicate", {"objects": "Spike", "location": [-1, 3, 0]},
     {"name": "Spike-linked", "instance": True},
     lambda r: bpy.data.objects["Spike-linked"].data is bpy.data.objects["Spike"].data),
    # .修改器: false → 一枚都不带
    ("object.duplicate", {"objects": "Spike", "location": [1, -3, 0]},
     {"name": "Spike-bare", "modifiers": False},
     lambda r: len(bpy.data.objects["Spike-bare"].modifiers) == 0),
    ("object.parent", {"child": "Spike-copy", "parent": "Box"}, {"keepTransform": True},
     lambda r: bpy.data.objects["Spike-copy"].parent is bpy.data.objects["Box"]),
    ("object.select", {"objects": "Box"}, {},
     lambda r: bpy.context.view_layer.objects.active is bpy.data.objects["Box"]
     and bpy.data.objects["Box"].select_get() and not bpy.data.objects["Ball"].select_get()),
    ("object.select", {"objects": "Ball"}, {"add": True},
     lambda r: bpy.data.objects["Box"].select_get() and bpy.data.objects["Ball"].select_get()),
    ("object.select", {"objects": "Box"}, {"remove": True},
     lambda r: not bpy.data.objects["Box"].select_get()
     and bpy.data.objects["Ball"].select_get()),
    ("object.select", {"objects": "Box"}, {"replace": True},
     lambda r: bpy.data.objects["Box"].select_get() and not bpy.data.objects["Ball"].select_get()),
    ("mesh.delete", {"objects": "Slab"}, {}, lambda r: not has("Slab")),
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
    ("modifier.mirror", {"objects": "Rod", "position": [0, 0, 0]}, {"x": True},
     lambda r: len(mods("Rod")) == 5
     and list(bpy.data.objects["Rod"].modifiers[-1].use_axis) == [True, False, False]
     and bpy.data.objects["Rod"].modifiers[-1].mirror_object is not None
     and tuple(bpy.data.objects["Rod"].modifiers[-1].mirror_object.location)
     == (0.0, 0.0, 0.0)
     and bpy.data.objects["Rod"].modifiers[-1].mirror_object.hide_get()),
    (None, _check_mirror_axis_switches, None, None),
    ("modifier.add", {"objects": "Rod", "type": "TRIANGULATE", "settings": {}},
     {"name": "三角化"}, lambda r: "三角化" in mods("Rod")),
    ("modifier.list", {"objects": "Rod"}, {}, lambda r: len(r) == 6),
    ("modifier.set", {"objects": "Rod", "name": "Solidify",
                      "settings": {"thickness": 0.09}}, {},
     lambda r: abs(bpy.data.objects["Rod"].modifiers["Solidify"].thickness - 0.09) < 1e-6),
    ("modifier.move", {"objects": "Rod", "name": "Bevel", "index": 0}, {},
     lambda r: mods("Rod")[0] == "Bevel"),
    ("modifier.remove", {"objects": "Rod", "name": "Array"}, {},
     lambda r: "Array" not in mods("Rod")),
    ("modifier.apply", {"objects": "Rod"}, _modifier_apply_first_opts,
     lambda r: r["applied"] == [BASE["modifier_apply_first"]]
     and BASE["modifier_apply_first"] not in mods("Rod") and len(mods("Rod")) == 4),
    ("modifier.apply", {"objects": "Rod"}, {},
     lambda r: len(r["applied"]) == 4 and not mods("Rod")),
    # ------------------------------------------------- 批量查找 / 可见性
    ("object.find", {"pattern": "R*"}, {"type": "MESH"},
     lambda r: isinstance(r, list) and any(o["name"] == "Rod" for o in r)),
    ("object.selected", {"objects": None}, {}, lambda r: isinstance(r, list)),
    ("collection.objects", {"collection": "道具"}, {"recursive": False},
     lambda r: isinstance(r, list) and len(r) >= 1),
    ("object.hide", {"objects": "Ring"}, {"render": True, "select": True},
     lambda r: bpy.data.objects["Ring"].hide_render is True),
    ("object.show", {"objects": "Ring"}, {"render": True, "select": True},
     lambda r: bpy.data.objects["Ring"].hide_render is False),
    # ------------------------------------------------- 网格选择（新增两种）
    ("mesh.selectByArea", {"objects": "Pad"}, {"min": 0.0, "max": 99.0},
     lambda r: isinstance(r, dict)),
    ("mesh.toLevel", {"objects": "Pad"},
     {"targetEdges": True},
     lambda r: r["kind"] == "edges" and r["count"] > 0),
    ("mesh.toLevel", {"objects": "Pad"},
     {"targetEdges": True, "sourceFaces": True},
     lambda r: r["kind"] == "edges" and r["count"] > 0),
    ("mesh.toLevel", {"objects": "Pad"},
     {"targetVerts": True, "sourceEdges": True},
     lambda r: r["kind"] == "verts" and r["count"] > 0),
    ("mesh.toLevel", {"objects": "Pad"},
     {"targetFaces": True, "sourceVerts": True, "whole": True},
     lambda r: r["kind"] == "faces"),
    ("mesh.toLevel", {"objects": "Pad"}, {"targetObject": True},
     lambda r: r["kind"] == "object" and r["name"] == "Pad"),
    ("mesh.selectLinked", {"objects": "Pad"}, {},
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
    # `.动画`（kinematic）= 由动画驱动：位置交给动画 / 每帧改 transform，不受重力。
    # 这里验它真落到 bpy 上、并且从返回值能读回来；「推 60 帧不掉、还挡得住东西」
    # 的行为面在 examples/08-物理.art 里实测（示例端到端那一关）。
    ("rigidbody.enable", {"objects": ["Box", "Ball"], "state": True},
     {"kinematic": True},
     lambda r: bpy.data.objects["Box"].rigid_body.kinematic is True
     and bpy.data.objects["Ball"].rigid_body.kinematic is True
     and bpy.data.objects["Box"].rigid_body.enabled is True
     and all(row.get("kinematic") is True
             for row in (r if isinstance(r, list) else [r]))),
    ("rigidbody.enable", {"objects": "Box", "state": True},
     {"kinematic": False},
     lambda r: bpy.data.objects["Box"].rigid_body.kinematic is False),
    ("rigidbody.clear", {"objects": ["Box", "Ball"]}, {},
     lambda r: bpy.data.objects["Box"].rigid_body is None),
    # ------------------------------------------------- 布尔
    ("modifier.boolean", {"objects": "Rod", "cutter": "Disc"}, {"hide": True},
     lambda r: r["mode"] == "DIFFERENCE"
     and bpy.data.objects["Rod"].modifiers[r["modifier"]].solver == "EXACT"
     and bpy.data.objects["Disc"].hide_render),
    ("modifier.boolean", {"objects": "Rod", "cutter": "Disc"},
     {"union": True, "fast": True},
     lambda r: r["mode"] == "UNION"
     and bpy.data.objects["Rod"].modifiers[r["modifier"]].solver in {"FAST", "FLOAT"}),
    ("modifier.boolean", {"objects": "Rod", "cutter": "Disc"},
     {"intersect": True, "exact": True},
     lambda r: r["mode"] == "INTERSECT"
     and bpy.data.objects["Rod"].modifiers[r["modifier"]].solver == "EXACT"),
    (None, _check_switch_flags_reject_conflicts, None, None),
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
    ("material.assign", {"objects": "Box", "material": "钢"}, {"faces": [0, 1]},
     lambda r: len(bpy.data.objects["Box"].data.materials) >= 1),
    ("material.list", {}, {}, lambda r: len(r) >= 2),
    ("material.remove", {"name": "红漆"}, {},
     lambda r: bpy.data.materials.get("红漆") is None),
    # ---------------------------------------------------------- 动画
    ("anim.range", {"start": 1, "end": 24}, {"fps": 25},
     lambda r: bpy.context.scene.frame_end == 24),
    ("anim.frame", {"frame": 5}, {}, lambda r: bpy.context.scene.frame_current == 5),
    ("anim.keyVisibility", {"frame": 12, "objects": "Ring", "visible": "开"},
     {"viewport": True},
     lambda r: r.get("visible") is True and r.get("frame") == 12
     and bpy.context.scene.frame_current == 5
     and key_value("Ring", "hide_viewport", 12) == 0.0),
    ("anim.keyVisibility", {"frame": 13, "objects": "Ring", "visible": "关"},
     {"render": True},
     lambda r: r.get("visible") is False and r.get("frame") == 13
     and key_value("Ring", "hide_render", 13) == 1.0),
    ("anim.keyVisibility", {"frame": 14, "objects": "Box", "visible": False},
     {"viewport": True, "render": True},
     lambda r: r.get("frame") == 14
     and r.get("keyed") == ["hide_viewport", "hide_render"]
     and key_value("Box", "hide_viewport", 14) == 1.0
     and key_value("Box", "hide_render", 14) == 1.0),
    ("anim.keyVisibility", {"frame": 15, "objects": ["Ball", "Spike"], "visible": True}, {},
     lambda r: isinstance(r, list) and len(r) == 2
     and all(item.get("frame") == 15 and item.get("keyed") == ["hide_viewport"]
             for item in r)
     and key_value("Ball", "hide_viewport", 15) == 0.0
     and key_value("Spike", "hide_viewport", 15) == 0.0),
    ("anim.keyLocation", {"objects": "Ball", "frame": 1, "location": [3, 0, 1]}, {}, None),
    ("anim.keyLocation", {"objects": "Ball", "frame": 24, "location": [3, 0, 3]}, {},
     lambda r: len([fc for fc in _bl.action_fcurves(bpy.data.objects["Ball"])
                    if fc.data_path == "location"]) == 3),
    ("anim.keyRotation", {"objects": "Ball", "frame": 12, "rotation": [0, 0, 180]}, {}, None),
    ("anim.keyScale", {"objects": "Ball", "frame": 12, "scale": [1, 1, 2]}, {}, None),
    ("anim.key", {"objects": "Ball", "frame": 6, "path": "hide_viewport", "value": False},
     {}, None),
    ("anim.keys", {"objects": "Ball"}, {}, lambda r: len(r) >= 9),
    ("anim.interpolation", {"objects": "Ball", "type": "LINEAR"}, {"path": "location"},
     lambda r: r.get("changed", 0) > 0),
    ("anim.marker", {"name": "交付", "frame": 12}, {},
     lambda r: len(bpy.context.scene.timeline_markers) == 1),
    ("anim.clear", {"objects": "Ball"}, {"path": "scale"},
     lambda r: r.get("cleared") == 3),
    ("anim.clear", {"objects": "Ball"}, {},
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
    ("mesh.move", {"objects": "FreshParent", "position": [0, 2, 0]},
     {"increment": True}, lambda r: abs(r["location"][1] - 50.0) < 1e-5),
    ("object.selected", {"objects": "FreshChild"}, {},
     lambda r: r.get("parent") == "FreshParent"
     and all(abs(r["worldLocation"][i] - expected) < 1e-5
             for i, expected in enumerate((41.0, 50.0, 1.0)))),
    (None, _prepare_parent_space_move, None, None),
    # 默认世界坐标与 .local 都在父子层级下核对世界落点。
    ("mesh.move", {"objects": "FreshChild", "position": [1, 0, 0]},
     {"increment": True},
     lambda r: all(abs(r["worldLocation"][i]
                       - BASE["world_space_move_expected"][i]) < 1e-4
                   for i in range(3))),
    ("mesh.move", {"objects": "FreshChild", "position": [1, 0, 0]},
     {"increment": True, "local": True},
     lambda r: all(abs(r["worldLocation"][i]
                       - BASE["local_space_move_expected"][i]) < 1e-4
                   for i in range(3))),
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
    ("mesh.selectIndices", _loop_seed_params, {"edges": True},
     lambda r: r.get("kind") == "edges" and r.get("count") == 1),
    ("mesh.loopCut", {"objects": "Loop"}, {"cuts": 2},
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
    ("mesh.move", {"objects": "JoinRoot", "position": [1, 0, 0]},
     {"increment": True},
     lambda r: abs(r["location"][0] - 11.0) < 1e-5),
    ("mesh.rotate", {"objects": "JoinRoot", "rotation": [0, 0, 30]}, {},
     lambda r: abs(r["rotation"][2] - 30.0) < 1e-5),
    # ------------------------------------------------ 转为网格 / 矢量与矩阵
    (None, _check_convert_case, None, None),
    ("mesh.toMesh", {"objects": "FontProbe"}, {},
     lambda r: r["type"] == "MESH" and r["mesh"]["verts"] > 0
     and r["name"] == "FontProbe"
     and all(abs(r["worldLocation"][i] - want) < 1e-5
             for i, want in enumerate((0.0, 27.0, 1.0)))),
    # 曲线带倒角 → 网格；同一次调用里顺带把网格上的修改器应用掉
    ("mesh.toMesh", {"objects": ["CurveProbe", "MeshProbe"]}, {},
     lambda r: isinstance(r, list) and [x["name"] for x in r] == ["CurveProbe", "MeshProbe"]
     and all(x["type"] == "MESH" and x["mesh"]["verts"] > 0 for x in r)
     and bpy.data.objects["CurveProbe"].parent is bpy.data.objects["FontRoot"]
     and abs(bpy.data.objects["CurveProbe"].matrix_world.translation[0] - 4.0) < 1e-4
     and len(bpy.data.objects["MeshProbe"].modifiers) == 0
     and r[1]["mesh"]["verts"] >= 24),
    # 转换后的文本能立刻挤出 —— 这正是「曲线 / 文件导入的物体挤不动」的解法
    ("mesh.selectAll", {"objects": "FontProbe"}, {"faces": True}, None),
    ("mesh.extrude", {"objects": "FontProbe", "offset": 0.2}, {"faces": True},
     lambda r: r.get("extruded", 0) > 0
     and bpy.data.objects["FontProbe"].type == "MESH"),
    ("vec.add", {"vector": [0, 0, 1], "other": [0, 1, 0]}, {},
     lambda r: r == [0.0, 1.0, 1.0]),
    ("vec.sub", {"vector": [2, 0, 0], "other": [0, 1, 0]}, {},
     lambda r: r == [2.0, -1.0, 0.0]),
    ("vec.scale", {"vector": [1, 2, 3], "factor": 2}, {},
     lambda r: r == [2.0, 4.0, 6.0]),
    ("vec.dot", {"vector": [1, 0, 0], "other": [0, 0, 1]}, {}, lambda r: r == 0.0),
    ("vec.cross", {"vector": [1, 0, 0], "other": [0, 1, 0]}, {},
     lambda r: r == [0.0, 0.0, 1.0]),
    ("vec.length", {"vector": [3, 4, 0]}, {}, lambda r: r == 5.0),
    ("vec.normalize", {"vector": [0, 0, 5]}, {}, lambda r: r == [0.0, 0.0, 1.0]),
    ("vec.lerp", {"vector": [0, 0, 0], "other": [10, 0, 0], "factor": 0.25}, {},
     lambda r: r == [2.5, 0.0, 0.0]),
    ("vec.angle", {"vector": [1, 0, 0], "other": [0, 1, 0]}, {}, lambda r: r == 90.0),
    ("vec.parts", {"vector": [3, 4, 0]}, {},
     lambda r: r["x"] == 3.0 and r["y"] == 4.0 and r["z"] == 0.0 and r["length"] == 5.0),
    # 绕 +Z 转 90 度：X 轴转到 Y 轴上
    ("rot.axis", {"vector": [1, 0, 0], "axis": [0, 0, 1], "angle": 90}, {},
     lambda r: all(abs(r[i] - want) < 1e-6 for i, want in enumerate((0.0, 1.0, 0.0)))),
    ("rot.euler", {"vector": [1, 0, 0], "rotation": [0, 0, 90]}, {},
     lambda r: all(abs(r[i] - want) < 1e-6 for i, want in enumerate((0.0, 1.0, 0.0)))),
    ("matrix.compose", {"location": [0, 0, 1], "rotation": [0, 0, 90],
                        "scale": [1, 1, 1]}, {},
     lambda r: _matrix_near(r, [[0, -1, 0, 0], [1, 0, 0, 0],
                                [0, 0, 1, 1], [0, 0, 0, 1]])),
    ("matrix.compose", {"location": [0, 0, 1], "rotation": [0, 0, 90],
                        "scale": None}, {},
     lambda r: _matrix_near(r, [[0, -1, 0, 0], [1, 0, 0, 0],
                                [0, 0, 1, 1], [0, 0, 0, 1]])),
    ("matrix.decompose", {"matrix": [[0, -1, 0, 1], [1, 0, 0, 2],
                                     [0, 0, 1, 3], [0, 0, 0, 1]]}, {},
     lambda r: all(abs(r["location"][i] - w) < 1e-6 for i, w in enumerate((1, 2, 3)))
     and abs(r["rotation"][2] - 90.0) < 1e-4
     and all(abs(r["scale"][i] - 1.0) < 1e-6 for i in range(3))),
    ("matrix.multiply", {"matrix": [[1, 0, 0, 1], [0, 1, 0, 0],
                                    [0, 0, 1, 0], [0, 0, 0, 1]],
                         "other": [[0, -1, 0, 0], [1, 0, 0, 0],
                                   [0, 0, 1, 0], [0, 0, 0, 1]]}, {},
     lambda r: _matrix_near(r, [[0, -1, 0, 1], [1, 0, 0, 0],
                                [0, 0, 1, 0], [0, 0, 0, 1]])),
    # 缩放 2 + 平移 5 的逆：缩放 0.5，平移 -2.5
    ("matrix.inverse", {"matrix": [[2, 0, 0, 5], [0, 2, 0, 0],
                                   [0, 0, 2, 0], [0, 0, 0, 1]]}, {},
     lambda r: _matrix_near(r, [[0.5, 0, 0, -2.5], [0, 0.5, 0, 0],
                                [0, 0, 0.5, 0], [0, 0, 0, 1]])),
    ("matrix.transform", {"matrix": [[0, -1, 0, 0], [1, 0, 0, 0],
                                     [0, 0, 1, 5], [0, 0, 0, 1]],
                          "point": [1, 0, 0]}, {},
     lambda r: all(abs(r[i] - want) < 1e-6 for i, want in enumerate((0.0, 1.0, 5.0)))),
    # 物体矩阵读的是世界矩阵：MatrixProbe 放在 (2 3 4)、绕 Z 转 90 度
    ("object.matrix", {"object": "MatrixProbe"}, {},
     lambda r: r["name"] == "MatrixProbe"
     and _matrix_near(r["matrix"], [[0, -1, 0, 2], [1, 0, 0, 3],
                                    [0, 0, 1, 4], [0, 0, 0, 1]], tol=1e-5)),
    (None, _check_math_batch_rejects_mismatch, None, None),
    # ------------------------------------------------ 数学词收「一个或一批」
    # 给一个还一个（上面那些用例），给一批还一批，形状不丢。
    ("vec.add", {"vector": [[1, 2, 3], [4, 5, 6]], "other": [0, 0, 1]}, {},
     lambda r: isinstance(r, list) and len(r) == 2
     and r[0] == [1.0, 2.0, 4.0] and r[1] == [4.0, 5.0, 7.0]),
    ("vec.scale", {"vector": [[1, 0, 0], [0, 1, 0]], "factor": 2}, {},
     lambda r: r == [[2.0, 0.0, 0.0], [0.0, 2.0, 0.0]]),
    # 降维的词照样按批给：一个矢量一个数，一批矢量一串数
    ("vec.length", {"vector": [[3, 4, 0], [0, 0, 5]]}, {},
     lambda r: r == [5.0, 5.0]),
    ("vec.dot", {"vector": [[1, 0, 0], [0, 1, 0]], "other": [0, 0, 1]}, {},
     lambda r: r == [0.0, 0.0]),
    ("vec.parts", {"vector": [[3, 4, 0], [0, 0, 5]]}, {},
     lambda r: isinstance(r, list) and len(r) == 2
     and [x["length"] for x in r] == [5.0, 5.0]),
    # 同一根轴、同一个角，转一整排方向 —— 不用自己 loop
    ("rot.axis", {"vector": [[1, 0, 0], [0, 1, 0]], "axis": [0, 0, 1],
                  "angle": 90}, {},
     lambda r: len(r) == 2
     and all(abs(r[k][i] - want[i]) < 1e-6
             for k, want in enumerate(([0, 1, 0], [-1, 0, 0])) for i in range(3))),
    # 矩阵同理：位置给一批，出来就是一批 4x4
    ("matrix.compose", {"location": [[0, 0, 1], [1, 0, 0]], "rotation": [0, 0, 90],
                        "scale": [1, 1, 1]}, {},
     lambda r: isinstance(r, list) and len(r) == 2
     and _matrix_near(r[0], [[0, -1, 0, 0], [1, 0, 0, 0], [0, 0, 1, 1], [0, 0, 0, 1]])
     and _matrix_near(r[1], [[0, -1, 0, 1], [1, 0, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])),
    ("matrix.decompose", {"matrix": [
        [[2, 0, 0, 5], [0, 2, 0, 0], [0, 0, 2, 0], [0, 0, 0, 1]],
        [[1, 0, 0, 0], [0, 3, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]]}, {},
     lambda r: len(r) == 2
     and all(abs(r[0]["location"][i] - want) < 1e-6
             for i, want in enumerate((5.0, 0.0, 0.0)))
     and abs(r[0]["scale"][0] - 2.0) < 1e-6
     and abs(r[1]["scale"][1] - 3.0) < 1e-6),
    ("matrix.multiply", {"matrix": [
        [[1, 0, 0, 1], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
        [[2, 0, 0, 0], [0, 2, 0, 0], [0, 0, 2, 0], [0, 0, 0, 1]]],
        "other": [[0, 1, 0, 0], [-1, 0, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]}, {},
     lambda r: len(r) == 2
     and _matrix_near(r[0], [[0, 1, 0, 1], [-1, 0, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])
     and _matrix_near(r[1], [[0, 2, 0, 0], [-2, 0, 0, 0], [0, 0, 2, 0], [0, 0, 0, 1]])),
    ("matrix.inverse", {"matrix": [
        [[2, 0, 0, 5], [0, 2, 0, 0], [0, 0, 2, 0], [0, 0, 0, 1]],
        [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]]}, {},
     lambda r: len(r) == 2
     and _matrix_near(r[0], [[0.5, 0, 0, -2.5], [0, 0.5, 0, 0],
                             [0, 0, 0.5, 0], [0, 0, 0, 1]])
     and _matrix_near(r[1], [[1, 0, 0, 0], [0, 1, 0, 0],
                             [0, 0, 1, 0], [0, 0, 0, 1]])),
    ("matrix.transform", {"matrix": [
        [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 5], [0, 0, 0, 1]],
        [[2, 0, 0, 0], [0, 2, 0, 0], [0, 0, 2, 0], [0, 0, 0, 1]]],
        "point": [1, 0, 0]}, {},
     lambda r: len(r) == 2
     and all(abs(r[0][i] - want) < 1e-6 for i, want in enumerate((1.0, 0.0, 5.0)))
     and all(abs(r[1][i] - want) < 1e-6 for i, want in enumerate((2.0, 0.0, 0.0)))),
    # 物体矩阵：一个物体给一个字典，一批给一批 —— 跟 `移动` 一个形状
    # 矩阵的第四列必须就是那个物体自己的世界位置，逐件对账
    ("object.matrix", {"object": ["MatrixProbe", "MeshProbe"]}, {},
     lambda r: isinstance(r, list) and len(r) == 2
     and [x["name"] for x in r] == ["MatrixProbe", "MeshProbe"]
     and all(abs(x["matrix"][i][3] - x["worldLocation"][i]) < 1e-5
             for x in r for i in range(3))
     and _matrix_near(r[0]["matrix"], [[0, -1, 0, 2], [1, 0, 0, 3],
                                       [0, 0, 1, 4], [0, 0, 0, 1]], tol=1e-4)),
    (None, _capture_join_world, None, None),
    # 字典流里的点数组真的参与合并；B 件故意抬一个顶点 0.25。
    # 合并后再分离，检查父子层级和世界几何都保住。
    ("mesh.join", _join_data_params, {"name": "Joined"},
     lambda r: r["name"] == "Joined" and r["merged"] == 2
     and not has("JoinB") and len(bpy.data.objects["Joined"].data.vertices) == 16
     and faces("Joined") == 12 and r.get("parent") == "JoinRoot"
     and all(abs(r["worldLocation"][i] - BASE["JoinA_world"][i]) < 1e-5
             for i in range(3))),
    # 走的是原生 separate(LOOSE)：哪一块留在原物体上由 Blender 决定，所以只验
    # 「两块都在、面数/点数对、父级和世界中心都对」，不锁死顺序。
    ("mesh.separate", {"objects": "Joined"}, {"name": "Part_###"},
     lambda r: len(r) == 2 and has("Part_001") and has("Part_002")
     and all(faces(n) == 6 for n in ("Part_001", "Part_002"))
     and all(len(bpy.data.objects[n].data.vertices) == 8
             for n in ("Part_001", "Part_002"))
     and all(bpy.data.objects[n].parent is bpy.data.objects["JoinRoot"]
             for n in ("Part_001", "Part_002"))
     and _separation_kept_world_centers()),
    # ----------------------------------------------- 点 / 边 / 面：成批读写
    # 成批移动：一次选中 3 个点并给一个目标坐标，三点都应到达同一位置。
    ("mesh.selectIndices", {"objects": "Grid", "indices": [0, 1, 2]},
     {"verts": True}, None),
    ("mesh.move", {"objects": "Grid", "position": [0, 0, 5]},
     {"verts": True, "absolute": True, "local": True},
     lambda r: r["name"] == "Grid" and all(
         abs(bpy.data.objects["Grid"].data.vertices[i].co.z - 5.0) < 1e-6
         for i in (0, 1, 2))),
    # 移动仍交出物体字典，可直接接入后续节点；绝对目标复用同一入口。
    ("mesh.selectIndices", {"objects": "Grid", "indices": [0]},
     {"verts": True}, None),
    ("mesh.move", {"objects": "Grid", "position": [0, 0, 1]},
     {"verts": True, "absolute": True, "local": True},
     lambda r: _bl.resolve_object(r).name == "Grid"
     and abs(bpy.data.objects["Grid"].data.vertices[0].co.z - 1.0) < 1e-6),
    # 默认增量 + null（= 全部点）：每个点都该在**自己原来**的高度上 +2，
    # 而不是被拍平到同一个高度（只数行数的断言抓不住这个）
    (None, snap_grid_z, None, None),
    ("mesh.selectAll", {"objects": "Grid"}, {"verts": True}, None),
    ("mesh.move", {"objects": "Grid", "position": [0, 0, 2]},
     {"verts": True, "local": True},
     lambda r: r["name"] == "Grid" and all(
         abs(v.co.z - (BASE["gridz"][i] + 2.0)) < 1e-5
         for i, v in enumerate(bpy.data.objects["Grid"].data.vertices))),
    # 读顶点必须带法线，而且是单位向量
    ("mesh.vertex", {"objects": "Probe", "index": [0, 1]}, {},
     lambda r: isinstance(r, list) and len(r) == 2
     and all(abs(sum(c * c for c in row["normal"]) - 1.0) < 1e-5 for row in r)),
    # 读边：端点、中点、长度、法线齐活；中点必须真的在两端点中间
    ("mesh.edge", {"objects": "Probe", "index": 0}, {},
     lambda r: isinstance(r, dict) and len(r["verts"]) == 2
     and r["length"] > 0 and len(r["normal"]) == 3
     and _mid_ok("Probe", r)),
    ("mesh.edge", {"objects": "Probe", "index": None}, {},
     lambda r: isinstance(r, list)
     and len(r) == len(bpy.data.objects["Probe"].data.edges)),
    # 按中点挪边：边长不能变（是平移，不是拉伸）
    ("mesh.selectIndices", {"objects": "Probe", "indices": [0]},
     {"edges": True}, None),
    ("mesh.move", {"objects": "Probe", "position": [0, 0, 0.5]},
     {"edges": True, "increment": True, "local": True},
     lambda r: r["name"] == "Probe"
     and abs(_edge_len("Probe", 0) - BASE["edge_len0"]) < 1e-5),
    # 按中心挪面：面积不能变
    ("mesh.selectIndices", {"objects": "ProbeF", "indices": [0]},
     {"faces": True}, None),
    ("mesh.move", {"objects": "ProbeF", "position": [0, 0, 0.3]},
     {"faces": True, "increment": True, "local": True},
     lambda r: r["name"] == "ProbeF"
     and abs(bpy.data.objects["ProbeF"].data.polygons[0].area
             - BASE["face_area0"]) < 1e-5),
    # 整网格读取：不要法线时不该多塞字段，要时两张表都得在
    ("mesh.data", {"objects": "Probe"}, {},
     lambda r: "vertNormals" not in r),
    ("mesh.data", {"objects": "Probe"}, {"normals": True},
     lambda r: len(r["vertNormals"]) == len(r["verts"])
     and len(r["faceNormals"]) == len(r["faces"])),
    # 自定义法线：设完再读回来，方向要对得上
    # 挑一个跟面法线明显不同的方向，否则「设了」和「没设」看起来一样。
    # 旧断言核对的是 op 自己算出来的数组 —— 那是自证，换成读回 Blender 真值。
    ("mesh.setNormal", {"objects": "NormTest", "index": None,
                        "normal": [0, 0.6, 0.8]},
     {}, lambda r: r["name"] == "NormTest" and all(
         abs(v.normal[1] - 0.6) < 1e-3 and abs(v.normal[2] - 0.8) < 1e-3
         for v in bpy.data.objects["NormTest"].data.vertices)),
    # ----------------------------------------------- 物体中点
    # 把原点挪到几何中心后，原点必须落在包围盒中心附近，而不是还在老地方
    ("object.origin", {"objects": "Off", "position": None}, {},
     lambda r: abs(r["origin"][0] - 5.0) < 0.01),
    ("object.origin", {"objects": "Off", "position": [0, 0, 0]}, {},
     lambda r: all(abs(c) < 1e-6 for c in r["origin"])),
    # Direct position wins; origin-mode switches are ignored in this form.
    ("object.origin", {"objects": "Off", "position": [0, 0, 0]},
     {"mass": True, "cursor": True},
     lambda r: all(abs(c) < 1e-6 for c in r["origin"])),
    ("object.origin", {"objects": "Off", "position": None}, {"mass": True},
     lambda r: abs(r["origin"][0] - 5.0) < 0.01),
    ("object.origin", {"objects": "Off", "position": None}, {"cursor": True},
     lambda r: all(abs(c) < 1e-6 for c in r["origin"])),
    ("object.origin", {"objects": "Off", "position": None}, {"volume": True},
     lambda r: abs(r["origin"][0] - 5.0) < 0.01),
    # ----------------------------------------------- 移动的坐标系
    # 绕 Z 转 90° 后沿「局部 +X」走 1，世界里应该是 +Y 方向
    ("mesh.move", {"objects": "Turned", "position": [1, 0, 0]},
     {"increment": True, "local": True},
     lambda r: abs(bpy.data.objects["Turned"].location[1] - 1.0) < 1e-4
     and abs(bpy.data.objects["Turned"].location[0]) < 1e-4),
    # 「刚转完就按局部方向挪」—— matrix_world 这时还是旧的，
    # 不强制刷依赖图就会按没转之前的朝向走。两条必须紧挨着。
    ("mesh.rotate", {"objects": "Turned2", "rotation": [0, 0, 90]}, {}, None),
    ("mesh.move", {"objects": "Turned2", "position": [1, 0, 0]},
     {"increment": True, "local": True},
     lambda r: abs(bpy.data.objects["Turned2"].location[1] - 1.0) < 1e-4),
    # 顶点法线必须按面积加权
    ("mesh.vertex", {"objects": "Weighted", "index": 0}, {},
     lambda r: _aligned_with_big_face(r)),
    # 默认世界方向，位移不随物体朝向旋转
    ("mesh.move", {"objects": "Turned", "position": [1, 0, 0]},
     {"increment": True},
     lambda r: abs(bpy.data.objects["Turned"].location[0] - 1.0) < 1e-4),
    # ----------------------------------------------- 局部倒角
    # `.边` 是纯开关：只倒当前选中的边；再换一次选区，旧权重必须清掉。
    (None, lambda: _set_bevel_edge_selection("BevA", [0, 1, 2]), None, None),
    ("modifier.bevel", {"objects": "BevA", "width": 0.1, "segments": 2},
     {"edges": True},
     lambda r: _eval_faces("BevA") < _eval_faces("BevB")),
    (None, lambda: _set_bevel_edge_selection("BevA", [5]), None, None),
    ("modifier.bevel", {"objects": "BevA", "width": 0.1, "segments": 2},
     {"edges": True}, lambda r: _bevel_weighted("BevA") == 1),
    # .点 / .面 同样是无值开关，标量用权重限制的非破坏修改器。
    (None, _prepare_bevel_component_probe, None, None),
    ("modifier.bevel", {"objects": "BevPointScalar", "width": 0.1, "segments": 2},
     {"points": True},
     lambda r: _mod_of("BevPointScalar").affect == "VERTICES"
     and _mod_of("BevPointScalar").limit_method == "WEIGHT"
     and _mod_of("BevPointScalar").vertex_weight == "bevel_weight_vert"
     and sum(1 for d in bpy.data.objects["BevPointScalar"].data.attributes[
         "bevel_weight_vert"].data if d.value > 0.5) == 2
     and _eval_faces("BevPointScalar") > 6),
    ("modifier.bevel", {"objects": "BevFaceScalar", "width": 0.1, "segments": 2},
     {"faces": True},
     lambda r: _mod_of("BevFaceScalar").affect == "EDGES"
     and _mod_of("BevFaceScalar").limit_method == "WEIGHT"
     and _mod_of("BevFaceScalar").edge_weight == "bevel_weight_edge"
     and _bevel_weighted("BevFaceScalar") == 7
     and _eval_faces("BevFaceScalar") > 6),
    # 数组按点 / 面编号升序逐项配对，直接写入网格而非创建修改器。
    ("modifier.bevel",
     {"objects": "BevPointArray", "width": [0.05, 0.1, 0.15],
      "segments": [1, 2, 3]},
     {"points": True},
     lambda r: r.get("applied") is True and r.get("modifier") is None
     and r.get("selectionKind") == "verts"
     and r.get("bevels") == [
         {"point": 0, "width": 0.05, "segments": 1, "applied": True},
         {"point": 1, "width": 0.1, "segments": 2, "applied": True},
         {"point": 2, "width": 0.15, "segments": 3, "applied": True}]
     and len(bpy.data.objects["BevPointArray"].data.polygons) > 6
     and not mods("BevPointArray")
     and bpy.data.objects["BevPointArray"].data.attributes.get(
         "__arturo_bevel_source_point") is None),
    ("modifier.bevel",
     {"objects": "BevFaceArray", "width": [0.05, 0.1], "segments": [1, 2]},
     {"faces": True},
     lambda r: r.get("applied") is True and r.get("modifier") is None
     and r.get("selectionKind") == "faces"
     and [(row["face"], row["width"], row["segments"])
          for row in r.get("bevels", [])] == [(0, 0.05, 1), (2, 0.1, 2)]
     and all(len(row["edges"]) == 4 for row in r.get("bevels", []))
     and len(bpy.data.objects["BevFaceArray"].data.polygons) > 6
     and not mods("BevFaceArray")
     and bpy.data.objects["BevFaceArray"].data.attributes.get(
         "__arturo_bevel_source_edge") is None),
    (None, _check_bevel_face_array_conflict, None, None),
    # 数组按边号升序逐项配对宽度与段数；这种逐边模式直接写入网格。
    (None, _prepare_bevel_array_probe, None, None),
    (None, _check_bevel_array_validation, None, None),
    ("modifier.bevel",
     {"objects": "BevWidthArray", "width": [0.05, 0.08], "segments": 2},
     {"edges": True},
     lambda r: r.get("applied") is True and r.get("modifier") is None
     and r.get("bevels") == [
         {"edge": 8, "width": 0.05, "segments": 2, "applied": True},
         {"edge": 9, "width": 0.08, "segments": 2, "applied": True}]
     and faces("BevWidthArray") > 6 and not mods("BevWidthArray")),
    ("modifier.bevel",
     {"objects": "BevSegmentsArray", "width": 0.07, "segments": [1, 3]},
     {"edges": True},
     lambda r: r.get("applied") is True and r.get("modifier") is None
     and r.get("bevels") == [
         {"edge": 8, "width": 0.07, "segments": 1, "applied": True},
         {"edge": 9, "width": 0.07, "segments": 3, "applied": True}]
     and faces("BevSegmentsArray") > 6 and not mods("BevSegmentsArray")),
    ("modifier.bevel",
     {"objects": "BevArray", "width": [0.05, 0.1, 0.15, 0.2],
      "segments": [1, 2, 3, 4]},
     {"edges": True},
     lambda r: (
         r.get("applied") is True and r.get("modifier") is None
         and r.get("bevels") == [
             {"edge": 8, "width": 0.05, "segments": 1, "applied": True},
             {"edge": 9, "width": 0.1, "segments": 2, "applied": True},
             {"edge": 10, "width": 0.15, "segments": 3, "applied": True},
             {"edge": 11, "width": 0.2, "segments": 4, "applied": True}]
         and faces("BevArray") > 6 and not mods("BevArray")
         and bpy.data.objects["BevArray"].data.attributes.get(
             "__arturo_bevel_source_edge") is None
         and _bl.get_selection(bpy.data.objects["BevArray"], "edges", required=False) == [])),
    (None, _cleanup_bevel_array_probe, None, None),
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

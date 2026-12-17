"""修改器 (Modifiers)。

``settings`` 是一个字典，键名直接对应 bpy 修改器的属性名
（如 ``levels`` / ``thickness`` / ``count``），所以 Blender 新增什么属性，
Arturo 侧立刻就能用，不需要改插件。
"""

from __future__ import annotations

from ..core.registry import A, O, OpError, op
from . import _bl

# 常用修改器的友好别名 → bpy 类型
_MIRROR_HELPER_PREFIX = "__ARTURO_MIRROR_PLANE__"


def _cleanup_mirror_helper(helper) -> None:
    """删掉不再被任何 MIRROR 修改器引用的插件辅助 Empty。"""
    if helper is None or not getattr(helper, "name", "").startswith(_MIRROR_HELPER_PREFIX):
        return
    b = _bl.bpy()
    still_used = any(
        getattr(mod, "mirror_object", None) is helper
        for ob in b.data.objects
        for mod in getattr(ob, "modifiers", ()))
    if not still_used:
        b.data.objects.remove(helper, do_unlink=True)


ALIASES = {
    "subsurf": "SUBSURF", "subdivision": "SUBSURF",
    "solidify": "SOLIDIFY", "mirror": "MIRROR", "array": "ARRAY",
    "bevel": "BEVEL", "screw": "SCREW", "remesh": "REMESH",
    "decimate": "DECIMATE", "wave": "WAVE", "cast": "CAST",
    "displace": "DISPLACE", "simpledeform": "SIMPLE_DEFORM",
    "weld": "WELD", "triangulate": "TRIANGULATE", "wireframe": "WIREFRAME",
    "boolean": "BOOLEAN", "shrinkwrap": "SHRINKWRAP", "smooth": "SMOOTH",
    "curve": "CURVE", "lattice": "LATTICE", "build": "BUILD",
}

# Blender 5.3 Modifier.type enum identifiers. Grease Pencil entries and other
# feature-dependent identifiers can vary across Blender versions/builds.
BLENDER_MODIFIER_TYPES_53 = (
    "GREASE_PENCIL_VERTEX_WEIGHT_PROXIMITY", "DATA_TRANSFER", "MESH_CACHE",
    "MESH_SEQUENCE_CACHE", "NORMAL_EDIT", "WEIGHTED_NORMAL", "UV_PROJECT",
    "UV_WARP", "VERTEX_WEIGHT_EDIT", "VERTEX_WEIGHT_MIX",
    "VERTEX_WEIGHT_PROXIMITY", "GREASE_PENCIL_COLOR", "GREASE_PENCIL_TINT",
    "GREASE_PENCIL_OPACITY", "GREASE_PENCIL_VERTEX_WEIGHT_ANGLE",
    "GREASE_PENCIL_TIME", "GREASE_PENCIL_TEXTURE", "ARRAY", "BEVEL",
    "BOOLEAN", "BUILD", "DECIMATE", "EDGE_SPLIT", "NODES", "MASK",
    "MIRROR", "MESH_TO_VOLUME", "MULTIRES", "REMESH", "SCREW", "SKIN",
    "SOLIDIFY", "SUBSURF", "TRIANGULATE", "VOLUME_TO_MESH", "WELD",
    "WIREFRAME", "GREASE_PENCIL_ARRAY", "GREASE_PENCIL_BUILD",
    "GREASE_PENCIL_LENGTH", "LINEART", "GREASE_PENCIL_MIRROR",
    "GREASE_PENCIL_MULTIPLY", "GREASE_PENCIL_SIMPLIFY", "GREASE_PENCIL_SUBDIV",
    "GREASE_PENCIL_ENVELOPE", "GREASE_PENCIL_OUTLINE", "ARMATURE", "CAST",
    "CURVE", "DISPLACE", "HOOK", "LAPLACIANDEFORM", "LATTICE",
    "MESH_DEFORM", "SHRINKWRAP", "SIMPLE_DEFORM", "SMOOTH",
    "CORRECTIVE_SMOOTH", "LAPLACIANSMOOTH", "SURFACE_DEFORM", "WARP",
    "WAVE", "VOLUME_DISPLACE", "GREASE_PENCIL_HOOK", "GREASE_PENCIL_NOISE",
    "GREASE_PENCIL_OFFSET", "GREASE_PENCIL_SMOOTH", "GREASE_PENCIL_THICKNESS",
    "GREASE_PENCIL_LATTICE", "GREASE_PENCIL_DASH", "GREASE_PENCIL_ARMATURE",
    "GREASE_PENCIL_SHRINKWRAP", "CLOTH", "COLLISION", "DYNAMIC_PAINT",
    "EXPLODE", "FLUID", "OCEAN", "PARTICLE_INSTANCE", "PARTICLE_SYSTEM",
    "SOFT_BODY", "SURFACE",
)


def _mod_type(name: str) -> str:
    key = str(name).strip().lower().replace(" ", "").replace("_", "")
    return ALIASES.get(key, str(name).strip().upper().replace(" ", "_"))


def _find(ob, name: str, required: bool = True):
    mod = ob.modifiers.get(name)
    if mod is None and required:
        raise OpError("no_modifier", name=name)
    return mod


def _apply_settings(mod, settings: dict, validate_only: bool = False) -> list[str]:
    """把一堆设置写到修改器上；``validate_only`` 时只查键名，不落笔（R8 预检用）。"""
    applied = []
    for key, value in (settings or {}).items():
        if isinstance(value, dict) and "name" in value:
            value = value["name"]
        if isinstance(value, str) and hasattr(mod, key):
            cur = getattr(mod, key)
            if hasattr(cur, "name") or cur is None:  # 物体类属性
                obj = _bl.bpy().data.objects.get(value)
                if obj is not None:
                    value = obj
        if not hasattr(mod, key):
            raise OpError("bad_type", op="modifier.set", param=key,
                          expect=f"a property of {mod.type} modifier", got="unknown")
        if not validate_only:
            setattr(mod, key, value)
        applied.append(key)
    return applied


def _info(mod) -> dict:
    return {"name": mod.name, "type": getattr(mod, "type", ""),
            "show_viewport": bool(getattr(mod, "show_viewport", True))}


@op("modifier.add",
    args=(A("objects", "objects", "一个或一批物体"),
          A("type", "string",
            "Blender Modifier.type 枚举 ID；Blender 5.3 的标识符列在下方。"
            "常用别名：subsurf/subdivision、solidify、mirror、array、bevel、screw、"
            "remesh、decimate、wave、cast、displace、simpledeform、weld、triangulate、"
            "wireframe、boolean、shrinkwrap、smooth、curve、lattice、build",
            choices=BLENDER_MODIFIER_TYPES_53),
          A("settings", "dict",
            "修改器属性字典，如 #[levels: 2]；属性名与枚举值由该修改器类型的 Blender RNA 决定；"
            "不用设置就写 #[]")),
    opts=(O("name", "string", None, "修改器名称"),),
    returns="dict", doc="加一个修改器（通用入口；常用的几种另有专门的词）",
    examples=('加修改器 柱子 "bevel" #[width: 0.02 segments: 3]',))
def modifier_add(objects, type, settings=None, name=None):  # noqa: A002
    return _add(objects, type, settings, name)


def _add(object, type, settings=None, name=None):  # noqa: A002
    """所有修改器词的共用底座 —— 一个物体和一批物体走同一条路。

    改在这里，`细分曲面` `加厚` `倒角` `阵列` `镜像` 一起获得批量能力。
    `shaped()` 保证给一个物体还一个字典、给一批还一批，老脚本不受影响。
    """
    mtype = _mod_type(type)
    out = []
    for ob in _bl.resolve_objects(object):
        mod = ob.modifiers.new(name=name or mtype.title(), type=mtype)
        if mod is None:
            raise OpError("blender_error", detail=f"unknown modifier type: {type}")
        _apply_settings(mod, settings or {})
        # 返回物体本身（带上这次加的修改器名），方便 | 接着写
        out.append(dict(_bl.obj_info(ob), modifier=mod.name))
    return _bl.shaped(object, out)


@op("modifier.subsurf", args=(A("objects", "objects", "一个或一批物体"), A("levels", "int", "细分级别")),
    opts=(O("name", "string", None, "修改器名称"),),
    returns="dict", doc="表面细分：让模型变圆滑",
    examples=("细分曲面 柱子 2",))
def modifier_subsurf(objects, levels, name=None):  # noqa: A002
    return _add(objects, "subsurf", {"levels": int(levels),
                                    "render_levels": int(levels) + 1}, name)


@op("modifier.solidify", args=(A("objects", "objects", "一个或一批物体"), A("thickness", "number", "厚度")),
    opts=(O("name", "string", None, "修改器名称"),),
    returns="dict", doc="加厚：给面片做出厚度（墙、壳）",
    examples=("加厚 墙 0.06",))
def modifier_solidify(objects, thickness, name=None):  # noqa: A002
    return _add(objects, "solidify", {"thickness": float(thickness)}, name)


def _bevel_values(value, param: str, *, integer: bool = False):
    """Validate a scalar or per-edge bevel-value array."""
    import math

    is_array = isinstance(value, (list, tuple))
    raw_values = list(value) if is_array else [value]
    expect = ("正整数，或与选中点 / 边 / 面一一对应的正整数数组" if integer else
              "有限非负数字，或与选中点 / 边 / 面一一对应的数字数组")
    if not raw_values:
        raise OpError("bad_type", op="modifier.bevel", param=param,
                      expect=expect, got=repr(value))

    values = []
    for raw in raw_values:
        if isinstance(raw, bool):
            raise OpError("bad_type", op="modifier.bevel", param=param,
                          expect=expect, got=repr(value))
        try:
            if integer:
                if isinstance(raw, str):
                    number = float(raw.strip())
                    if not math.isfinite(number) or not number.is_integer():
                        raise ValueError
                    parsed = int(number)
                elif isinstance(raw, int):
                    parsed = raw
                elif isinstance(raw, float) and math.isfinite(raw) and raw.is_integer():
                    parsed = int(raw)
                else:
                    raise ValueError
                if parsed < 1:
                    raise ValueError
            else:
                parsed = float(raw)
                if not math.isfinite(parsed) or parsed < 0:
                    raise ValueError
        except (TypeError, ValueError, OverflowError):
            raise OpError("bad_type", op="modifier.bevel", param=param,
                          expect=expect, got=repr(value)) from None
        values.append(parsed)
    return values, is_array


def _bevel_values_for_selection(values, is_array: bool, selected_count: int,
                                param: str) -> list:
    if is_array:
        if len(values) != selected_count:
            raise OpError("bad_type", op="modifier.bevel", param=param,
                          expect=f"{selected_count} 个（与当前选区一一对应）",
                          got=f"{len(values)} 个")
        return list(values)
    return list(values) * selected_count


def _bevel_edge_on_source_segment(edge, layer, source_index: int,
                                  endpoints: tuple) -> bool:
    """Find a surviving piece of an original edge after earlier bevels.

    Beveling one edge can replace adjacent original edges with shortened pieces.
    The temporary BMesh edge layer keeps their source index; projection onto the
    original line filters out the new cross-edges around the bevel corner.
    """
    if not edge.is_valid or edge[layer] != source_index:
        return False
    if (edge.verts[0].co - edge.verts[1].co).length_squared <= 1e-20:
        # BMesh bevel may leave a tagged zero-length edge at a clipped corner;
        # passing it back into the next bevel can fail or corrupt topology.
        return False
    p0, p1 = endpoints
    direction = p1 - p0
    length_squared = direction.length_squared
    if length_squared <= 1e-20:
        return False
    length = length_squared ** 0.5
    distance_tolerance = max(1e-6, length * 1e-5)
    parameter_tolerance = distance_tolerance / length
    for vertex in edge.verts:
        relative = vertex.co - p0
        t = relative.dot(direction) / length_squared
        if t < -parameter_tolerance or t > 1.0 + parameter_tolerance:
            return False
        projected = p0 + direction * t
        if (vertex.co - projected).length > distance_tolerance:
            return False
    return True


def _apply_bevel_arrays(ob, edge_indices: list[int], widths: list[float],
                        segments: list[int]) -> dict:
    """Bake per-edge width/segment pairs into mesh geometry with BMesh."""
    import bmesh  # noqa: PLC0415

    me = _bl.mesh_of(ob)
    bm = bmesh.new()
    source_layer = None
    bevels = []
    try:
        bm.from_mesh(me)
        bm.edges.ensure_lookup_table()
        bm.edges.index_update()
        for index in edge_indices:
            if not 0 <= index < len(bm.edges):
                raise OpError("bad_index", index=index, count=len(bm.edges))

        layer_name = "__arturo_bevel_source_edge"
        suffix = 1
        while bm.edges.layers.int.get(layer_name) is not None:
            layer_name = f"__arturo_bevel_source_edge_{suffix}"
            suffix += 1
        source_layer = bm.edges.layers.int.new(layer_name)
        for edge in bm.edges:
            edge[source_layer] = edge.index

        source_segments = {}
        for index in edge_indices:
            edge = bm.edges[index]
            source_segments[index] = (edge.verts[0].co.copy(), edge.verts[1].co.copy())

        for index, width, segment_count in zip(edge_indices, widths, segments):
            if width == 0:
                bevels.append({"edge": index, "width": width,
                               "segments": segment_count, "applied": False})
                continue
            endpoints = source_segments[index]
            targets = [edge for edge in bm.edges
                       if _bevel_edge_on_source_segment(
                           edge, source_layer, index, endpoints)]
            if not targets:
                raise OpError("blender_error",
                              detail=f"逐边倒角时找不到原边 {index} 的剩余网格边")
            bmesh.ops.bevel(bm, geom=targets, offset=float(width),
                            segments=int(segment_count), profile=0.5,
                            clamp_overlap=True, loop_slide=True)
            bevels.append({"edge": index, "width": width,
                           "segments": segment_count, "applied": True})

        bm.normal_update()
        bm.edges.layers.int.remove(source_layer)
        source_layer = None
        bm.to_mesh(me)
        me.update()
    except OpError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise OpError("blender_error", detail=f"逐边倒角失败（{ob.name}）：{exc}") from exc
    finally:
        bm.free()

    # Topology changes invalidate old component indices. Clear both the Arturo
    # cache and Blender's component-selection flags so later ops cannot use stale IDs.
    _bl.clear_selection(ob.name)
    _bl.sync_selection_flags(ob)
    return dict(_bl.obj_info(ob), modifier=None, applied=True, bevels=bevels)


def _apply_bevel_point_arrays(ob, point_indices: list[int], widths: list[float],
                              segments: list[int]) -> dict:
    """Bake per-point bevels into mesh geometry with BMesh."""
    import bmesh  # noqa: PLC0415

    me = _bl.mesh_of(ob)
    bm = bmesh.new()
    source_layer = None
    bevels = []
    try:
        bm.from_mesh(me)
        bm.verts.ensure_lookup_table()
        bm.verts.index_update()
        for index in point_indices:
            if not 0 <= index < len(bm.verts):
                raise OpError("bad_index", index=index, count=len(bm.verts))

        layer_name = "__arturo_bevel_source_point"
        suffix = 1
        while bm.verts.layers.int.get(layer_name) is not None:
            layer_name = f"__arturo_bevel_source_point_{suffix}"
            suffix += 1
        source_layer = bm.verts.layers.int.new(layer_name)
        source_coords = {}
        for point in bm.verts:
            point[source_layer] = point.index
        for index in point_indices:
            source_coords[index] = bm.verts[index].co.copy()

        for index, width, segment_count in zip(point_indices, widths, segments):
            if width == 0:
                bevels.append({"point": index, "width": width,
                               "segments": segment_count, "applied": False})
                continue
            origin = source_coords[index]
            candidates = [point for point in bm.verts
                          if point.is_valid and point[source_layer] == index]
            if not candidates:
                raise OpError("blender_error",
                              detail=f"逐点倒角时找不到原点 {index} 的后代")
            target = min(candidates, key=lambda point: (point.co - origin).length_squared)
            if (target.co - origin).length > 1e-6:
                raise OpError("blender_error",
                              detail=f"逐点倒角时找不到原点 {index} 的剩余点")
            bmesh.ops.bevel(bm, geom=[target], offset=float(width),
                            segments=int(segment_count), profile=0.5,
                            clamp_overlap=True, loop_slide=True,
                            affect="VERTICES")
            bevels.append({"point": index, "width": width,
                           "segments": segment_count, "applied": True})

        bm.normal_update()
        bm.verts.layers.int.remove(source_layer)
        source_layer = None
        bm.to_mesh(me)
        me.update()
    except OpError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise OpError("blender_error", detail=f"逐点倒角失败（{ob.name}）：{exc}") from exc
    finally:
        bm.free()

    _bl.clear_selection(ob.name)
    _bl.sync_selection_flags(ob)
    return dict(_bl.obj_info(ob), modifier=None, applied=True,
                selectionKind="verts", bevels=bevels)


def _bevel_face_edge_indices(ob, face_indices: list[int]) -> dict[int, list[int]]:
    """Map selected face IDs to their boundary edge IDs in the current mesh."""
    me = _bl.mesh_of(ob)
    edge_by_vertices = {
        tuple(sorted(int(vertex) for vertex in edge.vertices)): edge.index
        for edge in me.edges
    }
    result = {}
    for face_index in face_indices:
        if not 0 <= face_index < len(me.polygons):
            raise OpError("bad_index", index=face_index, count=len(me.polygons))
        vertices = [int(vertex) for vertex in me.polygons[face_index].vertices]
        face_edges = []
        for position, vertex in enumerate(vertices):
            next_vertex = vertices[(position + 1) % len(vertices)]
            edge_index = edge_by_vertices.get(tuple(sorted((vertex, next_vertex))))
            if edge_index is None:
                raise OpError("blender_error",
                              detail=f"面 {face_index} 的边 ({vertex}, {next_vertex}) 不在网格边表中")
            face_edges.append(edge_index)
        result[face_index] = sorted(set(face_edges))
    return result


def _plan_bevel_face_arrays(ob, face_indices: list[int], widths: list[float],
                            segments: list[int]) -> dict:
    """Validate and map per-face values to the face boundary edges they affect."""
    if len(face_indices) != len(widths) or len(face_indices) != len(segments):
        raise OpError("bad_type", op="modifier.bevel", param="width",
                      expect=f"{len(face_indices)} 组逐面宽度和段数",
                      got=f"{len(widths)} 个宽度 / {len(segments)} 个段数")
    face_edges = _bevel_face_edge_indices(ob, face_indices)
    edge_values = {}
    for face_index, width, segment_count in zip(face_indices, widths, segments):
        for edge_index in face_edges[face_index]:
            previous = edge_values.get(edge_index)
            current = (width, segment_count)
            if previous is not None and previous != current:
                param = "width" if previous[0] != width else "segments"
                raise OpError("bad_type", op="modifier.bevel", param=param,
                              expect="相邻选中面的共享边使用相同宽度和段数",
                              got=f"边 {edge_index}: {previous} / {current}")
            edge_values[edge_index] = current

    edge_indices = sorted(edge_values)
    return {
        "face_edges": face_edges,
        "edge_indices": edge_indices,
        "widths": [edge_values[index][0] for index in edge_indices],
        "segments": [edge_values[index][1] for index in edge_indices],
    }


def _apply_bevel_face_arrays(ob, face_indices: list[int], widths: list[float],
                             segments: list[int], plan: dict | None = None) -> dict:
    """Bake a validated per-face bevel plan into boundary edges."""
    plan = plan or _plan_bevel_face_arrays(ob, face_indices, widths, segments)
    result = _apply_bevel_arrays(ob, plan["edge_indices"],
                                 plan["widths"], plan["segments"])
    result["selectionKind"] = "faces"
    result["bevels"] = [
        {"face": face_index, "width": width, "segments": segment_count,
         "edges": plan["face_edges"][face_index], "applied": width > 0}
        for face_index, width, segment_count in zip(face_indices, widths, segments)
    ]
    return result


@op("modifier.bevel",
    args=(A("objects", "objects", "一个或一批物体"),
          A("width", "any", "单个倒角宽度；也可给与当前选区一一对应的数组"),
          A("segments", "any", "单个分段数；也可给与当前选区一一对应的数组")),
    opts=(O("name", "string", None, "修改器名称（数组逐元素模式不创建修改器）"),
          O("points", "bool", False, "对当前选中的点倒角；裸写 .点"),
          O("edges", "bool", False, "对当前选中的边倒角；裸写 .边"),
          O("faces", "bool", False, "对当前选中的面倒角；裸写 .面"),
          O("angle", "number", None,
            "只倒夹角大于这个度数的边，平缓的接缝留着不动")),
    returns="dict", doc="给整个物体或当前点 / 边 / 面选区倒角；.点 / .边 / .面 是纯开关；面选区展开为边界边；宽度和段数可各用单值或逐选区数组",
    examples=("倒角 柱子 0.02 3",
              "按编号选.边 柱子 [0 1 2] | 倒角.边 0.05 4",
              "按编号选.边 柱子 [0 1 2] | 倒角.边 [0.02 0.04 0.06] [1 2 3]",
              "按编号选.点 柱子 [0 1] | 倒角.点 0.05 2",
              "按编号选.面 柱子 [0 1] | 倒角.面 [0.02 0.04] [1 2]",
              "倒角.角度: 45 柱子 0.02 3"),
    attributes_before_last=True)
def modifier_bevel(objects, width, segments, name=None,  # noqa: A002
                   points=False, edges=False, faces=False, angle=None):
    import math

    widths, widths_are_array = _bevel_values(width, "width")
    segment_values, segments_are_array = _bevel_values(
        segments, "segments", integer=True)
    array_mode = widths_are_array or segments_are_array

    selected_modes = [kind for kind, enabled in
                      (("verts", points), ("edges", edges), ("faces", faces))
                      if enabled]
    if len(selected_modes) > 1:
        raise OpError("bad_type", op="modifier.bevel", param="selectionKind",
                      expect=".点 / .边 / .面 只能选一种",
                      got=" / ".join(selected_modes))
    kind = selected_modes[0] if selected_modes else None

    if array_mode and kind is None:
        param = "width" if widths_are_array else "segments"
        raise OpError("bad_type", op="modifier.bevel", param=param,
                      expect="标量；逐元素数组必须配合 .点 / .边 / .面 之一",
                      got="数组")

    if kind is not None:
        if array_mode and name is not None:
            raise OpError("bad_type", op="modifier.bevel", param="name",
                          expect="逐元素数组直接写入网格，不创建命名修改器",
                          got=repr(name))
        obs = _bl.resolve_objects(objects)
        selected_by_object = {
            ob.name: _bl.read_selection(ob, kind, required=True)
            for ob in obs
        }

        if array_mode:
            prepared = []
            for ob in obs:
                selected = selected_by_object[ob.name]
                aligned_widths = _bevel_values_for_selection(
                    widths, widths_are_array, len(selected), "width")
                aligned_segments = _bevel_values_for_selection(
                    segment_values, segments_are_array, len(selected), "segments")
                face_plan = (_plan_bevel_face_arrays(
                    ob, selected, aligned_widths, aligned_segments)
                    if kind == "faces" else None)
                prepared.append((ob, selected, aligned_widths,
                                 aligned_segments, face_plan))
            results = []
            for ob, selected, aligned_widths, aligned_segments, face_plan in prepared:
                if kind == "edges":
                    result = _apply_bevel_arrays(
                        ob, selected, aligned_widths, aligned_segments)
                elif kind == "verts":
                    result = _apply_bevel_point_arrays(
                        ob, selected, aligned_widths, aligned_segments)
                else:
                    result = _apply_bevel_face_arrays(
                        ob, selected, aligned_widths, aligned_segments, face_plan)
                results.append(result)
            return _bl.shaped(objects, results)

        for ob in obs:
            selected = selected_by_object[ob.name]
            if kind == "faces":
                edges_for_faces = _bevel_face_edge_indices(ob, selected)
                edge_ids = sorted({index for row in edges_for_faces.values()
                                   for index in row})
                _paint_bevel_weight(ob, edge_ids, "edges")
            else:
                _paint_bevel_weight(ob, selected, kind)
        settings = {"width": float(widths[0]), "segments": int(segment_values[0]),
                    "limit_method": "WEIGHT",
                    "affect": "VERTICES" if kind == "verts" else "EDGES"}
        return _add(objects, "bevel", settings, name)

    settings = {"width": float(widths[0]), "segments": int(segment_values[0])}
    if angle is not None:
        settings["limit_method"] = "ANGLE"
        settings["angle_limit"] = math.radians(float(angle))  # Blender stores radians
    else:
        settings["limit_method"] = "NONE"
    return _add(objects, "bevel", settings, name)


def _paint_bevel_weight(ob, indices, kind: str = "edges") -> None:
    me = getattr(ob, "data", None)
    if me is None or not hasattr(me, "edges"):
        raise OpError("bad_type", op="modifier.bevel", param="objects",
                      expect="网格物体", got=getattr(ob, "name", "?"))
    if kind == "verts":
        attribute_name, domain, count = "bevel_weight_vert", "POINT", len(me.vertices)
    elif kind == "edges":
        attribute_name, domain, count = "bevel_weight_edge", "EDGE", len(me.edges)
    else:
        raise OpError("bad_type", op="modifier.bevel", param="selectionKind",
                      expect="verts / edges", got=kind)
    idx, _single = _bl.indices(indices, count)
    attrs = me.attributes
    layer = attrs.get(attribute_name)
    if layer is None:
        layer = attrs.new(attribute_name, "FLOAT", domain)
    # Each selection pass replaces previous weights in its own domain.
    for d in layer.data:
        d.value = 0.0
    for i in idx:
        layer.data[i].value = 1.0


@op("modifier.array",
    args=(A("objects", "objects", "一个或一批物体"),
          A("count", "any", "总共几个；一批物体时可以逐个给"),
          A("offset", "any", "每个之间错开多少 [x y z]；可以逐个给")),
    opts=(O("name", "string", None, "修改器名称"),),
    returns="any", doc="阵列：复制成一排；一批物体各排各的",
    examples=("阵列 柱子 5 [2 0 0]",
              '阵列 (找物体 "柱_*") [3 6] [[1 0 0] [2 0 0]]'))
def modifier_array(objects, count, offset, name=None):  # noqa: A002
    obs = _bl.resolve_objects(objects)
    n = len(obs)
    plan = []
    for i, ob in enumerate(obs):          # R8：整批参数先验完
        c = int(_bl.per_scalar(count, n, i))
        off = list(_bl.vec3_rows(_bl.per_object(offset, n, i),
                                 op_id="modifier.array", param="offset")[0])
        if c < 1:
            raise OpError("bad_type", op="modifier.array", param="count",
                          expect=">= 1", got=str(c))
        plan.append((ob, {"count": c, "use_relative_offset": False,
                          "use_constant_offset": True,
                          "constant_offset_displace": off}))

    out = []
    for ob, settings in plan:
        mod = ob.modifiers.new(name=name or "Array", type="ARRAY")
        if mod is None:
            raise OpError("blender_error", detail="无法创建 ARRAY 修改器")
        _apply_settings(mod, settings)
        out.append(dict(_bl.obj_info(ob), modifier=mod.name))
    return _bl.shaped(objects, out)


@op("modifier.mirror",
    args=(A("objects", "objects", "一个或一批物体"),
          A("position", "any", "镜像平面上的世界坐标 [x y z]；一批物体时可以逐个给")),
    opts=(O("x", "bool", False, "沿 X 轴镜像"),
          O("y", "bool", False, "沿 Y 轴镜像"),
          O("z", "bool", False, "沿 Z 轴镜像"),
          O("name", "string", None, "修改器名称")),
    returns="any",
    doc="在指定世界坐标上建立镜像平面（内部使用隐藏 Empty）；轴用 .x / .y / .z 选择，"
        "可组合，默认 X。一批物体时每件给一个平面坐标，各用各的 Empty",
    examples=('创建立方体 1 [1 0 0] | 镜像.x [0 0 0]',
              '创建立方体 1 [0 1 0] | 镜像.y [0 0 0]',
              '创建立方体 1 [0 0 1] | 镜像.z [0 0 0]',
              '镜像.x (找物体 "柱_*") [[0 0 0] [0 0 1]]'),
    attributes_before_last=True)
def modifier_mirror(objects, position, x=False, y=False, z=False,
                    name=None):  # noqa: A002
    import bpy

    obs = _bl.resolve_objects(objects)
    n = len(obs)
    axes = [bool(x), bool(y), bool(z)]
    if not any(axes):
        axes[0] = True

    # MirrorModifier 没有可直接写入的平面坐标；它用一个参考物体的原点
    # 定义平面。建一个隐藏的 Empty，这样坐标不必通过改目标物体的原点
    # 或网格来实现。**每件一个 Empty** —— 一批物体给一批坐标时，
    # 共用一只 Empty 会让所有物体都对着同一个平面（那就不是 R9 了）。
    spots = [_bl.vec3_rows(_bl.per_object(position, n, i),
                           op_id="modifier.mirror", param="position")[0]
             for i in range(n)]

    helpers = []
    out = []
    try:
        for ob, spot in zip(obs, spots):
            helper = bpy.data.objects.new(_MIRROR_HELPER_PREFIX, None)
            _bl.scene().collection.objects.link(helper)
            helper.location = spot
            helper.empty_display_type = "PLAIN_AXES"
            helper.empty_display_size = 0.05
            helper.hide_render = True
            helper.hide_set(True)
            helpers.append(helper)

            mod = ob.modifiers.new(name=name or "Mirror", type="MIRROR")
            if mod is None:
                raise OpError("blender_error", detail="无法创建 MIRROR 修改器")
            mod.use_axis = axes
            mod.mirror_object = helper
            out.append(dict(_bl.obj_info(ob), modifier=mod.name))
    except Exception:
        # 创建过程中失败时别把悬空的隐藏 Empty 留在用户文件里。
        for helper in helpers:
            still_used = any(getattr(mod, "mirror_object", None) is helper
                             for target in bpy.data.objects
                             for mod in getattr(target, "modifiers", ()))
            if not still_used:
                bpy.data.objects.remove(helper, do_unlink=True)
        raise
    return _bl.shaped(objects, out)


@op("modifier.set",
    args=(A("objects", "objects", "物体，一个或一批"), A("name", "string", "修改器名称"),
          A("settings", "any", "要修改的属性字典；一批物体时可以逐个给")),
    opts=(), returns="any", doc="修改已存在修改器的参数",
    examples=('设置修改器 柱 "Bevel" #[宽度: 0.05]',
              '设置修改器 (找物体 "柱_*") "Bevel" [#[宽度: 0.05] #[宽度: 0.1]]'))
def modifier_set(objects, name, settings):
    obs = _bl.resolve_objects(objects)
    n = len(obs)
    rows = [_bl.per_object(settings, n, i) for i in range(n)]
    plan = []
    for ob, row in zip(obs, rows):       # R8：名字与键名都先验完，再写
        mod = _find(ob, name)
        if not isinstance(row, dict):
            raise OpError("bad_type", op="modifier.set", param="settings",
                          expect="属性字典", got=str(row))
        _apply_settings(mod, row, validate_only=True)
        plan.append((ob, mod, row))

    for _ob, mod, row in plan:
        _apply_settings(mod, row)

    return _bl.shaped(objects, [_bl.obj_info(ob) for ob, _m, _r in plan])


@op("modifier.list", args=(A("objects", "objects", "物体，一个或一批"),), opts=(),
    returns="any", doc="列出物体上的全部修改器（一个物体或一批，平铺）",
    examples=("列出修改器 柱",
              "找物体 \"灯_*\" | 列出修改器"))
def modifier_list(objects):
    # 行里带物体名，列完还能接着改：`列出修改器 柱子 | 倒角 0.01 2`
    # 一批物体时平铺成一个流，顺序 = 输入顺序（R5 / R6）。
    def one(ob, _at):
        return [dict(_info(m), object=ob.name) for m in ob.modifiers], False

    return _bl.stream_out(objects, one)


@op("modifier.remove",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("name", "string", "修改器名称（一批物体同一个名字）")),
    opts=(),
    returns="any", doc="删除一个修改器；一批物体各删各的",
    examples=('删除修改器 柱子 "Bevel"',
              '删除修改器 (找物体 "柱_*") "Bevel"'))
def modifier_remove(objects, name):
    obs = _bl.resolve_objects(objects)
    for ob in obs:                      # R8：同名修改器缺一个就一个都不动
        _find(ob, name)

    def one(ob):
        mod = _find(ob, name)
        helper = getattr(mod, "mirror_object", None)
        ob.modifiers.remove(mod)
        _cleanup_mirror_helper(helper)
        return {"object": ob.name, "removed": name}

    return _bl.shaped(objects, [one(ob) for ob in obs])


@op("modifier.apply",
    args=(A("objects", "objects", "物体，一个或一批"),),
    opts=(O("name", "string", None, "只应用这个修改器；省略则应用全部"),),
    returns="any", doc="把修改器效果烘进网格；默认应用全部修改器",
    examples=("应用修改器 柱子", '应用修改器.名称: "Bevel" 柱子',
              '应用修改器 (找物体 "柱_*")'))
def modifier_apply(objects, name=None):
    """一批物体逐个烘 —— 每个物体各自决定有没有这个修改器。

    指定了名字而某个物体上没有它，只跳过那一个（它没得可应用），
    不把整批撂下；不指定名字时，全批全部应用。
    """
    b = _bl.bpy()
    obs = _bl.resolve_objects(objects)

    def one(ob):
        names = [name] if name is not None else [m.name for m in ob.modifiers]
        applied = []
        for mod_name in names:
            mod = _find(ob, mod_name, required=(name is None))
            if mod is None:
                continue
            helper = getattr(mod, "mirror_object", None)
            try:
                ctx = b.context.copy()
                ctx["object"] = ob
                ctx["active_object"] = ob
                with b.context.temp_override(**ctx):
                    b.ops.object.modifier_apply(modifier=mod_name)
            except Exception as exc:  # noqa: BLE001
                raise OpError("blender_error", detail=f"modifier_apply: {exc}") from exc
            applied.append(mod_name)
            _cleanup_mirror_helper(helper)
        return {"object": ob.name, "applied": applied}

    return _bl.shaped(objects, [one(ob) for ob in obs])


@op("modifier.move",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("name", "string", "修改器名称"),
          A("index", "any", "目标位置（从 0 开始）；一批物体时可以逐个给")),
    opts=(),
    returns="any", doc="调整修改器在栈中的顺序",
    examples=('移动修改器 柱子 "Bevel" 0',
              '移动修改器 (找物体 "柱_*") "Bevel" [0 1]'))
def modifier_move(objects, name, index):
    b = _bl.bpy()
    obs = _bl.resolve_objects(objects)
    n = len(obs)
    spots = [int(_bl.per_scalar(index, n, i)) for i in range(n)]
    for ob in obs:                      # R8：全批都查过再动
        _find(ob, name)

    def one(ob, spot):
        try:
            ctx = b.context.copy()
            ctx["object"] = ob
            with b.context.temp_override(**ctx):
                b.ops.object.modifier_move_to_index(modifier=name, index=spot)
        except Exception as exc:  # noqa: BLE001
            raise OpError("blender_error", detail=f"modifier_move: {exc}") from exc
        # 交出物体；新的栈顺序在 obj_info 的「修改器表」里看得到
        return _bl.obj_info(ob)

    return _bl.shaped(objects, [one(ob, spot) for ob, spot in zip(obs, spots)])


def _boolean_choice(op_id, param, choices, default):
    """从互斥的中文布尔开关中取出布尔操作或求解器。"""
    selected = [(value, label) for value, enabled, label in choices if enabled]
    if len(selected) > 1:
        labels = [label for _value, _enabled, label in choices]
        raise OpError("bad_type", op=op_id, param=param,
                      expect="只能启用一个：" + " / ".join(labels),
                      got=" / ".join(label for _value, label in selected))
    return selected[0][0] if selected else default


def _boolean_solver_value(mod, requested):
    """将「快速」映射到当前 Blender 支持的快速求解器枚举。

    旧版把该选项叫 ``FAST``；Blender 5.3 使用 ``FLOAT``。拿不到 RNA 枚举
    （例如算子被别处代理）时沿用请求值即可。
    """
    try:
        supported = {item.identifier
                     for item in mod.bl_rna.properties["solver"].enum_items}
    except (AttributeError, KeyError, TypeError):
        return requested
    if requested in supported:
        return requested
    if requested == "FAST" and "FLOAT" in supported:
        return "FLOAT"
    raise OpError("bad_type", op="modifier.boolean", param="solver",
                  expect=" / ".join(sorted(supported)), got=requested)


@op("modifier.boolean",
    args=(A("objects", "objects", "被切的物体，一个或一批"),
          A("cutter", "object", "拿来切的物体")),
    opts=(O("difference", "bool", False, "差集（默认）"),
          O("intersect", "bool", False, "交集"),
          O("union", "bool", False, "并集"),
          O("exact", "bool", False, "精确求解（默认）"),
          O("fast", "bool", False, "快速求解"),
          O("apply", "bool", False, "立刻应用，不留修改器"),
          O("hide", "bool", False, "顺手把切割物体藏起来")),
    returns="any",
    doc="布尔运算：差集（默认）/ 交集 / 并集；求解器精确（默认）/ 快速",
    examples=('布尔 墙 窗洞', '找物体 "墙*" | 布尔.交集.快速.隐藏切割物体 窗洞'))
def modifier_boolean(objects, cutter, difference=False, intersect=False,
                     union=False, exact=False, fast=False,
                     apply=False, hide=False):  # noqa: A002
    op_mode = _boolean_choice("modifier.boolean", "mode", (
        ("DIFFERENCE", difference, "差集"),
        ("INTERSECT", intersect, "交集"),
        ("UNION", union, "并集")), "DIFFERENCE")
    solver_mode = _boolean_choice("modifier.boolean", "solver", (
        ("EXACT", exact, "精确"), ("FAST", fast, "快速")), "EXACT")
    obs = _bl.resolve_objects(objects)
    cut = _bl.resolve_object(cutter)
    out = []
    for ob in obs:
        if ob.name == cut.name:
            raise OpError("blender_error", detail="不能拿自己切自己")
        mod = ob.modifiers.new(name="布尔", type="BOOLEAN")
        if mod is None:
            raise OpError("blender_error", detail="建不出布尔修改器")
        mod.object = cut
        mod.operation = op_mode
        solver_value = _boolean_solver_value(mod, solver_mode)
        try:
            mod.solver = solver_value
        except Exception as exc:  # noqa: BLE001
            raise OpError("blender_error", detail=f"boolean solver: {exc}") from exc
        if apply:
            modifier_apply(ob.name, mod.name)
        out.append(dict(_bl.obj_info(ob), modifier=mod.name, cutter=cut.name,
                        mode=op_mode))
    if hide:
        cut.hide_viewport = True
        cut.hide_render = True
    return _bl.shaped(objects, out)

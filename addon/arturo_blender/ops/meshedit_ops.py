"""点 / 边 / 面 编辑。

选择集保存在插件侧（按物体名），所以脚本在物体模式下也能安全地做
"选面 → 挤出 → 内插 → 细分"这一套，不依赖 Blender 的编辑模式上下文。
每次操作后会把选择状态同步到网格元素的 select 标志，方便人工检查。
"""

from __future__ import annotations

import math
from contextlib import contextmanager

from ..core import meshkernel as mk
from ..core.registry import A, O, OpError, fuse_signs, op
from . import _bl

KINDS = ("verts", "edges", "faces", "elements")
KIND_LABELS = {"object": "物体", "verts": "点", "edges": "边",
               "faces": "面", "elements": "元素"}
_LEVEL_FLAGS = (O("verts", "bool", False, "按点层级操作"),
                O("edges", "bool", False, "按边层级操作"),
                O("faces", "bool", False, "按面层级操作"),
                O("elements", "bool", False, "按连通网格孤岛操作"))
_COMPONENT_FLAGS = _LEVEL_FLAGS[:3]


def _kind_from_flags(op_id, ob=None, *, verts=False, edges=False, faces=False,
                     elements=False, follow=False, default="object",
                     allowed=("object",) + KINDS) -> str:
    """读互斥层级属性；无属性时按该词的默认层级执行。"""
    chosen = [kind for kind, enabled in
              (("verts", verts), ("edges", edges), ("faces", faces),
               ("elements", elements)) if enabled]
    if len(chosen) > 1:
        raise OpError("bad_type", op=op_id, param="selectionKind",
                      expect="点 / 边 / 面 / 元素只能选一种",
                      got=" / ".join(KIND_LABELS[k] for k in chosen))
    kind = chosen[0] if chosen else (
        _bl.last_kind(ob.name) if follow and ob is not None else default)
    if kind not in allowed:
        supported = " / ".join(KIND_LABELS[k] for k in allowed)
        raise OpError("bad_type", op=op_id, param="selectionKind",
                      expect=supported, got=KIND_LABELS.get(kind, kind))
    return kind


def _apply_selection(ob, k, chosen):
    _bl.set_selection(ob.name, k, chosen)
    _bl.sync_selection_flags(ob)
    # 返回物体本身（外加选中数量），这样可以接着用 | 往下写
    return dict(_bl.obj_info(ob), kind=k, count=len(chosen))


def _pool(ob, k):
    verts, edges, faces = _bl.read_mesh(ob)
    pools = {"verts": len(verts), "edges": len(edges), "faces": len(faces),
             "elements": len(mk.mesh_elements(verts, edges, faces))}
    return verts, edges, faces, pools[k]


@op("mesh.selectAll", args=(A("objects", "objects", "物体或物体集"),),
    opts=_LEVEL_FLAGS + (O("cancel", "bool", False, "取消目标层级的选择"),),
    returns="any", doc="全选目标对象；加点 / 边 / 面 / 元素属性时全选对应网格层级",
    examples=("全选 板", "全选.点 板", "全选.取消.面 板"))
def mesh_select_all(objects, verts=False, edges=False, faces=False,
                    elements=False, cancel=False):
    obs = _bl.resolve_objects(objects)
    kind = _kind_from_flags("mesh.selectAll", default="object",
                            verts=verts, edges=edges, faces=faces,
                            elements=elements)
    out = []
    for ob in obs:
        if kind == "object":
            try:
                ob.select_set(not cancel)
            except Exception:  # noqa: BLE001
                setattr(ob, "_selected", not cancel)
            out.append(dict(_bl.obj_info(ob, with_mesh=False),
                            kind="object", count=0 if cancel else 1))
        else:
            _, _, _, pool = _pool(ob, kind)
            chosen = set() if cancel else set(range(pool))
            out.append(_apply_selection(ob, kind, chosen))
    return _bl.shaped(objects, out)


def mesh_select_none(object, verts=False, edges=False, faces=False):  # noqa: A002
    """内部清选区实现；公开词统一为「全选.取消」。"""
    ob = _bl.resolve_object(object)
    kind = _kind_from_flags("mesh.selectAll", ob, verts=verts,
                            edges=edges, faces=faces, default="faces",
                            allowed=("verts", "edges", "faces"))
    return _apply_selection(ob, kind, set())


@op("mesh.selectInvert", args=(A("objects", "objects", "物体或物体集"),),
    opts=_LEVEL_FLAGS, returns="any", doc="反转对象选择，或反转指定网格层级的选择",
    examples=("反选 板", "反选.面 板"))
def mesh_select_invert(objects, verts=False, edges=False, faces=False, elements=False):
    obs = _bl.resolve_objects(objects)
    kind = _kind_from_flags("mesh.selectInvert", default="object",
                            verts=verts, edges=edges, faces=faces,
                            elements=elements)
    out = []
    for ob in obs:
        if kind == "object":
            try:
                was_selected = bool(ob.select_get())
            except Exception:  # noqa: BLE001
                was_selected = bool(getattr(ob, "_selected", False))
            try:
                ob.select_set(not was_selected)
            except Exception:  # noqa: BLE001
                setattr(ob, "_selected", not was_selected)
            out.append(dict(_bl.obj_info(ob, with_mesh=False), kind="object",
                            count=0 if was_selected else 1))
            continue
        _, _, _, pool = _pool(ob, kind)
        cur = set(_bl.get_selection(ob, kind, required=False))
        out.append(_apply_selection(ob, kind, set(range(pool)) - cur))
    return _bl.shaped(objects, out)


@op("mesh.selectFacing",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("direction", "vec3", "朝哪个方向，如 [0 0 1] 是朝上；也可逐物体给")),
    opts=(O("tolerance", "number", 45.0, "角度容差（度）"),),
    returns="any", doc="按朝向选面：选出法线指着某个方向的那些面（一个物体或一批）",
    examples=("选朝向面 板 [0 0 1]", "选朝向面.容差:20 板 [1 0 0]",
              "找物体 \"板_*\" | 选朝向面 [0 0 1] | 挤出 0.2"))
def mesh_select_facing(objects, direction, tolerance=45.0):
    obs = _bl.resolve_objects(objects)

    def one(ob, at):
        verts, _, faces = _bl.read_mesh(ob)
        aim = _bl.per_object(direction, len(obs), at)
        chosen = set(mk.select_faces_by_normal(verts, faces, aim, tolerance))
        return _apply_selection(ob, "faces", chosen)

    return _bl.fan_out(objects, lambda ob: one(ob, obs.index(ob)))


def _box(ob, k, lo, hi):
    verts, edges, faces = _bl.read_mesh(ob)
    inside = set(mk.select_by_box(verts, lo, hi))
    if k == "verts":
        chosen = inside
    elif k == "faces":
        chosen = {i for i, f in enumerate(faces) if set(f) <= inside}
    else:
        chosen = {i for i, e in enumerate(edges) if set(e) <= inside}
    return _apply_selection(ob, k, chosen)


def _box_batch(objects, kind, lo, hi):
    """框选的一批版本：范围逐物体给，或一套范围广播给整批（R2）。

    范围用的是**物体局部坐标** —— 每个物体的坐标系不一样，所以默认那套
    范围对整批逐物体单独解释，而不是把整批并成一个大盒子。
    """
    obs = _bl.resolve_objects(objects)

    def one(ob, at):
        return _box(ob, kind, _bl.per_object(lo, len(obs), at),
                    _bl.per_object(hi, len(obs), at))

    return _bl.fan_out(objects, lambda ob: one(ob, obs.index(ob)))


@op("mesh.selectBoxVerts",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("min", "vec3", "盒子的一角 [x y z]；也可逐物体给"),
          A("max", "vec3", "对角 [x y z]；也可逐物体给")),
    opts=(), returns="any", doc="框选顶点：选中落在这个长方体里的点（一个物体或一批）",
    examples=("框选点 板 [-2 -2 0] [0 0 2]",))
def mesh_select_box_verts(objects, min, max):  # noqa: A002
    return _box_batch(objects, "verts", min, max)


@op("mesh.selectBoxFaces",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("min", "vec3", "盒子的一角 [x y z]；也可逐物体给"),
          A("max", "vec3", "对角 [x y z]；也可逐物体给")),
    opts=(), returns="any", doc="框选面：选中整个落在这个长方体里的面（一个物体或一批）",
    examples=("框选面 板 [-2 -2 0] [0 0 2]", "找物体 \"板_*\" | 框选面 [-2 -2 0] [0 0 2]"))
def mesh_select_box_faces(objects, min, max):  # noqa: A002
    return _box_batch(objects, "faces", min, max)


@op("mesh.selectIndices",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("indices", "block", "编号表，如 [0 3 7]；也可逐物体给 [[0] [3 7]]")),
    opts=_COMPONENT_FLAGS, returns="any",
    doc="按编号选点、边或面（一个物体或一批）；不写层级时仍按原有规则默认选面",
    examples=("按编号选 板 [0 3 7]", "按编号选.边 板 [0 3 7]",
              "按编号选 找物体 \"板_*\" @[[0] [3 7]]"))
def mesh_select_indices(objects, indices, verts=False, edges=False, faces=False):
    obs = _bl.resolve_objects(objects)

    def one(ob, at):
        k = _kind_from_flags("mesh.selectIndices", ob, verts=verts, edges=edges,
                             faces=faces, default="faces",
                             allowed=("verts", "edges", "faces"))
        _, _, _, pool = _pool(ob, k)
        mine = _bl.per_object(indices, len(obs), at)
        chosen = {_bl.clamp_index(int(i), pool) for i in mine}
        return _apply_selection(ob, k, chosen)

    return _bl.fan_out(objects, lambda ob: one(ob, obs.index(ob)))


def _boundary_keys(ob):
    """该物体上「只被一张面贴着」的边，按边表编号返回。"""
    verts, edges, faces = _bl.read_mesh(ob)
    return verts, edges, faces, mk.boundary_edges(edges, faces)


@op("mesh.selectBoundary",
    args=(A("objects", "objects", "物体，一个或一批"),),
    opts=_COMPONENT_FLAGS + (O("cancel", "bool", False, "取消这层选择"),),
    returns="any",
    doc="选择边界：把网格的开口（只被一张面贴着的边）选出来。"
        "`.点` 选边界上的点，`.面` 选挨着边界的面；默认选边。"
        "配合「断开」与「封口」用：断开之后先看看断口在哪，再补上",
    examples=("选择边界 块", "选择边界.点 块", "断开.面 块 | 选择边界.面 块"))
def mesh_select_boundary(objects, verts=False, edges=False, faces=False, cancel=False):
    kind = _kind_from_flags("mesh.selectBoundary", default="edges", verts=verts,
                            edges=edges, faces=faces,
                            allowed=("verts", "edges", "faces"))
    obs = _bl.resolve_objects(objects)
    out = []
    for ob in obs:
        v3, e3, f3, boundary = _boundary_keys(ob)
        if cancel:
            chosen = []
        elif kind == "edges":
            chosen = boundary
        elif kind == "verts":
            chosen = sorted({int(v) for i in boundary for v in e3[i][:2]})
        else:
            keys = {tuple(sorted((int(e3[i][0]), int(e3[i][1])))) for i in boundary}
            chosen = []
            for fi, f in enumerate(f3):
                m = len(f)
                if any(tuple(sorted((int(f[k]), int(f[(k + 1) % m])))) in keys
                       for k in range(m)):
                    chosen.append(fi)
        out.append(_apply_selection(ob, kind, chosen))
    return _bl.shaped(objects, out)


def _view3d_override(context):
    window = getattr(context, "window", None)
    if window is None:
        windows = list(getattr(getattr(context, "window_manager", None), "windows", []))
        window = windows[0] if windows else None
    screen = getattr(window, "screen", None) if window is not None else None
    if screen is None:
        return None
    for area in screen.areas:
        if area.type != "VIEW_3D":
            continue
        region = next((region for region in area.regions if region.type == "WINDOW"), None)
        if region is not None:
            return window, area, region
    return None


def _component_selection_snapshot(bm):
    return {
        "verts": {int(item.index) for item in bm.verts if item.select},
        "edges": {int(item.index) for item in bm.edges if item.select},
        "faces": {int(item.index) for item in bm.faces if item.select},
    }


def _restore_component_selection(ob, mesh, selection, select_mode) -> None:
    """Restore an interrupted Edit Mode selection after a failed native call."""
    import bmesh  # noqa: PLC0415

    try:
        _bl.bpy().context.tool_settings.mesh_select_mode = select_mode
        bm = bmesh.from_edit_mesh(mesh)
        for sequence in (bm.verts, bm.edges, bm.faces):
            sequence.ensure_lookup_table()
            sequence.index_update()
        for kind, sequence in (("verts", bm.verts), ("edges", bm.edges),
                               ("faces", bm.faces)):
            selected = selection.get(kind, set())
            for element in sequence:
                element.select_set(element.index in selected)
        bm.select_flush_mode()
        bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
    except Exception:  # noqa: BLE001
        pass


def _component_walk_batch(objects, indices, *, op_id: str, native_operator: str,
                          label: str, verts=False, edges=False, faces=False):
    """原生环选 / 并排选的批量入口。

    Blender 的 `loop_select` / `edgering_select` 是**算子**：它一次只认一个活动物体，
    会临时进编辑模式、切选择模式、再退回（`_select_native_component_walk` 里那一长段
    就是在收拾现场）。所以批量只能逐个来 —— 但每个物体的选区、种子编号、
    进出编辑模式都各管各的，不会串味（R9）。
    """
    obs = _bl.resolve_objects(objects)

    def one(ob, at):
        return _select_native_component_walk(
            ob, _bl.per_object(indices, len(obs), at), op_id=op_id,
            native_operator=native_operator, label=label,
            verts=verts, edges=edges, faces=faces)

    return _bl.fan_out(objects, lambda ob: one(ob, obs.index(ob)))


def _select_native_component_walk(object, indices, *, op_id: str,
                                  native_operator: str, label: str,
                                  verts=False, edges=False, faces=False):
    """Run Blender's native edge-ring or edge-loop operator for a component mode."""
    import bmesh  # noqa: PLC0415

    ob = _bl.resolve_object(object)
    kind = _kind_from_flags(op_id, ob, verts=verts, edges=edges,
                            faces=faces, default="edges",
                            allowed=("verts", "edges", "faces"))
    b = _bl.bpy()
    context = b.context
    me = _bl.mesh_of(ob)
    was_edit = getattr(ob, "mode", "OBJECT") == "EDIT"
    view_layer = context.view_layer
    original_active = view_layer.objects.active
    original_select_mode = tuple(context.tool_settings.mesh_select_mode)
    original_objects = list(view_layer.objects)
    original_object_selection = {
        item.name: bool(item.select_get()) for item in original_objects
    }
    original_components = None
    mode_entered = False
    completed = False
    chosen = []

    try:
        if not was_edit:
            for item in original_objects:
                item.select_set(False)
            ob.select_set(True)
            view_layer.objects.active = ob
            b.ops.object.mode_set(mode="EDIT")
            mode_entered = True
        else:
            view_layer.objects.active = ob

        bm = bmesh.from_edit_mesh(me)
        for sequence in (bm.verts, bm.edges, bm.faces):
            sequence.ensure_lookup_table()
            sequence.index_update()
        original_components = _component_selection_snapshot(bm)

        mode_name = {"verts": "VERT", "edges": "EDGE", "faces": "FACE"}[kind]
        b.ops.mesh.select_mode(type=mode_name, use_extend=False)
        bm = bmesh.from_edit_mesh(me)
        for sequence in (bm.verts, bm.edges, bm.faces):
            sequence.ensure_lookup_table()
            sequence.index_update()

        sequence = {"verts": bm.verts, "edges": bm.edges,
                    "faces": bm.faces}[kind]
        picked, _single = _bl.indices(indices, len(sequence))
        picked = sorted(set(picked))
        if not picked:
            raise OpError("bad_type", op=op_id, param="indices",
                          expect="至少一个有效种子编号",
                          got="空编号表")

        picked_set = set(picked)
        seed_pairs = []
        if kind == "edges":
            seed_pairs = [(index, None) for index in picked]
        elif kind == "verts":
            if len(picked) == 1:
                vertex_index = picked[0]
                incident = sorted(bm.verts[vertex_index].link_edges,
                                  key=lambda edge: edge.index)
                if not incident:
                    raise OpError("bad_type", op=op_id, param="indices",
                                  expect="种子点至少连接一条网格边",
                                  got=repr(picked))
                # One vertex has several possible directions. Use its lowest
                # numbered incident edge as the deterministic native seed.
                seed_pairs = [(int(incident[0].index), vertex_index)]
            else:
                participating = set()
                for edge in bm.edges:
                    endpoints = sorted(int(vertex.index) for vertex in edge.verts)
                    if all(index in picked_set for index in endpoints):
                        seed_pairs.append((int(edge.index), endpoints[0]))
                        participating.update(endpoints)
                if not seed_pairs or participating != picked_set:
                    raise OpError("bad_type", op=op_id, param="indices",
                                  expect="多个种子点需成对连接为边",
                                  got=repr(picked))
        elif len(picked) == 1:
            face_index = picked[0]
            incident = sorted(bm.faces[face_index].edges,
                              key=lambda edge: edge.index)
            if not incident:
                raise OpError("bad_type", op=op_id, param="indices",
                              expect="种子面至少包含一条网格边",
                              got=repr(picked))
            edge = incident[0]
            if len(edge.link_faces) > 2:
                raise OpError("bad_type", op=op_id, param="indices",
                              expect="种子边为流形边（最多连接两个面）",
                              got=f"边 {edge.index} 连接 {len(edge.link_faces)} 个面")
            # A lone face also needs a direction; pick its lowest numbered
            # boundary edge, then let Blender calculate the native face loop.
            seed_pairs = [(int(edge.index), face_index)]
        else:
            participating = set()
            for edge in bm.edges:
                linked = sorted(int(face.index) for face in edge.link_faces
                                if face.index in picked_set)
                if len(linked) < 2:
                    continue
                if len(edge.link_faces) > 2:
                    raise OpError("bad_type", op=op_id, param="indices",
                                  expect="共享种子边为流形边（最多连接两个面）",
                                  got=f"边 {edge.index} 连接 {len(edge.link_faces)} 个面")
                seed_pairs.append((int(edge.index), linked[0]))
                participating.update(linked)
            if not seed_pairs or participating != picked_set:
                raise OpError("bad_type", op=op_id, param="indices",
                              expect="多个种子面需成对共享一条边",
                              got=repr(picked))

        native_context = _view3d_override(context)
        if native_context is None:
            raise OpError("blender_error",
                          detail=f"{label}需要 Blender 中可用的 3D 视图区域")

        edit_objects = list(getattr(context, "objects_in_mode", []) or [])
        try:
            object_index = edit_objects.index(ob)
        except ValueError:
            object_index = 0

        # Clear old component flags before asking Blender to calculate the walk.
        # The plugin only maps seed indices; the native operator determines all
        # continuation through the mesh topology.
        for sequence_to_clear in (bm.verts, bm.edges, bm.faces):
            for element in sequence_to_clear:
                element.select_set(False)
        bm.select_history.clear()
        bmesh.update_edit_mesh(me, loop_triangles=False, destructive=False)

        window, area, region = native_context
        native_select = getattr(b.ops.mesh, native_operator)
        with context.temp_override(window=window, area=area, region=region):
            for position, (edge_index, component_index) in enumerate(seed_pairs):
                kwargs = {
                    "object_index": object_index,
                    "edge_index": edge_index,
                    "extend": position > 0,
                    "deselect": False,
                    "toggle": False,
                }
                if kind == "verts":
                    kwargs["vert_index"] = component_index
                elif kind == "faces":
                    kwargs["face_index"] = component_index
                result = native_select(**kwargs)
                if "FINISHED" not in result:
                    raise RuntimeError(f"Blender {native_operator} did not finish")

        bm = bmesh.from_edit_mesh(me)
        sequence = {"verts": bm.verts, "edges": bm.edges,
                    "faces": bm.faces}[kind]
        sequence.ensure_lookup_table()
        sequence.index_update()
        chosen = sorted(int(element.index) for element in sequence if element.select)
        if not set(picked).issubset(chosen):
            raise OpError("bad_type", op=op_id, param="indices",
                          expect=f"原生{label}结果包含全部种子编号",
                          got=f"种子 {picked}，结果 {chosen}")
        if not chosen:
            raise OpError("bad_type", op=op_id, param="indices",
                          expect=f"能形成有效的{label}", got=repr(picked))
        bmesh.update_edit_mesh(me, loop_triangles=False, destructive=False)
        completed = True
    except OpError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise OpError("blender_error", detail=f"{ob.name} {label}失败：{exc}") from exc
    finally:
        if not completed and original_components is not None \
                and getattr(ob, "mode", "OBJECT") == "EDIT":
            _restore_component_selection(ob, me, original_components,
                                         original_select_mode)
        if mode_entered and getattr(ob, "mode", "OBJECT") == "EDIT":
            try:
                b.ops.object.mode_set(mode="OBJECT")
            except Exception:  # noqa: BLE001
                pass
        if not was_edit:
            for item in original_objects:
                try:
                    item.select_set(original_object_selection.get(item.name, False))
                except Exception:  # noqa: BLE001
                    pass
            try:
                view_layer.objects.active = original_active
                context.tool_settings.mesh_select_mode = original_select_mode
            except Exception:  # noqa: BLE001
                pass
        elif original_active is not ob:
            try:
                view_layer.objects.active = original_active
            except Exception:  # noqa: BLE001
                pass

    _bl.set_selection(ob.name, kind, chosen)
    if not was_edit:
        _bl.sync_selection_flags(ob)
    return dict(_bl.obj_info(ob), kind=kind, count=len(chosen))


@op("mesh.selectRing",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("indices", "any", "单个或多个同层级的顶点、边或面种子编号；也可逐物体给")),
    opts=_COMPONENT_FLAGS, returns="any",
    doc="使用 Blender 原生 edgering_select 选取与种子边平行、沿垂直面行方向并排扩展的边环。可给单个或多个编号；单个点 / 面用编号最小的相邻边确定方向，多个点 / 面种子需边相邻",
    examples=('并排选择.边 "机身" 6',
              '并排选择.点 "机身" 8',
              '并排选择.面 "机身" 5'))
def mesh_select_ring(objects, indices, verts=False, edges=False, faces=False):
    """Select Blender's native edge ring (parallel edges/faces)."""
    return _component_walk_batch(
        objects, indices, op_id="mesh.selectRing", native_operator="edgering_select",
        label="并排选择", verts=verts, edges=edges, faces=faces)


@op("mesh.selectLoop",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("indices", "any", "单个或多个同层级的顶点、边或面种子编号；也可逐物体给")),
    opts=_COMPONENT_FLAGS, returns="any",
    doc="使用 Blender 原生 loop_select 沿走线方向选取循环点、边或面。可给单个或多个编号；单个点 / 面用编号最小的相邻边确定方向，多个点 / 面种子需边相邻",
    examples=('环状选择.边 "机身" 6',
              '环状选择.点 "机身" 8',
              '环状选择.面 "机身" 5'))
def mesh_select_loop(objects, indices, verts=False, edges=False, faces=False):
    """Select Blender's native edge loop in vertex, edge or face mode."""
    return _component_walk_batch(
        objects, indices, op_id="mesh.selectLoop", native_operator="loop_select",
        label="环状选择", verts=verts, edges=edges, faces=faces)


@op("mesh.selected", args=(A("objects", "objects", "物体，一个或一批"),),
    opts=_LEVEL_FLAGS, returns="any",
    doc="读取指定网格层级的当前选择（一个物体或一批）；未指定时沿用上次的网格选择",
    examples=("当前选区.点 板",
              "找物体 \"灯_*\" | 当前选区"),
    )
def mesh_selected(objects, verts=False, edges=False, faces=False,
                  elements=False):
    def one(ob):
        kind = _kind_from_flags("mesh.selected", ob, verts=verts, edges=edges,
                                faces=faces, elements=elements, follow=True,
                                default="faces", allowed=KINDS)
        selected = _bl.get_selection(ob, kind, required=False)
        return {"name": ob.name, "kind": kind, "count": len(selected),
                "indices": selected}

    if isinstance(objects, (list, tuple)) and not objects:
        return []
    return _bl.fan_out(objects, one)


def _selection_groups(ob, kind: str):
    """Return selected component groups as lists of vertex indices."""
    verts, edges, faces = _bl.read_mesh(ob)
    selected = _bl.get_selection(ob, kind)
    if kind == "verts":
        groups = [[_bl.clamp_index(i, len(verts))] for i in selected]
    elif kind == "edges":
        groups = [list(edges[_bl.clamp_index(i, len(edges))]) for i in selected]
    elif kind == "faces":
        groups = [list(faces[_bl.clamp_index(i, len(faces))]) for i in selected]
    elif kind == "elements":
        elements = mk.mesh_elements(verts, edges, faces)
        groups = [list(elements[_bl.clamp_index(i, len(elements))]["verts"])
                  for i in selected]
    else:
        raise OpError("bad_type", param="selectionKind",
                      expect="点 / 边 / 面 / 元素", got=KIND_LABELS.get(kind, kind))
    if not groups:
        raise OpError("no_selection", name=ob.name)
    return verts, edges, faces, groups


def _vec3(value, *, op_id: str, param: str) -> tuple[float, float, float]:
    value = fuse_signs(value)
    if (not isinstance(value, (list, tuple)) or len(value) != 3
            or not all(isinstance(c, (int, float)) and not isinstance(c, bool)
                       for c in value)):
        raise OpError("bad_type", op=op_id, param=param,
                      expect="三维坐标 [x y z]", got=str(value))
    return tuple(float(c) for c in value)


def _position_rows(value, *, op_id: str, param: str = "position"):
    """Accept a single xyz vector or a list of xyz vectors."""
    value = fuse_signs(value)
    if isinstance(value, (list, tuple)) and len(value) == 3 \
            and all(isinstance(c, (int, float)) and not isinstance(c, bool)
                    for c in value):
        return [_vec3(value, op_id=op_id, param=param)], True
    if isinstance(value, (list, tuple)):
        try:
            rows = [_vec3(row, op_id=op_id, param=param) for row in value]
        except OpError:
            raise
        if rows:
            return rows, False
    raise OpError("bad_type", op=op_id, param=param,
                  expect="[x y z] 或一组 [x y z] 坐标", got=str(value))


def _position_count_error(op_id: str, param: str, expected: int, got: int):
    raise OpError("bad_type", op=op_id, param=param,
                  expect=f"{expected} 组坐标（逐项对应）", got=f"{got} 组")


def _space_from_flags(op_id: str, local, world) -> str:
    if local and world:
        raise OpError("bad_type", op=op_id, param="space",
                      expect="局部 / 世界只能选一个",
                      got="局部 + 世界")
    return "LOCAL" if local else "WORLD"


def _fallback_local_to_world(ob, point):
    """Fake-bpy fallback; the real path uses matrix_world directly."""
    value = tuple(float(c) for c in point)
    chain, seen = [], set()
    cur = ob
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        chain.append(cur)
        cur = getattr(cur, "parent", None)
    for node in chain:
        scale = getattr(node, "scale", (1.0, 1.0, 1.0))
        value = tuple(value[i] * float(scale[i]) for i in range(3))
        euler = getattr(node, "rotation_euler", (0.0, 0.0, 0.0))
        degrees = tuple(math.degrees(float(c)) for c in euler)
        value = mk.rotate_euler_point(value, (0.0, 0.0, 0.0), degrees)
        location = getattr(node, "location", (0.0, 0.0, 0.0))
        value = tuple(value[i] + float(location[i]) for i in range(3))
    return value


def _fallback_world_to_local(ob, point):
    value = tuple(float(c) for c in point)
    chain, seen = [], set()
    cur = ob
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        chain.append(cur)
        cur = getattr(cur, "parent", None)
    for node in reversed(chain):
        location = getattr(node, "location", (0.0, 0.0, 0.0))
        value = tuple(value[i] - float(location[i]) for i in range(3))
        euler = getattr(node, "rotation_euler", (0.0, 0.0, 0.0))
        for axis, angle in reversed(tuple(zip(((1, 0, 0), (0, 1, 0), (0, 0, 1)), euler))):
            value = mk.rotate_point(value, (0.0, 0.0, 0.0), axis,
                                    -math.degrees(float(angle)))
        scale = getattr(node, "scale", (1.0, 1.0, 1.0))
        value = tuple(value[i] / float(scale[i]) if abs(float(scale[i])) > 1e-12
                      else 0.0 for i in range(3))
    return value


def _local_to_world(ob, point):
    try:
        from mathutils import Vector  # noqa: PLC0415
        result = ob.matrix_world @ Vector(point)
        return tuple(float(c) for c in result)
    except Exception:  # noqa: BLE001 —— fake bpy has no full Matrix API
        return _fallback_local_to_world(ob, point)


def _world_to_local(ob, point):
    try:
        from mathutils import Vector  # noqa: PLC0415
        result = ob.matrix_world.inverted() @ Vector(point)
        return tuple(float(c) for c in result)
    except Exception:  # noqa: BLE001 —— fake bpy has no full Matrix API
        return _fallback_world_to_local(ob, point)


def _local_points_to_work(ob, verts, space: str):
    if space == "LOCAL":
        return [tuple(float(c) for c in v) for v in verts]
    return [_local_to_world(ob, v) for v in verts]


def _write_work_points(ob, verts, work_points, indices, space: str):
    for i in indices:
        point = work_points[i]
        verts[i] = list(point if space == "LOCAL" else _world_to_local(ob, point))


def _set_object_world_position(ob, point):
    point = tuple(float(c) for c in point)
    try:
        import bpy  # noqa: PLC0415
        from mathutils import Vector  # noqa: PLC0415
        # 批内父物体先动过的话，这个子的 matrix_world 还是旧的 —— 强制刷。
        _bl.sync(force=getattr(ob, "parent", None) is not None)
        matrix = ob.matrix_world.copy()
        matrix.translation = Vector(point)
        ob.matrix_world = matrix
        _bl.sync()
    except Exception:  # noqa: BLE001 —— fake bpy / objects without writable matrices
        parent = getattr(ob, "parent", None)
        ob.location = (tuple(point) if parent is None
                       else _fallback_world_to_local(parent, point))


def _object_world_location(ob):
    # 创建/刚变换对象后，Blender 的 matrix_world 可能还停留在上一轮依赖图；
    # 先刷新再读，否则增量移动会把旧的零点当作当前位置。
    # 批内逐项不再重复刷（O(N²)），只有挂了父物体的才强制刷。
    _bl.sync(force=getattr(ob, "parent", None) is not None)
    return tuple(float(c) for c in _bl._world_xyz(ob))


def _rotation_chain(ob, vector, inverse=False):
    """Rotate a direction through object/parent Euler frames, without scale."""
    value = tuple(float(c) for c in vector)
    chain, seen = [], set()
    cur = ob
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        chain.append(cur)
        cur = getattr(cur, "parent", None)
    nodes = reversed(chain) if inverse else chain
    axes = ((1, 0, 0), (0, 1, 0), (0, 0, 1))
    for node in nodes:
        euler = tuple(float(c) for c in getattr(node, "rotation_euler", (0, 0, 0)))
        order = reversed(tuple(zip(axes, euler))) if inverse else zip(axes, euler)
        for axis, angle in order:
            value = mk.rotate_point(value, (0, 0, 0), axis,
                                    -math.degrees(angle) if inverse
                                    else math.degrees(angle))
    return value


def _object_local_direction_to_world(ob, direction):
    try:
        from mathutils import Vector  # noqa: PLC0415
        return tuple(float(c) for c in
                     (ob.matrix_world.to_quaternion() @ Vector(direction)))
    except Exception:  # noqa: BLE001 —— fake bpy matrix has no quaternion API
        return _rotation_chain(ob, direction)


def _set_object_scale(ob, factor, incremental: bool, space: str):
    factor = tuple(float(c) for c in factor)
    if space == "LOCAL":
        current = tuple(float(c) for c in ob.scale)
        ob.scale = tuple(current[i] * factor[i] if incremental else factor[i]
                         for i in range(3))
        return
    try:
        from mathutils import Matrix  # noqa: PLC0415
        _bl.sync(force=getattr(ob, "parent", None) is not None)
        location, rotation, current = ob.matrix_world.decompose()
        scale = tuple(float(current[i]) * factor[i] if incremental else factor[i]
                      for i in range(3))
        ob.matrix_world = Matrix.LocRotScale(location, rotation, scale)
        _bl.sync()
    except Exception:  # noqa: BLE001 —— fake bpy fallback
        current = tuple(float(c) for c in ob.scale)
        ob.scale = tuple(current[i] * factor[i] if incremental else factor[i]
                         for i in range(3))


def _set_object_rotation(ob, rotation, incremental: bool, space: str):
    angles = tuple(float(c) for c in rotation)
    try:
        from mathutils import Euler, Matrix  # noqa: PLC0415
        _bl.sync(force=getattr(ob, "parent", None) is not None)
        location, current_rotation, scale = ob.matrix_world.decompose()
        delta = Euler(tuple(math.radians(c) for c in angles), "XYZ").to_quaternion()
        if space == "LOCAL" and not incremental:
            # 绝对局部角直接写进对象自身的旋转通道。
            ob.rotation_euler = tuple(math.radians(c) for c in angles)
            _bl.sync()
        else:
            if incremental:
                new_rotation = (current_rotation @ delta if space == "LOCAL"
                                else delta @ current_rotation)
            else:
                new_rotation = delta
            ob.matrix_world = Matrix.LocRotScale(location, new_rotation, scale)
            _bl.sync()
    except Exception:  # noqa: BLE001 —— fake bpy fallback
        radians = tuple(math.radians(c) for c in angles)
        current = tuple(float(c) for c in ob.rotation_euler)
        ob.rotation_euler = (tuple(current[i] + radians[i] for i in range(3))
                             if incremental else radians)


def _component_center(points, indices):
    return mk.centroid([points[i] for i in sorted(set(indices))])


def _apply_group_deltas(points, groups, deltas):
    """Apply requested per-component translations, averaging shared vertices."""
    total: dict[int, list[float]] = {}
    counts: dict[int, int] = {}
    for group, delta in zip(groups, deltas):
        for vi in set(group):
            row = total.setdefault(vi, [0.0, 0.0, 0.0])
            for axis in range(3):
                row[axis] += float(delta[axis])
            counts[vi] = counts.get(vi, 0) + 1
    for vi, delta in total.items():
        points[vi] = tuple(points[vi][axis] + delta[axis] / counts[vi]
                           for axis in range(3))
    return set(total)


def _apply_component_move(ob, kind, position_rows, is_single, incremental,
                          space, op_id):
    verts, edges, faces, groups = _selection_groups(ob, kind)
    points = _local_points_to_work(ob, verts, space)
    if is_single:
        targets = [position_rows[0]] * len(groups)
    else:
        if len(position_rows) != len(groups):
            _position_count_error(op_id, "position", len(groups), len(position_rows))
        targets = position_rows

    deltas = []
    for group, target in zip(groups, targets):
        if incremental:
            deltas.append(target)
        else:
            component_center = _component_center(points, group)
            deltas.append(tuple(target[i] - component_center[i] for i in range(3)))
    changed = _apply_group_deltas(points, groups, deltas)
    _write_work_points(ob, verts, points, changed, space)
    _bl.write_mesh(ob, verts, edges, faces)
    _bl.sync_selection_flags(ob)
    return dict(_bl.obj_info(ob), moved=len(changed))


@op("mesh.move",
    args=(A("objects", "objects", "物体或物体集"),
          A("position", "positions", "默认位移增量 [x y z]；.位置 下为目标坐标，或与选中点 / 边 / 面 / 元素逐项对应的坐标表")),
    opts=_LEVEL_FLAGS + (O("increment", "bool", True,
                            "默认按位移增量解释坐标；也可显式写 .增量"),
                         O("absolute", "bool", False,
                           "把坐标解释为目标位置；.位置会覆盖默认增量模式"),
                         O("local", "bool", False, "按物体局部坐标解释")),
    returns="any", doc="默认把坐标作为位移增量加到物体或选中组件的当前位置；.位置显式设定目标坐标并覆盖默认增量。点 / 边 / 面 / 元素属性指定网格层级；边 / 面按各自中心定位，.局部按物体局部坐标解释",
    examples=('按编号选.点 "板" [0 1] | 移动.点 [0 0 0.1]',
              '按编号选.点 "板" [0 1] | 移动.点.位置 [[0 0 1] [1 0 1]]',
              '按编号选.面 "板" [0] | 移动.面.局部 [0 0 0.2]'))
def mesh_move(objects, position, verts=False, edges=False, faces=False,
              elements=False, increment=True, absolute=False, local=False):
    space = "LOCAL" if local else "WORLD"
    incremental = bool(increment) and not bool(absolute)
    pos_rows, is_single = _position_rows(position, op_id="mesh.move")
    kind = _kind_from_flags("mesh.move", default="object", verts=verts,
                            edges=edges, faces=faces, elements=elements)
    obs = _bl.resolve_objects(objects)
    if kind == "object":
        if is_single:
            targets = [pos_rows[0]] * len(obs)
        else:
            if len(pos_rows) != len(obs):
                _position_count_error("mesh.move", "position", len(obs), len(pos_rows))
            targets = pos_rows
        out = []
        with _bl.batch_sync():
            for ob, target in zip(obs, targets):
                if incremental:
                    delta = (target if space == "WORLD"
                             else _object_local_direction_to_world(ob, target))
                    current = _object_world_location(ob)
                    _set_object_world_position(ob, tuple(current[i] + delta[i]
                                                         for i in range(3)))
                elif space == "LOCAL":
                    ob.location = tuple(target)
                else:
                    _set_object_world_position(ob, target)
                out.append(dict(_bl.obj_info(ob, with_mesh=False), moved=1))
        return _bl.shaped(objects, out)

    total_groups = sum(len(_selection_groups(ob, kind)[3]) for ob in obs)
    if not is_single and len(pos_rows) != total_groups:
        _position_count_error("mesh.move", "position", total_groups, len(pos_rows))

    out, cursor = [], 0
    for ob in obs:
        count = len(_selection_groups(ob, kind)[3])
        if is_single:
            rows, one = pos_rows, True
        else:
            rows, one = pos_rows[cursor:cursor + count], False
            cursor += count
        out.append(_apply_component_move(ob, kind, rows, one, incremental,
                                         space, "mesh.move"))
    return _bl.shaped(objects, out)


def _rotation_angles(rotation):
    """三轴欧拉角（度），统一用于物体和网格层级。"""
    return _vec3(rotation, op_id="mesh.rotate", param="rotation")


def _component_rotate_or_scale(ob, kind, values, space, center, op_id,
                               scale=False):
    verts, edges, faces, groups = _selection_groups(ob, kind)
    indices = sorted({vi for group in groups for vi in group})
    points = _local_points_to_work(ob, verts, space)
    pivot = (tuple(center) if center is not None
             else mk.centroid([points[i] for i in indices]))
    if scale:
        factors = tuple(float(c) for c in values)
        for vi in indices:
            p = points[vi]
            points[vi] = tuple(pivot[i] + (p[i] - pivot[i]) * factors[i]
                               for i in range(3))
        changed = indices
    else:
        angles = tuple(float(c) for c in values)
        for vi in indices:
            points[vi] = mk.rotate_euler_point(points[vi], pivot, angles)
        changed = indices
    _write_work_points(ob, verts, points, changed, space)
    _bl.write_mesh(ob, verts, edges, faces)
    _bl.sync_selection_flags(ob)
    result = dict(_bl.obj_info(ob))
    result["scaled" if scale else "rotated"] = len(changed)
    return result


@op("mesh.scale",
    args=(A("objects", "objects", "物体或物体集"),
          A("factor", "any", "缩放倍数 [x y z]；一批物体时可以逐个给")),
    opts=_LEVEL_FLAGS + (O("increment", "bool", False, "物体层级在当前缩放上相乘"),
                         O("local", "bool", False, "按物体局部坐标轴缩放")),
    returns="any", doc="默认缩放物体或物体集合；点 / 边 / 面 / 元素属性指定网格层级。物体层级的 .增量在当前缩放上相乘；组件围绕当前选区中心缩放，.局部按物体局部轴",
    examples=("全选.面 板 | 缩放.面 [1.1 1.1 1]",
              "缩放.增量 柱子 [1.1 1.1 1.1]",
              '缩放 (找物体 "柱_*") [[1 1 2] [2 2 3]]'))
def mesh_scale(objects, factor, verts=False, edges=False, faces=False,
               elements=False, increment=False, local=False):
    space = "LOCAL" if local else "WORLD"
    kind = _kind_from_flags("mesh.scale", default="object", verts=verts,
                            edges=edges, faces=faces, elements=elements)
    obs = _bl.resolve_objects(objects)
    n = len(obs)
    scales = [_vec3(_bl.per_object(factor, n, i), op_id="mesh.scale", param="factor")
              for i in range(n)]
    out = []
    if kind == "object":
        with _bl.batch_sync():
            for ob, values in zip(obs, scales):
                _set_object_scale(ob, values, increment, space)
                out.append(dict(_bl.obj_info(ob, with_mesh=False), scaled=1))
    else:
        for ob, values in zip(obs, scales):
            out.append(_component_rotate_or_scale(ob, kind, values, space, None,
                                                   "mesh.scale", scale=True))
    return _bl.shaped(objects, out)


@op("mesh.rotate",
    args=(A("objects", "objects", "物体或物体集"),
          A("rotation", "any", "欧拉角（度）[x y z]；一批物体时可以逐个给")),
    opts=_LEVEL_FLAGS + (O("increment", "bool", False, "物体层级在当前旋转上叠加"),
                         O("local", "bool", False, "按物体局部坐标轴旋转")),
    returns="any", doc="默认旋转物体或物体集合；点 / 边 / 面 / 元素属性指定网格层级，角度为 XYZ 欧拉角（度）。物体层级的 .增量叠加当前旋转；组件围绕选区中心旋转，.局部按物体局部坐标解释",
    examples=("旋转.增量.局部 柱子 [0 0 15]",
              "按编号选.面 板 [0] | 旋转.面 [0 0 30]",
              '旋转 (找物体 "灯_*") [[0 0 15] [0 0 30]]'))
def mesh_rotate(objects, rotation, verts=False, edges=False, faces=False,
                elements=False, increment=False, local=False):
    space = "LOCAL" if local else "WORLD"
    kind = _kind_from_flags("mesh.rotate", default="object", verts=verts,
                            edges=edges, faces=faces, elements=elements)
    obs = _bl.resolve_objects(objects)
    n = len(obs)
    angles_of = [_rotation_angles(_bl.per_object(rotation, n, i)) for i in range(n)]  # R8 先验
    out = []
    if kind == "object":
        with _bl.batch_sync():
            for ob, angles in zip(obs, angles_of):
                _set_object_rotation(ob, angles, increment, space)
                out.append(dict(_bl.obj_info(ob, with_mesh=False), rotated=1))
    else:
        for ob, angles in zip(obs, angles_of):
            out.append(_component_rotate_or_scale(ob, kind, angles, space, None,
                                                   "mesh.rotate", scale=False))
    return _bl.shaped(objects, out)


@op("mesh.extrude",
    args=(A("objects", "objects", "物体或物体集"),
          A("offset", "number", "挤出距离")),
    opts=_COMPONENT_FLAGS + (O("direction", "vec3", None, "指定挤出方向；默认按点 / 边 / 面法线"),
                             O("keepSelection", "bool", True, "选择新生成的几何")),
    returns="any", doc="挤出选中的点、边或面；可直接接收「选中的」返回的网格编号，编辑模式下会临时切换模式并在完成后恢复；不写层级时默认挤出面",
    examples=('选中的.面 "板" | 挤出.面 0.5',
              "按编号选.点 板 [0] | 挤出.点 0.5",
              "按编号选.边 板 [0] | 挤出.边.方向:[0 0 1] 0.5"))
def mesh_extrude(objects, offset, verts=False, edges=False, faces=False,
                 direction=None, keepSelection=True):  # noqa: N803
    kind = _kind_from_flags("mesh.extrude", default="faces", verts=verts,
                            edges=edges, faces=faces,
                            allowed=("verts", "edges", "faces"))
    forced_direction = (_vec3(direction, op_id="mesh.extrude", param="direction")
                        if direction is not None else None)
    if forced_direction is not None and mk.length(forced_direction) < 1e-12:
        raise OpError("bad_type", op="mesh.extrude", param="direction",
                      expect="非零三维方向", got=str(forced_direction))

    def one(ob):
        verts_, edges_, faces_ = _bl.read_mesh(ob)
        selected = _bl.get_selection(ob, kind)
        before = (len(verts_), len(edges_), len(faces_))
        prov: dict = {}
        if kind == "faces":
            verts_, faces_, new_selection = mk.extrude_faces(
                verts_, faces_, selected, float(offset), forced_direction,
                prov=prov)
            _bl.write_mesh(ob, verts_, edges_, faces_, prov=prov)
            new_edges = _bl.read_mesh(ob)[1]
        elif kind == "verts":
            verts_, edges_, faces_, new_selection = mk.extrude_verts(
                verts_, edges_, faces_, selected, float(offset), forced_direction,
                prov=prov)
            _bl.write_mesh(ob, verts_, edges_, faces_, prov=prov)
            new_edges = _bl.read_mesh(ob)[1]
        else:
            verts_, edges_, faces_, top_keys = mk.extrude_edges(
                verts_, edges_, faces_, selected, float(offset), forced_direction,
                prov=prov)
            _bl.write_mesh(ob, verts_, edges_, faces_, prov=prov)
            new_edges = _bl.read_mesh(ob)[1]
            edge_index = {tuple(sorted(edge)): i for i, edge in enumerate(new_edges)}
            new_selection = [edge_index[tuple(sorted(edge))] for edge in top_keys]

        selection_after = _bl.set_selection(
            ob.name, kind, new_selection if keepSelection else [])
        _bl.sync_selection_flags(ob)
        after = (len(verts_), len(new_edges), len(faces_))
        return dict(_bl.obj_info(ob), kind=kind, count=len(selection_after),
                    indices=selection_after, extruded=len(selected),
                    addedVerts=after[0] - before[0],
                    addedEdges=after[1] - before[1],
                    addedFaces=after[2] - before[2])

    # Mesh.from_pydata cannot rebuild topology while the data is in Edit Mode.
    # Resolve selection payloads first, then switch modes so the BMesh is flushed
    # to Mesh, rebuild safely, and restore the user's previous editing mode.
    obs = _bl.resolve_objects(objects)
    b = _bl.bpy()
    context = b.context
    view_layer_objects = context.view_layer.objects
    active_before = view_layer_objects.active
    edit_obs = [ob for ob in obs if getattr(ob, "mode", "") == "EDIT"]
    restore_edit_mode = bool(edit_obs)
    edit_active = (active_before if getattr(active_before, "mode", "") == "EDIT"
                   else edit_obs[0] if edit_obs else None)
    if restore_edit_mode:
        view_layer_objects.active = edit_active
        b.ops.object.mode_set(mode="OBJECT")
    try:
        results = [one(ob) for ob in obs]
    finally:
        if restore_edit_mode:
            view_layer_objects.active = (active_before if active_before is not None
                                         else edit_active)
            b.ops.object.mode_set(mode="EDIT")
    return _bl.shaped(objects, results)


@op("mesh.inset", args=(A("objects", "objects", "物体，一个或一批"),
                        A("thickness", "number", "内插厚度")),
    opts=(O("keepSelection", "bool", True, "把内环面设为新的选择集"),),
    returns="any",
    doc="对选中的面做内插（每面生成内环 + 边框）。一个或一批都行",
    examples=("内插 板 0.1",
              '找物体 "格子_*" | 内插 0.05'))
def mesh_inset(objects, thickness, keepSelection=True):  # noqa: N803
    def one(ob):
        verts, edges, faces = _bl.read_mesh(ob)
        sel = _bl.get_selection(ob, "faces")
        prov: dict = {}
        verts, faces, inner = mk.inset_faces(verts, faces, sel,
                                             float(thickness), prov=prov)
        _bl.write_mesh(ob, verts, [], faces, prov=prov)
        if keepSelection:
            _bl.set_selection(ob.name, "faces", inner)
        _bl.sync_selection_flags(ob)
        return dict(_bl.obj_info(ob), inset=len(sel))

    return _bl.fan_out(objects, one)


@op("mesh.subdivide",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("cuts", "any", "切几刀（1-4）；一批物体时可以逐个给")),
    opts=(O("all", "bool", False, "细分整个网格，而不只是选中的面"),),
    returns="any", doc="细分：把选中的面切得更细",
    examples=("细分 板 1",
              '细分 (找物体 "板_*") [1 2]'))
def mesh_subdivide(objects, cuts, all=False):  # noqa: A002
    """每个物体切自己的刀数，选自己的面。"""
    obs = _bl.resolve_objects(objects)
    n = len(obs)
    counts = [int(_bl.per_scalar(cuts, n, i)) for i in range(n)]

    def one(ob, count):
        verts, edges, faces = _bl.read_mesh(ob)
        sel = list(range(len(faces))) if all else _bl.get_selection(ob, "faces")
        prov: dict = {}
        verts, faces, newsel = mk.subdivide_faces(verts, faces, sel, count, prov=prov)
        _bl.write_mesh(ob, verts, [], faces, prov=prov)
        _bl.set_selection(ob.name, "faces", newsel)
        _bl.sync_selection_flags(ob)
        return _bl.obj_info(ob)

    return _bl.shaped(objects, [one(ob, c) for ob, c in zip(obs, counts)])


@op("mesh.delete", args=(A("objects", "objects", "物体或物体集"),),
    opts=_LEVEL_FLAGS + (O("keepVerts", "bool", False,
                           "删组件时保留未被面使用的点和边"),),
    returns="any", doc="默认删除物体或物体集合；点 / 边 / 面 / 元素属性删除当前对应选区",
    examples=("删除 板",
              "按编号选.点 板 [0] | 删除.点",
              "按编号选.面 板 [0] | 删除.面.保留孤点",
              "全选.元素 碎块 | 删除.元素"))
def mesh_delete(objects, verts=False, edges=False, faces=False, elements=False,
                keepVerts=False):  # noqa: N803
    kind = _kind_from_flags("mesh.delete", default="object", verts=verts,
                            edges=edges, faces=faces, elements=elements)
    if kind == "object":
        # 复用物体删除的镜像辅助物体清理、数据块回收和输入形状保持。
        from .scene_ops import object_delete  # noqa: PLC0415
        return object_delete(objects)

    def one(ob):
        verts_, edges_, faces_ = _bl.read_mesh(ob)
        selected = _bl.get_selection(ob, kind)
        components = mk.mesh_elements(verts_, edges_, faces_)
        element_verts = [row["verts"] for row in components]
        prov: dict = {}
        try:
            new_verts, new_edges, new_faces = mk.delete_mesh_components(
                verts_, edges_, faces_, kind, selected,
                keep_verts=bool(keepVerts), element_verts=element_verts,
                prov=prov)
        except (IndexError, ValueError) as exc:
            raise OpError("bad_index", index=str(exc), count=len(selected)) from exc
        _bl.write_mesh(ob, new_verts, new_edges, new_faces, prov=prov)
        _bl.clear_selection(ob.name)
        _bl.sync_selection_flags(ob)
        return dict(_bl.obj_info(ob), kind=kind, deleted=len(selected))

    return _bl.fan_out(objects, one)


@op("mesh.merge",
    args=(A("objects", "objects", "物体，一个或一批"),),
    opts=(O("distance", "any", 0.0001, "合并距离阈值；一批物体时可以逐个给"),),
    returns="any", doc="按距离合并重复顶点")
def mesh_merge(objects, distance=0.0001):
    obs = _bl.resolve_objects(objects)
    n = len(obs)
    thresholds = [float(_bl.per_scalar(distance, n, i)) for i in range(n)]

    def one(ob, threshold):
        verts, edges, faces = _bl.read_mesh(ob)
        verts, faces, removed = mk.merge_by_distance(verts, faces, threshold)
        _bl.write_mesh(ob, verts, [], faces)
        _bl.set_selection(ob.name, "verts", [])
        return dict(_bl.obj_info(ob), removed=removed)

    return _bl.shaped(objects, [one(ob, t) for ob, t in zip(obs, thresholds)])


# ----------------------------------------------------------- 逐元素精细操作

@op("mesh.addVertex",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("position", "any", "坐标；一批物体时可以逐个给")),
    opts=(), returns="any", doc="添加一个顶点，返回它的索引",
    examples=("添加顶点 板 [1 1 0]",
              '添加顶点 (找物体 "板_*") [[1 1 0] [2 2 0]]'))
def mesh_add_vertex(objects, position):
    """一批物体各加各的点；坐标给一套就广播（R2），给一套列表就逐个（R3）。"""
    obs = _bl.resolve_objects(objects)
    n = len(obs)
    points = [_bl.per_object(position, n, i) for i in range(n)]
    for ref in points:                      # R8：先把坐标都验一遍，再动手
        _vec3(ref, op_id="mesh.addVertex", param="position")

    def one(ob, p):
        verts, edges, faces = _bl.read_mesh(ob)
        verts.append([float(c) for c in p])
        _bl.write_mesh(ob, verts, edges, faces)
        return {"name": ob.name, "index": len(verts) - 1, "verts": len(verts)}

    return _bl.shaped(objects, [one(ob, p) for ob, p in zip(obs, points)])


@op("mesh.addEdge",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("indices", "any", "两个顶点索引；一批物体时可以逐个给")),
    opts=(), returns="any", doc="在两点之间连一条边",
    examples=("添加边 板 [0 1]",
              '添加边 (找物体 "板_*") [[0 1] [2 3]]'))
def mesh_add_edge(objects, indices):
    obs = _bl.resolve_objects(objects)
    n = len(obs)
    pairs = [_bl.per_object(indices, n, i) for i in range(n)]
    plan = []
    for ob, ref in zip(obs, pairs):          # R8：长度、编号全部先验完
        if not isinstance(ref, (list, tuple)) or len(ref) != 2:
            raise OpError("bad_type", op="mesh.addEdge", param="indices",
                          expect="2 indices", got=f"{len(ref) if isinstance(ref, (list, tuple)) else ref}")
        verts = _bl.read_mesh(ob)[0]
        plan.append((ob, tuple(_bl.clamp_index(int(i), len(verts)) for i in ref)))

    def one(ob, e):
        verts, edges, faces = _bl.read_mesh(ob)
        edges.append(e)
        _bl.write_mesh(ob, verts, edges, faces)
        return {"name": ob.name, "edge": list(e), "edges": len(edges)}

    return _bl.shaped(objects, [one(ob, e) for ob, e in plan])


@op("mesh.addFace",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("indices", "any", "顶点索引表；一批物体时可以逐个给")),
    opts=(), returns="any", doc="用已有顶点构造一个面",
    examples=("添加面 板 [0 1 2 3]",
              '添加面 (找物体 "板_*") [[0 1 2] [0 1 2 3]]'))
def mesh_add_face(objects, indices):
    obs = _bl.resolve_objects(objects)
    n = len(obs)
    rows = [_bl.per_object(indices, n, i) for i in range(n)]
    plan = []
    for ob, ref in zip(obs, rows):
        if not isinstance(ref, (list, tuple)) or len(ref) < 3:
            raise OpError("bad_type", op="mesh.addFace", param="indices",
                          expect=">=3 indices",
                          got=f"{len(ref) if isinstance(ref, (list, tuple)) else ref}")
        verts = _bl.read_mesh(ob)[0]
        plan.append((ob, tuple(_bl.clamp_index(int(i), len(verts)) for i in ref)))

    def one(ob, f):
        verts, edges, faces = _bl.read_mesh(ob)
        faces.append(f)
        _bl.write_mesh(ob, verts, [], faces)
        return {"name": ob.name, "index": len(faces) - 1, "faces": len(faces)}

    return _bl.shaped(objects, [one(ob, f) for ob, f in plan])


# 网格修改一律交出**物体**，让流继续往下走：
#   按编号选.点 板 [0 1 2] | 移动.点.局部 [0 0 1] | 细分曲面 2 | 上色 "#C0392B"
# 不返回「改了哪几个」是故意的 —— 选择本身由插件按物体保存，
# 原样还回去没有新信息，却要为一次全选白建十几万行。



def mesh_set_vertex(object, index, position, relative=False):  # noqa: A002
    """旧的按编号点位辅助；用户入口统一为 mesh.move。"""
    ob = _bl.resolve_object(object)
    verts, edges, faces = _bl.read_mesh(ob)
    idx, single = _bl.indices(index, len(verts))
    moves = _positions_for(position, len(idx))

    for k, i in enumerate(idx):
        p = moves[k]
        if relative:
            verts[i] = [verts[i][c] + p[c] for c in range(3)]
        else:
            verts[i] = [float(c) for c in p]
    # 一次写回。这正是支持成批的意义：改 1000 个点只重建一次网格。
    _bl.write_mesh(ob, verts, edges, faces)
    return _bl.obj_info(ob)


def mesh_set_edge(object, index, position, relative=False):  # noqa: A002
    """旧的按编号边位辅助；用户入口统一为 mesh.move。"""
    ob = _bl.resolve_object(object)
    verts, edges, faces = _bl.read_mesh(ob)
    idx, single = _bl.indices(index, len(edges))
    moves = _positions_for(position, len(idx))

    rows = []
    for k, i in enumerate(idx):
        e = edges[i]
        c = mk.edge_center(verts, e)
        p = moves[k]
        # 相对量直接当位移；绝对坐标先算出「中点要走多远」
        d = ([float(x) for x in p] if relative
             else [float(p[j]) - c[j] for j in range(3)])
        for vi in set(e):
            verts[vi] = [verts[vi][j] + d[j] for j in range(3)]
        rows.append(i)
    _bl.write_mesh(ob, verts, edges, faces)
    return _bl.obj_info(ob)


def mesh_set_face(object, index, position, relative=False):  # noqa: A002
    """旧的按编号面位辅助；用户入口统一为 mesh.move。"""
    ob = _bl.resolve_object(object)
    verts, edges, faces = _bl.read_mesh(ob)
    idx, single = _bl.indices(index, len(faces))
    moves = _positions_for(position, len(idx))

    # 一个顶点可能同时属于好几个被选中的面。先把位移累加起来再一次性应用，
    # 否则先处理的面会把后面那个面的中心算错。
    delta = {}
    for k, i in enumerate(idx):
        f = faces[i]
        c = mk.centroid([verts[v] for v in f])
        p = moves[k]
        d = ([float(x) for x in p] if relative
             else [float(p[j]) - c[j] for j in range(3)])
        for vi in set(f):
            prev = delta.get(vi) or [0.0, 0.0, 0.0]
            delta[vi] = [prev[j] + d[j] for j in range(3)]
    for vi, d in delta.items():
        verts[vi] = [verts[vi][j] + d[j] for j in range(3)]

    _bl.write_mesh(ob, verts, edges, faces)
    return _bl.obj_info(ob)


def _positions_for(position, n: int) -> list:
    """坐标参数：给一个就全体通用，给一串就按编号一一对应。"""
    if position is None:
        raise OpError("bad_argument", expect="[x y z]", got="null")
    first = position[0] if len(position) else None
    if isinstance(first, (list, tuple)):
        if len(position) != n:
            raise OpError("bad_argument",
                          expect=f"{n} 组坐标（和编号一样多）",
                          got=f"{len(position)} 组")
        return [[float(c) for c in p] for p in position]
    return [[float(c) for c in position]] * n


def _face_row(verts, faces, i: int, name: str = "") -> dict:
    f = faces[i]
    return {"object": name, "index": i, "verts": list(f),
            "normal": [round(c, 6) for c in mk.face_normal(verts, f)],
            "center": [round(c, 6) for c in mk.centroid([verts[v] for v in f])],
            "area": round(mk.face_area(verts, f), 6)}


@op("mesh.vertex",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("index", "any", "顶点编号；一个数、一串数、逐物体一串，或 null = 全部",
            nullable=True)),
    opts=(), returns="any", doc="读取顶点：坐标和法线（一个物体或者一批）",
    examples=("读取顶点 板 0",
              "读取顶点 板 [0 1 2]",
              "全部点: 读取顶点 板 null",
              "找物体 \"灯_*\" | 读取顶点 null"))
def mesh_vertex(objects, index):
    """读一批物体的点：全部行**平铺**成一个流，每行带 `物体` 字段（R6）。

    `编号` 可以逐物体给：`读取顶点 灯们 @[[0 1] [3]]`；只给一套就广播给所有物体。
    """
    obs = _bl.read_objects(objects)

    def one(ob, pick):
        verts, _edges, faces = _bl.read_mesh(ob)
        idx, single = _bl.indices(pick, len(verts))
        # 只问坐标就别算法线：算法线要扫一遍全部面，几十万面的网格上
        # 这一步比取坐标本身贵得多。
        norms = mk.vertex_normals(verts, faces)
        # 每行都带着物体名。读出来的点不是断头路 —— 想接着改物体，
        # 直接 `读取顶点 … | 倒角 …` 就行（同名的多行会被收敛成一个物体）。
        rows = [{"object": ob.name, "index": i,
                 "position": [round(c, 6) for c in verts[i]],
                 "normal": [round(c, 6) for c in norms[i]]} for i in idx]
        return rows, single

    return _bl.stream_out(
        objects, lambda ob, at: one(ob, _bl.per_object(index, len(obs), at)))


@op("mesh.edge",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("index", "any", "边编号；一个数、一串数、逐物体一串，或 null = 全部",
            nullable=True)),
    opts=(), returns="any",
    doc="读取边：两个端点、中点、长度、法线（两端点法线的平均），一个或一批物体",
    examples=("读取边 板 0",
              "读取边 板 [0 1 2]",
              "全部边: 读取边 板 null",
              "找物体 \"灯_*\" | 读取边 null"))
def mesh_edge(objects, index):
    obs = _bl.read_objects(objects)
    return _bl.stream_out(
        objects, lambda ob, at: _edge_rows(ob, _bl.per_object(index, len(obs), at)))


def _edge_rows(ob, pick):
    verts, edges, faces = _bl.read_mesh(ob)
    idx, single = _bl.indices(pick, len(edges))
    # 边自己没有法线。拿它两个端点的法线一平均，方向上够用，
    # 也跟 Blender 在边模式下显示的朝向一致。只问长度／中点时不必算。
    norms = mk.vertex_normals(verts, faces)
    rows = []
    for i in idx:
        e = edges[i]
        rows.append({"object": ob.name, "index": i, "verts": list(e),
                     "center": [round(c, 6) for c in mk.edge_center(verts, e)],
                     "length": round(mk.edge_length(verts, e), 6),
                     "normal": [round(c, 6) for c in mk.normalize(
                         [(norms[e[0]][j] + norms[e[1]][j]) * 0.5
                          for j in range(3)])]})
    return rows, single


@op("mesh.face",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("index", "any", "面编号；一个数、一串数、逐物体一串，或 null = 全部",
            nullable=True)),
    opts=(), returns="any", doc="读取面：顶点、法线、中心、面积（一个物体或一批）",
    examples=("读取面 板 0",
              "读取面 板 [0 1 2]",
              "全部面: 读取面 板 null",
              "找物体 \"灯_*\" | 读取面 null"))
def mesh_face(objects, index):
    obs = _bl.read_objects(objects)

    def one(ob, pick):
        verts, _edges, faces = _bl.read_mesh(ob)
        idx, single = _bl.indices(pick, len(faces))
        return [_face_row(verts, faces, i, ob.name) for i in idx], single

    return _bl.stream_out(
        objects, lambda ob, at: one(ob, _bl.per_object(index, len(obs), at)))


@op("mesh.selectByArea", args=(A("objects", "objects", "物体，一个或一批"),),
    opts=(O("min", "number", None, "面积下限"),
          O("max", "number", None, "面积上限")),
    returns="any", doc="按面积选面：挑出大于/小于某个面积的那些面（一个物体或一批）",
    examples=("按面积选面.最大: 0.01 板",
              "按面积选面.最小: 1.0 板 | 挤出 0.2",
              "找物体 \"板_*\" | 按面积选面.最小: 0.5 | 挤出 0.1"))
def mesh_select_by_area(objects, min=None, max=None):  # noqa: A002
    if min is None and max is None:
        raise OpError("blender_error", detail="至少写一个 .最小 或 .最大")

    def one(ob):
        return _area_selection(ob, min, max)

    return _bl.fan_out(objects, one)


def _area_selection(ob, min=None, max=None):  # noqa: A002
    verts, _edges, faces = _bl.read_mesh(ob)
    lo = float(min) if min is not None else None
    hi = float(max) if max is not None else None
    chosen = set()
    for i, f in enumerate(faces):
        a = mk.face_area(verts, f)
        if lo is not None and a < lo:
            continue
        if hi is not None and a > hi:
            continue
        chosen.add(i)
    return _apply_selection(ob, "faces", chosen)


@op("mesh.selectLinked", args=(A("objects", "objects", "物体，一个或一批"),), opts=(),
    returns="any",
    doc="选相连：把当前选中的面，扩散到和它们连通的整座岛（一个物体或一批）",
    examples=("按面积选面.最大: 0.01 板 | 选相连",
              "找物体 \"板_*\" | 选相连 | 挤出 0.2"))
def mesh_select_linked(objects):
    """逐物体扩散：每个物体的种子面来自它自己的选区（R9，互不串味）。"""
    return _bl.fan_out(objects, _linked_selection)


def _linked_selection(ob):
    verts, _edges, faces = _bl.read_mesh(ob)
    seed = set(_bl.get_selection(ob, "faces", required=False) or [])
    if not seed:
        # 没有选区就全选（和 Blender 里 Ctrl+L 对空选区的直觉一致）
        return _apply_selection(ob, "faces", set(range(len(faces))))

    # 顶点 → 面 的反查表，然后从种子面做广度扩散
    by_vert: dict[int, list[int]] = {}
    for fi, f in enumerate(faces):
        for v in f:
            by_vert.setdefault(v, []).append(fi)
    seen = set(seed)
    stack = list(seed)
    while stack:
        fi = stack.pop()
        for v in faces[fi]:
            for nb in by_vert.get(v, ()):
                if nb not in seen:
                    seen.add(nb)
                    stack.append(nb)
    return _apply_selection(ob, "faces", seen)


# ------------------------------------------------------------- 整块网格
@op("mesh.loopCut",
    args=(A("objects", "objects", "要环切的物体，一个或一批"),),
    opts=(O("cuts", "any", 1, "插入几圈（1-64），默认一圈；一批物体时可以逐个给"),),
    returns="any",
    doc="环切：从唯一选中的种子边沿四边面拓扑走边环并插入等距边环；不是平面切割",
    examples=('按编号选.边 机身 [12] | 环切 机身',
              '按编号选.边 机身 [12] | 环切.次数: 3 机身',
              '按编号选.边 (找物体 "机_*") [[12] [3]] | 环切 (找物体 "机_*")'))
def mesh_loop_cut(objects, cuts=1):
    """真环切：遍历种子边所在的 quad edge ring，再由 BMesh 插入边环。

    种子边取**各物体自己的**选区（R9）—— 一批物体各选各的边，互不串味。
    批量时先把每一件的刀数与种子边都验完（R8），再逐件动拓扑：
    环切会改索引，半路失败会让后面的物体对着已经变过的场景报错。
    """
    obs = _bl.resolve_objects(objects)
    n = len(obs)
    counts = []
    for i in range(n):
        count = int(_bl.per_scalar(cuts, n, i))
        if not 1 <= count <= 64:
            raise OpError("bad_type", op="mesh.loopCut", param="cuts",
                          expect="1..64", got=str(count))
        counts.append(count)

    plan = []
    for ob in obs:
        selected = _bl.get_selection(ob, "edges", required=False)
        if not selected:
            raise OpError("no_selection", name=ob.name)
        if len(selected) != 1:
            raise OpError("bad_type", op="mesh.loopCut", param="edges",
                          expect="恰好一条种子边", got=f"{len(selected)} 条")
        _verts, edges, faces = _bl.read_mesh(ob)
        seed = _bl.clamp_index(int(selected[0]), len(edges))
        try:
            ring_indices = mk.edge_ring(edges, faces, seed)
        except ValueError as exc:
            raise OpError("blender_error", detail=f"{ob.name} 无法环切：{exc}") from exc
        plan.append((ob, edges, ring_indices))

    try:
        import bmesh  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - only Blender ships bmesh
        raise OpError("blender_error", detail="环切需要 Blender 的 BMesh") from exc

    def one(ob, edges, ring_indices, count):
        me = _bl.mesh_of(ob)
        before = (len(me.vertices), len(me.edges), len(me.polygons))
        bm = bmesh.new()
        try:
            bm.from_mesh(me)
            bm.verts.ensure_lookup_table()
            bm.edges.ensure_lookup_table()
            bm.verts.index_update()
            by_vertices = {
                tuple(sorted(int(v.index) for v in edge.verts)): edge
                for edge in bm.edges
            }
            ring = []
            for i in ring_indices:
                key = tuple(sorted(int(v) for v in edges[i]))
                edge = by_vertices.get(key)
                if edge is None:
                    raise ValueError(f"Blender 网格里找不到边 {key}")
                ring.append(edge)
            bmesh.ops.subdivide_edgering(bm, edges=ring, cuts=count)
            bm.to_mesh(me)
            me.update()
        except Exception as exc:  # noqa: BLE001
            if isinstance(exc, OpError):
                raise
            raise OpError("blender_error", detail=f"{ob.name} 环切失败：{exc}") from exc
        finally:
            bm.free()

        after = (len(me.vertices), len(me.edges), len(me.polygons))
        # 原边索引在拓扑变更后不再可靠；显式清空插件侧选择，避免下游误用旧索引。
        _bl.set_selection(ob.name, "edges", [])
        _bl.sync_selection_flags(ob)
        return dict(_bl.obj_info(ob), cuts=count, ringEdges=len(ring_indices),
                    addedVerts=after[0] - before[0], addedEdges=after[1] - before[1],
                    addedFaces=after[2] - before[2])

    return _bl.shaped(objects, [one(ob, edges, ring, count)
                                for (ob, edges, ring), count in zip(plan, counts)])


@op("mesh.bisect",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("point", "vec3", "切面经过的点 [x y z]")),
    opts=(O("normal", "vec3", None, "切面的法线，默认 [0 0 1]（水平切）"),),
    returns="any",
    doc="切割：用一个平面把网格切开，接缝上生成一圈新的点和边",
    examples=("切割 火箭 [0 0 1.5]",
              '切割.法线: [1 0 0] 火箭 [0 0 0]'))
def mesh_bisect(objects, point, normal=None):
    """只切不删 —— 平面两侧都留着，接缝上多出一圈共用的点。

    这是平面与网格求交；它不沿四边面拓扑走边环，因此和「环切」是两种操作。
    想真的切掉半边，切完再用选择 / 删除操作处理即可。
    """
    nrm = [float(c) for c in (normal if normal is not None else (0.0, 0.0, 1.0))]
    if mk.length(nrm) < 1e-12:
        raise OpError("bad_type", op="mesh.bisect", param="normal",
                      expect="非零向量", got=str(nrm))

    def one(ob):
        verts, _edges, faces = _bl.read_mesh(ob)
        prov: dict = {}
        verts, faces, cuts = mk.bisect(verts, faces, [float(c) for c in point],
                                       nrm, prov=prov)
        _bl.write_mesh(ob, verts, [], faces, prov=prov)
        _bl.sync_selection_flags(ob)
        return dict(_bl.obj_info(ob), cut=cuts)

    return _bl.fan_out(objects, one)


@op("mesh.smoothVerts",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("iterations", "int", "来回磨几遍")),
    opts=(O("factor", "number", 0.5, "每遍挪多少，0 不动、1 直接挪到邻居中心"),
          O("selectedOnly", "bool", False, "只磨选中的点")),
    returns="any",
    doc="网格平滑：把点往邻居的平均位置挪，棱角变软（动的是几何，不是着色）",
    examples=("网格平滑 岩石 3",
              "网格平滑.强度: 0.8 岩石 5"))
def mesh_smooth_verts(objects, iterations, factor=0.5, selectedOnly=False):  # noqa: N803
    """和 `平滑` 不是一回事 —— 那个只改着色，这个真的挪点。

    只磨选中的点时，**邻居仍然算上没选中的点**，不然选区边界会被扯出台阶。
    """
    if iterations < 1:
        raise OpError("bad_type", op="mesh.smoothVerts", param="iterations",
                      expect=">= 1", got=str(iterations))

    def one(ob):
        verts, _edges, faces = _bl.read_mesh(ob)
        sel = _bl.get_selection(ob, "verts") if selectedOnly else None
        moved = mk.smooth_verts(verts, faces, sel, int(iterations), float(factor))
        prov: dict = {"verts": list(range(len(verts))),
                      "faces": list(range(len(faces)))}
        _bl.write_mesh(ob, verts, [], faces, prov=prov)
        return dict(_bl.obj_info(ob), smoothed=moved)

    return _bl.fan_out(objects, one)


@op("mesh.unsubdivide",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("level", "int", "糙几级，1 大约是对半")),
    opts=(O("cell", "number", None, "直接指定格子边长，写了就不看级数"),),
    returns="any",
    doc="反细分：把网格变糙（顶点聚类，一格里的点并成一个）",
    examples=("反细分 高模 1",
              "反细分.格子: 0.2 高模 1"))
def mesh_unsubdivide(objects, level, cell=None):
    """不是 Blender 那个「逐级还原」—— 那个只对规规矩矩的四边形网格成立。

    这里用顶点聚类：空间切成格子，一格里的点并成一个。对任何网格都能用，
    格子越大越糙。默认格子 = 平均边长 × 2^级数，所以 1 级大约是对半。
    """
    if level < 1 and cell is None:
        raise OpError("bad_type", op="mesh.unsubdivide", param="level",
                      expect=">= 1", got=str(level))

    def one(ob):
        verts, _edges, faces = _bl.read_mesh(ob)
        size = float(cell) if cell is not None else \
            mk.average_edge_length(verts, faces) * (2 ** int(level))
        if size <= 0:
            return dict(_bl.obj_info(ob), removed=0)
        before = len(verts)
        prov: dict = {}
        verts, faces, removed = mk.unsubdivide(verts, faces, size, prov=prov)
        if not faces:
            raise OpError("blender_error",
                          detail=f"格子太大，{ob.name} 整个塌没了（格子 {size:g}）")
        _bl.write_mesh(ob, verts, [], faces, prov=prov)
        _bl.clear_selection(ob.name)
        return dict(_bl.obj_info(ob), removed=removed, before=before)

    return _bl.fan_out(objects, one)


def _mesh_payloads(ref) -> dict[str, tuple[list, list]]:
    """从网格字典流收集可直接合并的点/面数据，按物体名对应变换矩阵。"""
    out: dict[str, tuple[list, list]] = {}

    def visit(value):
        if isinstance(value, (list, tuple)):
            for item in value:
                visit(item)
            return
        if not isinstance(value, dict):
            return
        name = (value.get("name") or value.get("名称") or value.get("object")
                or value.get("物体"))
        verts_key = "verts" if "verts" in value else "点" if "点" in value else None
        faces_key = "faces" if "faces" in value else "面" if "面" in value else None
        if name is not None and verts_key and faces_key:
            out[str(name)] = (value[verts_key], value[faces_key])

    visit(ref)
    return out


@op("mesh.join",
    args=(A("objects", "objects", "物体集，或读取网格得到的字典流"),),
    opts=(O("name", "string", None, "合出来叫什么，默认沿用第一个的名字"),
          O("weld", "number", None, "顺手焊掉这个距离内的重合点")),
    returns="dict",
    doc="合并网格：把一批物体的网格接成一个物体（原来的会被删掉）",
    examples=('找物体 "零件*" | 合并网格',
              '合并网格.名称: "整机" .焊接: 0.001 (找物体 "零件*")'))
def mesh_join(objects, name=None, weld=None):
    """物体数组 → 一个物体；也可直接吃 `读取网格` 产出的网格字典表。

    字典表里的点/面会被真正使用，不是只按名字重新读一遍。名字对应的物体
    提供各自的世界变换；点先烘到世界坐标，再换算到第一个物体的局部坐标，
    因而父子关系、旋转、缩放都不会让零件乱飞。合并后原物体删除，沿用首件变换。

    默认**不焊接**：挨着的两块中间留着两层重合点。要焊就给 `.焊接:` 一个
    距离 —— 拆开说比焊死好，因为「合并」和「焊点」本来就是两件事。
    """
    payloads = _mesh_payloads(objects)
    obs = _bl.resolve_objects(objects)
    if len(obs) < 2:
        raise OpError("blender_error",
                      detail=f"合并网格至少要两个物体，给了 {len(obs)} 个")

    first = obs[0]
    inv = _bl.world_inverse(first)
    parts = []
    for ob in obs:
        payload = payloads.get(ob.name)
        if payload is None:
            verts, _edges, faces = _bl.read_mesh(ob)
        else:
            raw_verts, raw_faces = payload
            try:
                verts = [[float(c) for c in row] for row in raw_verts]
                faces = [tuple(_bl.clamp_index(int(i), len(verts)) for i in face)
                         for face in raw_faces]
            except (TypeError, ValueError) as exc:
                raise OpError("bad_type", op="mesh.join", param="objects",
                              expect="读取网格的点/面数组",
                              got=f"{ob.name}: {exc}") from exc
        # 先各自烘到世界坐标，再一起换算到第一个物体的局部坐标
        world = [_bl.apply_matrix(ob.matrix_world, v) for v in verts]
        parts.append(([_bl.apply_matrix(inv, v) for v in world], faces))

    verts, faces = mk.join_meshes(parts)
    welded = 0
    if weld is not None:
        verts, faces, welded = mk.merge_by_distance(verts, faces, float(weld))

    gone = [o.name for o in obs[1:]]
    for o in obs[1:]:
        _bl.clear_selection(o.name)
        _bl.remove_object(o)
    _bl.clear_selection(first.name)
    _bl.write_mesh(first, verts, [], faces, prov={"verts": [], "faces": []})
    if name:
        first.name = name
    return dict(_bl.obj_info(first), merged=len(obs), removed=gone,
                welded=welded)


def _separate_one(ob, name=None):
    if getattr(ob, "type", "MESH") != "MESH":
        raise OpError("no_mesh", name=ob.name)

    b = _bl.bpy()
    context = b.context
    view_layer = context.view_layer
    before = {item.name for item in b.data.objects}
    original_active = getattr(view_layer.objects, "active", None)
    original_mode = getattr(context, "mode", "OBJECT")
    original_selection = {}
    for item in list(view_layer.objects):
        try:
            original_selection[item.name] = bool(item.select_get())
        except Exception:  # noqa: BLE001
            pass
    entered_edit = False

    try:
        if original_mode != "OBJECT":
            b.ops.object.mode_set(mode="OBJECT")
        # 多物体编辑模式下 separate 会连带拆别的物体 —— 先把选区收窄到一个。
        for item in list(view_layer.objects):
            try:
                item.select_set(False)
            except Exception:  # noqa: BLE001
                pass
        ob.select_set(True)
        view_layer.objects.active = ob
        b.ops.object.mode_set(mode="EDIT")
        entered_edit = True
        b.ops.mesh.select_all(action="SELECT")
        result = b.ops.mesh.separate(type="LOOSE")
        # 只有一块时 Blender 返回 CANCELLED —— 那不是失败，是「没什么可拆的」。
        if "FINISHED" not in result and "CANCELLED" not in result:
            raise RuntimeError(f"Blender 返回 {result}")
        b.ops.object.mode_set(mode="OBJECT")
        entered_edit = False
    except OpError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise OpError("blender_error", detail=f"{ob.name} 分离失败：{exc}") from exc
    finally:
        if entered_edit:
            try:
                b.ops.object.mode_set(mode="OBJECT")
            except Exception:  # noqa: BLE001
                pass
        for item in list(view_layer.objects):
            try:
                item.select_set(original_selection.get(item.name, False))
            except Exception:  # noqa: BLE001
                pass
        try:
            view_layer.objects.active = original_active
        except Exception:  # noqa: BLE001
            pass

    created = [item for item in b.data.objects if item.name not in before]
    _bl.clear_selection(ob.name)      # 拓扑变了，缓存的编号不能再信
    base = name or (ob.name + "_###")
    if "#" not in base:
        base += "_###"
    parts = [ob] + created
    for index, item in enumerate(parts, start=1):
        try:
            item.name = _bl.numbered(base, index)
        except Exception:  # noqa: BLE001
            pass
        _bl.clear_selection(item.name)
    try:
        context.view_layer.update()
    except Exception:  # noqa: BLE001
        pass
    return parts


@op("mesh.separate",
    args=(A("objects", "objects", "要拆的物体，一个或一批"),),
    opts=(O("name", "string", None, "拆出来怎么命名，### 会变成 001、002 …"),),
    returns="any",
    doc="分离元素：把一个物体里互不相连的部分拆成各自独立的物体。"
        "一批物体各拆各的，结果**平铺**成一张表，每一行带「来源」字段",
    examples=("分离元素 碎了的石头",
              '分离元素.名称: "碎块_###" 石头',
              '分离元素 (找物体 "石_*")'))
def mesh_separate(objects, name=None):  # noqa: A002
    """一批 → 一张平铺的表（C 类：输出形状不是输入的镜像）。

    单个物体时行为与以前完全一样（列表、原物体在最前）。一批物体时，
    每件拆出来的零件都接在同一张表里，并带上 `source`（来源物体）——
    不这样做，用户就没法知道哪块是从哪拆出来的。
    """
    obs = _bl.resolve_objects(objects)
    out = []
    for ob in obs:
        # 名称模板给一批物体时加上物体名，否则 `碎块_###` 会在第二个物体上
        # 撞回 001，Blender 只能悄悄改名，用户对不上号。
        base = name if (name is None or len(obs) == 1) else f"{name}_{ob.name}"
        # 记下原名再拆 —— 拆的过程会把原物体改名，拆完再读就变成新名字了。
        origin = ob.name
        parts = _separate_one(ob, base)
        for item in parts:
            row = _bl.obj_info(item)
            if len(obs) > 1:
                row["source"] = origin
            out.append(row)
    return out


# ------------------------------------------------------------- 拓扑手术
#: 断开 / 封口这些要重建网格的词，和「挤出」遇到同一个问题：
#: `from_pydata` 不能在编辑模式下重建拓扑。这里统一把编辑模式收起来，
#: 干完再切回去 —— 用户按了 Ctrl+Tab 进来的，出去还得在那个模式里。
@contextmanager
def _object_mode(obs):
    b = _bl.bpy()
    context = b.context
    view_layer = context.view_layer
    active_before = view_layer.objects.active
    edit_obs = [ob for ob in obs if getattr(ob, "mode", "") == "EDIT"]
    restore = bool(edit_obs)
    if restore:
        view_layer.objects.active = (active_before
                                     if getattr(active_before, "mode", "") == "EDIT"
                                     else edit_obs[0])
        b.ops.object.mode_set(mode="OBJECT")
    try:
        yield
    finally:
        if restore:
            view_layer.objects.active = (active_before if active_before is not None
                                         else edit_obs[0])
            b.ops.object.mode_set(mode="EDIT")


@op("mesh.rip",
    args=(A("objects", "objects", "物体，一个或一批"),),
    opts=_COMPONENT_FLAGS + (O("keepSelection", "bool", True,
                              "把断开出来的那一侧设为选区"),),
    returns="any",
    doc="断开：位置一个点都不动，只把选中的点 / 边 / 面与邻居拆开（副本与原点的坐标完全重合）。"
        "`.面` 断开一片区域、`.边` 断开选中的边、`.点` 把那个角掰开；"
        "断开之后用「选择边界」看断口、用「封口」补洞、用「分离元素」把断下来的那块拿走",
    examples=("按编号选.面 块 [0] | 断开.面 块",
              "按编号选.边 块 [0 1 3 5] | 断开.边 块",
              "按编号选.点 块 [0] | 断开.点 块"))
def mesh_rip(objects, verts=False, edges=False, faces=False, keepSelection=True):
    kind = _kind_from_flags("mesh.rip", default="faces", verts=verts, edges=edges,
                            faces=faces, allowed=("verts", "edges", "faces"))
    obs = _bl.resolve_objects(objects)
    # 先把整批要用的数据取齐：选区缺一个、编号越界，都要在**动手之前**报错（R8）。
    plan = []
    for ob in obs:
        if getattr(ob, "type", "MESH") != "MESH":
            raise OpError("no_mesh", name=ob.name)
        v3, e3, f3 = _bl.read_mesh(ob)
        chosen = _bl.get_selection(ob, kind)
        plan.append((ob, v3, e3, f3, chosen))

    rows = []
    with _object_mode(obs):
        for ob, v3, e3, f3, chosen in plan:
            prov: dict = {}
            nv, ne, nf, changed, split, islands = mk.rip(
                v3, e3, f3, kind, chosen, prov=prov)
            if changed:
                _bl.write_mesh(ob, nv, ne, nf, prov=prov)
            selection_after = _bl.set_selection(
                ob.name, "faces", changed if keepSelection else [])
            _bl.sync_selection_flags(ob)
            rows.append(dict(_bl.obj_info(ob), kind=kind, ripped=len(changed),
                             split=split, islands=islands,
                             count=len(selection_after),
                             indices=selection_after))
    return _bl.shaped(objects, rows)


@op("mesh.capHoles",
    args=(A("objects", "objects", "物体，一个或一批"),),
    opts=(O("maxSides", "int", 0, "只补边数不超过这个数的洞；0 表示不限"),
          O("selectedOnly", "bool", False,
            "只补选区覆盖的那几圈边界（配合「选择边界」用）")),
    returns="any",
    doc="封口：把网格的开口一圈一圈补成面。已经被一张面原样盖住的边界环不算洞，不补 —— "
        "断开下来的那块面只会在原处留下一个洞，另一侧本来就盖着。"
        "补出来的是一张多边形，非平面的洞会得到非平面 n-gon",
    examples=("断开.面 块 | 封口 块",
              "选择边界 块 | 封口.只限选区 块",
              "封口.最大边数: 8 板"))
def mesh_cap_holes(objects, maxSides=0, selectedOnly=False):
    limit = int(maxSides or 0)
    if limit < 0:
        raise OpError("bad_type", op="mesh.capHoles", param="maxSides",
                      expect=">= 0 的整数（0 = 不限）", got=str(maxSides))
    obs = _bl.resolve_objects(objects)
    plan = []
    for ob in obs:
        if getattr(ob, "type", "MESH") != "MESH":
            raise OpError("no_mesh", name=ob.name)
        v3, e3, f3 = _bl.read_mesh(ob)
        only = None
        if selectedOnly:
            picked = _bl.get_selection(ob, "edges", required=False)
            only = {tuple(sorted((int(e3[i][0]), int(e3[i][1]))))
                    for i in picked if 0 <= i < len(e3)}
        plan.append((ob, v3, e3, f3, only))

    rows = []
    with _object_mode(obs):
        for ob, v3, e3, f3, only in plan:
            faces_after, added = mk.fill_holes(v3, e3, f3, limit, only)
            if added:
                loose = mk.loose_edges(e3, f3)
                edges_after = mk.derive_edges(faces_after)
                known = {tuple(sorted(e)) for e in edges_after}
                edges_after += [e for e in loose
                                if tuple(sorted(e)) not in known]
                prov = {"verts": list(range(len(v3))),
                        "faces": list(range(len(f3))) + [-1] * len(added)}
                _bl.write_mesh(ob, v3, edges_after, faces_after, prov=prov)
            rows.append(dict(_bl.obj_info(ob), capped=len(added),
                             faces=len(faces_after)))
    return _bl.shaped(objects, rows)


# ------------------------------------------------------------- 转为网格
#: 原生 convert 认这些类型。EMPTY / 灯光 / 摄像机没有可求值的网格数据，
#: Blender 对它们只打一行警告就返回 FINISHED —— 所以在这里先挡下来报错。
CONVERTIBLE_TYPES = ("MESH", "CURVE", "SURFACE", "FONT", "META", "CURVES")


def _convert_one(ob) -> None:
    """把一个物体原地转成网格（原生 ``bpy.ops.object.convert``）。"""
    b = _bl.bpy()
    context = b.context
    view_layer = context.view_layer
    original_active = getattr(view_layer.objects, "active", None)
    original_mode = getattr(context, "mode", "OBJECT")
    original_selection = {}
    for item in list(view_layer.objects):
        try:
            original_selection[item.name] = bool(item.select_get())
        except Exception:  # noqa: BLE001
            pass
    try:
        if original_mode != "OBJECT":
            b.ops.object.mode_set(mode="OBJECT")
        for item in list(view_layer.objects):
            try:
                item.select_set(False)
            except Exception:  # noqa: BLE001
                pass
        try:
            ob.select_set(True)
        except Exception as exc:  # noqa: BLE001
            raise OpError("blender_error",
                          detail=f"{ob.name} 选不中，转换要求物体可选且没被隐藏：{exc}") from exc
        view_layer.objects.active = ob
        result = b.ops.object.convert(target="MESH")
        if "FINISHED" not in result:
            raise RuntimeError(f"Blender 返回 {result}")
    finally:
        for item in list(view_layer.objects):
            try:
                item.select_set(original_selection.get(item.name, False))
            except Exception:  # noqa: BLE001
                pass
        try:
            view_layer.objects.active = original_active
        except Exception:  # noqa: BLE001
            pass


@op("mesh.toMesh",
    args=(A("objects", "objects", "物体，一个或一批；曲线 / 文本 / 曲面 / 元球都行"),),
    returns="any",
    doc="转为网格：把曲线、文本、曲面、元球这些「有网格但还不是网格」的物体转成真正的网格，之后才能挤出、倒角、加修改器；已经是网格的物体只应用修改器",
    examples=('创建文本.名称: "字" "ARTURO" 0.6 [0 0 1] | 转为网格 | 全选.面 | 挤出 0.2',))
def mesh_to_mesh(objects):
    """曲线的「不要改动原物体」是做不到的 —— 原生 convert 原地换数据。

    所以这个词**原地**改：名字、变换、父子、集合归属、材质全都留在原物体上，
    返回的还是同一批物体的字典，管道能接着往下走。

    已经是网格的物体不报错：原生 convert 对它们等于「应用掉修改器」，
    顺手就用，不必先分情况。摄像机、灯光、空物体没有网格可求值，
    会直接报 `bad_type`，而不是默默什么都不做。
    """
    def one(ob):
        kind = getattr(ob, "type", "MESH")
        if kind not in CONVERTIBLE_TYPES:
            raise OpError("bad_type", op="mesh.toMesh", param="objects",
                          expect=" / ".join(CONVERTIBLE_TYPES),
                          got=f"{ob.name} 是 {kind}")
        _convert_one(ob)
        if getattr(ob, "type", "MESH") != "MESH":
            raise OpError("blender_error",
                          detail=f"{ob.name} 转换后仍然是 {getattr(ob, 'type', '?')}")
        _bl.clear_selection(ob.name)
        return _bl.obj_info(ob)

    return _bl.fan_out(objects, one)


# ------------------------------------------------------------- 层级转换
#: 选区的层级阶梯，从细到粗。
LEVELS = ("verts", "edges", "faces", "element", "object")


def _choice_from_flags(op_id, param, choices, required=False):
    """从一组互斥布尔属性里取出唯一选择。"""
    selected = [(name, label) for name, enabled, label in choices if enabled]
    labels = [label for _name, _enabled, label in choices]
    if len(selected) > 1:
        raise OpError("bad_type", op=op_id, param=param,
                      expect="只能启用一个：" + " / ".join(labels),
                      got=" / ".join(label for _name, label in selected))
    if not selected:
        if required:
            raise OpError("missing_param", op=op_id, param=param)
        return None
    return selected[0][0]


def _islands(faces) -> list[set[int]]:
    """按顶点连通把面分成一座座岛。"""
    by_vert: dict[int, list[int]] = {}
    for fi, f in enumerate(faces):
        for v in f:
            by_vert.setdefault(v, []).append(fi)
    seen: set[int] = set()
    out: list[set[int]] = []
    for start in range(len(faces)):
        if start in seen:
            continue
        group = {start}
        seen.add(start)
        stack = [start]
        while stack:
            fi = stack.pop()
            for v in faces[fi]:
                for nb in by_vert.get(v, ()):
                    if nb not in seen:
                        seen.add(nb)
                        group.add(nb)
                        stack.append(nb)
        out.append(group)
    return out


@op("mesh.toLevel", args=(A("objects", "objects", "物体，一个或一批"),),
    opts=(O("targetVerts", "bool", False, "转到点"),
          O("targetEdges", "bool", False, "转到边"),
          O("targetFaces", "bool", False, "转到面"),
          O("targetElement", "bool", False, "转到连通元素（岛）"),
          O("targetObject", "bool", False, "筛出物体"),
          O("sourceVerts", "bool", False, "从点选择转换"),
          O("sourceEdges", "bool", False, "从边选择转换"),
          O("sourceFaces", "bool", False, "从面选择转换"),
          O("whole", "bool", False,
            "全包：只要整个元素都被选中才算（默认碰到一个就算）")),
    returns="any",
    doc="转换层级：在点 / 边 / 面 / 连通元素 / 物体之间转换；目标用一个开关指定",
    examples=('按编号选.点 板 [0] | 转换层级.边',
              '按编号选.点 板 [0] | 转换层级.面',
              '找物体 "*" | 选朝向面 [0 0 1] | 转换层级.物体 | 移动 [0 0 1]',
              '转换层级.面.源边 板'))
def mesh_to_level(objects, targetVerts=False, targetEdges=False,
                  targetFaces=False, targetElement=False, targetObject=False,
                  sourceVerts=False, sourceEdges=False, sourceFaces=False,
                  whole=False):
    """把选区换一级。目标层级用互斥开关指定；来源默认跟随上一次选择。

    默认是**碰到就算**：选了点 0，转到边，就选中所有碰到点 0 的边；
    再转到面，就是那些边所在的面。一路往粗了走，选区越滚越大，
    直到「元素」（整座连通的岛）和「物体」——
    于是这顺带成了一种挑物体的办法：

        找物体 "*" | 选朝向面 [0 0 1] | 转换层级.物体 | 移动 [0 0 1]
                                        ↑ 只有真的朝上的那些物体留下来

    `.全包` 换成 Blender 自己那套严格规则：边要两个端点都选中、
    面要所有顶点都选中、物体要整个网格都选中，才算数。
    往细了走（面 → 点）两种规则都是直接摊开，没有区别。
    """
    target = _choice_from_flags("mesh.toLevel", "targetLevel", (
        ("verts", targetVerts, "点"), ("edges", targetEdges, "边"),
        ("faces", targetFaces, "面"), ("element", targetElement, "元素"),
        ("object", targetObject, "物体")), required=True)
    source = _choice_from_flags("mesh.toLevel", "sourceKind", (
        ("verts", sourceVerts, "源点"), ("edges", sourceEdges, "源边"),
        ("faces", sourceFaces, "源面")))
    obs = _bl.resolve_objects(objects)
    out = []
    for ob in obs:
        verts, edges, faces = _bl.read_mesh(ob)
        edges = _bl.ensure_edges(faces, edges)
        src = source or _bl.last_kind(ob.name)
        sel = _bl.get_selection(ob, src, required=False)

        # 第一步：不管从哪儿来，都先摊成一把顶点
        if src == "verts":
            vset = set(sel)
        else:
            pool = edges if src == "edges" else faces
            vset = {v for i in sel for v in pool[i]}

        hit = (lambda els: all(v in vset for v in els)) if whole \
            else (lambda els: any(v in vset for v in els))

        if target == "verts":
            chosen = vset
        elif target == "edges":
            chosen = {i for i, e in enumerate(edges) if hit(e)}
        elif target == "faces":
            chosen = {i for i, f in enumerate(faces) if hit(f)}
        elif target == "element":
            chosen = set()
            for group in _islands(faces):
                if hit({v for fi in group for v in faces[fi]}):
                    chosen |= group
        else:  # object —— 这一级是**筛**物体，不是改选区
            if vset and hit(range(len(verts))):
                try:
                    ob.select_set(True)
                except Exception:  # noqa: BLE001
                    pass
                out.append(dict(_bl.obj_info(ob), kind="object", count=len(sel)))
            continue

        out.append(_apply_selection(ob, "faces" if target == "element" else target,
                                    chosen))
    return _bl.shaped(objects, out)


@op("mesh.setNormal",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("index", "any", "顶点编号；一个数、一串数、逐物体一串，或 null = 全部",
            nullable=True),
          A("normal", "any", "法线方向 [x y z]，或与编号等长的一串；也可逐物体给")),
    opts=(O("clear", "bool", False, "清掉自定义法线，恢复自动计算"),),
    returns="any", main_thread=True,
    doc="设置顶点自定义法线（一个物体或一批）。会影响着色明暗，不改变形状",
    examples=("设置法线 板 0 [0 0 1]",
              "设置法线 板 null [0 0 1]",
              "设置法线.清除 板 null [0 0 1]",
              "找物体 \"板_*\" | 设置法线 null [0 0 1]"))
def mesh_set_normal(objects, index, normal, clear=False):
    obs = _bl.resolve_objects(objects)

    def one(ob, at):
        return _set_normal(ob, _bl.per_object(index, len(obs), at),
                           _bl.per_object(normal, len(obs), at), clear)

    return _bl.fan_out(objects, lambda ob: one(ob, obs.index(ob)))


def _set_normal(ob, index, normal, clear=False):
    me = ob.data
    n_vert = len(me.vertices)
    if clear:
        # 5.3 没有 use_auto_smooth 了，清除就是把自定义法线层去掉
        if hasattr(me, "normals_split_custom_set_from_vertices"):
            me.normals_split_custom_set_from_vertices([(0.0, 0.0, 0.0)] * n_vert)
        me.update()
        return _bl.obj_info(ob)

    idx, single = _bl.indices(index, n_vert)
    dirs = _positions_for(normal, len(idx))
    # 没被点名的顶点保留它现在的法线，不能一刀切成 0 —— 那会让
    # 整个物体的着色塌掉。所以先把当前法线全读出来当底。
    base = [list(v.normal) for v in me.vertices]
    for k, i in enumerate(idx):
        base[i] = list(mk.normalize(dirs[k]))
    try:
        me.normals_split_custom_set_from_vertices([tuple(n) for n in base])
    except Exception as exc:  # noqa: BLE001
        raise OpError("blender_error", detail=f"设置法线失败：{exc}") from exc
    me.update()
    return _bl.obj_info(ob)

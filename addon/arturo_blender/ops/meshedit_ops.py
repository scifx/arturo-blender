"""点 / 线 / 面 编辑。

选择集保存在插件侧（按物体名），所以脚本在物体模式下也能安全地做
"选面 → 挤出 → 内插 → 细分"这一套，不依赖 Blender 的编辑模式上下文。
每次操作后会把选择状态同步到网格元素的 select 标志，方便人工检查。
"""

from __future__ import annotations

from ..core import meshkernel as mk
from ..core.registry import A, O, OpError, op
from . import _bl

KINDS = ("verts", "edges", "faces")


def _kind(value, ob=None) -> str:
    """没写元素类型时，用这个物体最近一次挑选的类型。"""
    if value is None and ob is not None:
        return _bl.last_kind(ob.name)
    k = str(value or "faces").lower()
    alias = {"vert": "verts", "vertex": "verts", "point": "verts", "points": "verts",
             "edge": "edges", "line": "edges", "lines": "edges",
             "face": "faces", "poly": "faces", "polygon": "faces"}
    k = alias.get(k, k)
    if k not in KINDS:
        raise OpError("bad_type", op="mesh.select", param="kind",
                      expect="verts|edges|faces", got=k)
    return k


def _apply_selection(ob, k, chosen):
    _bl.set_selection(ob.name, k, chosen)
    _bl.sync_selection_flags(ob)
    # 返回物体本身（外加选中数量），这样可以接着用 | 往下写
    return dict(_bl.obj_info(ob), kind=k, count=len(chosen))


def _pool(ob, k):
    verts, edges, faces = _bl.read_mesh(ob)
    return verts, edges, faces, {"verts": len(verts), "edges": len(edges),
                                 "faces": len(faces)}[k]


_KIND_OPT = O("kind", "string", "faces", "verts / edges / faces")
_KIND_FOLLOW = O("kind", "string", None, "点还是面；不写就跟着上一次的挑选")


@op("mesh.selectAll", args=(A("object", "object", "物体"),), opts=(_KIND_OPT,),
    returns="dict", doc="全选",
    examples=("全选 板",))
def mesh_select_all(object, kind="faces"):  # noqa: A002
    ob = _bl.resolve_object(object)
    k = _kind(kind, ob)
    _, _, _, pool = _pool(ob, k)
    return _apply_selection(ob, k, set(range(pool)))


@op("mesh.selectNone", args=(A("object", "object", "物体"),), opts=(_KIND_OPT,),
    returns="dict", doc="全不选")
def mesh_select_none(object, kind="faces"):  # noqa: A002
    ob = _bl.resolve_object(object)
    return _apply_selection(ob, _kind(kind), set())


@op("mesh.selectInvert", args=(A("object", "object", "物体"),), opts=(_KIND_OPT,),
    returns="dict", doc="反选")
def mesh_select_invert(object, kind="faces"):  # noqa: A002
    ob = _bl.resolve_object(object)
    k = _kind(kind, ob)
    _, _, _, pool = _pool(ob, k)
    # 反选不需要"先得有选区"：空集反过来就是全选。
    cur = set(_bl.get_selection(ob, k, required=False))
    return _apply_selection(ob, k, set(range(pool)) - cur)


@op("mesh.selectFacing",
    args=(A("object", "object", "物体"), A("direction", "vec3", "朝哪个方向，如 [0 0 1] 是朝上")),
    opts=(O("tolerance", "number", 45.0, "角度容差（度）"),),
    returns="dict", doc="按朝向选面：选出法线指着某个方向的那些面",
    examples=("选朝向面 板 [0 0 1]", "选朝向面.容差:20 板 [1 0 0]"))
def mesh_select_facing(object, direction, tolerance=45.0):  # noqa: A002
    ob = _bl.resolve_object(object)
    verts, _, faces = _bl.read_mesh(ob)
    chosen = set(mk.select_faces_by_normal(verts, faces, direction, tolerance))
    return _apply_selection(ob, "faces", chosen)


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


@op("mesh.selectBoxVerts",
    args=(A("object", "object", "物体"), A("min", "vec3", "盒子的一角 [x y z]"),
          A("max", "vec3", "对角 [x y z]")),
    opts=(), returns="dict", doc="框选顶点：选中落在这个长方体里的点",
    examples=("框选点 板 [-2 -2 0] [0 0 2]",))
def mesh_select_box_verts(object, min, max):  # noqa: A002
    return _box(_bl.resolve_object(object), "verts", min, max)


@op("mesh.selectBoxFaces",
    args=(A("object", "object", "物体"), A("min", "vec3", "盒子的一角 [x y z]"),
          A("max", "vec3", "对角 [x y z]")),
    opts=(), returns="dict", doc="框选面：选中整个落在这个长方体里的面")
def mesh_select_box_faces(object, min, max):  # noqa: A002
    return _box(_bl.resolve_object(object), "faces", min, max)


@op("mesh.selectIndices",
    args=(A("object", "object", "物体"), A("indices", "block", "编号表，如 [0 3 7]")),
    opts=(_KIND_OPT,), returns="dict", doc="按编号选")
def mesh_select_indices(object, indices, kind="faces"):  # noqa: A002
    ob = _bl.resolve_object(object)
    k = _kind(kind, ob)
    _, _, _, pool = _pool(ob, k)
    return _apply_selection(ob, k, {_bl.clamp_index(int(i), pool) for i in indices})


@op("mesh.selected", args=(A("object", "object", "物体"),),
    opts=(_KIND_FOLLOW,),
    returns="dict", doc="读回当前选择集")
def mesh_selected(object, kind=None):  # noqa: A002
    ob = _bl.resolve_object(object)
    k = _kind(kind, ob)
    sel = _bl.get_selection(ob, k, required=False)
    return {"name": ob.name, "kind": k, "count": len(sel), "indices": sel}


def _sel_verts(ob, kind: str) -> list[int]:
    """把任意类型的选择集展开成顶点索引。"""
    verts, edges, faces = _bl.read_mesh(ob)
    sel = _bl.get_selection(ob, kind)
    if kind == "verts":
        return sel
    pool = edges if kind == "edges" else faces
    out: set[int] = set()
    for i in sel:
        out.update(pool[i])
    return sorted(out)


@op("mesh.move", args=(A("object", "object", "物体"), A("offset", "vec3", "挪多少 [x y z]")),
    opts=(_KIND_FOLLOW,),
    returns="dict", doc="移动选中的点 / 线 / 面")
def mesh_move(object, offset, kind=None):  # noqa: A002
    ob = _bl.resolve_object(object)
    k = _kind(kind, ob)
    verts, edges, faces = _bl.read_mesh(ob)
    idx = _sel_verts(ob, k)
    n = mk.transform_verts(verts, idx, translate=tuple(offset))
    _bl.write_mesh(ob, verts, edges, faces)
    _bl.sync_selection_flags(ob)
    return dict(_bl.obj_info(ob), moved=n)


@op("mesh.scale", args=(A("object", "object", "物体"), A("factor", "vec3", "倍数 [x y z]")),
    opts=(_KIND_FOLLOW, O("pivot", "vec3", None, "缩放中心，默认取选区中心")),
    returns="dict", doc="缩放选中的元素")
def mesh_scale(object, factor, kind=None, pivot=None):  # noqa: A002
    ob = _bl.resolve_object(object)
    k = _kind(kind, ob)
    verts, edges, faces = _bl.read_mesh(ob)
    idx = _sel_verts(ob, k)
    n = mk.transform_verts(verts, idx, scale=tuple(factor), pivot=pivot)
    _bl.write_mesh(ob, verts, edges, faces)
    return dict(_bl.obj_info(ob), scaled=n)


@op("mesh.rotate", args=(A("object", "object", "物体"), A("angle", "number", "角度（度）")),
    opts=(_KIND_FOLLOW, O("axis", "vec3", (0, 0, 1), "旋转轴，默认 Z"),
          O("pivot", "vec3", None, "旋转中心，默认取选区中心")),
    returns="dict", doc="旋转选中的元素")
def mesh_rotate(object, angle, kind=None, axis=(0, 0, 1), pivot=None):  # noqa: A002
    ob = _bl.resolve_object(object)
    k = _kind(kind, ob)
    verts, edges, faces = _bl.read_mesh(ob)
    idx = _sel_verts(ob, k)
    n = mk.transform_verts(verts, idx, rotate_axis=tuple(axis),
                           rotate_angle=float(angle), pivot=pivot)
    _bl.write_mesh(ob, verts, edges, faces)
    return dict(_bl.obj_info(ob), rotated=n)


@op("mesh.extrude", args=(A("object", "object", "物体"), A("offset", "number", "挤出距离")),
    opts=(O("direction", "vec3", None, "指定方向，默认沿面法线"),
          O("keepSelection", "bool", True, "把新生成的顶面设为新的选择集")),
    returns="dict", doc="挤出选中的面（区域挤出，只在边界生成侧壁）")
def mesh_extrude(object, offset, direction=None, keepSelection=True):  # noqa: A002,N803
    ob = _bl.resolve_object(object)
    verts, edges, faces = _bl.read_mesh(ob)
    sel = _bl.get_selection(ob, "faces")
    before = len(faces)
    prov: dict = {}
    verts, faces, caps = mk.extrude_faces(verts, faces, sel, float(offset), direction,
                                          prov=prov)
    _bl.write_mesh(ob, verts, [], faces, prov=prov)
    if keepSelection:
        _bl.set_selection(ob.name, "faces", caps)
    _bl.sync_selection_flags(ob)
    return dict(_bl.obj_info(ob), extruded=len(sel), added=len(faces) - before)


@op("mesh.inset", args=(A("object", "object", "物体"), A("thickness", "number", "内插厚度")),
    opts=(O("keepSelection", "bool", True, "把内环面设为新的选择集"),),
    returns="dict", doc="对选中的面做内插（每面生成内环 + 边框）")
def mesh_inset(object, thickness, keepSelection=True):  # noqa: A002,N803
    ob = _bl.resolve_object(object)
    verts, edges, faces = _bl.read_mesh(ob)
    sel = _bl.get_selection(ob, "faces")
    prov: dict = {}
    verts, faces, inner = mk.inset_faces(verts, faces, sel, float(thickness), prov=prov)
    _bl.write_mesh(ob, verts, [], faces, prov=prov)
    if keepSelection:
        _bl.set_selection(ob.name, "faces", inner)
    _bl.sync_selection_flags(ob)
    return dict(_bl.obj_info(ob), inset=len(sel))


@op("mesh.subdivide", args=(A("object", "object", "物体"), A("cuts", "int", "切几刀（1-4）")),
    opts=(O("all", "bool", False, "细分整个网格，而不只是选中的面"),),
    returns="dict", doc="细分：把选中的面切得更细",
    examples=("细分 板 1",))
def mesh_subdivide(object, cuts, all=False):  # noqa: A002
    ob = _bl.resolve_object(object)
    verts, edges, faces = _bl.read_mesh(ob)
    sel = list(range(len(faces))) if all else _bl.get_selection(ob, "faces")
    prov: dict = {}
    verts, faces, newsel = mk.subdivide_faces(verts, faces, sel, int(cuts), prov=prov)
    _bl.write_mesh(ob, verts, [], faces, prov=prov)
    _bl.set_selection(ob.name, "faces", newsel)
    _bl.sync_selection_flags(ob)
    return _bl.obj_info(ob)


@op("mesh.delete", args=(A("object", "object", "物体"),),
    opts=(_KIND_FOLLOW, O("keepVerts", "bool", False, "删面时保留孤立顶点")),
    returns="dict", doc="删除选中的面或点")
def mesh_delete(object, kind=None, keepVerts=False):  # noqa: A002,N803
    ob = _bl.resolve_object(object)
    k = _kind(kind, ob)
    verts, edges, faces = _bl.read_mesh(ob)
    sel = _bl.get_selection(ob, k)
    prov: dict = {}
    if k == "faces":
        verts, faces = mk.delete_faces(verts, faces, sel, keepVerts, prov=prov)
    elif k == "verts":
        verts, faces = mk.delete_verts(verts, faces, sel, prov=prov)
    else:
        raise OpError("bad_type", op="mesh.delete", param="kind",
                      expect="verts|faces", got=k)
    _bl.write_mesh(ob, verts, [], faces, prov=prov)
    _bl.set_selection(ob.name, k, [])
    return _bl.obj_info(ob)


@op("mesh.merge", args=(A("object", "object", "物体"),),
    opts=(O("distance", "number", 0.0001, "合并距离阈值"),),
    returns="dict", doc="按距离合并重复顶点")
def mesh_merge(object, distance=0.0001):  # noqa: A002
    ob = _bl.resolve_object(object)
    verts, edges, faces = _bl.read_mesh(ob)
    verts, faces, removed = mk.merge_by_distance(verts, faces, float(distance))
    _bl.write_mesh(ob, verts, [], faces)
    _bl.set_selection(ob.name, "verts", [])
    return dict(_bl.obj_info(ob), removed=removed)


# ----------------------------------------------------------- 逐元素精细操作

@op("mesh.addVertex", args=(A("object", "object", "物体"), A("position", "vec3", "坐标")),
    opts=(), returns="dict", doc="添加一个顶点，返回它的索引")
def mesh_add_vertex(object, position):  # noqa: A002
    ob = _bl.resolve_object(object)
    verts, edges, faces = _bl.read_mesh(ob)
    verts.append([float(c) for c in position])
    _bl.write_mesh(ob, verts, edges, faces)
    return {"name": ob.name, "index": len(verts) - 1, "verts": len(verts)}


@op("mesh.addEdge", args=(A("object", "object", "物体"), A("indices", "block", "两个顶点索引")),
    opts=(), returns="dict", doc="在两点之间连一条边")
def mesh_add_edge(object, indices):  # noqa: A002
    ob = _bl.resolve_object(object)
    verts, edges, faces = _bl.read_mesh(ob)
    if len(indices) != 2:
        raise OpError("bad_type", op="mesh.addEdge", param="indices",
                      expect="2 indices", got=f"{len(indices)}")
    e = tuple(_bl.clamp_index(int(i), len(verts)) for i in indices)
    edges.append(e)
    _bl.write_mesh(ob, verts, edges, faces)
    return {"name": ob.name, "edge": list(e), "edges": len(edges)}


@op("mesh.addFace", args=(A("object", "object", "物体"), A("indices", "block", "顶点索引表")),
    opts=(), returns="dict", doc="用已有顶点构造一个面")
def mesh_add_face(object, indices):  # noqa: A002
    ob = _bl.resolve_object(object)
    verts, edges, faces = _bl.read_mesh(ob)
    if len(indices) < 3:
        raise OpError("bad_type", op="mesh.addFace", param="indices",
                      expect=">=3 indices", got=f"{len(indices)}")
    f = tuple(_bl.clamp_index(int(i), len(verts)) for i in indices)
    faces.append(f)
    _bl.write_mesh(ob, verts, [], faces)
    return {"name": ob.name, "index": len(faces) - 1, "faces": len(faces)}


@op("mesh.setVertex",
    args=(A("object", "object", "物体"), A("index", "int", "顶点索引"),
          A("position", "vec3", "新坐标")),
    opts=(O("relative", "bool", False, "按相对量偏移"),),
    returns="dict", doc="直接设置某个顶点的坐标")
def mesh_set_vertex(object, index, position, relative=False):  # noqa: A002
    ob = _bl.resolve_object(object)
    verts, edges, faces = _bl.read_mesh(ob)
    i = _bl.clamp_index(int(index), len(verts))
    if relative:
        verts[i] = [verts[i][k] + float(position[k]) for k in range(3)]
    else:
        verts[i] = [float(c) for c in position]
    _bl.write_mesh(ob, verts, edges, faces)
    return {"name": ob.name, "index": i, "position": verts[i]}


@op("mesh.vertex", args=(A("object", "object", "物体"), A("index", "int", "顶点索引")),
    opts=(), returns="dict", doc="读取某个顶点")
def mesh_vertex(object, index):  # noqa: A002
    ob = _bl.resolve_object(object)
    verts, _edges, _faces = _bl.read_mesh(ob)
    i = _bl.clamp_index(int(index), len(verts))
    return {"index": i, "position": [round(c, 6) for c in verts[i]]}


@op("mesh.face", args=(A("object", "object", "物体"), A("index", "int", "面索引")),
    opts=(), returns="dict", doc="读取某个面：顶点、法线、中心、面积")
def mesh_face(object, index):  # noqa: A002
    ob = _bl.resolve_object(object)
    verts, _edges, faces = _bl.read_mesh(ob)
    i = _bl.clamp_index(int(index), len(faces))
    f = faces[i]
    return {"index": i, "verts": list(f),
            "normal": [round(c, 6) for c in mk.face_normal(verts, f)],
            "center": [round(c, 6) for c in mk.centroid([verts[v] for v in f])],
            "area": round(mk.face_area(verts, f), 6)}


@op("mesh.selectByArea", args=(A("object", "object", "物体"),),
    opts=(O("min", "number", None, "面积下限"),
          O("max", "number", None, "面积上限")),
    returns="dict", doc="按面积选面：挑出大于/小于某个面积的那些面",
    examples=("按面积选面 板 .最大: 0.01",
              "按面积选面 板 .最小: 1.0 | 挤出 0.2"))
def mesh_select_by_area(object, min=None, max=None):  # noqa: A002
    ob = _bl.resolve_object(object)
    verts, _edges, faces = _bl.read_mesh(ob)
    lo = float(min) if min is not None else None
    hi = float(max) if max is not None else None
    if lo is None and hi is None:
        raise OpError("blender_error", detail="至少写一个 .最小 或 .最大")
    chosen = set()
    for i, f in enumerate(faces):
        a = mk.face_area(verts, f)
        if lo is not None and a < lo:
            continue
        if hi is not None and a > hi:
            continue
        chosen.add(i)
    return _apply_selection(ob, "faces", chosen)


@op("mesh.selectLinked", args=(A("object", "object", "物体"),), opts=(),
    returns="dict",
    doc="选相连：把当前选中的面，扩散到和它们连通的整座岛",
    examples=("按面积选面 板 .最大: 0.01 | 选相连",))
def mesh_select_linked(object):  # noqa: A002
    ob = _bl.resolve_object(object)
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

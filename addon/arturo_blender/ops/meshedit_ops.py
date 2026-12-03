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
             "face": "faces", "poly": "faces", "polygon": "faces",
             "点": "verts", "顶点": "verts", "边": "edges", "线": "edges",
             "面": "faces", "多边形": "faces"}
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


@op("mesh.extrude", args=(A("objects", "objects", "物体，一个或一批"),
                          A("offset", "number", "挤出距离")),
    opts=(O("direction", "vec3", None, "指定方向，默认沿面法线"),
          O("keepSelection", "bool", True, "把新生成的顶面设为新的选择集")),
    returns="any",
    doc="挤出选中的面（区域挤出，只在边界生成侧壁）。一个或一批都行",
    examples=("挤出 板 0.5",
              '找物体 "格子_*" | 选朝向面 [0 0 1] | 挤出 0.3'))
def mesh_extrude(objects, offset, direction=None, keepSelection=True):  # noqa: N803
    def one(ob):
        # 每个物体挤的是**自己**的选区 —— 选区本来就是按物体名存的
        verts, edges, faces = _bl.read_mesh(ob)
        sel = _bl.get_selection(ob, "faces")
        before = len(faces)
        prov: dict = {}
        verts, faces, caps = mk.extrude_faces(verts, faces, sel, float(offset),
                                              direction, prov=prov)
        _bl.write_mesh(ob, verts, [], faces, prov=prov)
        if keepSelection:
            _bl.set_selection(ob.name, "faces", caps)
        _bl.sync_selection_flags(ob)
        return dict(_bl.obj_info(ob), extruded=len(sel),
                    added=len(faces) - before)

    return _bl.fan_out(objects, one)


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


# 改东西的词一律交出**物体**，让流继续往下走：
#   设置顶点 板 [0 1 2] [0 0 1] | 细分曲面 2 | 上色 "#C0392B"
# 不返回「改了哪几个」是故意的 —— 那串编号是调用方刚传进去的，
# 原样还回去没有新信息，却要为一次 null（全部点）白建十几万行。



@op("mesh.setVertex",
    args=(A("object", "object", "物体"),
          A("index", "any", "顶点编号；可以是一个数、一串数，或 null = 全部", nullable=True),
          A("position", "any", "新坐标；一个 [x y z]，或与编号等长的一串")),
    opts=(O("relative", "bool", False, "按相对量偏移，而不是绝对坐标"),),
    returns="any", doc="设置顶点坐标。编号和坐标都支持成批给",
    examples=("设置顶点 板 0 [0 0 1]",
              "设置顶点.相对 板 [0 1 2 3] [0 0 0.5]",
              "设置顶点 板 null [0 0 0] | 细分曲面 2"))
def mesh_set_vertex(object, index, position, relative=False):  # noqa: A002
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


@op("mesh.setEdge",
    args=(A("object", "object", "物体"),
          A("index", "any", "边编号；一个数、一串数，或 null = 全部", nullable=True),
          A("position", "any", "边中点要挪到哪；一个 [x y z] 或一串")),
    opts=(O("relative", "bool", False, "按相对量偏移"),),
    returns="any",
    doc="按中点挪边：整条边平移过去，两个端点一起动，边长不变",
    examples=("设置边 板 3 [0 0 1]",
              "设置边.相对 板 [0 1 2] [0 0 0.2]"))
def mesh_set_edge(object, index, position, relative=False):  # noqa: A002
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


@op("mesh.setFace",
    args=(A("object", "object", "物体"),
          A("index", "any", "面编号；一个数、一串数，或 null = 全部", nullable=True),
          A("position", "any", "面中心要挪到哪；一个 [x y z] 或一串")),
    opts=(O("relative", "bool", False, "按相对量偏移"),),
    returns="any",
    doc="按中心挪面：整个面平移过去，形状不变",
    examples=("设置面 板 0 [0 0 1]",
              "设置面.相对 板 null [0 0 0.1]"))
def mesh_set_face(object, index, position, relative=False):  # noqa: A002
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
    args=(A("object", "object", "物体"),
          A("index", "any", "顶点编号；一个数、一串数，或 null = 全部", nullable=True)),
    opts=(), returns="any", doc="读取顶点：坐标和法线",
    examples=("读取顶点 板 0",
              "读取顶点 板 [0 1 2]",
              "全部点: 读取顶点 板 null"))
def mesh_vertex(object, index):  # noqa: A002
    ob = _bl.resolve_object(object)
    verts, _edges, faces = _bl.read_mesh(ob)
    idx, single = _bl.indices(index, len(verts))
    # 只问坐标就别算法线：算法线要扫一遍全部面，几十万面的网格上
    # 这一步比取坐标本身贵得多。
    norms = mk.vertex_normals(verts, faces)
    # 每行都带着物体名。读出来的点不是断头路 —— 想接着改物体，
    # 直接 `读取顶点 … | 倒角 …` 就行（同名的多行会被收敛成一个物体）。
    rows = [{"object": ob.name, "index": i,
             "position": [round(c, 6) for c in verts[i]],
             "normal": [round(c, 6) for c in norms[i]]} for i in idx]
    return _bl.shape_result(rows, single)


@op("mesh.edge",
    args=(A("object", "object", "物体"),
          A("index", "any", "边编号；一个数、一串数，或 null = 全部", nullable=True)),
    opts=(), returns="any",
    doc="读取边：两个端点、中点、长度、法线（两端点法线的平均）",
    examples=("读取边 板 0",
              "读取边 板 [0 1 2]",
              "全部边: 读取边 板 null"))
def mesh_edge(object, index):  # noqa: A002
    ob = _bl.resolve_object(object)
    verts, edges, faces = _bl.read_mesh(ob)
    idx, single = _bl.indices(index, len(edges))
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
    return _bl.shape_result(rows, single)


@op("mesh.face",
    args=(A("object", "object", "物体"),
          A("index", "any", "面编号；一个数、一串数，或 null = 全部", nullable=True)),
    opts=(), returns="any", doc="读取面：顶点、法线、中心、面积",
    examples=("读取面 板 0",
              "读取面 板 [0 1 2]",
              "全部面: 读取面 板 null"))
def mesh_face(object, index):  # noqa: A002
    ob = _bl.resolve_object(object)
    verts, _edges, faces = _bl.read_mesh(ob)
    idx, single = _bl.indices(index, len(faces))
    rows = [_face_row(verts, faces, i, ob.name) for i in idx]
    return _bl.shape_result(rows, single)


@op("mesh.selectByArea", args=(A("object", "object", "物体"),),
    opts=(O("min", "number", None, "面积下限"),
          O("max", "number", None, "面积上限")),
    returns="dict", doc="按面积选面：挑出大于/小于某个面积的那些面",
    examples=("按面积选面.最大: 0.01 板",
              "按面积选面.最小: 1.0 板 | 挤出 0.2"))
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
    examples=("按面积选面.最大: 0.01 板 | 选相连",))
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


# ------------------------------------------------------------- 整块网格
@op("mesh.loopCut",
    args=(A("object", "object", "要环切的物体"),),
    opts=(O("cuts", "int", 1, "插入几圈（1-64），默认一圈"),),
    returns="dict",
    doc="环切：从唯一选中的种子边沿四边面拓扑走边环并插入等距环线；不是平面切割",
    examples=('按编号选.元素: "边" 机身 [12] | 环切 机身',
              '按编号选.元素: "边" 机身 [12] | 环切.次数: 3 机身'))
def mesh_loop_cut(object, cuts=1):  # noqa: A002
    """真环切：遍历种子边所在的 quad edge ring，再由 BMesh 插入环线。

    必须先选中恰好一条边。遍历在边界或非四边面处停止；三角面上的种子边
    不会被误当成环切。几何由 Blender ``subdivide_edgering`` 修改，不是
    「切割」的平面求交。
    """
    ob = _bl.resolve_object(object)
    count = int(cuts)
    if not 1 <= count <= 64:
        raise OpError("bad_type", op="mesh.loopCut", param="cuts",
                      expect="1..64", got=str(cuts))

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

    try:
        import bmesh  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - only Blender ships bmesh
        raise OpError("blender_error", detail="环切需要 Blender 的 BMesh") from exc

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


@op("mesh.separate",
    args=(A("object", "object", "要拆的物体"),),
    opts=(O("name", "string", None, "拆出来怎么命名，### 会变成 001、002 …"),),
    returns="block",
    doc="分离元素：把一个物体里互不相连的部分拆成各自独立的物体",
    examples=("分离元素 碎了的石头",
              '分离元素.名称: "碎块_###" 石头'))
def mesh_separate(object, name=None):  # noqa: A002
    """一个物体 → 一批物体。这是「单物体」散回「数组流」的入口。

    按连通关系拆：顶点连在一起的算一块。只有一块就原样还回去（还是列表，
    这样下游不用分情况写）。拆出来的顺序按「最小面下标」固定，
    所以脚本里拿编号取第几块是稳的。
    """
    ob = _bl.resolve_object(object)
    verts, _edges, faces = _bl.read_mesh(ob)
    islands = mk.split_islands(verts, faces)
    if len(islands) <= 1:
        return [_bl.obj_info(ob)]

    base = name or (ob.name + "_###")
    if "#" not in base:
        base += "_###"
    out = []
    for i, (iv, iff) in enumerate(islands, start=1):
        if i == 1:
            _bl.clear_selection(ob.name)
            _bl.write_mesh(ob, iv, [], iff, prov={"verts": [], "faces": []})
            ob.name = _bl.numbered(base, i)
            out.append(_bl.obj_info(ob))
            continue
        new = _bl.new_mesh_object(_bl.numbered(base, i), iv, [], iff)
        if getattr(ob, "parent", None) is not None:
            new.parent = ob.parent
            parent_inverse = getattr(ob, "matrix_parent_inverse", None)
            if parent_inverse is not None:
                try:
                    new.matrix_parent_inverse = parent_inverse.copy()
                except Exception:  # noqa: BLE001
                    new.matrix_parent_inverse = parent_inverse
        new.location = tuple(ob.location)
        new.rotation_euler = tuple(ob.rotation_euler)
        new.scale = tuple(ob.scale)
        try:
            _bl.bpy().context.view_layer.update()
        except Exception:  # noqa: BLE001
            pass
        out.append(_bl.obj_info(new))
    return out


# ------------------------------------------------------------- 层级转换
#: 选区的层级阶梯，从细到粗。
LEVELS = ("verts", "edges", "faces", "element", "object")

_LEVEL_ALIAS = {
    "vert": "verts", "vertex": "verts", "point": "verts", "points": "verts",
    "edge": "edges", "line": "edges", "lines": "edges",
    "face": "faces", "poly": "faces", "polygon": "faces", "polygons": "faces",
    "island": "element", "elements": "element", "linked": "element",
    "obj": "object", "objects": "object",
    # 中文照样认 —— 写 转换层级 "面" 和写 "faces" 是一回事
    "点": "verts", "顶点": "verts",
    "边": "edges", "线": "edges",
    "面": "faces", "多边形": "faces",
    "元素": "element", "岛": "element", "块": "element", "连通块": "element",
    "物体": "object", "对象": "object",
}


def _level(value) -> str:
    k = _LEVEL_ALIAS.get(str(value or "").lower(), str(value or "").lower())
    if k not in LEVELS:
        raise OpError("bad_type", op="mesh.toLevel", param="level",
                      expect="verts|edges|faces|element|object", got=str(value))
    return k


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


@op("mesh.toLevel",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("level", "string", "转到哪一级：点 / 边 / 面 / 元素 / 物体")),
    opts=(O("source", "string", None, "从哪一级转；不写就跟着上一次的挑选"),
          O("whole", "bool", False,
            "全包：只要整个元素都被选中才算（默认碰到一个就算）")),
    returns="any",
    doc="转换层级：把选区在 点 / 边 / 面 / 元素 / 物体 之间换一级",
    examples=('按编号选.元素:"点" 板 [0] | 转换层级 "边"',
              '按编号选.元素:"点" 板 [0] | 转换层级 "面"',
              '找物体 "*" | 选朝向面 [0 0 1] | 转换层级 "物体" | 平移 [0 0 1]'))
def mesh_to_level(objects, level, source=None, whole=False):
    """把选区换一级。

    默认是**碰到就算**：选了点 0，转到边，就选中所有碰到点 0 的边；
    再转到面，就是那些边所在的面。一路往粗了走，选区越滚越大，
    直到「元素」（整座连通的岛）和「物体」——
    于是这顺带成了一种挑物体的办法：

        找物体 "*" | 选朝向面 [0 0 1] | 转换层级 "物体" | 平移 [0 0 1]
                                        ↑ 只有真的朝上的那些物体留下来

    `.全包` 换成 Blender 自己那套严格规则：边要两个端点都选中、
    面要所有顶点都选中、物体要整个网格都选中，才算数。
    往细了走（面 → 点）两种规则都是直接摊开，没有区别。
    """
    want = _level(level)
    obs = _bl.resolve_objects(objects)
    out = []
    for ob in obs:
        verts, edges, faces = _bl.read_mesh(ob)
        edges = _bl.ensure_edges(faces, edges)
        src = _kind(source, ob) if source else _bl.last_kind(ob.name)
        sel = _bl.get_selection(ob, src, required=False)

        # 第一步：不管从哪儿来，都先摊成一把顶点
        if src == "verts":
            vset = set(sel)
        else:
            pool = edges if src == "edges" else faces
            vset = {v for i in sel for v in pool[i]}

        hit = (lambda els: all(v in vset for v in els)) if whole \
            else (lambda els: any(v in vset for v in els))

        if want == "verts":
            chosen = vset
        elif want == "edges":
            chosen = {i for i, e in enumerate(edges) if hit(e)}
        elif want == "faces":
            chosen = {i for i, f in enumerate(faces) if hit(f)}
        elif want == "element":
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

        out.append(_apply_selection(ob, "faces" if want == "element" else want,
                                    chosen))
    return _bl.shaped(objects, out)


@op("mesh.setNormal",
    args=(A("object", "object", "物体"),
          A("index", "any", "顶点编号；一个数、一串数，或 null = 全部", nullable=True),
          A("normal", "any", "法线方向 [x y z]，或与编号等长的一串")),
    opts=(O("clear", "bool", False, "清掉自定义法线，恢复自动计算"),),
    returns="any", main_thread=True,
    doc="设置顶点自定义法线。会影响着色明暗，不改变形状",
    examples=("设置法线 板 0 [0 0 1]",
              "设置法线 板 null [0 0 1]",
              "设置法线.清除 板 null [0 0 1]"))
def mesh_set_normal(object, index, normal, clear=False):  # noqa: A002
    ob = _bl.resolve_object(object)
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

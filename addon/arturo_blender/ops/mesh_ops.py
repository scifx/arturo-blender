"""建模：图元创建与网格数据读写。"""

from __future__ import annotations

import math

from ..core import meshkernel as mk
from ..core.registry import A, O, OpError, op
from . import _bl

# 位置是"必须说清楚"的东西，所以它是位置参数，不在这里。
# 这里只放真正可省的细节。
_COMMON = (
    O("name", "string", None, "名字，省略则自动起名"),
    O("rotation", "vec3", None, "旋转（角度制）[x y z]"),
    O("scale", "vec3", None, "缩放 [x y z]"),
    O("smooth", "bool", False, "使用平滑着色"),
    O("collection", "string", None, "放入指定集合"),
)


def _place(ob, location=None, rotation=None, scale=None, smooth=False, collection=None):
    if location is not None:
        ob.location = tuple(location)
    if rotation is not None:
        ob.rotation_euler = tuple(math.radians(a) for a in rotation)
    if scale is not None:
        ob.scale = tuple(scale)
    if smooth:
        for p in _bl.mesh_of(ob).polygons:
            p.use_smooth = True
    if collection:
        b = _bl.bpy()
        coll = b.data.collections.get(collection) or b.data.collections.new(collection)
        if coll.name not in [c.name for c in getattr(_bl.scene().collection, "children", [])]:
            try:
                _bl.scene().collection.children.link(coll)
            except Exception:  # noqa: BLE001
                pass
        for c in list(getattr(ob, "users_collection", [])):
            try:
                c.objects.unlink(ob)
            except Exception:  # noqa: BLE001
                pass
        coll.objects.link(ob)
    return _bl.obj_info(ob)


def _build(default_name, verts, edges, faces, kw, location=None):
    ob = _bl.new_mesh_object(kw.get("name") or default_name, verts, edges, faces)
    return _place(ob, location, kw.get("rotation"), kw.get("scale"),
                  kw.get("smooth"), kw.get("collection"))


@op("mesh.cube", args=(A("size", "number", "边长"), A("location", "vec3", "放在哪 [x y z]")), opts=_COMMON,
    returns="dict", doc="创建立方体",
    examples=("创建立方体 2 [0 0 1]",))
def mesh_cube(size, location, **kw):
    return _build("Cube", *mk.cube(size), kw, location)


@op("mesh.plane", args=(A("size", "number", "边长"), A("location", "vec3", "放在哪 [x y z]")), opts=_COMMON,
    returns="dict", doc="创建平面",
    examples=("创建平面 20 [0 0 0]",))
def mesh_plane(size, location, **kw):
    return _build("Plane", *mk.plane(size), kw, location)


@op("mesh.grid", args=(A("size", "number", "边长"), A("segments", "int", "每边切成几段"),
                       A("location", "vec3", "放在哪 [x y z]")),
    opts=_COMMON + (O("x", "int", None, "单独指定 X 方向分段"),
                    O("y", "int", None, "单独指定 Y 方向分段")),
    returns="dict", doc="创建栅格面（地形、布料常用）",
    examples=("创建栅格 4 4 [0 0 0]",))
def mesh_grid(size, segments, location, x=None, y=None, **kw):
    return _build("Grid", *mk.grid(size, x or segments, y or segments), kw, location)


@op("mesh.circle", args=(A("radius", "number", "半径"), A("location", "vec3", "放在哪 [x y z]")),
    opts=_COMMON + (O("segments", "int", 32, "分段数"), O("fill", "bool", True, "填充成面")),
    returns="dict", doc="创建圆形",
    examples=("创建圆 1.5 [0 0 0]",))
def mesh_circle(radius, location, segments=32, fill=True, **kw):
    return _build("Circle", *mk.circle(radius, segments, fill), kw, location)


@op("mesh.cylinder", args=(A("radius", "number", "半径"), A("depth", "number", "高度"),
                           A("location", "vec3", "放在哪 [x y z]")),
    opts=_COMMON + (O("segments", "int", 32, "分段数"),),
    returns="dict", doc="创建圆柱",
    examples=("创建圆柱 0.35 3 [0 0 1.5]",))
def mesh_cylinder(radius, depth, location, segments=32, **kw):
    return _build("Cylinder", *mk.cylinder(radius, depth, segments), kw, location)


@op("mesh.cone", args=(A("radius", "number", "底面半径"), A("depth", "number", "高度"),
                       A("location", "vec3", "放在哪 [x y z]")),
    opts=_COMMON + (O("segments", "int", 32, "分段数"),),
    returns="dict", doc="创建圆锥",
    examples=("创建圆锥 1 2 [0 0 1]",))
def mesh_cone(radius, depth, location, segments=32, **kw):
    return _build("Cone", *mk.cone(radius, depth, segments), kw, location)


@op("mesh.sphere", args=(A("radius", "number", "半径"), A("location", "vec3", "放在哪 [x y z]")),
    opts=_COMMON + (O("segments", "int", 32, "经向分段"), O("rings", "int", 16, "纬向分段")),
    returns="dict", doc="创建球体",
    examples=("创建球体 0.8 [0 0 1]",))
def mesh_sphere(radius, location, segments=32, rings=16, **kw):
    return _build("Sphere", *mk.uv_sphere(radius, segments, rings), kw, location)


@op("mesh.torus", args=(A("major", "number", "主半径"), A("minor", "number", "管子半径"),
                        A("location", "vec3", "放在哪 [x y z]")),
    opts=_COMMON + (O("segments", "int", 32, "主分段"), O("rings", "int", 12, "次分段")),
    returns="dict", doc="创建圆环",
    examples=("创建圆环 1 0.25 [0 0 1]",))
def mesh_torus(major, minor, location, segments=32, rings=12, **kw):
    return _build("Torus", *mk.torus(major, minor, segments, rings), kw, location)


@op("mesh.fromData", args=(A("verts", "block", "顶点坐标表 [[x y z] ...]"),
                           A("faces", "block", "面索引表 [[0 1 2 3] ...]", nullable=True),
                           A("location", "vec3", "放在哪 [x y z]")),
    opts=_COMMON + (O("edges", "block", None, "边索引表 [[0 1] ...]"),),
    returns="dict", doc="用点和面的原始数据直接建网格",
    examples=('按数据建网格 [[0 0 0][1 0 0][1 1 0]] [[0 1 2]] [0 0 0]',))
def mesh_from_data(verts, faces=None, location=None, edges=None, **kw):
    vs = [[float(c) for c in v] for v in verts]
    fs = [tuple(int(i) for i in f) for f in (faces or [])]
    es = [tuple(int(i) for i in e) for e in (edges or [])]
    for f in fs:
        for i in f:
            _bl.clamp_index(i, len(vs))
    return _build("Mesh", vs, es, fs, kw, location)


@op("mesh.loft",
    args=(A("sections", "block", "截面环数组；每环由相同数量的三维点组成"),
          A("location", "vec3", "放在哪 [x y z]")),
    opts=_COMMON + (O("caps", "bool", True, "封住首尾截面"),),
    returns="dict", doc="连接一串有序截面环，放样成封闭或开口网格",
    examples=('截面放样 [[[-1 -1 0][-1 1 0][1 1 0][1 -1 0]] '
              '[[-0.7 -0.7 2][-0.7 0.7 2][0.7 0.7 2][0.7 -0.7 2]]] [0 0 0]',))
def mesh_loft(sections, location, caps=True, **kw):
    if not isinstance(sections, (list, tuple)) or len(sections) < 2:
        raise OpError("bad_type", op="mesh.loft", param="sections",
                      expect="至少两圈截面", got=str(type(sections).__name__))
    rings = []
    try:
        for ring in sections:
            if not isinstance(ring, (list, tuple)):
                raise TypeError("截面必须是点数组")
            points = []
            for point in ring:
                if not isinstance(point, (list, tuple)) or len(point) != 3:
                    raise TypeError("每个点必须是三维坐标 [x y z]")
                xyz = tuple(float(c) for c in point)
                if not all(math.isfinite(c) for c in xyz):
                    raise ValueError("坐标必须是有限数值")
                points.append(xyz)
            rings.append(points)
    except (TypeError, ValueError) as exc:
        raise OpError("bad_type", op="mesh.loft", param="sections",
                      expect="每个截面由三维坐标组成", got=str(exc)) from exc
    count = len(rings[0])
    if count < 3 or any(len(ring) != count for ring in rings):
        raise OpError("bad_type", op="mesh.loft", param="sections",
                      expect="每圈至少三个、且各圈点数相同", got=str([len(r) for r in rings]))

    verts = [point for ring in rings for point in ring]
    faces = []
    for section in range(len(rings) - 1):
        start, next_start = section * count, (section + 1) * count
        for i in range(count):
            j = (i + 1) % count
            faces.append((start + i, start + j, next_start + j, next_start + i))
    if caps:
        faces.append(tuple(reversed(range(count))))
        end = (len(rings) - 1) * count
        faces.append(tuple(range(end, end + count)))
    return _build("Loft", verts, [], faces, kw, location)


@op("mesh.data", args=(A("object", "object", "物体"),),
    opts=(O("normals", "bool", False,
            "连法线一起给：点法线和面法线各一张表"),),
    returns="dict", doc="读回网格的点 / 边 / 面原始数据",
    examples=("读取网格 板",
              "读取网格.法线 板"))
def mesh_data(object, normals=False):  # noqa: A002
    ob = _bl.resolve_object(object)
    verts, edges, faces = _bl.read_mesh(ob)
    out = {"name": ob.name,
           "verts": [[round(c, 6) for c in v] for v in verts],
           "edges": [list(e) for e in edges],
           "faces": [list(f) for f in faces]}
    # 法线要扫一遍全部面才算得出来，几十万面的网格上不便宜。
    # 大多数调用只想要点和面，所以默认不算，要才给。
    if normals:
        out["vertNormals"] = [[round(c, 6) for c in n]
                              for n in mk.vertex_normals(verts, faces)]
        out["faceNormals"] = [[round(c, 6) for c in mk.face_normal(verts, f)]
                              for f in faces]
    return out


@op("mesh.stats", args=(A("object", "object", "物体"),), opts=(),
    returns="dict", doc="网格统计：点线面数量、包围盒、总面积")
def mesh_stats(object):  # noqa: A002
    ob = _bl.resolve_object(object)
    verts, edges, faces = _bl.read_mesh(ob)
    lo, hi = mk.bbox(verts)
    area = sum(mk.face_area(verts, f) for f in faces)
    return {"name": ob.name, "verts": len(verts), "edges": len(edges),
            "faces": len(faces), "min": [round(v, 6) for v in lo],
            "max": [round(v, 6) for v in hi],
            "size": [round(hi[i] - lo[i], 6) for i in range(3)],
            "area": round(area, 6)}


def _shade(object, smooth):  # noqa: A002
    ob = _bl.resolve_object(object)
    for p in _bl.mesh_of(ob).polygons:
        p.use_smooth = bool(smooth)
    return _bl.obj_info(ob)


@op("mesh.smooth", args=(A("object", "object", "物体"),), opts=(),
    returns="dict", doc="改成平滑着色（返回物体本身，可以接着用 | 往下写）",
    examples=("创建球体 1 [0 0 0] | 平滑",))
def mesh_smooth(object):  # noqa: A002
    return _shade(object, True)


@op("mesh.flat", args=(A("object", "object", "物体"),), opts=(),
    returns="dict", doc="改成平直着色")
def mesh_flat(object):  # noqa: A002
    return _shade(object, False)


@op("mesh.recalcNormals", args=(A("object", "object", "物体"),),
    opts=(O("inside", "bool", False, "翻向内侧"),),
    returns="dict", doc="按几何中心重算面朝向（简化版法线修正）")
def mesh_recalc_normals(object, inside=False):  # noqa: A002
    ob = _bl.resolve_object(object)
    verts, edges, faces = _bl.read_mesh(ob)
    if not faces:
        raise OpError("no_mesh", name=ob.name)
    center = mk.centroid(verts)
    flipped = 0
    out = []
    for f in faces:
        n = mk.face_normal(verts, f)
        outward = mk.sub(mk.centroid([verts[i] for i in f]), center)
        facing = mk.dot(n, outward)
        want_flip = (facing < 0) if not inside else (facing > 0)
        if want_flip:
            out.append(tuple(reversed(f)))
            flipped += 1
        else:
            out.append(tuple(f))
    _bl.write_mesh(ob, verts, edges, out)
    return dict(_bl.obj_info(ob), flipped=flipped)

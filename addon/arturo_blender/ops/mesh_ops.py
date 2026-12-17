"""建模：图元创建与网格数据读写。"""

from __future__ import annotations

import math

from ..core import meshkernel as mk
from ..core.registry import A, O, OpError, fuse_signs, op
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


def _spots(location) -> list:
    """把「一个位置」或「一批位置」统一成位置表（F 类创建词的入口）。

    `[0 0 0]` 是一个位置；`[[0 0 0] [0 0 1]]` 是一排。
    写 null 也是一个位置（交给下游按默认处理），不是「零个」——
    创建词给空表没有任何意义，所以明确报错，别静默建出空气。
    """
    if location is None:
        return [None]
    return _bl.vec3_rows(location, op_id="mesh.build", param="location")


def _label(template, default_name, index, total):
    """`.名称` 里的 `###` 换成三位序号；一批而没写模板时，让 Blender 自己加后缀。"""
    if not template:
        return default_name
    if "###" in template:
        return template.replace("###", f"{index + 1:03d}")
    return template


def _build(default_name, verts, edges, faces, kw, location=None):
    """建一个 —— 给一批位置就建一排（R1：一个位置还是一个字典）。"""
    spots = _spots(location)
    total = len(spots)
    out = []
    for i, spot in enumerate(spots):
        # 每个物体一份独立的点面表：Blender 会自己拷一份，但别让两个物体
        # 共享同一个 Python 列表，将来在别处原地改会互相污染。
        ob = _bl.new_mesh_object(_label(kw.get("name"), default_name, i, total),
                                 [list(v) for v in verts], list(edges),
                                 [tuple(f) for f in faces])
        out.append(_place(ob, spot, kw.get("rotation"), kw.get("scale"),
                          kw.get("smooth"), kw.get("collection")))
    return out[0] if len(out) == 1 else out


@op("mesh.cube", args=(A("size", "number", "边长"), A("location", "any", "放在哪 [x y z]；给一批位置就建一排")), opts=_COMMON,
    returns="dict", doc="创建立方体",
    examples=("创建立方体 2 [0 0 1]",))
def mesh_cube(size, location, **kw):
    return _build("Cube", *mk.cube(size), kw, location)


@op("mesh.plane", args=(A("size", "number", "边长"), A("location", "any", "放在哪 [x y z]；给一批位置就建一排")), opts=_COMMON,
    returns="dict", doc="创建平面",
    examples=("创建平面 20 [0 0 0]",))
def mesh_plane(size, location, **kw):
    return _build("Plane", *mk.plane(size), kw, location)


@op("mesh.grid", args=(A("size", "number", "边长"), A("segments", "int", "每边切成几段"),
                       A("location", "any", "放在哪 [x y z]；给一批位置就建一排")),
    opts=_COMMON + (O("x", "int", None, "单独指定 X 方向分段"),
                    O("y", "int", None, "单独指定 Y 方向分段")),
    returns="dict", doc="创建栅格面（地形、布料常用）",
    examples=("创建栅格 4 4 [0 0 0]",))
def mesh_grid(size, segments, location, x=None, y=None, **kw):
    return _build("Grid", *mk.grid(size, x or segments, y or segments), kw, location)


@op("mesh.circle", args=(A("radius", "number", "半径"), A("location", "any", "放在哪 [x y z]；给一批位置就建一排")),
    opts=_COMMON + (O("segments", "int", 32, "分段数"), O("fill", "bool", True, "填充成面")),
    returns="dict", doc="创建圆形",
    examples=("创建圆 1.5 [0 0 0]",))
def mesh_circle(radius, location, segments=32, fill=True, **kw):
    return _build("Circle", *mk.circle(radius, segments, fill), kw, location)


@op("mesh.cylinder", args=(A("radius", "number", "半径"), A("depth", "number", "高度"),
                           A("location", "any", "放在哪 [x y z]；给一批位置就建一排")),
    opts=_COMMON + (O("segments", "int", 32, "分段数"),),
    returns="dict", doc="创建圆柱",
    examples=("创建圆柱 0.35 3 [0 0 1.5]",))
def mesh_cylinder(radius, depth, location, segments=32, **kw):
    return _build("Cylinder", *mk.cylinder(radius, depth, segments), kw, location)


@op("mesh.cone", args=(A("radius", "number", "底面半径"), A("depth", "number", "高度"),
                       A("location", "any", "放在哪 [x y z]；给一批位置就建一排")),
    opts=_COMMON + (O("segments", "int", 32, "分段数"),),
    returns="dict", doc="创建圆锥",
    examples=("创建圆锥 1 2 [0 0 1]",))
def mesh_cone(radius, depth, location, segments=32, **kw):
    return _build("Cone", *mk.cone(radius, depth, segments), kw, location)


@op("mesh.sphere", args=(A("radius", "number", "半径"), A("location", "any", "放在哪 [x y z]；给一批位置就建一排")),
    opts=_COMMON + (O("segments", "int", 32, "经向分段"), O("rings", "int", 16, "纬向分段")),
    returns="dict", doc="创建球体",
    examples=("创建球体 0.8 [0 0 1]",))
def mesh_sphere(radius, location, segments=32, rings=16, **kw):
    return _build("Sphere", *mk.uv_sphere(radius, segments, rings), kw, location)


@op("mesh.torus", args=(A("major", "number", "主半径"), A("minor", "number", "管子半径"),
                        A("location", "any", "放在哪 [x y z]；给一批位置就建一排")),
    opts=_COMMON + (O("segments", "int", 32, "主分段"), O("rings", "int", 12, "次分段")),
    returns="dict", doc="创建圆环",
    examples=("创建圆环 1 0.25 [0 0 1]",))
def mesh_torus(major, minor, location, segments=32, rings=12, **kw):
    return _build("Torus", *mk.torus(major, minor, segments, rings), kw, location)


@op("mesh.text",
    args=(A("text", "string", "要写入文本物体的内容"),
          A("size", "number", "文字尺寸"),
          A("location", "any", "放在哪 [x y z]；给一批位置就建一排")),
    opts=(), returns="dict", doc="创建 Blender 文本物体，不转换为曲线",
    examples=('创建文本 "Hello, Blender" 1 [0 0 0]',))
def mesh_text(text, size, location):
    size = float(size)
    if not math.isfinite(size) or size <= 0:
        raise OpError("bad_type", op="mesh.text", param="size",
                      expect="大于 0 的有限数字", got=str(size))

    b = _bl.bpy()
    curve = b.data.curves.new(name="Text", type="FONT")
    ob = None
    try:
        curve.body = str(text)
        curve.size = size
        ob = b.data.objects.new("Text", curve)
        ob.location = tuple(location)
        _bl.target_collection().objects.link(ob)
    except Exception:
        if ob is not None:
            b.data.objects.remove(ob, do_unlink=True)
        if getattr(curve, "users", 0) == 0:
            b.data.curves.remove(curve)
        raise

    result = _bl.obj_info(ob, with_mesh=False)
    result.update({"text": curve.body, "size": round(float(curve.size), 6)})
    return result


@op("mesh.fromData", args=(A("verts", "block", "顶点坐标表 [[x y z] ...]"),
                           A("faces", "block", "面索引表 [[0 1 2 3] ...]", nullable=True),
                           A("location", "any", "放在哪 [x y z]；给一批位置就建一排")),
    opts=_COMMON + (O("edges", "block", None, "边索引表 [[0 1] ...]"),),
    returns="dict", doc="用点和面的原始数据直接建网格",
    examples=('按数据建网格 [[0 0 0][0 -1 0][1 0 0]] [[0 1 2]] [0 0 0]',))
def mesh_from_data(verts, faces=None, location=None, edges=None, **kw):
    # Arturo 会把负号当成独立运算符；原始网格数据块里的 `[0 -1 0]`
    # 会成为 `[0, "-", 1, 0]`，在这里把它粘回一个负数。
    vs = [[float(c) for c in fuse_signs(v)] for v in verts]
    fs = [tuple(int(i) for i in fuse_signs(f)) for f in (faces or [])]
    es = [tuple(int(i) for i in fuse_signs(e)) for e in (edges or [])]
    for f in fs:
        for i in f:
            _bl.clamp_index(i, len(vs))
    return _build("Mesh", vs, es, fs, kw, location)


@op("mesh.loft",
    args=(A("sections", "block", "至少两圈截面；每圈至少三点、点数相同，且为有限三维坐标"),
          A("location", "any", "放在哪 [x y z]；给一批位置就建一排")),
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
                point = fuse_signs(point)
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


@op("mesh.data", args=(A("objects", "objects", "物体，一个或一批"),),
    opts=(O("normals", "bool", False,
            "连法线一起给：点法线和面法线各一张表"),),
    returns="any", doc="读回网格的点 / 边 / 面原始数据（一个物体或一批）",
    examples=("读取网格 板",
              "读取网格.法线 板",
              "找物体 \"灯_*\" | 读取网格"))
def mesh_data(objects, normals=False):
    def one(ob):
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

    if isinstance(objects, (list, tuple)) and not objects:
        return []
    return _bl.fan_out(objects, one)


@op("mesh.stats", args=(A("objects", "objects", "物体，一个或一批"),), opts=(),
    returns="any", doc="网格统计：点 / 边 / 面数量、包围盒、总面积（一个物体或一批）",
    examples=("网格统计 板",
              "找物体 \"灯_*\" | 网格统计"))
def mesh_stats(objects):
    def one(ob):
        verts, edges, faces = _bl.read_mesh(ob)
        lo, hi = mk.bbox(verts)
        area = sum(mk.face_area(verts, f) for f in faces)
        return {"name": ob.name, "verts": len(verts), "edges": len(edges),
                "faces": len(faces), "min": [round(v, 6) for v in lo],
                "max": [round(v, 6) for v in hi],
                "size": [round(hi[i] - lo[i], 6) for i in range(3)],
                "area": round(area, 6)}

    if isinstance(objects, (list, tuple)) and not objects:
        return []
    return _bl.fan_out(objects, one)


def _shade(object, smooth):  # noqa: A002
    ob = _bl.resolve_object(object)
    for p in _bl.mesh_of(ob).polygons:
        p.use_smooth = bool(smooth)
    return _bl.obj_info(ob)


def mesh_smooth(object):  # noqa: A002
    """旧的平滑着色辅助；用户入口统一为「着色.平滑」。"""
    return _shade(object, True)


def mesh_flat(object):  # noqa: A002
    """旧的平直着色辅助；用户入口统一为「着色.平直」。"""
    return _shade(object, False)


@op("mesh.shade", args=(A("objects", "objects", "物体或物体集"),),
    opts=(O("smooth", "bool", False, "将目标面设为平滑着色"),
          O("flat", "bool", False, "将目标面设为平直着色"),
          O("face", "bool", False, "只修改当前选中的面")),
    returns="any", doc="无层级属性时修改对象或物体集合并使用平滑着色；.平滑 / .平直选择方式，.面只改当前选中的面",
    examples=("着色 板", "着色.平滑 板", "着色.平直 板",
              "选朝向面 板 [0 0 1] | 着色.面"))
def mesh_shade(objects, smooth=False, flat=False, face=False):
    if smooth and flat:
        raise OpError("bad_type", op="mesh.shade", param="shading",
                      expect="平滑 / 平直只能选一种", got="平滑 + 平直")
    use_smooth = not flat
    out = []
    for ob in _bl.resolve_objects(objects):
        polygons = list(_bl.mesh_of(ob).polygons)
        if face:
            indices = _bl.get_selection(ob, "faces", required=False)
            if not indices:
                raise OpError("no_selection", name=ob.name)
        else:
            indices = range(len(polygons))
        for index in indices:
            i = _bl.clamp_index(int(index), len(polygons))
            polygons[i].use_smooth = bool(use_smooth)
        out.append(_bl.obj_info(ob))
    return _bl.shaped(objects, out)


@op("mesh.recalcNormals",
    args=(A("objects", "objects", "物体，一个或一批"),),
    opts=(O("inside", "bool", False, "翻向内侧"),),
    returns="any", doc="按几何中心重算面朝向（简化版法线修正）",
    examples=("重算法线 球",
              '重算法线 (找物体 "块_*")'))
def mesh_recalc_normals(objects, inside=False):
    """每个物体按**自己的**几何中心判内外，不拿整批的中心（R9）。"""

    def one(ob):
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

    return _bl.fan_out(objects, one)

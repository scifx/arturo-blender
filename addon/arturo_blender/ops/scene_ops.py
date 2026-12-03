"""场景 / 物体 / 集合 操作。"""

from __future__ import annotations

import math

from ..core.registry import A, O, OpError, op
from . import _bl


def _fps(sc) -> float:
    """有效帧率 = fps / fps_base。

    影视工程常用 23.976 / 29.97，Blender 存成 fps=24、fps_base=1.001。
    只读 fps 的话这些工程全算错，而且错得很隐蔽（差 0.1%）。
    """
    r = sc.render
    base = float(getattr(r, "fps_base", 1.0) or 1.0)
    return round(float(getattr(r, "fps", 24)) / base, 6)


@op("scene.info", args=(), opts=(), returns="dict", doc="读取当前场景的总体信息")
def scene_info():
    sc = _bl.scene()
    r = sc.render
    return {
        "name": sc.name,
        "frame": int(sc.frame_current),
        "start": int(sc.frame_start),
        "end": int(sc.frame_end),
        "fps": _fps(sc),
        "engine": getattr(r, "engine", ""),
        "resolution": [int(r.resolution_x), int(r.resolution_y)],
        "objects": len(getattr(sc, "objects", []) or []),
    }


@op("scene.now", args=(), opts=(),
    returns="dict",
    doc="现在停在第几帧、帧率多少、换算成秒是多少",
    examples=("当前 | print",
              "此刻: 当前\n打印 此刻\\秒"))
def scene_now():
    # 「场景信息」也有帧和帧率，但那一坨还带着引擎、分辨率、物体数 ——
    # 在逐帧循环里每帧取一次太重，而且读的人也找不着重点。
    # 秒数是算出来的：Blender 只存帧，不存时间。
    sc = _bl.scene()
    fps = _fps(sc)
    frame = int(sc.frame_current)
    # frame_subframe 在渲染运动模糊等场合是小数，正常推帧时为 0
    sub = float(getattr(sc, "frame_subframe", 0.0) or 0.0)
    return {
        "frame": frame,
        "subframe": round(sub, 6),
        "fps": fps,
        "seconds": round((frame + sub) / fps, 6) if fps else 0.0,
        "start": int(sc.frame_start),
        "end": int(sc.frame_end),
        "duration": round((int(sc.frame_end) - int(sc.frame_start) + 1) / fps, 6)
        if fps else 0.0,
    }


@op("scene.objects", args=(),
    opts=(O("type", "string", None, "只列某种类型，如 MESH / CAMERA / LIGHT"),),
    returns="block", doc="列出场景里的物体")
def scene_objects(type=None):  # noqa: A002
    out = []
    for ob in _bl.scene().objects:
        if type and getattr(ob, "type", "") != str(type).upper():
            continue
        out.append(_bl.obj_info(ob, with_mesh=False))
    return out


@op("object.selected", args=(), opts=(),
    returns="block", doc="列出此刻在视图里被选中的物体",
    examples=("选中的 | 隐藏",))
def object_selected():
    out = []
    for ob in _bl.scene().objects:
        try:
            if ob.select_get():
                out.append(_bl.obj_info(ob, with_mesh=False))
        except Exception:  # noqa: BLE001
            # 替身/无 view_layer 的环境拿不到选中态，退回内部标记
            if getattr(ob, "_selected", False):
                out.append(_bl.obj_info(ob, with_mesh=False))
    return out


def _glob(pattern: str, name: str) -> bool:
    import fnmatch  # noqa: PLC0415
    return fnmatch.fnmatchcase(name, pattern)


@op("object.find", args=(A("pattern", "string", "名字通配，如 shard* 或 *"),),
    opts=(O("type", "string", None, "只要某种类型，如 MESH / LIGHT"),
          O("collection", "string", None, "只在某个集合里找")),
    returns="block", doc="按名字通配（和类型）找出一批物体",
    examples=('找物体 "shard*"', '找物体.类型: "MESH" "*"'))
def object_find(pattern, type=None, collection=None):  # noqa: A002
    b = _bl.bpy()
    pool = _bl.scene().objects
    if collection:
        coll = b.data.collections.get(collection)
        if coll is None:
            raise OpError("no_object", name=str(collection))
        pool = list(coll.objects)
    want = str(type).upper() if type else None
    out = []
    for ob in pool:
        if want and getattr(ob, "type", "") != want:
            continue
        if not _glob(str(pattern), ob.name):
            continue
        out.append(_bl.obj_info(ob, with_mesh=False))
    return out


@op("collection.objects", args=(A("collection", "string", "集合名"),),
    opts=(O("recursive", "bool", False, "连子集合一起"),),
    returns="block", doc="列出某个集合里的物体",
    examples=('集合内 "建筑"', '集合内.递归 "建筑"'))
def collection_objects(collection, recursive=False):
    b = _bl.bpy()
    coll = b.data.collections.get(collection)
    if coll is None:
        raise OpError("no_object", name=str(collection))
    seen, out, stack = set(), [], [coll]
    while stack:
        c = stack.pop()
        for ob in c.objects:
            if ob.name not in seen:
                seen.add(ob.name)
                out.append(_bl.obj_info(ob, with_mesh=False))
        if recursive:
            stack.extend(getattr(c, "children", []))
    return out


def _vis(objects, hidden: bool, viewport, render, select):
    """隐藏/显示共用的实现。

    不写任何属性 = 只管视图（最常用）。写了属性 = 只按写了的来。
    这样 `隐藏 物体集` 够短，而 `隐藏 物体集 .渲染` 又能精确地只关渲染。
    """
    obs = _bl.resolve_objects(objects)
    picked = [k for k, v in (("viewport", viewport), ("render", render),
                             ("select", select)) if v]
    if not picked:
        picked = ["viewport"]
    out = []
    for ob in obs:
        if "viewport" in picked:
            ob.hide_viewport = hidden
            if hasattr(ob, "hide_set"):
                try:
                    ob.hide_set(hidden)
                except Exception:  # noqa: BLE001
                    pass
        if "render" in picked:
            ob.hide_render = hidden
        if "select" in picked:
            ob.hide_select = hidden
        out.append(_bl.obj_info(ob, with_mesh=False))
    return _bl.shaped(objects, out)


_VIS_OPTS = (O("viewport", "bool", False, "视图里藏起来"),
             O("render", "bool", False, "渲染时排除"),
             O("select", "bool", False, "禁止被选中"))


@op("object.hide", args=(A("objects", "objects", "一个或一批物体"),),
    opts=_VIS_OPTS, returns="any", doc="藏起来。不写属性就只藏视图",
    examples=("隐藏 柱子", '找物体 "辅助*" | 隐藏 .渲染 .选取'))
def object_hide(objects, viewport=False, render=False, select=False):
    return _vis(objects, True, viewport, render, select)


@op("object.show", args=(A("objects", "objects", "一个或一批物体"),),
    opts=_VIS_OPTS, returns="any", doc="放出来。不写属性就只管视图",
    examples=("显示 柱子",))
def object_show(objects, viewport=False, render=False, select=False):
    return _vis(objects, False, viewport, render, select)


@op("object.get", args=(A("object", "object", "物体名或物体字典"),), opts=(),
    returns="dict", doc="读取一个物体的详细信息（含网格统计）")
def object_get(object):  # noqa: A002
    b = _bl.bpy()
    try:
        # 父级刚改过平移/旋转/缩放时，子物体的 matrix_world 可能还是上一帧；
        # 读取“世界位置”前刷新依赖图，确保返回的是这次变换的结果。
        b.context.view_layer.update()
    except Exception:  # noqa: BLE001
        pass
    return _bl.obj_info(_bl.resolve_object(object))


@op("object.delete", args=(A("objects", "objects", "一个或一批要删除的物体"),),
    opts=(), returns="any", doc="删掉物体")
def object_delete(objects):
    out = []
    for ob in _bl.resolve_objects(objects):
        name = ob.name
        _bl.clear_selection(name)
        data = getattr(ob, "data", None)
        _bl.bpy().data.objects.remove(ob, do_unlink=True)
        if data is not None and getattr(data, "users", 0) == 0:
            try:
                _bl.bpy().data.meshes.remove(data)
            except Exception:  # noqa: BLE001
                pass
        out.append({"deleted": name})
    return _bl.shaped(objects, out)


@op("object.rename", args=(A("objects", "objects", "一个或一批物体"),
                           A("name", "string", "新名称；批量时可带 # 号占位")),
    opts=(O("start", "int", 1, "编号从几开始"),),
    returns="any", doc="改名。名字里的 ### 会换成序号（位数照写几个 #）",
    examples=('改名 柱子 "主柱"', '找物体 "Cube*" | 改名 "柱_###"'))
def object_rename(objects, name, start=1):
    import re  # noqa: PLC0415
    obs = _bl.resolve_objects(objects)
    pat = re.search(r"#+", str(name))
    out = []
    for i, ob in enumerate(obs):
        old = ob.name
        if pat:
            num = str(start + i).zfill(len(pat.group(0)))
            new = str(name)[:pat.start()] + num + str(name)[pat.end():]
        else:
            new = str(name)
        _bl.clear_selection(old)
        ob.name = new
        out.append({"name": ob.name, "previous": old})
    return _bl.shaped(objects, out)


def _set_loc(ob, location, relative):
    base = tuple(ob.location) if relative else (0.0, 0.0, 0.0)
    ob.location = tuple(base[i] + location[i] for i in range(3))
    return _bl.obj_info(ob, with_mesh=False)


@op("object.moveTo", args=(A("object", "object", "物体"), A("location", "vec3", "放到哪 [x y z]")),
    opts=(), returns="dict", doc="把物体放到某个坐标",
    examples=("移到 柱子 [0 0 2]",))
def object_move_to(object, location):  # noqa: A002
    return _set_loc(_bl.resolve_object(object), location, False)


SPACES = {
    "世界": "WORLD", "world": "WORLD", "全局": "WORLD", "global": "WORLD",
    "局部": "LOCAL", "local": "LOCAL", "自身": "LOCAL",
    "父级": "PARENT", "parent": "PARENT",
}


@op("object.move", args=(A("objects", "objects", "物体，一个或一批"),
                         A("offset", "vec3", "挪多少 [x y z]")),
    opts=(O("space", "string", None,
            "按谁的坐标轴走：世界（默认）/ 局部 / 父级"),),
    returns="any", doc="把物体挪一段距离（相对当前位置）。一个或一批都行",
    examples=("平移 柱子 [0 0 0.5]",
              '平移.坐标系: "局部" 柱子 [0 0 1]',
              '找物体 "灯*" | 平移 [0 0 0.2]'))
def object_move(objects, offset, space=None):
    mode = _bl.lookup(SPACES, space, "坐标系") if space else "WORLD"

    def one(ob):
        # 局部/父级坐标系要按**各自**的朝向换算，不能算一次用到底
        d = _rotate_offset(ob, offset, mode) if mode != "WORLD" else offset
        return _set_loc(ob, d, True)

    return _bl.fan_out(objects, one)


def _rotate_offset(ob, offset, mode: str):
    """把一段「局部/父级坐标系下的位移」换算成世界位移。

    **只转方向，不乘缩放** —— 让 scale 2 的物体「沿自身 Z 走 1 米」真的走
    1 米，而不是 2 米。Blender 界面里按 G Z Z 也是这个行为。
    用 `to_quaternion()` 而不是 `to_3x3()`，差别就在这儿。
    """
    import bpy

    d = _bl.vec3(offset)
    # 刚改过 rotation_euler 的话，matrix_world 里还是**旧**矩阵 ——
    # Blender 要等依赖图刷新才重算。不强制刷一下，「转 90° 再沿局部 X 走」
    # 会按没转之前的朝向走，而且一声不吭。
    bpy.context.view_layer.update()
    if mode == "PARENT":
        par = getattr(ob, "parent", None)
        if par is None:
            return d          # 没有父级，父级坐标系就是世界坐标系
        q = par.matrix_world.to_quaternion()
    else:
        q = ob.matrix_world.to_quaternion()
    # 真机的 Quaternion 只跟 Vector 相乘，不收普通元组。
    from mathutils import Vector

    return tuple(q @ Vector(d))


@op("object.rotate", args=(A("objects", "objects", "物体，一个或一批"),
                           A("rotation", "vec3", "角度 [x y z]")),
    opts=(O("relative", "bool", False, "在当前角度上叠加"),),
    returns="any", doc="旋转物体（角度制）。一个或一批都行",
    examples=("旋转 柱子 [0 0 30]",
              '找物体 "柱*" | 旋转.相对 [0 0 15]'))
def object_rotate(objects, rotation, relative=False):
    rad = tuple(math.radians(a) for a in rotation)

    def one(ob):
        base = tuple(ob.rotation_euler) if relative else (0.0, 0.0, 0.0)
        ob.rotation_euler = tuple(base[i] + rad[i] for i in range(3))
        return _bl.obj_info(ob, with_mesh=False)

    return _bl.fan_out(objects, one)


@op("object.scale", args=(A("objects", "objects", "物体，一个或一批"),
                          A("factor", "vec3", "倍数 [x y z]")),
    opts=(O("relative", "bool", False, "在当前缩放上叠加"),),
    returns="any", doc="缩放物体。一个或一批都行",
    examples=("缩放 柱子 [1 1 2]",
              '找物体 "碎块_*" | 缩放 [0.9 0.9 0.9]'))
def object_scale(objects, factor, relative=False):
    def one(ob):
        if relative:
            ob.scale = tuple(ob.scale[i] * factor[i] for i in range(3))
        else:
            ob.scale = tuple(factor)
        return _bl.obj_info(ob, with_mesh=False)

    return _bl.fan_out(objects, one)


@op("object.duplicate", args=(A("object", "object", "要复制的物体"),
                              A("location", "vec3", "副本放到哪 [x y z]")),
    opts=(O("name", "string", None, "副本的名字"),
          O("linked", "bool", False, "关联复制（共享网格数据）")),
    returns="dict", doc="复制一个物体",
    examples=("复制物体 柱子 [3 3 1]",))
def object_duplicate(object, location, name=None, linked=False):  # noqa: A002
    ob = _bl.resolve_object(object)
    data = ob.data
    if data is not None and not linked and hasattr(data, "copy"):
        data = data.copy()
    new = _bl.bpy().data.objects.new(name or f"{ob.name}.copy", data)
    new.location = tuple(location) if location is not None else tuple(ob.location)
    new.rotation_euler = tuple(getattr(ob, "rotation_euler", (0, 0, 0)))
    new.scale = tuple(ob.scale)
    _bl.target_collection().objects.link(new)
    return _bl.obj_info(new)


@op("object.parent",
    args=(A("child", "objects", "一个或一批子物体"),
          A("parent", "object", "父物体")),
    opts=(O("keepTransform", "bool", True, "保持世界变换"),),
    returns="any", doc="把一个或一批子物体挂到同一个父物体下面",
    examples=("设置父子 轮子 车身",
              '找物体 "轮子_*" | 设置父子.保持变换 车身'))
def object_parent(child, parent, keepTransform=True):  # noqa: N803
    # 空数组是有效的零件流；非空输入中的无效名字仍交给解析器明确报错。
    if isinstance(child, (list, tuple)) and not child:
        children = []
    else:
        children = _bl.resolve_objects(child)
    p = _bl.resolve_object(parent)
    b = _bl.bpy()
    try:
        # 新建物体刚链接进场景时，matrix_world 可能尚未计算；先刷新，
        # 否则“保持变换”会把单位矩阵当成父级矩阵缓存进去。
        b.context.view_layer.update()
    except Exception:  # noqa: BLE001
        pass

    parent_world = None
    if keepTransform:
        parent_matrix = getattr(p, "matrix_world", None)
        if parent_matrix is not None and hasattr(parent_matrix, "copy"):
            parent_world = parent_matrix.copy()

    out = []
    for c in children:
        world = None
        if keepTransform:
            child_matrix = getattr(c, "matrix_world", None)
            if child_matrix is not None and hasattr(child_matrix, "copy"):
                world = child_matrix.copy()
        c.parent = p
        if (keepTransform and world is not None and parent_world is not None
                and hasattr(c, "matrix_parent_inverse")):
            try:
                c.matrix_parent_inverse = parent_world.inverted()
                # 对已有父级的子物体也保持世界矩阵；对新物体则保持其当前位置。
                c.matrix_world = world
                b.context.view_layer.update()
            except Exception:  # noqa: BLE001
                pass
        out.append(_bl.obj_info(c))

    # 往下流的是原来的子物体，输入一件还一件，输入一批还一批。
    return _bl.shaped(child, out)


@op("object.select", args=(A("objects", "objects", "一个或一批物体"),),
    opts=(O("mode", "string", "set", "set / add / remove"),
          O("active", "bool", True, "同时设为活动物体")),
    returns="any", doc="在 Blender 界面里选中物体")
def object_select(objects, mode="set", active=True):
    b = _bl.bpy()
    obs = _bl.resolve_objects(objects)
    mode = str(mode).lower()
    if mode == "set":
        for o in _bl.scene().objects:
            try:
                o.select_set(False)
            except Exception:  # noqa: BLE001
                break
    out = []
    for ob in obs:
        try:
            ob.select_set(mode != "remove")
        except Exception:  # noqa: BLE001
            pass
        out.append({"name": ob.name, "mode": mode})
    if active and mode != "remove" and obs:
        try:
            b.context.view_layer.objects.active = obs[-1]
        except Exception:  # noqa: BLE001
            pass
    return _bl.shaped(objects, out)


@op("collection.create", args=(A("name", "string", "集合名称"),),
    opts=(O("parent", "string", None, "父集合名称"),),
    returns="dict", doc="新建一个集合（图层/分组）")
def collection_create(name, parent=None):
    b = _bl.bpy()
    coll = b.data.collections.get(name) or b.data.collections.new(name)
    target = b.data.collections.get(parent) if parent else _bl.scene().collection
    if target is None:
        raise OpError("no_object", name=str(parent))
    if coll.name not in [c.name for c in getattr(target, "children", [])]:
        target.children.link(coll)
    return {"name": coll.name, "parent": getattr(target, "name", "")}


@op("collection.link",
    args=(A("objects", "objects", "一个或一批物体"), A("collection", "string", "目标集合")),
    opts=(O("move", "bool", True, "从原集合中移出"),
          O("new", "bool", False, "集合不存在就新建")),
    returns="any", doc="把物体放进某个集合",
    examples=('找物体 "shard*" | 移入集合.新建 "碎块"',))
def collection_link(objects, collection, move=True, new=False):
    b = _bl.bpy()
    obs = _bl.resolve_objects(objects)
    coll = b.data.collections.get(collection)
    if coll is None:
        if not new:
            raise OpError("no_object", name=collection)
        coll = b.data.collections.new(collection)
        _bl.scene().collection.children.link(coll)
    out = []
    for ob in obs:
        if move:
            for c in list(getattr(ob, "users_collection", [])):
                try:
                    c.objects.unlink(ob)
                except Exception:  # noqa: BLE001
                    pass
        if ob.name not in [o.name for o in coll.objects]:
            coll.objects.link(ob)
        out.append({"name": ob.name, "collection": coll.name})
    return _bl.shaped(objects, out)


ORIGINS = {
    "几何中心": "ORIGIN_GEOMETRY", "geometry": "ORIGIN_GEOMETRY",
    "中心": "ORIGIN_GEOMETRY", "包围盒": "ORIGIN_GEOMETRY",
    "质心": "ORIGIN_CENTER_OF_MASS", "mass": "ORIGIN_CENTER_OF_MASS",
    "重心": "ORIGIN_CENTER_OF_MASS",
    "体积中心": "ORIGIN_CENTER_OF_VOLUME", "volume": "ORIGIN_CENTER_OF_VOLUME",
    "游标": "ORIGIN_CURSOR", "cursor": "ORIGIN_CURSOR",
}


@op("object.origin",
    args=(A("objects", "objects", "物体或物体表"),),
    opts=(O("mode", "string", None,
            "挪到哪：几何中心（默认）/ 质心 / 体积中心 / 游标"),
          O("position", "vec3", None,
            "直接指定世界坐标，给了就忽略 mode")),
    returns="any", main_thread=True,
    doc="设置物体中点（原点）。刚体的质心就取这里，摆错了物体会绕着怪轴转",
    examples=("物体中点 杯子",
              '物体中点.方式: "质心" 杯子',
              "物体中点.位置: [0 0 0] 杯子"))
def object_origin(objects, mode=None, position=None):
    import bpy

    obs = _bl.resolve_objects(objects)
    out = []
    for ob in obs:
        bpy.ops.object.select_all(action="DESELECT")
        ob.select_set(True)
        bpy.context.view_layer.objects.active = ob
        if position is not None:
            # 没有「把原点放到任意坐标」的直接接口，官方路子就是
            # 借 3D 游标：先把游标摆过去，再 ORIGIN_CURSOR。用完还原，
            # 免得把用户正在用的游标位置吃掉。
            sc = bpy.context.scene
            keep = tuple(sc.cursor.location)
            sc.cursor.location = _bl.vec3(position)
            try:
                bpy.ops.object.origin_set(type="ORIGIN_CURSOR")
            finally:
                sc.cursor.location = keep
        else:
            kind = _bl.lookup(ORIGINS, mode, "方式") if mode else "ORIGIN_GEOMETRY"
            bpy.ops.object.origin_set(type=kind)
        out.append({"name": ob.name,
                    "origin": [round(c, 6) for c in ob.location]})
    return _bl.shaped(objects, out)

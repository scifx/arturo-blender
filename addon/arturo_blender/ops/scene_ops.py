"""场景 / 物体 / 集合 操作。"""

from __future__ import annotations

import math

from ..core.registry import A, O, OpError, op
from . import _bl


@op("scene.info", args=(), opts=(), returns="dict", doc="读取当前场景的总体信息")
def scene_info():
    sc = _bl.scene()
    r = sc.render
    return {
        "name": sc.name,
        "frame": int(sc.frame_current),
        "start": int(sc.frame_start),
        "end": int(sc.frame_end),
        "fps": int(getattr(r, "fps", 24)),
        "engine": getattr(r, "engine", ""),
        "resolution": [int(r.resolution_x), int(r.resolution_y)],
        "objects": len(getattr(sc, "objects", []) or []),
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
    examples=('找物体 "shard*"', '找物体 "*" .类型: "MESH"'))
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
    examples=('集合内 "建筑"', '集合内 "建筑" .递归'))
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


@op("object.move", args=(A("object", "object", "物体"), A("offset", "vec3", "挪多少 [x y z]")),
    opts=(), returns="dict", doc="把物体挪一段距离（相对当前位置）",
    examples=("平移 柱子 [0 0 0.5]",))
def object_move(object, offset):  # noqa: A002
    return _set_loc(_bl.resolve_object(object), offset, True)


@op("object.rotate", args=(A("object", "object", "物体"), A("rotation", "vec3", "角度 [x y z]")),
    opts=(O("relative", "bool", False, "在当前角度上叠加"),),
    returns="dict", doc="旋转物体（角度制）",
    examples=("旋转 柱子 [0 0 30]",))
def object_rotate(object, rotation, relative=False):  # noqa: A002
    ob = _bl.resolve_object(object)
    rad = tuple(math.radians(a) for a in rotation)
    base = tuple(ob.rotation_euler) if relative else (0.0, 0.0, 0.0)
    ob.rotation_euler = tuple(base[i] + rad[i] for i in range(3))
    return _bl.obj_info(ob, with_mesh=False)


@op("object.scale", args=(A("object", "object", "物体"), A("factor", "vec3", "倍数 [x y z]")),
    opts=(O("relative", "bool", False, "在当前缩放上叠加"),),
    returns="dict", doc="缩放物体",
    examples=("缩放 柱子 [1 1 2]",))
def object_scale(object, factor, relative=False):  # noqa: A002
    ob = _bl.resolve_object(object)
    if relative:
        ob.scale = tuple(ob.scale[i] * factor[i] for i in range(3))
    else:
        ob.scale = tuple(factor)
    return _bl.obj_info(ob, with_mesh=False)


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


@op("object.parent", args=(A("child", "object", "子物体"), A("parent", "object", "父物体")),
    opts=(O("keepTransform", "bool", True, "保持世界变换"),),
    returns="dict", doc="设置父子关系")
def object_parent(child, parent, keepTransform=True):  # noqa: N803
    c = _bl.resolve_object(child)
    p = _bl.resolve_object(parent)
    c.parent = p
    if keepTransform and hasattr(p, "matrix_world") and hasattr(c, "matrix_parent_inverse"):
        try:
            c.matrix_parent_inverse = p.matrix_world.inverted()
        except Exception:  # noqa: BLE001
            pass
    return {"child": c.name, "parent": p.name}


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

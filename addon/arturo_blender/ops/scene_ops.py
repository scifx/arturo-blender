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


@op("object.get", args=(A("object", "object", "物体名或物体字典"),), opts=(),
    returns="dict", doc="读取一个物体的详细信息（含网格统计）")
def object_get(object):  # noqa: A002
    return _bl.obj_info(_bl.resolve_object(object))


@op("object.delete", args=(A("object", "object", "要删除的物体"),), opts=(),
    returns="dict", doc="从场景中删除物体")
def object_delete(object):  # noqa: A002
    ob = _bl.resolve_object(object)
    name = ob.name
    _bl.clear_selection(name)
    data = getattr(ob, "data", None)
    _bl.bpy().data.objects.remove(ob, do_unlink=True)
    if data is not None and getattr(data, "users", 0) == 0:
        try:
            _bl.bpy().data.meshes.remove(data)
        except Exception:  # noqa: BLE001
            pass
    return {"deleted": name}


@op("object.rename", args=(A("object", "object", "物体"), A("name", "string", "新名称")),
    opts=(), returns="dict", doc="重命名物体")
def object_rename(object, name):  # noqa: A002
    ob = _bl.resolve_object(object)
    old = ob.name
    _bl.clear_selection(old)
    ob.name = name
    return {"name": ob.name, "previous": old}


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


@op("object.select", args=(A("object", "object", "物体"),),
    opts=(O("mode", "string", "set", "set / add / remove"),
          O("active", "bool", True, "同时设为活动物体")),
    returns="dict", doc="在 Blender 界面里选中物体")
def object_select(object, mode="set", active=True):  # noqa: A002
    b = _bl.bpy()
    ob = _bl.resolve_object(object)
    mode = str(mode).lower()
    if mode == "set":
        for o in _bl.scene().objects:
            try:
                o.select_set(False)
            except Exception:  # noqa: BLE001
                break
    try:
        ob.select_set(mode != "remove")
    except Exception:  # noqa: BLE001
        pass
    if active and mode != "remove":
        try:
            b.context.view_layer.objects.active = ob
        except Exception:  # noqa: BLE001
            pass
    return {"name": ob.name, "mode": mode}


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
    args=(A("object", "object", "物体"), A("collection", "string", "目标集合")),
    opts=(O("move", "bool", True, "从原集合中移出"),),
    returns="dict", doc="把物体放进某个集合")
def collection_link(object, collection, move=True):  # noqa: A002
    b = _bl.bpy()
    ob = _bl.resolve_object(object)
    coll = b.data.collections.get(collection)
    if coll is None:
        raise OpError("no_object", name=collection)
    if move:
        for c in list(getattr(ob, "users_collection", [])):
            try:
                c.objects.unlink(ob)
            except Exception:  # noqa: BLE001
                pass
    coll.objects.link(ob)
    return {"name": ob.name, "collection": coll.name}

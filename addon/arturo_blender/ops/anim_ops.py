"""动画控制：帧范围、关键帧、标记、插值。"""

from __future__ import annotations

import math

from ..core.registry import A, O, OpError, op
from . import _bl

PATHS = {
    "location": ("location", 3, False),
    "rotation": ("rotation_euler", 3, True),
    "scale": ("scale", 3, False),
}


@op("anim.range", args=(A("start", "int", "从第几帧"), A("end", "int", "到第几帧")),
    opts=(O("fps", "int", None, "帧率，默认不改"),),
    returns="dict", doc="设定时间线从第几帧到第几帧",
    examples=("帧范围 1 48", "帧范围.帧率:25 1 100"))
def anim_range(start, end=None, fps=None):
    sc = _bl.scene()
    sc.frame_start = int(start)
    if end is not None:
        sc.frame_end = int(end)
    if fps is not None:
        sc.render.fps = int(fps)
    return {"start": int(sc.frame_start), "end": int(sc.frame_end),
            "fps": int(getattr(sc.render, "fps", 24))}


@op("anim.frame", args=(A("frame", "int", "帧号"),), opts=(),
    returns="dict", doc="跳到指定帧（会触发帧变化事件）")
def anim_frame(frame):
    sc = _bl.scene()
    sc.frame_set(int(frame))
    return {"frame": int(sc.frame_current)}


def _key(ob, f, attr, val, is_angle=False):
    setattr(ob, attr, tuple(math.radians(a) for a in val) if is_angle else tuple(val))
    ob.keyframe_insert(data_path=attr, frame=f)
    return dict(_bl.obj_info(ob, with_mesh=False), frame=f, keyed=[attr])


@op("anim.keyLocation",
    args=(A("object", "object", "物体"), A("frame", "int", "第几帧"),
          A("location", "vec3", "这一帧在哪 [x y z]")),
    opts=(), returns="dict", doc="记录一个位置关键帧",
    examples=("关键帧位置 球 12 [0 0 4]",))
def anim_key_location(object, frame, location):  # noqa: A002
    return _key(_bl.resolve_object(object), int(frame), "location", location)


@op("anim.keyRotation",
    args=(A("object", "object", "物体"), A("frame", "int", "第几帧"),
          A("rotation", "vec3", "这一帧的角度 [x y z]")),
    opts=(), returns="dict", doc="记录一个旋转关键帧（角度制）",
    examples=("关键帧旋转 风车 24 [0 0 360]",))
def anim_key_rotation(object, frame, rotation):  # noqa: A002
    return _key(_bl.resolve_object(object), int(frame), "rotation_euler", rotation, True)


@op("anim.keyScale",
    args=(A("object", "object", "物体"), A("frame", "int", "第几帧"),
          A("scale", "vec3", "这一帧的缩放 [x y z]")),
    opts=(), returns="dict", doc="记录一个缩放关键帧")
def anim_key_scale(object, frame, scale):  # noqa: A002
    return _key(_bl.resolve_object(object), int(frame), "scale", scale)


@op("anim.key",
    args=(A("object", "object", "物体"), A("frame", "int", "第几帧"),
          A("path", "string", '属性名，如 "hide_viewport"'),
          A("value", "any", "该帧的值", nullable=True)),
    opts=(), returns="dict",
    doc="给任意一个 Blender 属性打关键帧（高级用法）",
    examples=('关键帧 灯 10 "hide_viewport" true',))
def anim_key_any(object, frame, path, value=None):  # noqa: A002
    ob = _bl.resolve_object(object)
    f = int(frame)
    if value is not None:
        try:
            setattr(ob, path, value)
        except Exception as exc:  # noqa: BLE001
            raise OpError("bad_type", op="anim.key", param="path",
                          expect="a writable property", got=str(exc)) from exc
    ob.keyframe_insert(data_path=path, frame=f)
    return dict(_bl.obj_info(ob, with_mesh=False), frame=f, keyed=[path])


@op("anim.keys", args=(A("object", "object", "物体"),), opts=(),
    returns="block", doc="列出物体上所有的关键帧曲线")
def anim_keys(object):  # noqa: A002
    ob = _bl.resolve_object(object)
    out = []
    for fc in _bl.action_fcurves(ob):
        out.append({
            "path": fc.data_path,
            "index": int(getattr(fc, "array_index", 0)),
            "frames": [round(float(kp.co[0]), 3) for kp in fc.keyframe_points],
            "values": [round(float(kp.co[1]), 6) for kp in fc.keyframe_points],
        })
    return out


@op("anim.clear", args=(A("object", "object", "物体"),),
    opts=(O("path", "string", None, "只清除某条数据路径"),),
    returns="dict", doc="清除物体的动画数据")
def anim_clear(object, path=None):  # noqa: A002
    ob = _bl.resolve_object(object)
    bags = _bl.action_channelbags(ob)
    if not bags:
        return {"object": ob.name, "cleared": 0}
    if path is None:
        n = sum(len(b.fcurves) for b in bags)
        ob.animation_data_clear()
        return {"object": ob.name, "cleared": n}
    removed = 0
    for bag in bags:
        for fc in list(bag.fcurves):
            if fc.data_path == path:
                bag.fcurves.remove(fc)
                removed += 1
    return {"object": ob.name, "cleared": removed}


@op("anim.marker", args=(A("name", "string", "标记名"), A("frame", "int", "帧号")),
    opts=(), returns="dict", doc="在时间线上打一个标记")
def anim_marker(name, frame):
    sc = _bl.scene()
    markers = sc.timeline_markers
    existing = markers.get(name) if hasattr(markers, "get") else None
    if existing is not None:
        existing.frame = int(frame)
        mk = existing
    else:
        mk = markers.new(name, frame=int(frame))
    return {"name": mk.name, "frame": int(mk.frame)}


@op("anim.interpolation", args=(A("object", "object", "物体"),
                                A("type", "string", "CONSTANT / LINEAR / BEZIER")),
    opts=(O("path", "string", None, "只作用于某条数据路径"),),
    returns="dict", doc="统一设置关键帧插值方式")
def anim_interpolation(object, type, path=None):  # noqa: A002
    ob = _bl.resolve_object(object)
    fcurves = _bl.action_fcurves(ob)
    if not fcurves:
        return {"object": ob.name, "changed": 0}
    mode = str(type).upper()
    n = 0
    for fc in fcurves:
        if path and fc.data_path != path:
            continue
        for kp in fc.keyframe_points:
            kp.interpolation = mode
            n += 1
    return {"object": ob.name, "interpolation": mode, "changed": n}

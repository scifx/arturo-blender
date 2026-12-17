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

# Blender 5.3 Keyframe.interpolation enum identifiers. Older/newer Blender
# versions may expose a slightly different RNA enum.
KEYFRAME_INTERPOLATIONS = (
    "CONSTANT", "LINEAR", "BEZIER", "SINE", "QUAD", "CUBIC", "QUART",
    "QUINT", "EXPO", "CIRC", "BACK", "BOUNCE", "ELASTIC",
)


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


def _key_batch(objects, frame, attr, values, is_angle=False):
    """一批物体各打各的关键帧 —— 帧号与值都能逐物体给（R2 / R3）。"""
    obs = _bl.resolve_objects(objects)
    n = len(obs)
    frames = [int(_bl.per_scalar(frame, n, i)) for i in range(n)]
    rows = [_bl.per_object(values, n, i) for i in range(n)]
    for row in rows:                     # R8：全部先验坐标，再动手
        if (not isinstance(row, (list, tuple)) or len(row) != 3
                or not all(isinstance(c, (int, float)) and not isinstance(c, bool)
                           for c in row)):
            raise OpError("bad_type", op=f"anim.key{attr}", param="value",
                          expect="三维数值", got=str(row))
    return _bl.shaped(objects, [_key(ob, f, attr, row, is_angle)
                                for ob, f, row in zip(obs, frames, rows)])


def _key(ob, f, attr, val, is_angle=False):
    setattr(ob, attr, tuple(math.radians(a) for a in val) if is_angle else tuple(val))
    ob.keyframe_insert(data_path=attr, frame=f)
    return dict(_bl.obj_info(ob, with_mesh=False), frame=f, keyed=[attr])


@op("anim.keyLocation",
    args=(A("objects", "objects", "物体，一个或一批"), A("frame", "any", "第几帧；一批物体时可以逐个给"),
          A("location", "any", "这一帧在哪 [x y z]；可以逐个给")),
    opts=(), returns="any", doc="记录一个位置关键帧",
    examples=("关键帧位置 球 12 [0 0 4]",
              '关键帧位置 (找物体 "球_*") 12 [[0 0 1] [0 0 2]]'))
def anim_key_location(objects, frame, location):
    return _key_batch(objects, frame, "location", location)


@op("anim.keyRotation",
    args=(A("objects", "objects", "物体，一个或一批"), A("frame", "any", "第几帧；一批物体时可以逐个给"),
          A("rotation", "any", "这一帧的角度 [x y z]；可以逐个给")),
    opts=(), returns="any", doc="记录一个旋转关键帧（角度制）",
    examples=("关键帧旋转 风车 24 [0 0 360]",
              '关键帧旋转 (找物体 "叶_*") 24 [[0 0 90] [0 0 180]]'))
def anim_key_rotation(objects, frame, rotation):
    return _key_batch(objects, frame, "rotation_euler", rotation, True)


@op("anim.keyScale",
    args=(A("objects", "objects", "物体，一个或一批"), A("frame", "any", "第几帧；一批物体时可以逐个给"),
          A("scale", "any", "这一帧的缩放 [x y z]；可以逐个给")),
    opts=(), returns="any", doc="记录一个缩放关键帧",
    examples=("关键帧缩放 球 30 [1 1 1]",
              '关键帧缩放 (找物体 "球_*") 30 [1 1 1]'))
def anim_key_scale(objects, frame, scale):
    return _key_batch(objects, frame, "scale", scale)


@op("anim.key",
    args=(A("objects", "objects", "物体，一个或一批"), A("frame", "any", "第几帧；可以逐个给"),
          A("path", "string", '属性名，如 "hide_viewport"'),
          A("value", "any", "该帧的值", nullable=True)),
    opts=(), returns="any",
    doc="给任意一个 Blender 属性打关键帧（高级用法）",
    examples=('关键帧 灯 10 "hide_viewport" true',
              '关键帧 (找物体 "灯_*") 10 "hide_viewport" true'))
def anim_key_any(objects, frame, path, value=None):
    obs = _bl.resolve_objects(objects)
    n = len(obs)
    frames = [int(_bl.per_scalar(frame, n, i)) for i in range(n)]
    if value is not None:                # R8：先确认每个物体都写得进这个属性
        for ob in obs:
            try:
                getattr(ob, path)
            except Exception as exc:  # noqa: BLE001
                raise OpError("bad_type", op="anim.key", param="path",
                              expect="a writable property", got=str(exc)) from exc

    def one(ob, f):
        if value is not None:
            try:
                setattr(ob, path, value)
            except Exception as exc:  # noqa: BLE001
                raise OpError("bad_type", op="anim.key", param="path",
                              expect="a writable property", got=str(exc)) from exc
        ob.keyframe_insert(data_path=path, frame=f)
        return dict(_bl.obj_info(ob, with_mesh=False), frame=f, keyed=[path])

    return _bl.shaped(objects, [one(ob, f) for ob, f in zip(obs, frames)])


def _visibility_value(value):
    """Normalize visible-state inputs while keeping Arturo logicals native."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        token = value.strip().lower()
        if token in {"开", "开启", "显示", "可见", "true", "yes", "1"}:
            return True
        if token in {"关", "关闭", "隐藏", "不可见", "false", "no", "0"}:
            return False
    raise OpError("bad_type", op="anim.keyVisibility", param="visible",
                  expect="开 / 关 或 Arturo true / false", got=repr(value))


def _key_visibility(ob, visible, frame, paths):
    keyed = []
    for path in paths:
        # Blender stores the inverse of the user-facing visible state.
        setattr(ob, path, not visible)
        inserted = ob.keyframe_insert(data_path=path, frame=frame)
        if inserted is False:
            raise OpError("blender_error",
                          detail=f"无法给 {ob.name}.{path} 插入第 {frame} 帧关键帧")
        # Visibility is discrete; a constant key avoids interpolating through
        # a partial state between adjacent frames.
        for curve in _bl.action_fcurves(ob):
            if curve.data_path != path:
                continue
            for point in curve.keyframe_points:
                if abs(float(point.co[0]) - frame) < 1e-4:
                    point.interpolation = "CONSTANT"
            curve.update()
        keyed.append(path)
    return dict(_bl.obj_info(ob, with_mesh=False),
                visible=visible, frame=frame, keyed=keyed)


@op("anim.keyVisibility",
    args=(A("frame", "int", "插入关键帧的帧号"),
          A("objects", "objects", "一个或多个物体"),
          A("visible", "any", "开 / 关，也可写 Arturo true / false")),
    opts=(O("viewport", "bool", False, "给视图显示状态打关键帧"),
          O("render", "bool", False, "给渲染显示状态打关键帧")),
    returns="any", doc="在指定帧记录物体显示状态；默认视图，.视图 / .渲染指定通道",
    examples=('关键帧显示.视图.渲染 12 "灯" true',),
    attributes_at_start=True)
def anim_key_visibility(frame, objects, visible, viewport=False, render=False):
    is_visible = _visibility_value(visible)
    channels = []
    if viewport:
        channels.append("hide_viewport")
    if render:
        channels.append("hide_render")
    if not channels:
        # Match the existing show/hide vocabulary: without a channel switch,
        # the operation affects viewport visibility only.
        channels = ["hide_viewport"]

    frame = int(frame)
    obs = _bl.resolve_objects(objects)
    results = [_key_visibility(ob, is_visible, frame, channels) for ob in obs]
    return _bl.shaped(objects, results)


@op("anim.keys", args=(A("objects", "objects", "物体，一个或一批"),), opts=(),
    returns="any", doc="列出物体上所有的关键帧曲线（一个物体或一批，平铺）",
    examples=("列出关键帧 柱",
              "找物体 \"灯_*\" | 列出关键帧"))
def anim_keys(objects):
    """一批物体时平铺成一个流，每行带 `物体` 字段（R6）。"""

    def one(ob, _at):
        rows = []
        for fc in _bl.action_fcurves(ob):
            rows.append({
                "object": ob.name,
                "path": fc.data_path,
                "index": int(getattr(fc, "array_index", 0)),
                "frames": [round(float(kp.co[0]), 3) for kp in fc.keyframe_points],
                "values": [round(float(kp.co[1]), 6) for kp in fc.keyframe_points],
            })
        return rows, False

    return _bl.stream_out(objects, one)


@op("anim.clear",
    args=(A("objects", "objects", "物体，一个或一批"),),
    opts=(O("path", "string", None, "只清除某条数据路径"),),
    returns="any", doc="清除物体的动画数据；一批物体各清各的",
    examples=("清除动画 球",
              '清除动画 (找物体 "球_*")'))
def anim_clear(objects, path=None):
    def one(ob):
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

    return _bl.fan_out(objects, one)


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


@op("anim.interpolation",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("type", "string",
            "Blender 关键帧插值枚举；当前版本的完整标识符见下方可用值",
            choices=KEYFRAME_INTERPOLATIONS)),
    opts=(O("path", "string", None, "只作用于某条数据路径"),),
    returns="any", doc="统一设置关键帧插值方式",
    examples=('插值方式 球 "LINEAR"',
              '插值方式 (找物体 "球_*") "BEZIER"'))
def anim_interpolation(objects, type, path=None):  # noqa: A002
    mode = str(type).upper()

    def one(ob):
        fcurves = _bl.action_fcurves(ob)
        if not fcurves:
            return {"object": ob.name, "changed": 0}
        n = 0
        for fc in fcurves:
            if path and fc.data_path != path:
                continue
            for kp in fc.keyframe_points:
                kp.interpolation = mode
                n += 1
        return {"object": ob.name, "interpolation": mode, "changed": n}

    return _bl.fan_out(objects, one)

"""修改器 (Modifiers)。

``settings`` 是一个字典，键名直接对应 bpy 修改器的属性名
（如 ``levels`` / ``thickness`` / ``count``），所以 Blender 新增什么属性，
Arturo 侧立刻就能用，不需要改插件。
"""

from __future__ import annotations

from ..core.registry import A, O, OpError, op
from . import _bl

# 常用修改器的友好别名 → bpy 类型
ALIASES = {
    "subsurf": "SUBSURF", "subdivision": "SUBSURF",
    "solidify": "SOLIDIFY", "mirror": "MIRROR", "array": "ARRAY",
    "bevel": "BEVEL", "screw": "SCREW", "remesh": "REMESH",
    "decimate": "DECIMATE", "wave": "WAVE", "cast": "CAST",
    "displace": "DISPLACE", "simpledeform": "SIMPLE_DEFORM",
    "weld": "WELD", "triangulate": "TRIANGULATE", "wireframe": "WIREFRAME",
    "boolean": "BOOLEAN", "shrinkwrap": "SHRINKWRAP", "smooth": "SMOOTH",
    "curve": "CURVE", "lattice": "LATTICE", "build": "BUILD",
}


def _mod_type(name: str) -> str:
    key = str(name).strip().lower().replace(" ", "").replace("_", "")
    return ALIASES.get(key, str(name).strip().upper().replace(" ", "_"))


def _find(ob, name: str):
    mod = ob.modifiers.get(name)
    if mod is None:
        raise OpError("no_modifier", name=name)
    return mod


def _apply_settings(mod, settings: dict) -> list[str]:
    applied = []
    for key, value in (settings or {}).items():
        if isinstance(value, dict) and "name" in value:
            value = value["name"]
        if isinstance(value, str) and hasattr(mod, key):
            cur = getattr(mod, key)
            if hasattr(cur, "name") or cur is None:  # 物体类属性
                obj = _bl.bpy().data.objects.get(value)
                if obj is not None:
                    value = obj
        if not hasattr(mod, key):
            raise OpError("bad_type", op="modifier.set", param=key,
                          expect=f"a property of {mod.type} modifier", got="unknown")
        setattr(mod, key, value)
        applied.append(key)
    return applied


def _info(mod) -> dict:
    return {"name": mod.name, "type": getattr(mod, "type", ""),
            "show_viewport": bool(getattr(mod, "show_viewport", True))}


@op("modifier.add",
    args=(A("object", "object", "物体"), A("type", "string", "类型，如 subsurf / bevel"),
          A("settings", "dict", "参数字典，如 #[levels: 2]；不用设就写 #[]")),
    opts=(O("name", "string", None, "修改器名称"),),
    returns="dict", doc="加一个修改器（通用入口；常用的几种另有专门的词）",
    examples=('加修改器 柱子 "bevel" #[width: 0.02 segments: 3]',))
def modifier_add(object, type, settings=None, name=None):  # noqa: A002
    return _add(object, type, settings, name)


def _add(object, type, settings=None, name=None):  # noqa: A002
    ob = _bl.resolve_object(object)
    mtype = _mod_type(type)
    mod = ob.modifiers.new(name=name or mtype.title(), type=mtype)
    if mod is None:
        raise OpError("blender_error", detail=f"unknown modifier type: {type}")
    _apply_settings(mod, settings or {})
    # 返回物体本身（带上这次加的修改器名），方便 | 接着写
    return dict(_bl.obj_info(ob), modifier=mod.name)


@op("modifier.subsurf", args=(A("object", "object", "物体"), A("levels", "int", "细分级别")),
    opts=(O("name", "string", None, "修改器名称"),),
    returns="dict", doc="表面细分：让模型变圆滑",
    examples=("细分曲面 柱子 2",))
def modifier_subsurf(object, levels, name=None):  # noqa: A002
    return _add(object, "subsurf", {"levels": int(levels),
                                    "render_levels": int(levels) + 1}, name)


@op("modifier.solidify", args=(A("object", "object", "物体"), A("thickness", "number", "厚度")),
    opts=(O("name", "string", None, "修改器名称"),),
    returns="dict", doc="加厚：给面片做出厚度（墙、壳）",
    examples=("加厚 墙 0.06",))
def modifier_solidify(object, thickness, name=None):  # noqa: A002
    return _add(object, "solidify", {"thickness": float(thickness)}, name)


@op("modifier.bevel", args=(A("object", "object", "物体"), A("width", "number", "倒角宽度"),
                            A("segments", "int", "段数，越大越圆")),
    opts=(O("name", "string", None, "修改器名称"),),
    returns="dict", doc="倒角：把硬边磨圆",
    examples=("倒角 柱子 0.02 3",))
def modifier_bevel(object, width, segments, name=None):  # noqa: A002
    return _add(object, "bevel", {"width": float(width), "segments": int(segments)}, name)


@op("modifier.array", args=(A("object", "object", "物体"), A("count", "int", "总共几个"),
                            A("offset", "vec3", "每个之间错开多少 [x y z]")),
    opts=(O("name", "string", None, "修改器名称"),),
    returns="dict", doc="阵列：复制成一排",
    examples=("阵列 柱子 5 [2 0 0]",))
def modifier_array(object, count, offset, name=None):  # noqa: A002
    return _add(object, "array",
                {"count": int(count), "use_relative_offset": False,
                 "use_constant_offset": True,
                 "constant_offset_displace": [float(v) for v in offset]}, name)


@op("modifier.mirror", args=(A("object", "object", "物体"), A("axis", "string", "轴：x / y / z")),
    opts=(O("name", "string", None, "修改器名称"),),
    returns="dict", doc="镜像：沿某个轴对称复制",
    examples=('镜像 左手 "x"',))
def modifier_mirror(object, axis, name=None):  # noqa: A002
    a = str(axis).strip().lower()
    if a not in ("x", "y", "z"):
        raise OpError("bad_type", op="modifier.mirror", param="axis",
                      expect="x|y|z", got=str(axis))
    return _add(object, "mirror", {"use_axis": [a == "x", a == "y", a == "z"]}, name)


@op("modifier.set",
    args=(A("object", "object", "物体"), A("name", "string", "修改器名称"),
          A("settings", "dict", "要修改的属性字典")),
    opts=(), returns="dict", doc="修改已存在修改器的参数")
def modifier_set(object, name, settings):  # noqa: A002
    ob = _bl.resolve_object(object)
    mod = _find(ob, name)
    keys = _apply_settings(mod, settings)
    return dict(_bl.obj_info(ob), modifier=mod.name, changed=keys)


@op("modifier.list", args=(A("object", "object", "物体"),), opts=(),
    returns="block", doc="列出物体上的全部修改器")
def modifier_list(object):  # noqa: A002
    ob = _bl.resolve_object(object)
    return [_info(m) for m in ob.modifiers]


@op("modifier.remove",
    args=(A("object", "object", "物体"), A("name", "string", "修改器名称")),
    opts=(), returns="dict", doc="删除一个修改器")
def modifier_remove(object, name):  # noqa: A002
    ob = _bl.resolve_object(object)
    mod = _find(ob, name)
    ob.modifiers.remove(mod)
    return {"object": ob.name, "removed": name}


@op("modifier.apply",
    args=(A("object", "object", "物体"), A("name", "string", "修改器名称")),
    opts=(), returns="dict", doc="应用（烘焙）一个修改器到网格")
def modifier_apply(object, name):  # noqa: A002
    b = _bl.bpy()
    ob = _bl.resolve_object(object)
    _find(ob, name)
    try:
        ctx = b.context.copy()
        ctx["object"] = ob
        ctx["active_object"] = ob
        with b.context.temp_override(**ctx):
            b.ops.object.modifier_apply(modifier=name)
    except Exception as exc:  # noqa: BLE001
        raise OpError("blender_error", detail=f"modifier_apply: {exc}") from exc
    return {"object": ob.name, "applied": name}


@op("modifier.move",
    args=(A("object", "object", "物体"), A("name", "string", "修改器名称"),
          A("index", "int", "目标位置（从 0 开始）")),
    opts=(), returns="dict", doc="调整修改器在栈中的顺序")
def modifier_move(object, name, index):  # noqa: A002
    b = _bl.bpy()
    ob = _bl.resolve_object(object)
    _find(ob, name)
    try:
        ctx = b.context.copy()
        ctx["object"] = ob
        with b.context.temp_override(**ctx):
            b.ops.object.modifier_move_to_index(modifier=name, index=int(index))
    except Exception as exc:  # noqa: BLE001
        raise OpError("blender_error", detail=f"modifier_move: {exc}") from exc
    return {"object": ob.name, "name": name, "index": int(index)}

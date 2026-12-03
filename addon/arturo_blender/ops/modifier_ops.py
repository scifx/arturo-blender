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
    args=(A("objects", "objects", "一个或一批物体"), A("type", "string", "类型，如 subsurf / bevel"),
          A("settings", "dict", "参数字典，如 #[levels: 2]；不用设就写 #[]")),
    opts=(O("name", "string", None, "修改器名称"),),
    returns="dict", doc="加一个修改器（通用入口；常用的几种另有专门的词）",
    examples=('加修改器 柱子 "bevel" #[width: 0.02 segments: 3]',))
def modifier_add(objects, type, settings=None, name=None):  # noqa: A002
    return _add(objects, type, settings, name)


def _add(object, type, settings=None, name=None):  # noqa: A002
    """所有修改器词的共用底座 —— 一个物体和一批物体走同一条路。

    改在这里，`细分曲面` `加厚` `倒角` `阵列` `镜像` 一起获得批量能力。
    `shaped()` 保证给一个物体还一个字典、给一批还一批，老脚本不受影响。
    """
    mtype = _mod_type(type)
    out = []
    for ob in _bl.resolve_objects(object):
        mod = ob.modifiers.new(name=name or mtype.title(), type=mtype)
        if mod is None:
            raise OpError("blender_error", detail=f"unknown modifier type: {type}")
        _apply_settings(mod, settings or {})
        # 返回物体本身（带上这次加的修改器名），方便 | 接着写
        out.append(dict(_bl.obj_info(ob), modifier=mod.name))
    return _bl.shaped(object, out)


@op("modifier.subsurf", args=(A("objects", "objects", "一个或一批物体"), A("levels", "int", "细分级别")),
    opts=(O("name", "string", None, "修改器名称"),),
    returns="dict", doc="表面细分：让模型变圆滑",
    examples=("细分曲面 柱子 2",))
def modifier_subsurf(objects, levels, name=None):  # noqa: A002
    return _add(objects, "subsurf", {"levels": int(levels),
                                    "render_levels": int(levels) + 1}, name)


@op("modifier.solidify", args=(A("objects", "objects", "一个或一批物体"), A("thickness", "number", "厚度")),
    opts=(O("name", "string", None, "修改器名称"),),
    returns="dict", doc="加厚：给面片做出厚度（墙、壳）",
    examples=("加厚 墙 0.06",))
def modifier_solidify(objects, thickness, name=None):  # noqa: A002
    return _add(objects, "solidify", {"thickness": float(thickness)}, name)


@op("modifier.bevel", args=(A("objects", "objects", "一个或一批物体"), A("width", "number", "倒角宽度"),
                            A("segments", "int", "段数，越大越圆")),
    opts=(O("name", "string", None, "修改器名称"),
          O("edges", "any", None,
            "只倒这些边（边编号或编号表）。不给就按 angle 或整个物体"),
          O("angle", "number", None,
            "只倒夹角大于这个度数的边，平缓的接缝留着不动")),
    returns="dict", doc="倒角：把硬边磨圆。可以只倒指定的边，或只倒够尖的边",
    examples=("倒角 柱子 0.02 3",
              "倒角.边表: [0 1 2] 柱子 0.05 4",
              "倒角.角度: 45 柱子 0.02 3"))
def modifier_bevel(objects, width, segments, name=None,  # noqa: A002
                   edges=None, angle=None):
    import math

    settings = {"width": float(width), "segments": int(segments)}
    if edges is not None:
        # 「只倒这几条边」在 Blender 里没有直接入口，官方路子是给边刷
        # 权重、再让修改器只认有权重的边。4.x 之后权重从 edge.bevel_weight
        # 搬进了名叫 bevel_weight_edge 的属性层，5.3 上只有这一条路。
        settings["limit_method"] = "WEIGHT"
    elif angle is not None:
        settings["limit_method"] = "ANGLE"
        settings["angle_limit"] = math.radians(float(angle))  # Blender 存弧度
    else:
        settings["limit_method"] = "NONE"

    if edges is not None:
        for ob in _bl.resolve_objects(objects):
            _paint_bevel_weight(ob, edges)
    return _add(objects, "bevel", settings, name)


def _paint_bevel_weight(ob, edges) -> None:
    me = getattr(ob, "data", None)
    if me is None or not hasattr(me, "edges"):
        raise OpError("bad_type", op="modifier.bevel", param="objects",
                      expect="网格物体", got=getattr(ob, "name", "?"))
    idx, _single = _bl.indices(edges, len(me.edges))
    attrs = me.attributes
    layer = attrs.get("bevel_weight_edge")
    if layer is None:
        layer = attrs.new("bevel_weight_edge", "FLOAT", "EDGE")
    # 先清零再刷：否则上一次倒角留下的权重会跟这次叠在一起，
    # 用户以为只倒了 3 条边，结果上回那 10 条也跟着倒。
    for d in layer.data:
        d.value = 0.0
    for i in idx:
        layer.data[i].value = 1.0


@op("modifier.array", args=(A("objects", "objects", "一个或一批物体"), A("count", "int", "总共几个"),
                            A("offset", "vec3", "每个之间错开多少 [x y z]")),
    opts=(O("name", "string", None, "修改器名称"),),
    returns="dict", doc="阵列：复制成一排",
    examples=("阵列 柱子 5 [2 0 0]",))
def modifier_array(objects, count, offset, name=None):  # noqa: A002
    return _add(objects, "array",
                {"count": int(count), "use_relative_offset": False,
                 "use_constant_offset": True,
                 "constant_offset_displace": [float(v) for v in offset]}, name)


@op("modifier.mirror", args=(A("objects", "objects", "一个或一批物体"), A("axis", "string", "轴：x / y / z")),
    opts=(O("name", "string", None, "修改器名称"),),
    returns="dict", doc="镜像：沿某个轴对称复制",
    examples=('镜像 左手 "x"',))
def modifier_mirror(objects, axis, name=None):  # noqa: A002
    a = str(axis).strip().lower()
    if a not in ("x", "y", "z"):
        raise OpError("bad_type", op="modifier.mirror", param="axis",
                      expect="x|y|z", got=str(axis))
    return _add(objects, "mirror", {"use_axis": [a == "x", a == "y", a == "z"]}, name)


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
    # 行里带物体名，列完还能接着改：`列出修改器 柱子 | 倒角 0.01 2`
    return [dict(_info(m), object=ob.name) for m in ob.modifiers]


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
    opts=(), returns="dict", doc="调整修改器在栈中的顺序",
    examples=('移动修改器 柱子 "Bevel" 0',))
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
    # 交出物体；新的栈顺序在 obj_info 的「修改器表」里看得到
    return _bl.obj_info(ob)


_BOOL_MODES = {"差集": "DIFFERENCE", "difference": "DIFFERENCE", "减": "DIFFERENCE",
               "交集": "INTERSECT", "intersect": "INTERSECT", "交": "INTERSECT",
               "并集": "UNION", "union": "UNION", "并": "UNION"}


@op("modifier.boolean",
    args=(A("objects", "objects", "被切的物体，一个或一批"),
          A("cutter", "object", "拿来切的物体")),
    opts=(O("mode", "string", None, "差集（默认）/ 交集 / 并集"),
          O("solver", "string", None, "求解器：exact（默认）/ fast"),
          O("apply", "bool", False, "立刻应用，不留修改器"),
          O("hide", "bool", False, "顺手把切割物体藏起来")),
    returns="any",
    doc="布尔运算。省掉「加修改器 x \"boolean\" #[...]」那个字典",
    examples=('布尔 墙 窗洞', '找物体 "墙*" | 布尔 .方式: "交集" .隐藏切割物体 窗洞'))
def modifier_boolean(objects, cutter, mode=None, solver=None,
                     apply=False, hide=False):  # noqa: A002
    obs = _bl.resolve_objects(objects)
    cut = _bl.resolve_object(cutter)
    op_mode = "DIFFERENCE"
    if mode:
        key = str(mode).strip()
        op_mode = _BOOL_MODES.get(key) or _BOOL_MODES.get(key.lower())
        if op_mode is None:
            raise OpError("blender_error", detail=f"不认识的布尔方式：{mode}")
    out = []
    for ob in obs:
        if ob.name == cut.name:
            raise OpError("blender_error", detail="不能拿自己切自己")
        mod = ob.modifiers.new(name="布尔", type="BOOLEAN")
        if mod is None:
            raise OpError("blender_error", detail="建不出布尔修改器")
        mod.object = cut
        mod.operation = op_mode
        if solver is not None:
            try:
                mod.solver = str(solver).upper()
            except Exception:  # noqa: BLE001
                pass
        if apply:
            modifier_apply(ob.name, mod.name)
        out.append(dict(_bl.obj_info(ob), modifier=mod.name, cutter=cut.name,
                        mode=op_mode))
    if hide:
        cut.hide_viewport = True
        cut.hide_render = True
    return _bl.shaped(objects, out)

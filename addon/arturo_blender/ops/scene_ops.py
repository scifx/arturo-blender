"""场景 / 物体 / 集合 操作。"""

from __future__ import annotations

import math

from ..core.registry import A, O, OpError, op
from . import _bl

# Blender 5.3 Object.type identifiers. Older versions may not expose newer
# types; filters always compare against the target Blender's actual object type.
OBJECT_TYPES = (
    "MESH", "CURVE", "SURFACE", "META", "FONT", "CURVES", "POINTCLOUD",
    "VOLUME", "GREASEPENCIL", "ARMATURE", "LATTICE", "EMPTY", "LIGHT",
    "LIGHT_PROBE", "CAMERA", "SPEAKER",
)


def _fps(sc) -> float:
    """有效帧率 = fps / fps_base。

    影视工程常用 23.976 / 29.97，Blender 存成 fps=24、fps_base=1.001。
    只读 fps 的话这些工程全算错，而且错得很隐蔽（差 0.1%）。
    """
    r = sc.render
    base = float(getattr(r, "fps_base", 1.0) or 1.0)
    return round(float(getattr(r, "fps", 24)) / base, 6)


def _flag_choice(op_id, param, choices, default):
    """从互斥的中文布尔开关中取出模式；不写时保留操作默认值。"""
    selected = [(value, label) for value, enabled, label in choices if enabled]
    if len(selected) > 1:
        labels = [label for _value, _enabled, label in choices]
        raise OpError("bad_type", op=op_id, param=param,
                      expect="只能启用一个：" + " / ".join(labels),
                      got=" / ".join(label for _value, label in selected))
    return selected[0][0] if selected else default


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
    opts=(O("type", "string", None,
            "只列这种 Blender Object.type；枚举因版本而异",
            choices=OBJECT_TYPES),),
    returns="block", doc="列出场景里的物体")
def scene_objects(type=None):  # noqa: A002
    out = []
    for ob in _bl.scene().objects:
        if type and getattr(ob, "type", "") != str(type).upper():
            continue
        out.append(_bl.obj_info(ob, with_mesh=False))
    return out


_SELECTED_LEVELS = (O("verts", "bool", False, "读取所选点"),
                    O("edges", "bool", False, "读取所选边"),
                    O("faces", "bool", False, "读取所选面"),
                    O("elements", "bool", False, "读取所选连通网格元素"))


@op("object.selected",
    args=(A("objects", "objects", "物体或物体集；写 null 时读取当前选择", nullable=True),),
    opts=_SELECTED_LEVELS, returns="any",
    doc="读取物体信息或网格选区；点 / 边 / 面层级返回 Blender 当前选中编号（编辑模式读取实时选区），可直接管道给对应网格操作；元素层级沿用 Arturo 选区；默认物体层级，传 null 时读取场景当前选择",
    examples=('选中的.面 "板" | print',))
def object_selected(objects, verts=False, edges=False, faces=False, elements=False):
    # 刷新父级刚变换后的 matrix_world，保证返回最新世界位置。
    b = _bl.bpy()
    try:
        b.context.view_layer.update()
    except Exception:  # noqa: BLE001
        pass
    chosen = [(kind, enabled) for kind, enabled in
              (("verts", verts), ("edges", edges), ("faces", faces),
               ("elements", elements)) if enabled]
    if len(chosen) > 1:
        labels = {"verts": "点", "edges": "边", "faces": "面",
                  "elements": "元素"}
        raise OpError("bad_type", op="object.selected", param="selectionKind",
                      expect="点 / 边 / 面 / 元素只能选一种",
                      got=" / ".join(labels[k] for k, _ in chosen))
    kind = chosen[0][0] if chosen else "object"

    if objects is None:
        candidates = list(_bl.scene().objects)
        if kind == "object":
            obs = []
            for ob in candidates:
                try:
                    selected = bool(ob.select_get())
                except Exception:  # noqa: BLE001
                    selected = bool(getattr(ob, "_selected", False))
                if selected:
                    obs.append(ob)
        else:
            obs = [ob for ob in candidates if _bl.read_selection(
                ob, kind, required=False)]
        is_many = True
    else:
        obs = _bl.resolve_objects(objects, required=False)
        is_many = isinstance(objects, (list, tuple))

    out = []
    for ob in obs:
        info = _bl.obj_info(ob)
        if kind == "object":
            out.append(info)
        else:
            indices = _bl.read_selection(ob, kind, required=False)
            out.append(dict(info, kind=kind, count=len(indices), indices=indices))
    if objects is None or is_many:
        return out
    return out[0] if out else {}


def _glob(pattern: str, name: str) -> bool:
    import fnmatch  # noqa: PLC0415
    return fnmatch.fnmatchcase(name, pattern)


@op("object.find", args=(A("pattern", "string", "名字通配，如 shard* 或 *"),),
    opts=(O("type", "string", None,
            "只找这种 Blender Object.type；枚举因版本而异",
            choices=OBJECT_TYPES),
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


def object_delete(objects):
    """内部删除实现；用户入口统一为 mesh.delete（词：删除）。"""
    out = []
    for ob in _bl.resolve_objects(objects):
        name = ob.name
        _bl.clear_selection(name)
        data = getattr(ob, "data", None)
        helpers = [getattr(mod, "mirror_object", None)
                   for mod in getattr(ob, "modifiers", ())]
        _bl.bpy().data.objects.remove(ob, do_unlink=True)
        from .modifier_ops import _cleanup_mirror_helper  # noqa: PLC0415
        for helper in helpers:
            _cleanup_mirror_helper(helper)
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


def _move_world(ob, offset):
    """按世界位移移动物体，并在有父级时保留正确的局部 location。"""
    import bpy

    # 刚设置过 location / parent 的物体，其 matrix_world 可能还没刷新。
    # 先更新依赖图，否则会把旧世界位置当作起点，覆盖刚写入的位置。
    view_layer = getattr(bpy.context, "view_layer", None)
    update = getattr(view_layer, "update", None)
    if update is not None:
        update()

    matrix = getattr(ob, "matrix_world", None)
    # 拿不到可写的世界矩阵时，无父级的物体仍可直接改 location。
    if matrix is None or not hasattr(matrix, "copy"):
        return _set_loc(ob, offset, True)

    from mathutils import Vector

    world = matrix.copy()
    world.translation = world.translation + Vector(offset)
    ob.matrix_world = world
    bpy.context.view_layer.update()
    return _bl.obj_info(ob, with_mesh=False)


def object_move_to(object, location):  # noqa: A002
    """旧的单物体定位辅助实现；语言入口已并入 mesh.move（词：移动）。"""
    return _set_loc(_bl.resolve_object(object), location, False)


def object_move(objects, offset, world=False, local=False, parent=False):
    """内部物体相对移动辅助；语言入口统一为 mesh.move（词：移动）。"""
    mode = _flag_choice("mesh.move", "space", (
        ("WORLD", world, "世界"), ("LOCAL", local, "局部"),
        ("PARENT", parent, "父级")), "WORLD")

    def one(ob):
        # 先换成世界位移，再改 matrix_world；对有父级的物体，location 是局部坐标，
        # 不能把世界位移直接加到它上面。
        d = _rotate_offset(ob, offset, mode) if mode != "WORLD" else offset
        return _move_world(ob, d)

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


def object_rotate(objects, rotation, relative=False):
    """旧的物体旋转辅助实现；语言入口已并入 mesh.rotate（词：旋转）。"""
    rad = tuple(math.radians(a) for a in rotation)

    def one(ob):
        base = tuple(ob.rotation_euler) if relative else (0.0, 0.0, 0.0)
        ob.rotation_euler = tuple(base[i] + rad[i] for i in range(3))
        return _bl.obj_info(ob, with_mesh=False)

    return _bl.fan_out(objects, one)


def object_scale(objects, factor, relative=False):
    """旧的物体缩放辅助实现；语言入口已并入 mesh.scale（词：缩放）。"""
    def one(ob):
        if relative:
            ob.scale = tuple(ob.scale[i] * factor[i] for i in range(3))
        else:
            ob.scale = tuple(factor)
        return _bl.obj_info(ob, with_mesh=False)

    return _bl.fan_out(objects, one)


@op("object.duplicate",
    args=(A("objects", "objects", "要复制的物体，一个或一批"),
          A("location", "any", "副本放到哪 [x y z]；一批物体时可以逐个给")),
    opts=(O("name", "string", None, "副本的名字（一批时请用 ### 模板）"),
          O("instance", "bool", False,
            "实例：与原件共享网格数据（Blender 的 Alt+D）—— 改一个，另一个跟着变"),
          O("modifiers", "bool", True, "把修改器带过去（软体 / 碰撞也在修改器栈里，归这一项管）"),
          O("physics", "bool", True, "把物理带过去（刚体、力场）"),
          O("particles", "bool", True, "把粒子系统带过去")),
    returns="any",
    doc=("复制物体：默认复制出与原件毫无关系的一份 —— 数据自己一份、修改器 / 物理 / 粒子都带走；"
         "`.实例` 改成共享网格数据，改一个另一个跟着变。父级 / 约束 / 动画不带走："
         "带上它们，副本就跟原件还有关系了"),
    examples=("复制物体 柱子 [3 3 1]",
              "复制物体.实例 柱子 [0 0 2]",
              "复制物体.修改器: false .物理: false .粒子: false 柱子 [0 0 4]"))
def object_duplicate(objects, location, name=None, instance=False,
                     modifiers=True, physics=True, particles=True):
    obs = _bl.resolve_objects(objects)
    n = len(obs)
    spots = [_bl.vec3_rows(_bl.per_object(location, n, i),
                           op_id="object.duplicate", param="location")[0]
             for i in range(n)]         # R8：位置先全批验完

    def one(ob, spot, index):
        # 先整份复制：修改器、约束、刚体、粒子系统、父级全在副本身上了，
        # 再按四个开关一件件摘 —— 比手工 new 一个空物体再逐项去补可靠得多
        # （修改器类型太多，逐个 new + 抄属性必然漏）。
        new = ob.copy()
        if not instance:
            data = getattr(ob, "data", None)
            if data is not None and hasattr(data, "copy"):
                new.data = data.copy()      # 数据自己一份：改一个不影响另一个

        # `###` 模板：一批时依次编号，否则全都叫同一个名字会被 Blender 改名
        if name and "###" in name:
            label = name.replace("###", f"{index + 1:03d}")
        elif name and n > 1:
            label = f"{name}_{index + 1:02d}"
        else:
            label = name or f"{ob.name}.copy"
        new.name = label

        # 「毫无关系」也包括这几样：父级、约束、动画都会让副本跟别的物体继续牵扯，
        # 而旧的复制本来就不带它们 —— 行为保持不变。
        new.parent = None
        for con in list(new.constraints):
            new.constraints.remove(con)
        if new.animation_data is not None:
            new.animation_data_clear()

        new.location = tuple(spot) if spot is not None else tuple(ob.location)
        _bl.target_collection().objects.link(new)

        # 粒子系统在 Blender 里就是一枚 PARTICLE_SYSTEM 修改器：先按 `.粒子` 摘，
        # 再按 `.修改器` 摘其余的 —— 这样「不带修改器、但带粒子」也说得清。
        if not particles:
            for mod in [m for m in new.modifiers if m.type == "PARTICLE_SYSTEM"]:
                new.modifiers.remove(mod)
        if not modifiers:
            for mod in [m for m in new.modifiers if m.type != "PARTICLE_SYSTEM"]:
                new.modifiers.remove(mod)
        if not physics:
            _strip_physics(new)
        return new

    news = [one(ob, spot, i) for i, (ob, spot) in enumerate(zip(obs, spots))]
    # 刚建出来的物体 matrix_world 还是旧的：不刷新一次，「世界位置」会读成 0
    # （`.物理: false` 那条路上刚动过刚体世界，更容易撞上）。
    try:
        _bl.bpy().context.view_layer.update()
    except Exception:  # noqa: BLE001
        pass
    return _bl.shaped(objects, [_bl.obj_info(ob) for ob in news])


def _strip_physics(ob) -> None:
    """把副本身上的物理摘干净：刚体只能过操作符摘（`rigid_body` 是只读指针），力场把类型清成 NONE。"""
    if getattr(ob, "rigid_body", None) is not None:
        b = _bl.bpy()
        try:
            with b.context.temp_override(object=ob, active_object=ob,
                                         selected_objects=[ob]):
                b.ops.rigidbody.object_remove()
        except Exception:  # noqa: BLE001
            # 没有刚体世界 / 操作符不可用时也不能把整条流带崩：能摘就摘，摘不掉就算了。
            pass
    fld = getattr(ob, "field", None)
    if fld is not None:
        try:
            fld.type = "NONE"
        except Exception:  # noqa: BLE001
            pass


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
    opts=(O("replace", "bool", False, "替换当前选择（默认）"),
          O("add", "bool", False, "追加到当前选择"),
          O("remove", "bool", False, "从当前选择中移除"),
          O("active", "bool", True, "同时设为活动物体")),
    returns="any", doc="在 Blender 界面里选中物体；选择方式用互斥开关指定",
    examples=("选中物体 目标", "选中物体.追加 目标", "选中物体.移除 目标"))
def object_select(objects, replace=False, add=False, remove=False, active=True):
    b = _bl.bpy()
    obs = _bl.resolve_objects(objects)
    mode = _flag_choice("object.select", "mode", (
        ("set", replace, "替换"), ("add", add, "追加"),
        ("remove", remove, "移除")), "set")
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


@op("object.origin",
    args=(A("objects", "objects", "物体或物体表"),
          A("position", "any",
            "原点的世界坐标 [x y z]；一批物体时可以逐个给；写 null 时按模式开关设置",
            nullable=True)),
    opts=(O("geometry", "bool", False, "移到几何中心（默认）"),
          O("mass", "bool", False, "移到质心"),
          O("volume", "bool", False, "移到体积中心"),
          O("cursor", "bool", False, "移到 3D 游标")),
    returns="any", main_thread=True,
    doc="设置物体中点（原点）。传世界坐标直接定位；传 null 时按模式开关设置，默认几何中心",
    examples=("物体中点 杯子 [0 0 0]",
              "物体中点.质心 杯子 null",
              "创建立方体 0 [0 0 1] | 物体中点 [0 0 0] | 旋转 [0 45 0]",
              '物体中点 (找物体 "杯_*") [[0 0 0] [0 0 1]]'),
    attributes_before_last=True)
def object_origin(objects, position, geometry=False, mass=False, volume=False,
                  cursor=False):
    import bpy

    obs = _bl.resolve_objects(objects)
    origin_kind = None if position is not None else _flag_choice(
        "object.origin", "mode", (
            ("ORIGIN_GEOMETRY", geometry, "几何中心"),
            ("ORIGIN_CENTER_OF_MASS", mass, "质心"),
            ("ORIGIN_CENTER_OF_VOLUME", volume, "体积中心"),
            ("ORIGIN_CURSOR", cursor, "游标")), "ORIGIN_GEOMETRY")
    n = len(obs)
    spots = []
    for i in range(n):                    # R8：整批先验
        ref = _bl.per_object(position, n, i)
        spots.append(None if ref is None else
                     _bl.vec3_rows(ref, op_id="object.origin", param="position")[0])
    out = []
    for ob, position in zip(obs, spots):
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
            bpy.ops.object.origin_set(type=origin_kind)
        out.append({"name": ob.name,
                    "origin": [round(c, 6) for c in ob.location]})
    return _bl.shaped(objects, out)

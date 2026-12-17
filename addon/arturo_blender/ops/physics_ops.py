"""刚体 —— 官方没给公开的批量入口，手工一个个点根本做不了的那类活。

**刚体没有数据 API。** 实测 `scene.rigidbody_world` 和 `object.rigid_body`
初始都是 `None`，没法像约束那样 `constraints.new()` 直接建，只能走
`bpy.ops.rigidbody.object_add()`。代价约 12ms/个，1000 个碎块就是 12 秒。

所以这里用「首个走 ops，其余直接 link」的办法：第一个物体用 ops 建，
顺带把 `RigidBodyWorld` 建出来；之后的直接 link 进
`rigidbody_world.collection` 并自己填数据块，省掉每个 12ms。
"""

from __future__ import annotations

from ..core.registry import A, O, OpError, op
from . import _bl

RIGID_BODY_SHAPES = (
    "BOX", "SPHERE", "CAPSULE", "CYLINDER", "CONE", "CONVEX_HULL",
    "MESH", "COMPOUND",
)
RIGID_BODY_JOINT_TYPES = (
    "FIXED", "POINT", "HINGE", "SLIDER", "PISTON", "GENERIC",
    "GENERIC_SPRING", "MOTOR",
)

SHAPES = {
    "凸包": "CONVEX_HULL", "convex": "CONVEX_HULL", "convexhull": "CONVEX_HULL",
    "网格": "MESH", "mesh": "MESH",
    "盒": "BOX", "box": "BOX", "方块": "BOX",
    "球": "SPHERE", "sphere": "SPHERE",
    "胶囊": "CAPSULE", "capsule": "CAPSULE",
    "圆柱": "CYLINDER", "cylinder": "CYLINDER",
    "圆锥": "CONE", "cone": "CONE",
    "复合": "COMPOUND", "compound": "COMPOUND",
}

JOINTS = {
    "固定": "FIXED", "fixed": "FIXED",
    "点": "POINT", "point": "POINT",
    "铰链": "HINGE", "hinge": "HINGE",
    "滑块": "SLIDER", "slider": "SLIDER",
    "活塞": "PISTON", "piston": "PISTON",
    "通用": "GENERIC", "generic": "GENERIC",
    "弹簧": "GENERIC_SPRING", "spring": "GENERIC_SPRING",
    "马达": "MOTOR", "motor": "MOTOR",
}


def _lookup(table: dict, value, field: str) -> str:
    return _bl.lookup(table, value, field)


def _activate(ob):
    """把物体设成活动物体 —— 刚体 ops 只认活动物体。"""
    try:
        _bl.bpy().context.view_layer.objects.active = ob
    except Exception:  # noqa: BLE001
        pass


def _world():
    return getattr(_bl.scene(), "rigidbody_world", None)


def _ensure_world(first_ob):
    """没有刚体世界就靠 ops 建一个（顺带给 first_ob 装上刚体）。"""
    w = _world()
    if w is not None:
        return w, False
    _activate(first_ob)
    _bl.bpy().ops.rigidbody.object_add()
    return _world(), True


def _rb_info(ob) -> dict:
    rb = getattr(ob, "rigid_body", None)
    if rb is None:
        return {"name": ob.name, "rigidBody": None}
    return {
        "name": ob.name,
        "rigidBody": rb.type,
        "mass": round(float(rb.mass), 6),
        "shape": rb.collision_shape,
        # enabled = 动力学开关；kinematic = 由动画驱动、不受重力。
        # 读得到才能确认到底设上没有。
        "enabled": bool(getattr(rb, "enabled", True)),
        "kinematic": bool(getattr(rb, "kinematic", False)),
    }


@op("rigidbody.set", args=(A("objects", "objects", "一个或一批物体"),),
    opts=(O("passive", "bool", False, "被动（不受力，只挡别人）"),
          O("mass", "number", None, "质量"),
          O("shape", "string", None,
            "碰撞形状 ID：CONVEX_HULL/MESH/BOX/SPHERE/CAPSULE/CYLINDER/CONE/COMPOUND；"
            "别名：凸包/网格/盒(方块)/球/胶囊/圆柱/圆锥/复合，以及 convex/convexhull/mesh/box/sphere/capsule/cylinder/cone/compound",
            choices=RIGID_BODY_SHAPES),
          O("friction", "number", None, "摩擦"),
          O("bounce", "number", None, "弹性"),
          O("margin", "number", None, "碰撞边距"),
          O("enabled", "bool", None, "动力学开关；关掉就停在原地不参与解算"),
          O("kinematic", "bool", None, "`.动画`：由动画驱动，自己不受重力，但推得动别人")),
    returns="any", doc="给物体装上刚体",
    examples=("设刚体.质量: 2.0 碎块",
              '找物体 "ground*" | 设刚体 .被动 .形状: "网格"'))
def rigidbody_set(objects, passive=False, mass=None, shape=None,
                  friction=None, bounce=None, margin=None,
                  enabled=None, kinematic=None):
    obs = _bl.resolve_objects(objects)
    shp = _lookup(SHAPES, shape, "碰撞形状") if shape else None
    w, first_done = _ensure_world(obs[0])
    if w is None:
        raise OpError("blender_error", detail="建不出刚体世界")

    out = []
    for n, ob in enumerate(obs):
        if getattr(ob, "rigid_body", None) is None:
            # 第一个已经被 _ensure_world 用 ops 装好了；其余走 link，
            # 省掉每个 ~12ms 的 ops 开销。
            if n == 0 and first_done:
                pass
            else:
                _link_rigidbody(ob, w)
        rb = ob.rigid_body
        if rb is None:
            raise OpError("blender_error", detail=f"{ob.name} 装不上刚体")
        rb.type = "PASSIVE" if passive else "ACTIVE"
        if mass is not None:
            rb.mass = float(mass)
        if shp is not None:
            rb.collision_shape = shp
        if friction is not None:
            rb.friction = float(friction)
        if bounce is not None:
            rb.restitution = float(bounce)
        if margin is not None:
            rb.use_margin = True
            rb.collision_margin = float(margin)
        # 三态：None 不碰它。这两个默认都是「开/关」里偏常用的那一侧，
        # 写成 `if enabled:` 就会变成只能单向设置。
        if enabled is not None:
            rb.enabled = bool(enabled)
        if kinematic is not None:
            rb.kinematic = bool(kinematic)
        out.append(_rb_info(ob))
    return _bl.shaped(objects, out)


def _link_rigidbody(ob, w):
    """不走 ops 装刚体：link 进刚体世界集合，Blender 会补出数据块。"""
    coll = getattr(w, "collection", None)
    if coll is not None and ob.name not in [o.name for o in coll.objects]:
        try:
            coll.objects.link(ob)
        except Exception:  # noqa: BLE001
            pass
    if getattr(ob, "rigid_body", None) is None:
        # link 没能补出数据块（有些版本不会），退回 ops
        _activate(ob)
        try:
            _bl.bpy().ops.rigidbody.object_add()
        except Exception:  # noqa: BLE001
            pass


@op("rigidbody.enable",
    args=(A("objects", "objects", "一个或一批物体"),
          A("state", "bool", "开还是关")),
    opts=(O("kinematic", "bool", None,
            "顺带设 `.动画`（由动画驱动）：自己不受重力，但推得动别人"),),
    returns="any",
    doc="开关刚体的动力学。关掉的物体停在原地、不参与解算，但刚体设置还在",
    examples=("刚体开关 碎块 false",
              '刚体开关 (找物体 "碎块_*") true',
              "刚体开关.动画: true 平台 true"))
def rigidbody_enable(objects, state, kinematic=None):
    # 为什么要单独一个词：整堵墙先静止站着，到某一帧再一起「活」过来，
    # 是最常见的拍法。走「卸掉再装回」会丢掉质量/形状/摩擦这些设置，
    # 而 enabled 只是个开关，关掉再打开什么都不丢。
    obs = _bl.resolve_objects(objects)
    out = []
    for ob in obs:
        rb = getattr(ob, "rigid_body", None)
        if rb is None:
            raise OpError("blender_error",
                          detail=f"{ob.name} 身上没有刚体，先用「设刚体」装一个")
        rb.enabled = bool(state)
        if kinematic is not None:
            rb.kinematic = bool(kinematic)
        out.append(_rb_info(ob))
    return _bl.shaped(objects, out)


@op("rigidbody.clear", args=(A("objects", "objects", "一个或一批物体"),), opts=(),
    returns="any", doc="卸掉刚体")
def rigidbody_clear(objects):
    obs = _bl.resolve_objects(objects)
    w = _world()
    out = []
    for ob in obs:
        had = getattr(ob, "rigid_body", None) is not None
        if w is not None and getattr(w, "collection", None) is not None:
            try:
                w.collection.objects.unlink(ob)
            except Exception:  # noqa: BLE001
                pass
        _activate(ob)
        try:
            _bl.bpy().ops.rigidbody.object_remove()
        except Exception:  # noqa: BLE001
            pass
        out.append({"name": ob.name, "removed": had})
    return _bl.shaped(objects, out)


@op("rigidbody.constrain", args=(A("pairs", "block", "对表，来自「就近配对」"),),
    opts=(O("type", "string", None,
            "刚体关节类型 ID；别名：固定/点/铰链/滑块/活塞/通用/弹簧/马达，"
            "以及 fixed/point/hinge/slider/piston/generic/spring/motor",
            choices=RIGID_BODY_JOINT_TYPES),
          O("breaking", "number", None, "断裂阈值；不写就不会断"),
          O("disableCollisions", "bool", None,
            "两者之间不再碰撞；Blender 默认开着，写 false 才关得掉"),
          O("collection", "string", None, "约束空物体放哪个集合")),
    returns="block", doc="按对表建刚体约束（每对一个空物体）",
    examples=("就近配对 碎块 0.35 | 刚体约束 .断裂: 20.0",))
def rigidbody_constrain(pairs, type=None, breaking=None,
                        disableCollisions=None, collection=None):  # noqa: A002, N803
    b = _bl.bpy()
    jtype = _lookup(JOINTS, type, "刚体约束类型") if type else "FIXED"
    rows = [p for p in (pairs or []) if p]
    if not rows:
        return []

    first = _bl.resolve_object(rows[0][0] if isinstance(rows[0], (list, tuple))
                               else rows[0])
    w, _ = _ensure_world(first)
    if w is None:
        raise OpError("blender_error", detail="建不出刚体世界")

    target = None
    if collection:
        target = b.data.collections.get(collection)
        if target is None:
            target = b.data.collections.new(collection)
            _bl.scene().collection.children.link(target)

    out = []
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            raise OpError("blender_error",
                          detail="对表的每一项得是两个物体，如 [甲 乙]")
        a = _bl.resolve_object(row[0])
        c = _bl.resolve_object(row[1])
        empty = b.data.objects.new(f"约束_{a.name}_{c.name}", None)
        mid = [(float(a.location[i]) + float(c.location[i])) / 2.0 for i in range(3)]
        empty.location = mid
        (target or _bl.target_collection()).objects.link(empty)
        _activate(empty)
        b.ops.rigidbody.constraint_add()
        rbc = empty.rigid_body_constraint
        if rbc is None:
            raise OpError("blender_error", detail="建不出刚体约束")
        rbc.type = jtype
        rbc.object1 = a
        rbc.object2 = c
        if breaking is not None:
            rbc.use_breaking = True
            rbc.breaking_threshold = float(breaking)
        # 三态：None = 不碰它（随 Blender，默认开着）；给了值就照写。
        # 写成 `if disableCollisions:` 的话只能开不能关 —— 因为 bpy 这个属性
        # 本来就是 True，「没传」和「传 false」会落进同一条不写的分支。
        if disableCollisions is not None:
            rbc.disable_collisions = bool(disableCollisions)
        out.append({"name": empty.name, "type": rbc.type,
                    "a": a.name, "b": c.name})
    return out


@op("rigidbody.world", args=(),
    opts=(O("speed", "number", None, "时间缩放"),
          O("substeps", "int", None, "每帧子步数"),
          O("iterations", "int", None, "求解迭代次数")),
    returns="dict", doc="读取/调整刚体世界的设置")
def rigidbody_world(speed=None, substeps=None, iterations=None):
    w = _world()
    if w is None:
        raise OpError("blender_error", detail="还没有刚体世界，先给物体装刚体")
    if speed is not None:
        w.time_scale = float(speed)
    if substeps is not None:
        w.substeps_per_frame = int(substeps)
    if iterations is not None:
        w.solver_iterations = int(iterations)
    return {
        "speed": round(float(w.time_scale), 6),
        "substeps": int(w.substeps_per_frame),
        "iterations": int(w.solver_iterations),
        "objects": len(getattr(getattr(w, "collection", None), "objects", []) or []),
        "constraints": len(getattr(getattr(w, "constraints", None), "objects", []) or []),
    }

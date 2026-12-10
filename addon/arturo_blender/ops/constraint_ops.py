"""物体约束 —— 29 种类型一个通用词搞定，外加一个纯查询的「就近配对」。

为什么不给每种约束做一个词：Blender 有 29 种物体约束，各自又有一堆类型专属参数。
挨个做词既追不上上游，也违背「原子要小而正交」。通用词 + 类型名就够，
顺手的成品词留给 `stdlib/*.art` 去拼。

为什么 `.目标` 是属性而不是位置参数：`LIMIT_LOCATION`、`LIMIT_ROTATION`、
`MAINTAIN_VOLUME` 这些约束**根本没有目标**。按「占位只留给不写就没法干活的东西」，
目标必须挪成属性。
"""

from __future__ import annotations

from ..core.registry import A, O, OpError, op
from . import _bl

# Blender 5.3 Constraint.type enum identifiers. The host Blender version is
# authoritative; releases can add or remove identifiers.
CONSTRAINT_TYPES = (
    "CAMERA_SOLVER", "FOLLOW_TRACK", "OBJECT_SOLVER", "COPY_LOCATION",
    "COPY_ROTATION", "COPY_SCALE", "COPY_TRANSFORMS", "LIMIT_DISTANCE",
    "LIMIT_LOCATION", "LIMIT_ROTATION", "LIMIT_SCALE", "MAINTAIN_VOLUME",
    "TRANSFORM", "TRANSFORM_CACHE", "CLAMP_TO", "DAMPED_TRACK", "IK",
    "LOCKED_TRACK", "SPLINE_IK", "STRETCH_TO", "TRACK_TO", "ACTION",
    "ARMATURE", "CHILD_OF", "FLOOR", "FOLLOW_PATH", "GEOMETRY_ATTRIBUTE",
    "PIVOT", "SHRINKWRAP",
)

#: 常用约束的顺手写法 —— 全大写的规范名当然也照收
ALIASES = {
    "copylocation": "COPY_LOCATION", "copyrotation": "COPY_ROTATION",
    "copyscale": "COPY_SCALE", "copytransforms": "COPY_TRANSFORMS",
    "limitlocation": "LIMIT_LOCATION", "limitrotation": "LIMIT_ROTATION",
    "limitscale": "LIMIT_SCALE", "limitdistance": "LIMIT_DISTANCE",
    "trackto": "TRACK_TO", "dampedtrack": "DAMPED_TRACK",
    "lockedtrack": "LOCKED_TRACK", "stretchto": "STRETCH_TO",
    "childof": "CHILD_OF", "floor": "FLOOR", "followpath": "FOLLOW_PATH",
    "shrinkwrap": "SHRINKWRAP", "pivot": "PIVOT", "armature": "ARMATURE",
    "ik": "IK", "action": "ACTION", "transform": "TRANSFORM",
    "clampto": "CLAMP_TO", "maintainvolume": "MAINTAIN_VOLUME",
    "splineik": "SPLINE_IK",
}


def _ctype(name: str) -> str:
    key = str(name).strip().lower().replace(" ", "").replace("_", "")
    return ALIASES.get(key, str(name).strip().upper().replace(" ", "_"))


def _info(ob, con) -> dict:
    return {
        "name": ob.name,
        "constraint": con.name,
        "type": con.type,
        "target": getattr(getattr(con, "target", None), "name", None),
        "influence": round(float(getattr(con, "influence", 1.0)), 6),
    }


@op("constraint.add",
    args=(A("objects", "objects", "一个或一批物体"),
          A("type", "string",
            "Blender 约束类型枚举标识符（版本可能不同）；常用短写也可用",
            choices=CONSTRAINT_TYPES)),
    opts=(O("target", "object", None, "目标物体（没有目标的约束不用写）"),
          O("influence", "number", None, "影响力 0–1"),
          O("name", "string", None, "约束名称")),
    returns="any", doc="给物体加一条约束（29 种类型通用）",
    examples=('加约束.目标: 摄像机 柱子 "TRACK_TO"',
              '找物体 "眼*" | 加约束 "DAMPED_TRACK" .目标: "焦点"'))
def constraint_add(objects, type, target=None, influence=None, name=None):  # noqa: A002
    obs = _bl.resolve_objects(objects)
    ctype = _ctype(type)
    tgt = _bl.resolve_object(target) if target is not None else None
    out = []
    for ob in obs:
        try:
            con = ob.constraints.new(ctype)
        except (TypeError, RuntimeError) as exc:
            raise OpError("blender_error",
                          detail=f"unknown constraint type: {type}") from exc
        if con is None:
            raise OpError("blender_error", detail=f"unknown constraint type: {type}")
        if name:
            con.name = name
        if tgt is not None:
            if not hasattr(con, "target"):
                raise OpError("blender_error",
                              detail=f"{ctype} 这种约束没有「目标」")
            con.target = tgt
        if influence is not None:
            con.influence = float(influence)
        out.append(_info(ob, con))
    return _bl.shaped(objects, out)


@op("constraint.list", args=(A("objects", "objects", "一个或一批物体"),), opts=(),
    returns="block", doc="列出物体身上的约束")
def constraint_list(objects):
    out = []
    for ob in _bl.resolve_objects(objects):
        for con in ob.constraints:
            out.append(_info(ob, con))
    return out


@op("constraint.clear", args=(A("objects", "objects", "一个或一批物体"),),
    opts=(O("type", "string", None,
            "只清某一种 Blender 约束类型；枚举随 Blender 版本变化",
            choices=CONSTRAINT_TYPES),),
    returns="any", doc="清掉物体身上的约束",
    examples=("清约束 柱子", '清约束.类型: "TRACK_TO" 柱子'))
def constraint_clear(objects, type=None):  # noqa: A002
    obs = _bl.resolve_objects(objects)
    want = _ctype(type) if type else None
    out = []
    for ob in obs:
        gone = []
        for con in list(ob.constraints):
            if want and con.type != want:
                continue
            gone.append(con.name)
            ob.constraints.remove(con)
        out.append({"name": ob.name, "removed": gone})
    return _bl.shaped(objects, out)


@op("object.pairNearby",
    args=(A("objects", "objects", "一批物体"), A("radius", "number", "多近算邻居")),
    opts=(O("max", "int", None, "每个物体最多配几个邻居"),),
    returns="block",
    doc="把挨得近的物体两两配对，返回对表。只查不改，不建任何东西",
    examples=("就近配对 碎块 0.35",
              "就近配对 碎块 0.35 | 刚体约束 .断裂: 20.0"))
def object_pair_nearby(objects, radius, max=None):  # noqa: A002
    """纯查询。拆成「配对」和「建约束」两步，对表才能喂给别的词。"""
    obs = _bl.resolve_objects(objects)
    r = float(radius)
    locs = [tuple(float(v) for v in ob.location) for ob in obs]
    cap = int(max) if max else None

    pairs: list[list[str]] = []
    counts = [0] * len(obs)

    def accept(i: int, j: int) -> bool:
        if cap is not None and (counts[i] >= cap or counts[j] >= cap):
            return False
        counts[i] += 1
        counts[j] += 1
        return True

    neighbours = _neighbours(locs, r)
    for i, j in neighbours:
        if accept(i, j):
            pairs.append([obs[i].name, obs[j].name])
    return pairs


def _neighbours(locs: list[tuple], r: float) -> list[tuple[int, int]]:
    """半径内的 (i, j) 对，i < j，按距离从近到远。

    有 mathutils 就用 KD 树（实测 300 物体 660 对只要 0.001s）；
    替身 bpy 里没有 mathutils，退回暴力两两比 —— 结果必须完全一致。
    """
    found: list[tuple[float, int, int]] = []
    try:
        from mathutils.kdtree import KDTree  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        KDTree = None  # noqa: N806
    if KDTree is not None and len(locs) > 1:
        kd = KDTree(len(locs))
        for i, co in enumerate(locs):
            kd.insert(co, i)
        kd.balance()
        for i, co in enumerate(locs):
            for (_co, j, d) in kd.find_range(co, r):
                if j > i:
                    found.append((float(d), i, j))
    else:
        for i in range(len(locs)):
            for j in range(i + 1, len(locs)):
                d = sum((locs[i][k] - locs[j][k]) ** 2 for k in range(3)) ** 0.5
                if d <= r:
                    found.append((d, i, j))
    found.sort()
    return [(i, j) for _d, i, j in found]

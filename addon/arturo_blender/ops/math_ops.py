"""矢量、旋转、矩阵运算。

这一组词不碰场景里的几何体（只有「物体矩阵」读一下 ``matrix_world``），
全部是纯 Python 算术。这样写有三个好处：

1. **离线替身 bpy 也能跑** —— 不用等真机才知道算错了；
2. **结果可复现** —— 没有依赖图、没有编辑模式上下文；
3. **能直接接进管道** —— 矢量就是 ``[x y z]``，矩阵就是四行四列，
   正好都是 Arturo 的 block，打印出来就能看。

两条约定，跟仓库其它词一模一样：

* **角度一律是度**（``math.radians`` 只在函数体里出现）；
* **欧拉角顺序是 XYZ**，也就是先绕 X、再绕 Y、最后绕 Z，
  ``矩阵合成`` 出来的旋转跟 Blender 物体上的 ``rotation_euler`` 对得上。

矩阵用「四行、每行四个数」的嵌套列表表示，行主序::

    [[1 0 0 0]
     [0 1 0 0]
     [0 0 1 0]
     [0 0 0 1]]

最后一行是 [0 0 0 1]，也就是仿射变换 —— 平移在第四列。
"""

from __future__ import annotations

import math

from ..core.registry import A, O, OpError, op
from . import _bl

ZERO = 1e-12


# --------------------------------------------------------------- 取值校验
def _num(value, op_id: str, param: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise OpError("bad_type", op=op_id, param=param,
                      expect="一个数字", got=repr(value))
    return float(value)


def _vec(value, op_id: str, param: str) -> list[float]:
    """把 ``[x y z]`` / ``{x: .. y: .. z: ..}`` 统一成三个浮点数。"""
    if isinstance(value, dict):
        value = [value.get("x", 0.0), value.get("y", 0.0), value.get("z", 0.0)]
    if isinstance(value, (list, tuple)) and len(value) == 3:
        return [_num(c, op_id, param) for c in value]
    raise OpError("bad_type", op=op_id, param=param,
                  expect="三个数的矢量 [x y z]", got=repr(value))


def _mat(value, op_id: str, param: str) -> list[list[float]]:
    """四行四列的矩阵；行数/列数不对就说清楚是哪一条不对。"""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise OpError("bad_type", op=op_id, param=param,
                      expect="四行四列的矩阵（4 个 block，每个 4 个数）",
                      got=repr(value))
    rows = []
    for row in value:
        if not isinstance(row, (list, tuple)) or len(row) != 4:
            raise OpError("bad_type", op=op_id, param=param,
                          expect="每行四个数", got=repr(row))
        rows.append([_num(c, op_id, param) for c in row])
    return rows


# --------------------------------------------------------------- 标量工具
def _clean(x: float) -> float:
    """收掉 ``-0.0`` 和浮点毛刺：打印出来是 ``0.0`` 而不是 ``-1e-17``。"""
    value = round(float(x), 6)
    return 0.0 if abs(value) < 1e-9 else value


def _vec_out(seq) -> list[float]:
    return [_clean(c) for c in seq]


def _mat_out(rows) -> list[list[float]]:
    return [[_clean(c) for c in row] for row in rows]


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b) -> list[float]:
    return [a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0]]


def _length(a) -> float:
    return math.sqrt(_dot(a, a))


# --------------------------------------------------------------- 旋转矩阵
def _rot_matrix(euler_deg) -> list[list[float]]:
    """XYZ 欧拉角（度）→ 3x3 旋转矩阵，等价于 Rz @ Ry @ Rx。"""
    rx, ry, rz = (math.radians(float(a)) for a in euler_deg)
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    return [
        [cz * cy, cz * sy * sx - sz * cx, cz * sy * cx + sz * sx],
        [sz * cy, sz * sy * sx + cz * cx, sz * sy * cx - cz * sx],
        [-sy, cy * sx, cy * cx],
    ]


def _axis_matrix(axis, degrees: float) -> list[list[float]]:
    """绕任意轴旋转（右手定则，罗德里格斯公式）。"""
    n = _length(axis)
    if n < ZERO:
        return [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    x, y, z = (c / n for c in axis)
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    t = 1.0 - c
    return [
        [t * x * x + c, t * x * y - s * z, t * x * z + s * y],
        [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
        [t * x * z - s * y, t * y * z + s * x, t * z * z + c],
    ]


def _apply3(m, v) -> list[float]:
    return [_dot(m[row], v) for row in range(3)]


def _euler_from(m) -> list[float]:
    """3x3 旋转矩阵 → XYZ 欧拉角（度）；顺带处理万向节死锁。"""
    sy = -m[2][0]
    sy = max(-1.0, min(1.0, sy))
    ry = math.asin(sy)
    if abs(math.cos(ry)) > 1e-6:
        rx = math.atan2(m[2][1], m[2][2])
        rz = math.atan2(m[1][0], m[0][0])
    else:                      # 死锁：Y 已经 ±90°，X 与 Z 只能合成一个转角
        rx = math.atan2(-m[1][2], m[1][1])
        rz = 0.0
    return [math.degrees(rx), math.degrees(ry), math.degrees(rz)]


# --------------------------------------------------------------- 4x4 工具
def _identity() -> list[list[float]]:
    return [[1.0 if r == c else 0.0 for c in range(4)] for r in range(4)]


def _compose_matrix(location, euler_deg, scale) -> list[list[float]]:
    rot = _rot_matrix(euler_deg)
    out = []
    for row in range(4):
        if row == 3:
            out.append([0.0, 0.0, 0.0, 1.0])
            continue
        line = [rot[row][col] * scale[col] for col in range(3)]
        line.append(float(location[row]))
        out.append(line)
    return out


def _multiply_matrix(a, b) -> list[list[float]]:
    return [[sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)]
            for r in range(4)]


def _inverse_matrix(m) -> list[list[float]]:
    """高斯-约当消元求逆；对角元太小就认定不可逆。"""
    work = [list(row) + [1.0 if r == c else 0.0 for c in range(4)]
            for r, row in enumerate(m)]
    for col in range(4):
        pivot = max(range(col, 4), key=lambda r: abs(work[r][col]))
        if abs(work[pivot][col]) < 1e-10:
            raise OpError("bad_type", op="matrix.inverse", param="matrix",
                          expect="可逆的矩阵", got="行列式为 0")
        work[col], work[pivot] = work[pivot], work[col]
        scale = work[col][col]
        work[col] = [value / scale for value in work[col]]
        for r in range(4):
            if r == col:
                continue
            factor = work[r][col]
            if abs(factor) < 1e-15:
                continue
            work[r] = [work[r][c] - factor * work[col][c] for c in range(8)]
    return [row[4:] for row in work]


def _transform_point(m, point) -> list[float]:
    x, y, z = point
    out = [m[r][0] * x + m[r][1] * y + m[r][2] * z + m[r][3] for r in range(4)]
    w = out[3]
    if abs(w) > ZERO and abs(w - 1.0) > ZERO:
        return [out[0] / w, out[1] / w, out[2] / w]
    return out[:3]


# ================================================================= 矢量
@op("vec.add",
    args=(A("vector", "vec3", "第一个矢量 [x y z]"),
          A("other", "vec3", "第二个矢量")),
    returns="block",
    doc="矢量加：两个矢量逐分量相加",
    examples=("矢量加 [0 0 1] [0 1 0] | print",))
def vec_add(vector, other):
    """分量相加。挪物体用 `移动`，这里只是把两个数对算成一个。"""
    a = _vec(vector, "vec.add", "vector")
    b = _vec(other, "vec.add", "other")
    return _vec_out(a[i] + b[i] for i in range(3))


@op("vec.sub",
    args=(A("vector", "vec3", "被减的矢量 [x y z]"),
          A("other", "vec3", "减去的矢量")),
    returns="block",
    doc="矢量减：逐分量相减，也就是从第一个指向第二个的位移",
    examples=("矢量减 [2 0 0] [0 1 0] | print",))
def vec_sub(vector, other):
    """`矢量减 起点 终点` 得到的是从起点指向终点的位移。"""
    a = _vec(vector, "vec.sub", "vector")
    b = _vec(other, "vec.sub", "other")
    return _vec_out(a[i] - b[i] for i in range(3))


@op("vec.scale",
    args=(A("vector", "vec3", "矢量 [x y z]"),
          A("factor", "number", "乘上去的数字")),
    returns="block",
    doc="矢量乘：矢量乘一个数字，方向和长度一起缩放",
    examples=("矢量乘 [1 2 3] 2 | print",))
def vec_scale(vector, factor):
    """负数就是把方向翻过来，0 把矢量压成一个点。"""
    a = _vec(vector, "vec.scale", "vector")
    k = _num(factor, "vec.scale", "factor")
    return _vec_out(c * k for c in a)


@op("vec.dot",
    args=(A("vector", "vec3", "第一个矢量 [x y z]"),
          A("other", "vec3", "第二个矢量")),
    returns="number",
    doc="点乘：返回一个数字；为 0 说明两个方向垂直，为负说明夹角超过 90 度",
    examples=("点乘 [1 0 0] [0 0 1] | print",))
def vec_dot(vector, other):
    """等于 `模长 a × 模长 b × cos 夹角`，所以点乘能直接判断朝向关系。"""
    a = _vec(vector, "vec.dot", "vector")
    b = _vec(other, "vec.dot", "other")
    return _clean(_dot(a, b))


@op("vec.cross",
    args=(A("vector", "vec3", "第一个矢量 [x y z]"),
          A("other", "vec3", "第二个矢量")),
    returns="block",
    doc="叉乘：得到同时垂直于两个输入的新矢量，长度是两个矢量张成的平行四边形面积",
    examples=("叉乘 [1 0 0] [0 1 0] | print",))
def vec_cross(vector, other):
    """右手定则：`叉乘 X Y` 得到 Z。两个方向平行时结果是零矢量。"""
    a = _vec(vector, "vec.cross", "vector")
    b = _vec(other, "vec.cross", "other")
    return _vec_out(_cross(a, b))


@op("vec.length",
    args=(A("vector", "vec3", "矢量 [x y z]"),),
    returns="number",
    doc="模长：矢量有多长，等于三个分量平方和开根号",
    examples=("模长 [3 4 0] | print",))
def vec_length(vector):
    """一个数字。要单位方向请用 `归一`。"""
    return _clean(_length(_vec(vector, "vec.length", "vector")))


@op("vec.normalize",
    args=(A("vector", "vec3", "矢量 [x y z]"),),
    returns="block",
    doc="归一：保持方向不变，把长度压到 1；零矢量会报错，因为方向无从谈起",
    examples=("归一 [0 0 5] | print",))
def vec_normalize(vector):
    """长度 1 的方向矢量。长度已经很小就报错，而不是悄悄返回零。"""
    a = _vec(vector, "vec.normalize", "vector")
    n = _length(a)
    if n < ZERO:
        raise OpError("bad_type", op="vec.normalize", param="vector",
                      expect="非零矢量", got=str(a))
    return _vec_out(c / n for c in a)


@op("vec.lerp",
    args=(A("vector", "vec3", "起点矢量 [x y z]"),
          A("other", "vec3", "终点矢量"),
          A("factor", "number", "0 到 1 之间的位置；0.5 就是正中")),
    returns="block",
    doc="矢量插值：在两个矢量之间按比例取一点，0 是起点、1 是终点",
    examples=("插值 [0 0 0] [10 0 0] 0.25 | print",))
def vec_lerp(vector, other, factor):
    """比例可以超出 0~1（得到延长线上的点），这里不设上下限。"""
    a = _vec(vector, "vec.lerp", "vector")
    b = _vec(other, "vec.lerp", "other")
    t = _num(factor, "vec.lerp", "factor")
    return _vec_out(a[i] + (b[i] - a[i]) * t for i in range(3))


@op("vec.angle",
    args=(A("vector", "vec3", "第一个矢量 [x y z]"),
          A("other", "vec3", "第二个矢量")),
    returns="number",
    doc="夹角：两个方向之间的角度（度），0 到 180",
    examples=("夹角 [1 0 0] [0 1 0] | print",))
def vec_angle(vector, other):
    """用点乘算 cos 再反解，比逐个分量算 atan2 稳。"""
    a = _vec(vector, "vec.angle", "vector")
    b = _vec(other, "vec.angle", "other")
    la, lb = _length(a), _length(b)
    if la < ZERO or lb < ZERO:
        raise OpError("bad_type", op="vec.angle", param="vector",
                      expect="两个非零矢量", got=f"{a} / {b}")
    cos = max(-1.0, min(1.0, _dot(a, b) / (la * lb)))
    return _clean(math.degrees(math.acos(cos)))


@op("vec.parts",
    args=(A("vector", "vec3", "矢量 [x y z]"),),
    returns="dict",
    doc="矢量分量：把三个数拆成名字，顺带给出模长",
    examples=("矢量分量 [3 4 0] | print",))
def vec_parts(vector):
    """给 `\\\\x` 这类字段读取用；直接按下标取也可以，看个人顺不顺手。"""
    a = _vec(vector, "vec.parts", "vector")
    return {"x": _clean(a[0]), "y": _clean(a[1]), "z": _clean(a[2]),
            "length": _clean(_length(a))}


# ================================================================= 旋转
@op("rot.axis",
    args=(A("vector", "vec3", "要转的矢量 [x y z]"),
          A("axis", "vec3", "绕哪根轴转；不用归一，内部会自己归一"),
          A("angle", "number", "转多少度，右手定则（正数是逆时针）")),
    returns="block",
    doc="绕轴转：让一个矢量绕指定轴旋转，只改方向不改长度",
    examples=("绕轴转 [1 0 0] [0 0 1] 90 | print",))
def rot_axis(vector, axis, angle):
    """罗德里格斯公式，等价于 Blender 的 `Matrix.Rotation`。"""
    a = _vec(vector, "rot.axis", "vector")
    ax = _vec(axis, "rot.axis", "axis")
    if _length(ax) < ZERO:
        raise OpError("bad_type", op="rot.axis", param="axis",
                      expect="非零的轴", got=str(ax))
    deg = _num(angle, "rot.axis", "angle")
    return _vec_out(_apply3(_axis_matrix(ax, deg), a))


@op("rot.euler",
    args=(A("vector", "vec3", "要转的矢量 [x y z]"),
          A("rotation", "vec3", "XYZ 欧拉角（度），跟物体上的旋转一致")),
    returns="block",
    doc="欧拉转：按 XYZ 顺序依次绕三根轴转，矢量不动长度",
    examples=("欧拉转 [1 0 0] [0 0 90] | print",))
def rot_euler(vector, rotation):
    """顺序是死的：先 X、再 Y、最后 Z —— 换个顺序结果就不一样。"""
    a = _vec(vector, "rot.euler", "vector")
    deg = _vec(rotation, "rot.euler", "rotation")
    return _vec_out(_apply3(_rot_matrix(deg), a))


# ================================================================= 矩阵
@op("matrix.compose",
    args=(A("location", "vec3", "平移量 [x y z]"),
          A("rotation", "vec3", "XYZ 欧拉角（度）"),
          A("scale", "vec3", "三轴缩放，写 null 就是不变形", nullable=True)),
    returns="block",
    doc="矩阵合成：位置 + 旋转 + 缩放 → 一个 4x4 矩阵",
    examples=("矩阵合成 [0 0 1] [0 0 90] [1 1 1] | print",))
def matrix_compose(location, rotation, scale=None):
    """结果就是「先缩放、再旋转、最后平移到位置」的那一个矩阵。"""
    loc = _vec(location, "matrix.compose", "location")
    rot = _vec(rotation, "matrix.compose", "rotation")
    sca = [1.0, 1.0, 1.0] if scale is None else _vec(scale, "matrix.compose", "scale")
    return _mat_out(_compose_matrix(loc, rot, sca))


@op("matrix.decompose",
    args=(A("matrix", "block", "4x4 矩阵，四行四列"),),
    returns="dict",
    doc="矩阵分解：把 4x4 拆回位置、XYZ 欧拉角（度）和三轴缩放",
    examples=("矩阵合成 [1 2 3] [0 0 90] [2 2 2] | 矩阵分解 | print",))
def matrix_decompose(matrix):
    """带镜像（行列式为负）的矩阵会被折到 X 轴上：缩放给负号。"""
    m = _mat(matrix, "matrix.decompose", "matrix")
    location = [m[0][3], m[1][3], m[2][3]]
    basis = [[m[r][c] for r in range(3)] for c in range(3)]
    scale = [_length(basis[c]) for c in range(3)]
    det = (basis[0][0] * (basis[1][1] * basis[2][2] - basis[1][2] * basis[2][1])
           - basis[0][1] * (basis[1][0] * basis[2][2] - basis[1][2] * basis[2][0])
           + basis[0][2] * (basis[1][0] * basis[2][1] - basis[1][1] * basis[2][0]))
    if det < 0:
        scale[0] = -scale[0]
    rot = [[basis[c][r] / scale[c] if abs(scale[c]) > ZERO else 0.0
            for c in range(3)] for r in range(3)]
    euler = _euler_from(rot) if all(abs(s) > ZERO for s in scale) else [0.0, 0.0, 0.0]
    return {"location": _vec_out(location), "rotation": _vec_out(euler),
            "scale": _vec_out(scale)}


@op("matrix.multiply",
    args=(A("matrix", "block", "左边的矩阵"),
          A("other", "block", "右边的矩阵，先作用在点上")),
    returns="block",
    doc="矩阵乘：两个变换接起来，右边的先作用；顺序反了结果就不一样",
    examples=("矩阵合成 [1 0 0] [0 0 0] [1 1 1] "
              "| 矩阵乘 (矩阵合成 [0 0 0] [0 0 90] [1 1 1]) | print",))
def matrix_multiply(matrix, other):
    """`矩阵乘 A B` 等于先做 B 再做 A。矩阵乘法不满足交换律。"""
    a = _mat(matrix, "matrix.multiply", "matrix")
    b = _mat(other, "matrix.multiply", "other")
    return _mat_out(_multiply_matrix(a, b))


@op("matrix.inverse",
    args=(A("matrix", "block", "4x4 矩阵，四行四列"),),
    returns="block",
    doc="矩阵逆：抵消掉原来的变换；行列式为 0 的矩阵没有逆，会报错",
    examples=("矩阵合成 [5 0 0] [0 0 45] [2 2 2] | 矩阵逆 | print",))
def matrix_inverse(matrix):
    """`矩阵乘 M (矩阵逆 M)` 得到单位矩阵。"""
    return _mat_out(_inverse_matrix(_mat(matrix, "matrix.inverse", "matrix")))


@op("matrix.transform",
    args=(A("matrix", "block", "4x4 矩阵，四行四列"),
          A("point", "vec3", "要变换的点 [x y z]")),
    returns="block",
    doc="矩阵变换：用一个 4x4 矩阵把一个点搬到新位置（带平移）",
    examples=("矩阵变换 (矩阵合成 [0 0 5] [0 0 0] [1 1 1]) [1 0 0] | print",))
def matrix_transform(matrix, point):
    """平移会算进去，所以给的是点，不是方向；方向用 `欧拉转` / `绕轴转`。

    透视矩阵（第四行不是 [0 0 0 1]）会做齐次除法，这是数学上的正解。
    """
    m = _mat(matrix, "matrix.transform", "matrix")
    p = _vec(point, "matrix.transform", "point")
    return _vec_out(_transform_point(m, p))


# ================================================================= 物体矩阵
def _world_rows(ob) -> list[list[float]]:
    """读物体的世界矩阵。真机是 `matrix_world` 的四行。

    **先让依赖图更新一次**：刚建好 / 刚移动过的物体，`matrix_world` 还是上一帧的
    值（新建物体甚至还是单位矩阵）。这和 `选中的` 读世界位置踩的是同一个坑。
    """
    try:
        _bl.bpy().context.view_layer.update()
    except Exception:  # noqa: BLE001
        pass
    mw = getattr(ob, "matrix_world", None)
    if mw is not None:
        try:
            return _mat_out([[float(c) for c in row] for row in mw])
        except TypeError:
            pass
    # 替身 bpy 的 matrix_world 没有行迭代：退回用自己那三个字段拼一个，
    # 至少父子位移和旋转是对的（缩放也跟着，替身本来就这么存）。
    rotation = getattr(ob, "rotation_euler", (0.0, 0.0, 0.0))
    scale = getattr(ob, "scale", (1.0, 1.0, 1.0))
    location = getattr(ob, "location", (0.0, 0.0, 0.0))
    return _mat_out(_compose_matrix([float(c) for c in location],
                                    [math.degrees(float(c)) for c in rotation],
                                    [float(c) for c in scale]))


@op("object.matrix",
    args=(A("object", "object", "物体"),),
    returns="dict",
    doc="物体矩阵：读出物体的世界矩阵（父子、约束、物理解算的结果都算在里面）",
    examples=('物体矩阵 "柱子" | print',))
def object_matrix(object):  # noqa: A002
    """返回物体信息加上 `矩阵` 一项；矩阵可以直接喂给 `矩阵变换` / `矩阵分解`。"""
    ob = _bl.resolve_object(object)
    return dict(_bl.obj_info(ob), matrix=_world_rows(ob))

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

**这些词全都收「一个或一批」**，跟 `移动` / `旋转` / `缩放` 一个规矩：

* 给一个还算一个（返回值的形状跟以前一样）；
* 给一批（``[[x y z] [x y z] …]`` / 一批 4x4）就算一批，返回一批；
* 一边一个、一边一批会自动广播 —— 所以「同一根轴转一整排方向」
  就是 ``绕轴转 方向表 [0 0 1] 90``，不必自己 loop。

为什么值得做批量：一次调用就有一次跨线程往返 + 一次值转换（千分之几秒），
几千个矢量 loop 一圈能到秒级；树莓那么多次，不如一次算完。
"""

from __future__ import annotations

import math

from ..core.registry import A, O, OpError, op
from . import _bl

ZERO = 1e-12


# --------------------------------------------------------------- 单值校验
def _is_num(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _num(value, op_id: str, param: str) -> float:
    if not _is_num(value):
        raise OpError("bad_type", op=op_id, param=param,
                      expect="一个数字（或一批数字）", got=repr(value))
    return float(value)


def _keep(value, op_id: str, param: str):
    """校验是数字，但**原样保留 int / float** —— 整数进整数出，打印才干净。"""
    if not _is_num(value):
        raise OpError("bad_type", op=op_id, param=param,
                      expect="一个数字（或一批数字）", got=repr(value))
    return value


def _vec3(value, op_id: str, param: str) -> list[float]:
    """一个 ``[x y z]`` / ``{x: .. y: .. z: ..}`` → 三个数（int 保持 int）。"""
    if isinstance(value, dict):
        value = [value.get("x", 0.0), value.get("y", 0.0), value.get("z", 0.0)]
    if isinstance(value, (list, tuple)) and len(value) == 3:
        return [_keep(c, op_id, param) for c in value]
    raise OpError("bad_type", op=op_id, param=param,
                  expect="三个数的矢量 [x y z]", got=repr(value))


def _mat4(value, op_id: str, param: str) -> list[list[float]]:
    """一个四行四列的矩阵。"""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise OpError("bad_type", op=op_id, param=param,
                      expect="四行四列的矩阵（4 个 block，每个 4 个数）",
                      got=repr(value))
    return [_vec_row(row, op_id, param) for row in value]


def _vec_row(row, op_id: str, param: str) -> list[float]:
    if not isinstance(row, (list, tuple)) or len(row) != 4:
        raise OpError("bad_type", op=op_id, param=param,
                      expect="每行四个数", got=repr(row))
    return [_keep(c, op_id, param) for c in row]


def _looks_like_row(value) -> bool:
    return (isinstance(value, (list, tuple)) and len(value) == 4
            and all(_is_num(c) for c in value))


# --------------------------------------------------------------- 批量拆包
def _vec_items(value, op_id: str, param: str) -> tuple[list, bool]:
    """「一个矢量」或「一批矢量」→ (列表, 是不是一批)。"""
    if isinstance(value, dict):
        return ([_vec3(value, op_id, param)], False)
    if _is_num(value):
        return ([_broadcast_vec(value, op_id, param)], False)
    if isinstance(value, (list, tuple)):
        if not value:
            return ([], True)                      # 空批次 = 什么都不算
        if len(value) == 3 and all(_is_num(c) for c in value):
            return ([_vec3(value, op_id, param)], False)
        items = []
        for index, item in enumerate(value, 1):
            if not isinstance(item, (list, tuple, dict)) or (
                    isinstance(item, (list, tuple)) and len(item) != 3):
                raise OpError("bad_type", op=op_id, param=param,
                              expect="三个数的矢量 [x y z]，或者一批这样的矢量",
                              got=f"第 {index} 个是 {item!r}")
            items.append(_vec3(item, op_id, param))
        return (items, True)
    raise OpError("bad_type", op=op_id, param=param,
                  expect="三个数的矢量 [x y z]，或者一批这样的矢量",
                  got=repr(value))


def _broadcast_vec(value, op_id: str, param: str) -> list[float]:
    """写一个数字就当三轴一样 —— 跟 `vec3` 的老规矩保持一致。"""
    n = _num(value, op_id, param)
    return [n, n, n]


def _mat_items(value, op_id: str, param: str) -> tuple[list, bool]:
    """「一个 4x4」或「一批 4x4」→ (列表, 是不是一批)。

    靠**第四层有没有数字**分辨：单个矩阵是「4 个数字行」，
    一批矩阵是「每个元素自己又是 4 行」，所以一批哪怕正好 4 个也不会看错。
    """
    if not isinstance(value, (list, tuple)):
        raise OpError("bad_type", op=op_id, param=param,
                      expect="四行四列的矩阵，或者一批这样的矩阵",
                      got=repr(value))
    if len(value) == 4 and all(_looks_like_row(row) for row in value):
        return ([_mat4(value, op_id, param)], False)
    if not value:
        return ([], True)                          # 空批次 = 什么都不算
    items = []
    for index, item in enumerate(value, 1):
        try:
            items.append(_mat4(item, op_id, param))
        except OpError as exc:
            raise OpError("bad_type", op=op_id, param=param,
                          expect="四行四列的矩阵，或者一批这样的矩阵",
                          got=f"第 {index} 个是 {item!r}") from exc
    return (items, True)


def _num_items(value, op_id: str, param: str) -> tuple[list, bool]:
    """「一个数字」或「一批数字」→ (列表, 是不是一批)。

    `numbers` 类型的参数经 `coerce` 之后单个数字也会变成 ``[2.0]``，
    所以长度为 1 的列表按「一个」处理，这样 `矢量乘 点们 2` 才是广播。
    """
    if _is_num(value):
        return ([float(value)], False)
    if isinstance(value, (list, tuple)):
        nums = [_num(v, op_id, param) for v in value]
        if len(nums) == 1:
            return (nums, False)
        return (nums, True)
    raise OpError("bad_type", op=op_id, param=param,
                  expect="一个数字，或者一批数字", got=repr(value))


def _batch_len(op_id: str, operands) -> tuple[int, bool]:
    """这一批要算几次：成批的那几个长度必须一致，单个的自动广播。"""
    batches = [(len(items), per_item)
               for items, per_item in operands if per_item]
    sizes = sorted({size for size, _flag in batches})
    if len(sizes) > 1:
        raise OpError("bad_type", op=op_id, param="batch",
                      expect="几批数量一样，或者一边只给一个（自动广播）",
                      got=" / ".join(str(size) for size in sizes))
    if sizes:
        return sizes[0], True
    return 1, False


def _at(items, per_item: bool, index: int):
    return items[index] if per_item else items[0]


def _shape(out: list, batched: bool):
    """一个进一个出，一批进一批出 —— 跟 `shaped()` 是同一个规矩。"""
    return out if batched else out[0]


def _apply(op_id: str, operands, work, param: str = "vector"):
    """把「一个或一批」的操作数配好对，逐项调用 ``work``。"""
    count, batched = _batch_len(op_id, operands)
    out = []
    for index in range(count):
        args = [_at(items, per_item, index) for items, per_item in operands]
        try:
            out.append(work(*args))
        except OpError as exc:
            if not batched:
                raise
            raise OpError("bad_type", op=op_id, param=param,
                          expect=f"第 {index + 1} 项也能算",
                          got=str(exc.ctx.get("got") or exc.code)) from exc
    return _shape(out, batched)


# --------------------------------------------------------------- 标量工具
def _clean(x):
    """收掉 ``-0.0`` 和浮点毛刺：打印出来是 ``0.0`` 而不是 ``-1e-17``。

    整数原样返回 —— `矢量加 [1 2 3] [4 5 6]` 打印出来是 ``[5 7 9]`` 而不是
    ``[5.0 7.0 9.0]``；一旦除了、开了方就自然是浮点。
    """
    if isinstance(x, int):
        return x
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
    args=(A("vector", "vectors", "第一个矢量 [x y z]，也可以是一批这样的矢量"),
          A("other", "vectors", "第二个矢量，也可以是一批（一边一个会自动广播）")),
    returns="any",
    doc="矢量加：两个矢量逐分量相加；给一个还算一个，给一批算一批",
    examples=("矢量加 [0 0 1] [0 1 0] | print",))
def vec_add(vector, other):
    """分量相加。挪物体用 `移动`，这里只是把两个数对算成一个。"""
    return _apply("vec.add",
                  [_vec_items(vector, "vec.add", "vector"),
                   _vec_items(other, "vec.add", "other")],
                  lambda a, b: _vec_out(a[i] + b[i] for i in range(3)))


@op("vec.sub",
    args=(A("vector", "vectors", "被减的矢量 [x y z]，也可以是一批"),
          A("other", "vectors", "减去的矢量，也可以是一批（一边一个会自动广播）")),
    returns="any",
    doc="矢量减：逐分量相减，也就是从第一个指向第二个的位移；支持一个或一批",
    examples=("矢量减 [2 0 0] [0 1 0] | print",))
def vec_sub(vector, other):
    """`矢量减 起点 终点` 得到的是从起点指向终点的位移。"""
    return _apply("vec.sub",
                  [_vec_items(vector, "vec.sub", "vector"),
                   _vec_items(other, "vec.sub", "other")],
                  lambda a, b: _vec_out(a[i] - b[i] for i in range(3)))


@op("vec.scale",
    args=(A("vector", "vectors", "矢量 [x y z]，也可以是一批"),
          A("factor", "numbers", "乘上去的数字，也可以是一批数字（一边一个会自动广播）")),
    returns="any",
    doc="矢量乘：矢量乘一个数字，方向和长度一起缩放；支持一个或一批，倍数也能给一批",
    examples=("矢量乘 [1 2 3] 2 | print",))
def vec_scale(vector, factor):
    """负数就是把方向翻过来，0 把矢量压成一个点。"""
    return _apply("vec.scale",
                  [_vec_items(vector, "vec.scale", "vector"),
                   _num_items(factor, "vec.scale", "factor")],
                  lambda a, k: _vec_out(c * k for c in a))


@op("vec.dot",
    args=(A("vector", "vectors", "第一个矢量 [x y z]，也可以是一批"),
          A("other", "vectors", "第二个矢量，也可以是一批（一边一个会自动广播）")),
    returns="any",
    doc="点乘：返回一个数字；为 0 说明两个方向垂直，为负说明夹角超过 90 度；支持一个或一批",
    examples=("点乘 [1 0 0] [0 0 1] | print",))
def vec_dot(vector, other):
    """等于 `模长 a × 模长 b × cos 夹角`，所以点乘能直接判断朝向关系。"""
    return _apply("vec.dot",
                  [_vec_items(vector, "vec.dot", "vector"),
                   _vec_items(other, "vec.dot", "other")],
                  lambda a, b: _clean(_dot(a, b)))


@op("vec.cross",
    args=(A("vector", "vectors", "第一个矢量 [x y z]，也可以是一批"),
          A("other", "vectors", "第二个矢量，也可以是一批（一边一个会自动广播）")),
    returns="any",
    doc="叉乘：得到同时垂直于两个输入的新矢量，长度是两矢量张成的平行四边形面积；支持一个或一批",
    examples=("叉乘 [1 0 0] [0 1 0] | print",))
def vec_cross(vector, other):
    """右手定则：`叉乘 X Y` 得到 Z。两个方向平行时结果是零矢量。"""
    return _apply("vec.cross",
                  [_vec_items(vector, "vec.cross", "vector"),
                   _vec_items(other, "vec.cross", "other")],
                  lambda a, b: _vec_out(_cross(a, b)))


@op("vec.length",
    args=(A("vector", "vectors", "矢量 [x y z]，也可以是一批"),),
    returns="any",
    doc="模长：矢量有多长，等于三个分量平方和开根号；给一批就还一批长度",
    examples=("模长 [3 4 0] | print",))
def vec_length(vector):
    """一个数字。要单位方向请用 `归一`。"""
    return _apply("vec.length", [_vec_items(vector, "vec.length", "vector")],
                  lambda a: _clean(_length(a)))


@op("vec.normalize",
    args=(A("vector", "vectors", "矢量 [x y z]，也可以是一批"),),
    returns="any",
    doc="归一：保持方向不变，把长度压到 1；零矢量会报错，因为方向无从谈起；支持一个或一批",
    examples=("归一 [0 0 5] | print",))
def vec_normalize(vector):
    """长度 1 的方向矢量。长度已经很小就报错，而不是悄悄返回零。"""
    def one(a):
        n = _length(a)
        if n < ZERO:
            raise OpError("bad_type", op="vec.normalize", param="vector",
                          expect="非零矢量", got=str(a))
        return _vec_out(c / n for c in a)

    return _apply("vec.normalize", [_vec_items(vector, "vec.normalize", "vector")],
                  one)


@op("vec.lerp",
    args=(A("vector", "vectors", "起点矢量 [x y z]，也可以是一批"),
          A("other", "vectors", "终点矢量，也可以是一批（一边一个会自动广播）"),
          A("factor", "numbers", "0 到 1 之间的位置；0.5 就是正中；也可以给一批")),
    returns="any",
    doc="矢量插值：在两个矢量之间按比例取一点，0 是起点、1 是终点；支持一个或一批",
    examples=("矢量插值 [0 0 0] [10 0 0] 0.25 | print",))
def vec_lerp(vector, other, factor):
    """比例可以超出 0~1（得到延长线上的点），这里不设上下限。"""
    return _apply("vec.lerp",
                  [_vec_items(vector, "vec.lerp", "vector"),
                   _vec_items(other, "vec.lerp", "other"),
                   _num_items(factor, "vec.lerp", "factor")],
                  lambda a, b, t: _vec_out(a[i] + (b[i] - a[i]) * t
                                           for i in range(3)))


@op("vec.angle",
    args=(A("vector", "vectors", "第一个矢量 [x y z]，也可以是一批"),
          A("other", "vectors", "第二个矢量，也可以是一批（一边一个会自动广播）")),
    returns="any",
    doc="夹角：两个方向之间的角度（度），0 到 180；支持一个或一批",
    examples=("夹角 [1 0 0] [0 1 0] | print",))
def vec_angle(vector, other):
    """用点乘算 cos 再反解，比逐个分量算 atan2 稳。"""
    def one(a, b):
        la, lb = _length(a), _length(b)
        if la < ZERO or lb < ZERO:
            raise OpError("bad_type", op="vec.angle", param="vector",
                          expect="两个非零矢量", got=f"{a} / {b}")
        cos = max(-1.0, min(1.0, _dot(a, b) / (la * lb)))
        return _clean(math.degrees(math.acos(cos)))

    return _apply("vec.angle",
                  [_vec_items(vector, "vec.angle", "vector"),
                   _vec_items(other, "vec.angle", "other")],
                  one)


@op("vec.parts",
    args=(A("vector", "vectors", "矢量 [x y z]，也可以是一批"),),
    returns="any",
    doc="矢量分量：把三个数拆成名字，顺带给出模长；给一批就还一批字典",
    examples=("矢量分量 [3 4 0] | print",))
def vec_parts(vector):
    """给 `\\\\X` 这类字段读取用；直接按下标取也可以，看个人顺不顺手。"""
    def one(a):
        return {"x": _clean(a[0]), "y": _clean(a[1]), "z": _clean(a[2]),
                "length": _clean(_length(a))}

    return _apply("vec.parts", [_vec_items(vector, "vec.parts", "vector")], one)


# ================================================================= 旋转
@op("rot.axis",
    args=(A("vector", "vectors", "要转的矢量 [x y z]，也可以是一批"),
          A("axis", "vectors", "绕哪根轴转；不用归一，内部会自己归一；也可以给一批"),
          A("angle", "numbers", "转多少度，右手定则（正数是逆时针）；也可以给一批")),
    returns="any",
    doc="绕轴转：让一个矢量绕指定轴旋转，只改方向不改长度；支持一个或一批",
    examples=("绕轴转 [1 0 0] [0 0 1] 90 | print",))
def rot_axis(vector, axis, angle):
    """罗德里格斯公式，等价于 Blender 的 `Matrix.Rotation`。"""
    def one(a, ax, deg):
        if _length(ax) < ZERO:
            raise OpError("bad_type", op="rot.axis", param="axis",
                          expect="非零的轴", got=str(ax))
        return _vec_out(_apply3(_axis_matrix(ax, deg), a))

    return _apply("rot.axis",
                  [_vec_items(vector, "rot.axis", "vector"),
                   _vec_items(axis, "rot.axis", "axis"),
                   _num_items(angle, "rot.axis", "angle")],
                  one)


@op("rot.euler",
    args=(A("vector", "vectors", "要转的矢量 [x y z]，也可以是一批"),
          A("rotation", "vectors", "XYZ 欧拉角（度），跟物体上的旋转一致；也可以给一批")),
    returns="any",
    doc="欧拉转：按 XYZ 顺序依次绕三根轴转，矢量不动长度；支持一个或一批",
    examples=("欧拉转 [1 0 0] [0 0 90] | print",))
def rot_euler(vector, rotation):
    """顺序是死的：先 X、再 Y、最后 Z —— 换个顺序结果就不一样。"""
    return _apply("rot.euler",
                  [_vec_items(vector, "rot.euler", "vector"),
                   _vec_items(rotation, "rot.euler", "rotation")],
                  lambda a, deg: _vec_out(_apply3(_rot_matrix(deg), a)))


# ================================================================= 矩阵
@op("matrix.compose",
    args=(A("location", "vectors", "平移量 [x y z]，也可以是一批"),
          A("rotation", "vectors", "XYZ 欧拉角（度），也可以是一批（一边一个会自动广播）"),
          A("scale", "vectors", "三轴缩放，写 null 就是不变形；也可以给一批（一边一个会自动广播）",
            nullable=True)),
    returns="any",
    doc="矩阵合成：位置 + 旋转 + 缩放 → 一个 4x4 矩阵；三样都能给一个或一批",
    examples=("矩阵合成 [0 0 1] [0 0 90] [1 1 1] | print",))
def matrix_compose(location, rotation, scale=None):
    """结果就是「先缩放、再旋转、最后平移到位置」的那一个矩阵。"""
    operands = [_vec_items(location, "matrix.compose", "location"),
                _vec_items(rotation, "matrix.compose", "rotation")]
    if scale is None:
        operands.append(([[1.0, 1.0, 1.0]], False))    # 不写就是不变形
    else:
        operands.append(_vec_items(scale, "matrix.compose", "scale"))
    return _apply("matrix.compose", operands,
                  lambda loc, rot, sca: _mat_out(_compose_matrix(loc, rot, sca)))


@op("matrix.decompose",
    args=(A("matrix", "matrices", "4x4 矩阵，四行四列；也可以给一批"),),
    returns="any",
    doc="矩阵分解：把 4x4 拆回位置、XYZ 欧拉角（度）和三轴缩放；支持一个或一批",
    examples=("矩阵合成 [1 2 3] [0 0 90] [2 2 2] | 矩阵分解 | print",))
def matrix_decompose(matrix):
    """带镜像（行列式为负）的矩阵会被折到 X 轴上：缩放给负号。"""
    def one(m):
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
        euler = (_euler_from(rot) if all(abs(s) > ZERO for s in scale)
                 else [0.0, 0.0, 0.0])
        return {"location": _vec_out(location), "rotation": _vec_out(euler),
                "scale": _vec_out(scale)}

    return _apply("matrix.decompose",
                  [_mat_items(matrix, "matrix.decompose", "matrix")], one,
                  param="matrix")


@op("matrix.multiply",
    args=(A("matrix", "matrices", "左边的矩阵，也可以是一批"),
          A("other", "matrices", "右边的矩阵，先作用在点上；也可以是一批（一边一个会自动广播）")),
    returns="any",
    doc="矩阵乘：两个变换接起来，右边的先作用；顺序反了结果就不一样；支持一个或一批",
    examples=("矩阵合成 [1 0 0] [0 0 0] [1 1 1] "
              "| 矩阵乘 (矩阵合成 [0 0 0] [0 0 90] [1 1 1]) | print",))
def matrix_multiply(matrix, other):
    """`矩阵乘 A B` 等于先做 B 再做 A。矩阵乘法不满足交换律。"""
    return _apply("matrix.multiply",
                  [_mat_items(matrix, "matrix.multiply", "matrix"),
                   _mat_items(other, "matrix.multiply", "other")],
                  lambda a, b: _mat_out(_multiply_matrix(a, b)),
                  param="matrix")


@op("matrix.inverse",
    args=(A("matrix", "matrices", "4x4 矩阵，四行四列；也可以给一批"),),
    returns="any",
    doc="矩阵逆：抵消掉原来的变换；行列式为 0 的矩阵没有逆，会报错；支持一个或一批",
    examples=("矩阵合成 [5 0 0] [0 0 45] [2 2 2] | 矩阵逆 | print",))
def matrix_inverse(matrix):
    """`矩阵乘 M (矩阵逆 M)` 得到单位矩阵。"""
    return _apply("matrix.inverse",
                  [_mat_items(matrix, "matrix.inverse", "matrix")],
                  lambda m: _mat_out(_inverse_matrix(m)), param="matrix")


@op("matrix.transform",
    args=(A("matrix", "matrices", "4x4 矩阵，四行四列；也可以是一批"),
          A("point", "vectors", "要变换的点 [x y z]，也可以是一批（一边一个会自动广播）")),
    returns="any",
    doc="矩阵变换：用一个 4x4 矩阵把一个点搬到新位置（带平移）；支持一个或一批",
    examples=("矩阵变换 (矩阵合成 [0 0 5] [0 0 0] [1 1 1]) [1 0 0] | print",))
def matrix_transform(matrix, point):
    """平移会算进去，所以给的是点，不是方向；方向用 `欧拉转` / `绕轴转`。

    透视矩阵（第四行不是 [0 0 0 1]）会做齐次除法，这是数学上的正解。
    """
    return _apply("matrix.transform",
                  [_mat_items(matrix, "matrix.transform", "matrix"),
                   _vec_items(point, "matrix.transform", "point")],
                  lambda m, p: _vec_out(_transform_point(m, p)),
                  param="matrix")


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
    args=(A("object", "objects", "物体，一个或一批"),),
    returns="any",
    doc="物体矩阵：读出物体的世界矩阵（父子、约束、物理解算的结果都算在里面）；给一批就还一批",
    examples=('物体矩阵 "柱子" | print',))
def object_matrix(object):  # noqa: A002
    """返回物体信息加上 `矩阵` 一项；矩阵可以直接喂给 `矩阵变换` / `矩阵分解`。

    形状跟 `移动` / `旋转` 一样：给一个还一个字典，给一批还一批。
    """
    def one(ob):
        return dict(_bl.obj_info(ob), matrix=_world_rows(ob))

    return _bl.fan_out(object, one)

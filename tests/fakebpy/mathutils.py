"""够用的 mathutils 替身。

真机的 `Quaternion @ Vector` 不接受普通元组，所以产品代码必须用 Vector。
那替身就得提供 Vector —— 让替身贴着真机走，而不是把产品代码改成
「只有替身认得」的写法。后者会让离线关变绿、真机炸。
"""

from __future__ import annotations

import math


class Vector(tuple):
    def __new__(cls, seq=(0.0, 0.0, 0.0)):
        return super().__new__(cls, (float(seq[0]), float(seq[1]), float(seq[2])))

    @property
    def x(self):
        return self[0]

    @property
    def y(self):
        return self[1]

    @property
    def z(self):
        return self[2]

    @property
    def length(self):
        return math.sqrt(sum(c * c for c in self))

    def __add__(self, o):
        return Vector([self[i] + o[i] for i in range(3)])

    def __sub__(self, o):
        return Vector([self[i] - o[i] for i in range(3)])


class Quaternion:
    """用欧拉角（XYZ 顺序）表示朝向，只需支持 `q @ Vector`。"""

    def __init__(self, euler=(0.0, 0.0, 0.0)):
        self.euler = list(euler)

    def __matmul__(self, v):
        if not isinstance(v, (Vector, tuple, list)):
            raise TypeError("Quaternion multiplication: 只支持 Vector")
        x, y, z = float(v[0]), float(v[1]), float(v[2])
        rx, ry, rz = self.euler
        c, s = math.cos(rx), math.sin(rx)
        y, z = y * c - z * s, y * s + z * c
        c, s = math.cos(ry), math.sin(ry)
        x, z = x * c + z * s, -x * s + z * c
        c, s = math.cos(rz), math.sin(rz)
        x, y = x * c - y * s, x * s + y * c
        return Vector((x, y, z))

# -*- coding: utf-8 -*-
"""方案 B 原型：在 **Blender 自带的 Python** 里跑 pyart，驱动真 bpy。

这是整份调研里最关键的一个验证 —— 如果这步不成立，方案 B 就不存在。

    PYART=/path/to/pyart blender -b --factory-startup --python in_blender.py

实测（见 ../方案B-嵌入式运行时-pyart.md 第 2 节）：
    Blender 5.3.0 → Python 3.13.13，import arturo 13 ms，每次建模 5.98 ms
    Blender 4.5.9 → Python 3.11.11，import arturo 55 ms，每次建模 5.03 ms
（那个 ~5 ms 是 bpy.ops 建模本身的开销，不是 pyart 的 —— pyart 的词调用是 3 µs。）
"""
import os
import sys
import time

sys.path.insert(0, os.environ.get("PYART", "/tmp/pyart"))

import bpy  # noqa: E402

print("Blender 自带 Python:", sys.version.split()[0])
_t = time.perf_counter()
from arturo import Interpreter          # noqa: E402
from arturo import values as V          # noqa: E402
print(f"import arturo 耗时: {(time.perf_counter() - _t) * 1000:.0f} ms")

ip = Interpreter()


def cube(ev, args):
    size = float(args[0].data)
    pos = [float(x.data) for x in args[1].data]
    bpy.ops.mesh.primitive_cube_add(size=size, location=pos)
    return V.Dictionary({"名称": V.String(bpy.context.active_object.name)})


def move(ev, args):
    ob = bpy.data.objects[V.to_string(args[0].data["名称"])]
    d = [float(x.data) for x in args[1].data]
    ob.location = [ob.location[i] + d[i] for i in range(3)]
    return args[0]


ip.library.register("创建立方体", 2, cube)
ip.library.register("平移", 2, move)

# 管道、loop、中文词名 —— 全都是标准 Arturo
ip.exec("""
loop 1..5 'i [
    创建立方体 1.0 @[(2.0 * i) 0 0] | 平移 [0 0 1]
]
""")
print("场景里的网格物体:", [o.name for o in bpy.data.objects if o.type == "MESH"])
print("其中一个的 Z:", round(bpy.data.objects["Cube.001"].location.z, 3))

_t = time.perf_counter()
ip.exec("loop 1..300 'i [ 创建立方体 0.1 [0 0 0] ]")
_dt = (time.perf_counter() - _t) * 1000
print(f"300 次真 bpy 建模（经 pyart 原生词）: {_dt:.0f} ms → 每次 {_dt / 300:.2f} ms")

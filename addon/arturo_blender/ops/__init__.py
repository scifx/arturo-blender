"""导入即注册：所有 ops 模块在这里汇总。

新增一个领域（比如几何节点、物理、合成器）只要：
1. 写一个 ``xxx_ops.py``，用 ``@op`` 登记函数；
2. 在这里 import 一下；
3. 在词汇包 JSON 里给它起个中文名。
词汇库 .art 会自动重新生成，Arturo 侧立刻可用。
"""

from . import (  # noqa: F401
    anim_ops,
    constraint_ops,
    event_ops,
    material_ops,
    math_ops,
    mesh_ops,
    meshedit_ops,
    modifier_ops,
    physics_ops,
    render_ops,
    io_ops,
    scene_ops,
    sys_ops,
)

__all__ = [
    "sys_ops", "scene_ops", "io_ops", "mesh_ops", "meshedit_ops",
    "modifier_ops", "material_ops", "math_ops", "anim_ops", "render_ops",
    "event_ops", "constraint_ops", "physics_ops",
]

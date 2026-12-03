#!/usr/bin/env python3
"""在真实 Blender 中按实际数据形状分类 Arturo 节点流。

语义上分两族：

* **物体数组流**：一批物体信息字典，供筛选、批量变换和场景操作；
* **点 / 边 / 面字典流**：一个网格内部、逐元素的记录行，各自有不同字段。

另外，``读取网格`` 返回的是一份完整的**网格载荷字典**（点/边/面原始数组），
不是逐行的点/边/面字典流。``合并网格`` 可以消费物体数组，也能消费由
``读取网格`` 产生的载荷字典数组。

脚本不从词名或源码猜输出形状：它运行 ``tests/run_blender_ops.py`` 的真实
Blender 用例，在调用注册 op 时观察真实返回值。运行时会先执行完整的逐 op
覆盖闸门；新 op 没有用例时，分类结果也不会被报告为完整。

用法::

    blender -b --factory-startup -noaudio --python tools/classify_flow.py
"""

from __future__ import annotations

import collections
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "addon"))
sys.path.insert(0, str(ROOT / "tests"))

import run_blender_ops as R  # noqa: E402
from arturo_blender.core.registry import REGISTRY  # noqa: E402

OUT: dict[str, str] = {}
_real = R.invoke

_OBJECT_KEYS = ("name", "名称", "object", "物体")

# 明确列出接口，便于读分类报告时看到「这一跳到底怎么过」。
INTERFACES = {
    "mesh.vertex": "单物体 → 点字典流",
    "mesh.edge": "单物体 → 边字典流",
    "mesh.face": "单物体 → 面字典流",
    "mesh.data": "单物体 → 网格载荷字典",
    "mesh.fromData": "点/边/面原始数组 → 单物体",
    "mesh.join": "物体数组或网格载荷字典数组 → 单物体",
    "mesh.separate": "单物体 → 物体数组",
    "mesh.toLevel": "选区层级：点 / 边 / 面 / 元素 / 物体",
    "mesh.setVertex": "物体 + 点编号/坐标 → 更新物体",
    "mesh.setEdge": "物体 + 边编号/中点 → 更新物体",
    "mesh.setFace": "物体 + 面编号/中心 → 更新物体",
}

_ELEMENT_IDS = {
    "mesh.vertex": "点字典流",
    "mesh.edge": "边字典流",
    "mesh.face": "面字典流",
}


def _record_shape(row: dict) -> str:
    """判别一个网格元素行，顺序上先于含 ``object`` 字段的物体键判断。"""
    if "index" in row and "position" in row:
        return "点字典流"
    if "index" in row and "length" in row and "verts" in row:
        return "边字典流"
    if "index" in row and "area" in row and "verts" in row:
        return "面字典流"
    if (("name" in row or "名称" in row)
            and "verts" in row and "faces" in row):
        return "网格载荷字典"
    return ""


def shape_of(value, op_id: str = "") -> str:
    """把真实返回值归为元素字典流、物体流或普通数据。"""
    if value is None:
        return "无"
    if isinstance(value, dict):
        record = _record_shape(value)
        if record:
            return record
        if any(k in value for k in _OBJECT_KEYS):
            return "单物体"
        return "数据字典"
    if isinstance(value, (list, tuple)):
        if not value:
            return _ELEMENT_IDS.get(op_id, "物体数组流")
        head = value[0]
        if isinstance(head, dict):
            record = _record_shape(head)
            if record:
                return record
            if any(k in head for k in _OBJECT_KEYS):
                return "物体数组流"
            return "数据表"
        return "数据表"
    return "数据"


def spy(op_id, params, opts):
    result = _real(op_id, params, opts)
    if op_id not in OUT:
        OUT[op_id] = shape_of(result, op_id)
    return result


def inflow(op) -> str:
    """按注册表第一个位置参数判断管道左值的入口类型。"""
    if not op.args:
        return "不吃流"
    ptype = op.args[0].type
    if ptype == "objects":
        return "单物体/物体数组流"
    if ptype == "object":
        return "单物体"
    if ptype in ("block", "any"):
        return "原始数组/值"
    return "不吃流"


def main() -> int:
    R.invoke = spy
    try:
        run_rc = R.main()
    except SystemExit as exc:
        run_rc = exc.code if isinstance(exc.code, int) else 1

    if run_rc:
        print("真实 Blender 覆盖测试未通过；中止流形状汇总。")
        return int(run_rc)

    missing = sorted(set(REGISTRY) - set(OUT))
    if missing:
        print(f"真实调用未观察到 {len(missing)} 个 op：{', '.join(missing)}")
        return 1

    rows = [(op_id, inflow(REGISTRY[op_id]), OUT[op_id])
            for op_id in sorted(REGISTRY)]
    totals = collections.Counter(shape for _op_id, _in, shape in rows)

    print("\n" + "=" * 76)
    print("节点流分类 · 真实返回值")
    print("=" * 76)
    print(f"已观察 {len(OUT)}/{len(REGISTRY)} 个注册 op；逐 op 覆盖闸门通过。")

    print("\n【一】字典流：点 / 边 / 面记录")
    for op_id in ("mesh.vertex", "mesh.edge", "mesh.face"):
        op = REGISTRY[op_id]
        print(f"  {op_id:<20} {inflow(op)} → {OUT[op_id]}")

    print("\n【二】物体数组流：筛选与批量操作")
    object_rows = [r for r in rows if r[2] == "物体数组流"]
    print(f"  {len(object_rows)} 个 op 返回物体集合；单物体输出由 N=1 形状保留。")
    print("  典型来源：object.find / collection.objects / scene.objects / mesh.separate")
    print("  典型去向：object.move / object.rotate / object.scale / mesh.bisect")

    print("\n【三】两族流的转换接口词")
    for op_id, note in INTERFACES.items():
        actual = OUT.get(op_id, "未观察")
        incoming = inflow(REGISTRY[op_id])
        print(f"  {op_id:<20} {incoming} → {actual:<14}  {note}")

    print("\n【四】真实输出形状计数")
    for shape in ("点字典流", "边字典流", "面字典流", "网格载荷字典",
                  "物体数组流", "单物体", "数据字典", "数据表", "数据", "无"):
        if totals.get(shape):
            print(f"  {shape:<14} {totals[shape]}")
    print("\n  注意：所有流都由 Arturo 的 block/dictionary 值承载；这些名称表示数据模式，")
    print("  不是另造的运行时类型。读顶点/边/面产生的行字典，也不等于读取网格的整块载荷。")
    return 0


if __name__ == "__main__":
    sys.exit(main())

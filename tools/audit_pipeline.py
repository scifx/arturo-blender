#!/usr/bin/env python3
"""管道适配性审计：每个词能不能当「节点」用。

一个词要能接在管道里，要同时满足两件事：

* **进得去**　第一个位置参数就是上游那个东西（物体 / 物体表）。
  Arturo 的 `|` 把上游结果塞进**第一个**位置参数，所以第一个参数
  不是物体的词，天生接不上。
* **出得来**　返回值能被下一个词当物体认出来（`resolve_object` 收得下）。
  返回统计数字、返回 null 的词，流到这里就断了。

判定「出得来」不靠读代码猜，而是把 `tests/run_blender_ops.py` 里那 146 条
**已经验证过**的真实调用跑一遍，拿真返回值去试 `resolve_object`。

用法：blender -b --factory-startup --python tools/audit_pipeline.py
"""

from __future__ import annotations

import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "addon"))
sys.path.insert(0, str(ROOT / "tests"))

import run_blender_ops as R  # noqa: E402
from arturo_blender.core.registry import REGISTRY  # noqa: E402
from arturo_blender.ops import _bl  # noqa: E402

CAPTURED: dict = {}
_real_invoke = R.invoke


def _spy(op_id, params, opts):
    out = _real_invoke(op_id, params, opts)
    # **当场**判定，不能等全部跑完再判：
    # 早先建的物体可能被后面的用例删掉／改名，等到最后再拿名字去查
    # 就会把一个本来好好的词误判成「流不出去」。第一版审计就是这么
    # 冤枉了 创建平面 和 创建圆锥。
    if op_id not in CAPTURED:
        CAPTURED[op_id] = chainable(out)
    return out


def chainable(value) -> str:
    """这个返回值能不能当下一个节点的输入"""
    if value is None:
        return "空"
    try:
        _bl.resolve_object(value)
        return "物体"
    except Exception:  # noqa: BLE001
        pass
    if isinstance(value, list):
        if not value:
            return "物体表"     # 空集合照样能往下流，只是没东西
        try:
            _bl.resolve_objects(value)
            return "物体表"
        except Exception:  # noqa: BLE001
            pass
    return "数据"


def main() -> int:
    R.invoke = _spy
    devnull = open(os.devnull, "w")          # noqa: SIM115
    keep = sys.stdout
    sys.stdout = devnull
    try:
        R.main()
    finally:
        sys.stdout = keep
        devnull.close()

    rows = []
    for op_id in sorted(REGISTRY):
        op = REGISTRY[op_id]
        first = op.args[0].type if op.args else None
        pin = first in ("object", "objects")
        pout = CAPTURED.get(op_id, "？")
        rows.append((op_id, pin, pout, first or "—"))

    def show(title, keep_fn):
        sel = [r for r in rows if keep_fn(r)]
        print(f"\n{title}（{len(sel)} 个）")
        print("-" * 72)
        for op_id, pin, pout, first in sel:
            print(f"  {op_id:<26} 首参={first:<9} 出={pout}")

    print("=" * 72)
    print(f"管道适配性审计 · {len(REGISTRY)} 个词")
    print("=" * 72)

    show("① 全通：接得进，也流得出 —— 真正的「节点」",
         lambda r: r[1] and r[2] in ("物体", "物体表"))
    show("② 只进不出：接得进，但流到这里断了 —— 末端节点",
         lambda r: r[1] and r[2] == "数据")
    show("③ 进得去却吐空：接得进，但什么都不返回 —— 流被掐断",
         lambda r: r[1] and r[2] == "空")
    show("④ 源头：不吃上游，但吐得出物体 —— 起始节点",
         lambda r: not r[1] and r[2] in ("物体", "物体表"))
    show("⑤ 接不进：第一个参数不是物体 —— 想入流得改签名或换写法",
         lambda r: not r[1] and r[2] not in ("物体", "物体表"))

    n_node = sum(1 for r in rows if r[1] and r[2] in ("物体", "物体表"))
    n_src = sum(1 for r in rows if not r[1] and r[2] in ("物体", "物体表"))
    print("\n" + "=" * 72)
    print(f"可串联节点 {n_node} · 起始节点 {n_src} · "
          f"其余 {len(rows) - n_node - n_src}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""真机性能基准：这套东西到底快不快，慢在哪一层。

分四层量，便于定位瓶颈：

  1. 冷启动    —— 解释器起来 + 注册 92 个操作词
  2. 单次调用  —— 脚本里调一次词，到 Blender 执行完回来，要多久
  3. op 直调   —— 绕开解释器，纯 Python/bpy 这一层的开销（含几何内核）
  4. 真实脚本  —— 六个示例的端到端耗时

用法::

    blender -b --factory-startup --python tests/bench_blender.py
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if os.path.join(ROOT, "addon") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "addon"))

from arturo_blender.core.dispatch import DISPATCHER  # noqa: E402
from arturo_blender.core.registry import invoke  # noqa: E402
from arturo_blender.core.service import SERVICE  # noqa: E402
from arturo_blender.ops import _bl  # noqa: E402

OUT = os.path.join(ROOT, ".testout-blender", "bench")
ROWS: list[tuple[str, str, str]] = []


def row(group: str, label: str, value: str) -> None:
    ROWS.append((group, label, value))
    print(f"  {label:<34} {value}", flush=True)


def run_source(src: str, locale: str = "zh-Hans") -> float:
    """跑一段 Arturo 源码，返回墙钟秒数（主线程同时泵调度队列）。"""
    t0 = time.perf_counter()
    run = SERVICE.run_source(src, locale=locale)
    while run.running and (time.perf_counter() - t0) < 300:
        if DISPATCHER.pump() == 0:
            time.sleep(0.0005)
    DISPATCHER.pump()
    rc = run.wait(15)
    dt = time.perf_counter() - t0
    if rc != 0:
        print("    (脚本非零退出)", "\n".join(run.lines[-6:]))
    return dt


def bench_startup() -> float:
    print("\n【1】冷启动", flush=True)
    # 跑 3 次取最小值，避开首次磁盘缓存抖动
    t = min(run_source('print "ok"') for _ in range(3))
    row("startup", "解释器起来 + 注册 92 个词", f"{t*1000:7.0f} ms")
    row("startup", "= 脚本开跑前的固定成本", f"{t*1000:7.0f} ms")
    return t


def bench_roundtrip(base: float) -> None:
    print("\n【2】单次调用（脚本 → 主线程 → bpy → 回脚本）", flush=True)
    for n in (50, 200):
        t = min(run_source(f"loop 1..{n} 'i [ 检查连接 ]\n") for _ in range(3))
        per = (t - base) / n * 1000
        row("rtt", f"{n} 次 检查连接", f"{per:7.2f} ms/次   （总 {t:.2f}s）")
    # 带网格读写的真实 op
    invoke("mesh.grid", {"size": 4, "segments": 8, "location": [0, 0, 0]}, {"name": "B"})
    t = min(run_source('loop 1..100 \'i [ 网格统计 "B" ]\n') for _ in range(2))
    row("rtt", "100 次 网格统计（64 面）", f"{(t-base)/100*1000:7.2f} ms/次   （总 {t:.2f}s）")


def bench_ops() -> None:
    print("\n【3】op 直调（不走 HTTP，只看 Python + bpy + 几何内核）", flush=True)

    def timeit(label, fn, repeat=5):
        best = min(_timed(fn) for _ in range(repeat))
        row("ops", label, f"{best*1000:7.2f} ms")
        return best

    def _timed(fn):
        t = time.perf_counter()
        fn()
        return time.perf_counter() - t

    bpy.ops.wm.read_factory_settings(use_empty=True)
    _bl._SELECTION.clear()
    n = [0]

    def mk_cube():
        n[0] += 1
        invoke("mesh.cube", {"size": 1, "location": [0, 0, 0]}, {"name": f"C{n[0]}"})
    timeit("创建立方体", mk_cube, repeat=10)

    for seg in (8, 32, 64):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _bl._SELECTION.clear()
        invoke("mesh.grid", {"size": 4, "segments": seg, "location": [0, 0, 0]}, {"name": "G"})
        faces = len(bpy.data.objects["G"].data.polygons)
        invoke("mesh.selectAll", {"objects": "G"}, {"faces": True})
        timeit(f"挤出 {faces} 个面", lambda: invoke("mesh.extrude", {"objects": "G", "offset": 0.1}, {}), repeat=3)

    for seg in (8, 32):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _bl._SELECTION.clear()
        invoke("mesh.grid", {"size": 4, "segments": seg, "location": [0, 0, 0]}, {"name": "G"})
        faces = len(bpy.data.objects["G"].data.polygons)
        timeit(f"细分 {faces} 个面（all）",
               lambda: invoke("mesh.subdivide", {"objects": "G", "cuts": 1}, {"all": True}),
               repeat=3)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    _bl._SELECTION.clear()
    invoke("mesh.grid", {"size": 4, "segments": 64, "location": [0, 0, 0]}, {"name": "G"})
    timeit("读回 4096 面网格（mesh.data）",
           lambda: invoke("mesh.data", {"objects": "G"}, {}), repeat=3)
    timeit("按法线选面 4096 面",
           lambda: invoke("mesh.selectFacing", {"objects": "G", "direction": [0, 0, 1]}, {}),
           repeat=3)


def bench_examples() -> None:
    print("\n【4】六个示例端到端", flush=True)
    total = 0.0
    for name, locale in (("01-建模.art", "zh-Hans"), ("02-点线面.art", "zh-Hans"),
                         ("03-修改器与材质.art", "zh-Hans"), ("05-事件触发.art", "zh-Hans"),
                         ("06-workflow.en.art", "en")):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _bl._SELECTION.clear()
        path = os.path.join(ROOT, "examples", name)
        t0 = time.perf_counter()
        run = SERVICE.run_script(path, locale=locale)
        while run.running and (time.perf_counter() - t0) < 300:
            if DISPATCHER.pump() == 0:
                time.sleep(0.0005)
        DISPATCHER.pump()
        run.wait(15)
        dt = time.perf_counter() - t0
        total += dt
        row("examples", name, f"{dt*1000:7.0f} ms")
    row("examples", "合计（不含 04 渲染）", f"{total*1000:7.0f} ms")


def main() -> int:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.parse_args(argv)

    os.makedirs(OUT, exist_ok=True)
    os.environ["ARTURO_BLENDER_OUT"] = OUT
    print("=" * 72)
    print(f"性能基准 · Blender {bpy.app.version_string} · "
          f"{os.cpu_count()} 核 · 后台模式")
    print("=" * 72)

    SERVICE.start(locale="zh-Hans")
    base = bench_startup()
    bench_roundtrip(base)
    bench_ops()
    bench_examples()
    SERVICE.stop()

    with open(os.path.join(OUT, "bench.json"), "w", encoding="utf-8") as fh:
        json.dump([{"group": g, "label": l, "value": v} for g, l, v in ROWS],
                  fh, ensure_ascii=False, indent=2)
    print("\n" + "=" * 72)
    print(f"结果已存 {os.path.join(OUT, 'bench.json')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

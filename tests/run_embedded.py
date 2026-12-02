#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""运行时的行为关卡。

`run_offline.py` / `run_blender.py` 保证「跑出来的东西是对的」，
这一关保证的是另外半边：**跑的过程本身要听话**。

    1. 六个示例在嵌入式后端下都能跑完
    2. 脚本跑的时候主线程还能干活（界面不会被独占）
    3. 停止按钮真的停得下来 —— 包括纯计算的长循环，
       以及主线程正忙、脚本卡在等主线程的最坏情况
    4. 脚本里的错误不会带崩宿主，并且翻译成人话
    5. 停过之后还能接着跑下一个脚本

    python3 tests/run_embedded.py
    blender -b --factory-startup --python tests/run_embedded.py
"""
from __future__ import annotations

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests", "fakebpy"))
sys.path.insert(0, os.path.join(ROOT, "addon"))

import bpy  # type: ignore # noqa: E402

REAL = not hasattr(bpy, "reset")

from arturo_blender.core import embedded  # noqa: E402
from arturo_blender.core.dispatch import DISPATCHER  # noqa: E402
from arturo_blender.core.events import BUS  # noqa: E402
from arturo_blender.core.service import SERVICE  # noqa: E402
from arturo_blender.ops import _bl  # noqa: E402
from arturo_blender.ops import *  # noqa: F401,F403,E402

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"  {'✓' if ok else '✗'} {name}" + ("" if ok else f" — {detail}"))


def reset_scene() -> None:
    BUS.clear()
    _bl._SELECTION.clear()
    getattr(_bl, "_LAST_KIND", {}).clear()
    if REAL:
        bpy.ops.wm.read_factory_settings(use_empty=True)
    else:
        bpy.reset()


def pump_until(pred, limit: float) -> float:
    """帮主线程干活，直到 pred() 为真或超时；返回泵了多久。"""
    t0 = time.time()
    while not pred() and time.time() - t0 < limit:
        DISPATCHER.pump()
        time.sleep(0.002)
    DISPATCHER.pump()
    return time.time() - t0


def main() -> int:
    print("=" * 72)
    print(f" 运行时行为关卡   （{'真机 Blender' if REAL else '替身 bpy'}）")
    print("=" * 72)

    check("内置解释器随插件分发", embedded.available(), embedded.describe())
    if not embedded.available():
        return 1

    SERVICE.start(locale="zh-Hans")
    check("服务启动", SERVICE.running)

    # ---------------------------------------------------------- 1. 示例
    print("\n[示例]")
    ex_dir = os.path.join(ROOT, "examples")
    for fname in sorted(f for f in os.listdir(ex_dir) if f.endswith(".art")):
        locale = "en" if ".en." in fname else "zh-Hans"
        reset_scene()
        with open(os.path.join(ex_dir, fname), encoding="utf-8") as fh:
            source = fh.read()
        run = SERVICE.run_source(source, locale=locale, name=fname)
        pump_until(lambda r=run: not r.running, 300)
        code = run.wait(10)
        check(f"{fname} 跑通", code == 0,
              f"退出码 {code}；最后一行 {run.lines[-1] if run.lines else '(无)'}")
        if fname.startswith("05"):
            # 退出码 0 不代表事件真的派发了 —— 事件名翻译错过一次，
            # 脚本照样 0 退出，但指示器一动不动。这里盯住场景本身。
            ob = bpy.data.objects.get("指示器")
            check("05 · 帧事件真的派发了（指示器被抬起来）",
                  ob is not None and ob.location[2] > 1.4,
                  str(tuple(ob.location) if ob else None))

    # ------------------------------------------------- 2. 界面不被独占
    print("\n[不卡界面]")
    reset_scene()
    run = SERVICE.run_source("loop 1..300 'i [ 创建立方体 0.1 [0 0 0] ]\n",
                             name="压力.art")
    ticks = 0
    t0 = time.time()
    while run.running and time.time() - t0 < 180:
        DISPATCHER.pump()
        ticks += 1
        time.sleep(0.002)
    DISPATCHER.pump()
    code = run.wait(10)
    check("脚本在工作线程上跑，主线程仍可自由轮转", code == 0 and ticks > 20,
          f"退出码 {code}，主线程轮转 {ticks} 次")

    # ---------------------------------------------------------- 3. 停止
    print("\n[停得下来]")
    reset_scene()
    run = SERVICE.run_source(
        "记录日志 \"开始算\"\nt: 0\nloop 1..40000000 'i [ t: t + i ]\n", name="长计算.art")
    pump_until(lambda: False, 1.0)          # 让它真的跑起来
    was_running = run.running
    t0 = time.time()
    run.stop()
    took = time.time() - t0
    check("纯计算长循环能被停止", was_running and not run.running and took < 6,
          f"跑起来={was_running} 用时 {took:.2f}s 退出码 {run.returncode}")
    check("停止的退出码是 130", run.returncode == 130, str(run.returncode))

    # 最坏情况：主线程完全不理它，脚本卡在等主线程
    run = SERVICE.run_source('记录日志 "我在等主线程"\n', name="卡住.art")
    time.sleep(0.4)
    t0 = time.time()
    run.stop()
    check("主线程正忙时，停止键依然有效", not run.running and time.time() - t0 < 3,
          f"用时 {time.time() - t0:.2f}s 退出码 {run.returncode}")

    # ------------------------------------------------------ 4. 错误处理
    print("\n[错误不带崩宿主]")
    reset_scene()
    run = SERVICE.run_source("创建立方体 1 [0 0 0]\n这个词根本不存在 1 2 3\n",
                             name="报错.art")
    pump_until(lambda r=run: not r.running, 60)
    code = run.wait(10)
    check("脚本报错时退出码非 0", code != 0, str(code))
    check("报错信息进了日志", any("rror" in x or "错" in x for x in run.lines),
          str(run.lines[-2:]))

    run = SERVICE.run_source("上色 \"根本没有这个物体\" \"#FF0000\"\n", name="操作错.art")
    pump_until(lambda r=run: not r.running, 60)
    run.wait(10)
    check("Blender 侧的错误用的是词表里的中文文案",
          any("找不到" in x or "no_object" in x or "物体" in x for x in run.lines),
          str(run.lines[-2:]))

    # -------------------------------------------------- 5. 停过还能再跑
    print("\n[停过之后还能用]")
    reset_scene()
    run = SERVICE.run_source("创建立方体 1 [0 0 0]\nprint \"还活着\"\n", name="之后.art")
    pump_until(lambda r=run: not r.running, 60)
    code = run.wait(10)
    check("停止之后还能正常跑下一个脚本", code == 0 and "还活着" in run.lines,
          f"退出码 {code}，输出 {run.lines}")

    # ---------------------------------------- 6. 超时限的是排队，不是耗时
    # 真机上首次渲染要编译着色器，示例 04 冷缓存下实测 29.9 秒，贴着 30 秒上限。
    # 一旦主线程把活儿接走就不该再计时 —— 否则渲染会在干净环境里被误杀
    # （曾经真的被误杀过，而且只在第一次跑的时候，极难查）。
    print("\n[慢操作不该被超时掐掉]")
    import threading, time as _t  # noqa: PLC0415

    out = {}

    def _slow():
        try:
            out["r"] = DISPATCHER.submit(lambda: (_t.sleep(3), "慢活干完了")[1],
                                         timeout=1.0)
        except TimeoutError:
            out["r"] = "被掐了"

    th = threading.Thread(target=_slow, daemon=True)
    th.start()
    t0 = _t.time()
    while th.is_alive() and _t.time() - t0 < 20:
        DISPATCHER.pump()
        _t.sleep(0.01)
    th.join(5)
    check("主线程接走后，跑得比超时还久也不会被掐", out.get("r") == "慢活干完了",
          str(out.get("r")))

    out2 = {}

    def _stuck():
        try:
            DISPATCHER.submit(lambda: "永远轮不到", timeout=1.0)
            out2["r"] = "没超时"
        except TimeoutError:
            out2["r"] = "超时"

    th2 = threading.Thread(target=_stuck, daemon=True)
    th2.start()
    th2.join(10)  # 故意不泵队列
    check("但没人泵队列时该超时还是会超时", out2.get("r") == "超时",
          str(out2.get("r")))

    SERVICE.stop()
    check("服务能干净停下", not SERVICE.running)

    print("\n" + "=" * 72)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    for f in FAIL:
        print(f"  ✗ {f}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())

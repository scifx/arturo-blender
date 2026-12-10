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
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests", "fakebpy"))
sys.path.insert(0, os.path.join(ROOT, "addon"))

import bpy  # type: ignore # noqa: E402

REAL = not hasattr(bpy, "reset")

from arturo_blender.core import embedded, vocab  # noqa: E402
from arturo_blender.core.dispatch import DISPATCHER  # noqa: E402
from arturo_blender.core.events import BUS, HANDLER_MAP, VIRTUAL_EVENTS  # noqa: E402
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
    # 这些示例需要真 Blender 的特性：09-12、16 要刚体解算；17 要 BMesh 拓扑遍历
    # 和真实渲染。替身 bpy 不能模拟它们，离线时跳过，真机 Blender 照跑。
    # 注意这个 runner 会**自动扫 examples 目录**，新加的示例需要按需加入名单。
    needs_physics = ("09-", "10-", "11-", "12-", "16-")
    needs_bmesh = ("13-",)
    needs_bmesh_and_render = ("17-",)
    for fname in sorted(f for f in os.listdir(ex_dir) if f.endswith(".art")):
        if not REAL and fname.startswith(needs_physics):
            print(f"  · 跳过 {fname}（替身 bpy 不算物理）")
            continue
        if not REAL and fname.startswith(needs_bmesh):
            print(f"  · 跳过 {fname}（替身 bpy 不含 BMesh）")
            continue
        if not REAL and fname.startswith(needs_bmesh_and_render):
            print(f"  · 跳过 {fname}（替身 bpy 不含 BMesh / 真实渲染）")
            continue
        locale = "en" if ".en." in fname else "zh-Hans"
        reset_scene()
        with open(os.path.join(ex_dir, fname), encoding="utf-8") as fh:
            source = fh.read()
        run = SERVICE.run_source(source, locale=locale, name=fname)
        pump_until(lambda r=run: not r.running, 300)
        code = run.wait(10)
        check(f"{fname} 跑通", code == 0,
              f"退出码 {code}；最后一行 {run.lines[-1] if run.lines else '(无)'}")
        if fname.startswith("07"):
            # 批量这层：只验场景操作，不碰物理
            shards = [o for o in bpy.data.objects if o.name.startswith("碎块_")]
            check("07 · 批量删除只删掉了该删的",
                  len(shards) == 9, f"剩 {len(shards)} 块（应为 9）")
            check("07 · 编号命名把整批重排成了 碎块_###",
                  bpy.data.objects.get("碎块_001") is not None,
                  str(sorted(o.name for o in bpy.data.objects)[:4]))
            check("07 · 磨圆给整批加了倒角",
                  all(any(m.name == "磨圆" for m in o.modifiers) for o in shards),
                  str([(o.name, [m.name for m in o.modifiers]) for o in shards[:2]]))
            check("07 · 收进 建出了碎片集合",
                  bpy.data.collections.get("碎片") is not None,
                  str([c.name for c in bpy.data.collections]))
            ref = bpy.data.objects.get("参考图")
            check("07 · 全放出来 把三处都放回来了",
                  ref is not None and not ref.hide_render and not ref.hide_select,
                  f"渲染={getattr(ref, 'hide_render', None)} "
                  f"选取={getattr(ref, 'hide_select', None)}")
        if fname.startswith("08"):
            # 物理这层：刚体和约束都要真的建出来
            ground = bpy.data.objects.get("地面")
            rb = getattr(ground, "rigid_body", None)
            check("08 · 摆平给地面上了被动刚体",
                  rb is not None and rb.type == "PASSIVE",
                  str(getattr(rb, "type", None)))
            check("08 · 摆平的 .摩擦 属性真的传下去了",
                  rb is not None and abs(rb.friction - 0.9) < 1e-6,
                  f"friction={getattr(rb, 'friction', None)}（应 0.9）")
            ball = bpy.data.objects.get("铁球")
            brb = getattr(ball, "rigid_body", None)
            check("08 · 能掉的 .质量 属性真的传下去了",
                  brb is not None and abs(brb.mass - 12.0) < 1e-6,
                  f"mass={getattr(brb, 'mass', None)}（应 12.0）")
            world = bpy.context.scene.rigidbody_world
            n_con = len(world.constraints.objects) if world and world.constraints else 0
            check("08 · 碎开建出了刚体约束", n_con >= 10, f"约束 {n_con} 条")
            first3 = [bpy.data.objects.get(f"碎块_00{i}") for i in (1, 2, 3)]
            check("08 · 清约束把物体约束清干净了",
                  all(o is not None and len(o.constraints) == 0 for o in first3),
                  str([(o.name, len(o.constraints)) for o in first3 if o]))
            check("08 · 去刚体摘掉了前三块的刚体",
                  all(o is not None and o.rigid_body is None for o in first3),
                  str([(o.name, o.rigid_body is not None) for o in first3 if o]))
        if fname.startswith("05"):
            # 退出码 0 不代表事件真的派发了 —— 事件名翻译错过一次，
            # 脚本照样 0 退出，但指示器一动不动。这里盯住场景本身。
            ob = bpy.data.objects.get("指示器")
            check("05 · 帧事件真的派发了（指示器被抬起来）",
                  ob is not None and ob.location[2] > 1.4,
                  str(tuple(ob.location) if ob else None))
            joined = "\n".join(run.lines)
            pack_events = vocab.load("zh-Hans").get("events") or {}
            actual_events = set(HANDLER_MAP) | set(VIRTUAL_EVENTS)
            event_map_ok = (set(pack_events) == actual_events
                            and all(f'{key}: "{value}"' in joined
                                    for key, value in pack_events.items()))
            check("05 · info '注册事件 显示完整且与可监听事件一致的字典",
                  event_map_ok,
                  f"keys={sorted(pack_events)} output_has_all={event_map_ok}")
            check("05 · 超时后同一自定义事件能重新注册并再次派发",
                  "[重新注册收到事件]" in joined)
            check("05 · 结束后事件总线和 Blender handler 都已清空",
                  not BUS.installed() and len(bpy.app.handlers.frame_change_post) == 0,
                  f"BUS={BUS.installed()} handlers={len(bpy.app.handlers.frame_change_post)}")

    # --------------------------------------------------- 事件超时清理回归
    print("\n[事件侦听超时与重新注册]")
    reset_scene()
    first = SERVICE.run_source(
        '注册事件 "帧变化" $[事件][print "首轮"]\n'
        '注册事件 "定时" .间隔:0.05 $[事件][print "定时"]\n'
        'print "开始限时监听"\n'
        '监听事件 0.05\n', name="event-timeout-first.art")
    pump_until(lambda: BUS._timer_tick is not None, 5)
    first_timer = BUS._timer_tick
    pump_until(lambda r=first: not r.running, 10)
    first_code = first.wait(10)
    first_timer_removed = (first_timer is not None
                           and not bpy.app.timers.is_registered(first_timer))
    check("帧与定时侦听超时后从总线、handlers 和 timers 移除",
          first_code == 0 and not BUS.installed()
          and len(bpy.app.handlers.frame_change_post) == 0
          and BUS._timer_tick is None and first_timer_removed,
          f"code={first_code} BUS={BUS.installed()} "
          f"handlers={len(bpy.app.handlers.frame_change_post)} "
          f"timer_removed={first_timer_removed}")

    second = SERVICE.run_source(
        '注册事件 "帧变化" $[事件][print "重新注册收到帧事件"]\n'
        '注册事件 "定时" .间隔:0.05 $[事件][print "定时"]\n'
        '注册事件 "自定义" $[事件][print "通用自定义事件收到"]\n'
        '触发事件 "自定义" #[kind: "generic"]\n'
        '跳到帧 2\n'
        '监听事件 0.05\n', name="event-timeout-second.art")
    pump_until(lambda: BUS._timer_tick is not None, 5)
    second_timer = BUS._timer_tick
    pump_until(lambda r=second: not r.running, 10)
    second_code = second.wait(10)
    second_timer_removed = (second_timer is not None
                            and not bpy.app.timers.is_registered(second_timer))
    check("超时清理后可重新注册并收到事件回调",
          second_code == 0 and "重新注册收到帧事件" in second.lines,
          f"code={second_code} lines={second.lines[-5:]}")
    check("第二次限时监听也会清理自己的 handler 与 timer",
          not BUS.installed() and len(bpy.app.handlers.frame_change_post) == 0
          and BUS._timer_tick is None and second_timer_removed,
          f"BUS={BUS.installed()} handlers={len(bpy.app.handlers.frame_change_post)} "
          f"timer_removed={second_timer_removed}")

    # ------------------------------------------ 脚本自然结束与停止时清理
    print("\n[脚本收尾与停止清理事件]")
    reset_scene()
    subscribed = {}
    subscribe = BUS.subscribe

    def record_subscribe(name, interval=1.0):
        result = subscribe(name, interval)
        if name == "frame":
            callback = BUS._installed.get(name)
            subscribed[name] = (callback, callback in bpy.app.handlers.frame_change_post)
        elif name == "timer":
            callback = BUS._timer_tick
            subscribed[name] = (callback, callback is not None
                                and bpy.app.timers.is_registered(callback))
        return result

    BUS.subscribe = record_subscribe
    try:
        natural = SERVICE.run_source(
            '注册事件 "帧变化" $[事件][print "不应派发"]\n'
            '注册事件 "定时" .间隔:30 $[事件][print "不应派发"]\n'
            'print "自然结束"\n', name="event-natural-end.art")
        pump_until(lambda r=natural: not r.running, 10)
        natural_code = natural.wait(5)
    finally:
        BUS.subscribe = subscribe
    frame_record = subscribed.get("frame", (None, False))
    timer_record = subscribed.get("timer", (None, False))
    natural_cleanup = (
        frame_record[0] is not None and frame_record[1]
        and frame_record[0] not in bpy.app.handlers.frame_change_post
        and timer_record[0] is not None and timer_record[1]
        and not bpy.app.timers.is_registered(timer_record[0])
        and not BUS.installed() and BUS._timer_tick is None
    )
    check("脚本自然结束（未进入监听）也清理 handler 与 timer",
          natural_code == 0 and natural_cleanup,
          f"code={natural_code} subscribed={subscribed} "
          f"BUS={BUS.installed()} timer={BUS._timer_tick}")

    reset_scene()
    listen_started = threading.Event()
    poll = BUS.poll

    def mark_listen_started(since, timeout=20.0):
        listen_started.set()
        return poll(since, timeout)

    BUS.poll = mark_listen_started
    try:
        stopped = SERVICE.run_source(
            '注册事件 "帧变化" $[事件][print "不应派发"]\n'
            '注册事件 "定时" .间隔:30 $[事件][print "不应派发"]\n'
            '监听事件 60\n', name="event-stop-listening.art")
        pump_until(lambda: listen_started.is_set(), 5)
    finally:
        BUS.poll = poll
    stop_frame = BUS._installed.get("frame")
    stop_timer = BUS._timer_tick
    stopped.stop()
    stop_code = stopped.wait(5)
    stopped_cleanup = (
        stop_frame is not None
        and stop_frame not in bpy.app.handlers.frame_change_post
        and stop_timer is not None
        and not bpy.app.timers.is_registered(stop_timer)
        and not BUS.installed() and BUS._timer_tick is None
    )
    check("停止正在监听的脚本时清理 handler 与 timer",
          listen_started.is_set() and stop_code == 130 and stopped_cleanup,
          f"entered={listen_started.is_set()} code={stop_code} "
          f"BUS={BUS.installed()} timer={BUS._timer_tick}")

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
    import time as _t  # noqa: PLC0415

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

    # ------------------------------------------------------------------
    # 停止信号落在收尾代码之外，不能让 run 变成「永远在跑」的僵尸
    # ------------------------------------------------------------------
    # 真实故障：stop() 靠往线程里丢异步异常来打断脚本，异常可以落在任意
    # 一条字节码上。它曾经落在 `_run()` 开头那行日志（在 try 之外），于是
    # 异常穿出 _run()、finally 不执行、`_done` 永不置位 —— 这个 run 永远
    # 报告「在跑」：停止按钮点了没反应，新脚本也起不来，只能重启 Blender。
    print("\n[停止信号打偏了也不能留下僵尸 run]")
    real_log = SERVICE.log
    hit = {"n": 0}

    def _log_that_blows_up(tag, message):
        if tag == "run" and hit["n"] == 0:      # 正是 try 之外那一行
            hit["n"] += 1
            raise embedded.ScriptStopped()
        return real_log(tag, message)

    zombie = embedded.EmbeddedRun('print "你好"\n', name="z.art",
                                  locale="zh-Hans", logger=_log_that_blows_up)
    t0 = time.time()
    rc = zombie.wait(5)
    check("异常落在 _run() 开头，run 照样会结束", not zombie.running,
          f"running={zombie.running}")
    check("退出码不是 None（收尾代码跑到了）", rc is not None and rc != -1, str(rc))
    check("wait() 不会干等到超时", time.time() - t0 < 2.0,
          f"{time.time() - t0:.2f}s")

    t0 = time.time()
    zombie.stop()
    check("对已经结束的 run 调 stop() 立刻返回", time.time() - t0 < 0.5,
          f"{time.time() - t0:.2f}s")

    # 安全网：就算收尾代码一行都没跑到，`running` 也要以线程存活为准
    ghost = embedded.EmbeddedRun('print "x"\n', name="g.art", locale="zh-Hans")
    ghost.wait(5)
    ghost._done.clear()          # 伪造「线程没了但没置位」
    ghost.returncode = None
    check("线程已死时 running 自愈为 False", not ghost.running)
    check("自愈时会补一个退出码", ghost.returncode is not None,
          str(ghost.returncode))

    check("僵尸不会挡住下一个脚本", SERVICE.run_source('print "后续"\n',
                                                      name="after.art") is not None)
    SERVICE.current.wait(10)

    # ------------------------------------------------------------------
    # 「跑完了却什么都没干」必须出声
    #
    # 真实故障：鼠标停在文本编辑器上按 Delete，删掉的不是场景里的物体，而是
    # 光标处的一个字符 —— 正好是首行 `; ----` 的那个分号。少了分号，`----`
    # 成了一个普通的词，把整份脚本当操作数吞下去：解析通过、不报错、一个操作
    # 都不执行、退出码 0。用户只看到「点了运行什么也没发生」。
    # ------------------------------------------------------------------
    print("\n【跑完了却什么都没干，要出声】")
    banner = '; ----------------\n; 标题\n; ----------------\nprint "干活了"\n'
    good = embedded.EmbeddedRun(banner, name="b.art", locale="zh-Hans")
    good.wait(10)
    check("完好的脚本会执行并输出", good.n_emitted > 0, f"{good.n_emitted} 行")
    check("完好的脚本不报「什么都没干」",
          not any("一个操作也没执行" in s for s in good.lines))

    eaten = embedded.EmbeddedRun(banner[1:], name="b.art", locale="zh-Hans")
    rc = eaten.wait(10)
    joined = "\n".join(eaten.lines)
    check("吞掉分号后确实一个操作都没跑", eaten.n_ops_run == 0,
          f"{eaten.n_ops_run} 次")
    check("不再静默：会报「一个操作也没执行」", "一个操作也没执行" in joined)
    check("告警里带上源码字符数", f"{len(banner) - 1} 字符" in joined)
    check("告警会点名首行少了分号", "';' 没了" in joined or "分号" in joined)
    check("告警会解释 Delete 键删的是字符", "Delete" in joined)
    check("只是告警，不改退出码", rc == 0, str(rc))

    SERVICE.stop()
    check("服务能干净停下", not SERVICE.running)

    print("\n" + "=" * 72)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    for f in FAIL:
        print(f"  ✗ {f}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())

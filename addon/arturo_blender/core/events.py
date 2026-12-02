"""事件总线：bpy.app.handlers → Arturo
=====================================

Blender 的事件（帧变化、依赖图更新、渲染完成、文件加载/保存…）通过
``bpy.app.handlers`` 回调进来，这里统一编号后放进环形缓冲；Arturo 侧用
``监听``（内部是对 ``GET /events`` 的长轮询）取走并派发给自己注册的块。

好处：事件处理逻辑**留在 Arturo 脚本里**（可读、可审计、可热改），
Blender 侧只负责"发生了什么"。
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Callable

try:  # pragma: no cover
    import bpy  # type: ignore
except Exception:  # noqa: BLE001
    bpy = None  # type: ignore

# 事件名 → bpy.app.handlers 上的属性名
HANDLER_MAP = {
    "frame": "frame_change_post",
    "frame.pre": "frame_change_pre",
    "depsgraph": "depsgraph_update_post",
    "render.init": "render_init",
    "render.pre": "render_pre",
    "render.post": "render_post",
    "render.complete": "render_complete",
    "render.cancel": "render_cancel",
    "file.load": "load_post",
    "file.save": "save_post",
    "undo": "undo_post",
    "redo": "redo_post",
}

# 不走 bpy.app.handlers 的内部事件
VIRTUAL_EVENTS = {"timer", "custom"}


class EventBus:
    def __init__(self, capacity: int = 512):
        self._buf: deque[dict] = deque(maxlen=capacity)
        self._seq = 0
        self._cond = threading.Condition()
        self._installed: dict[str, Callable] = {}
        self._timers: dict[str, dict] = {}

    # ------------------------------------------------------------- 产出
    def emit(self, name: str, data: dict | None = None) -> int:
        with self._cond:
            self._seq += 1
            ev = {
                "seq": self._seq,
                "name": name,
                "time": round(time.time(), 3),
                "data": data or {},
            }
            self._buf.append(ev)
            self._cond.notify_all()
            return self._seq

    def poll(self, since: int, timeout: float = 20.0) -> dict:
        """长轮询：返回 seq > since 的事件；没有就等到超时。"""
        deadline = time.time() + max(0.0, timeout)
        with self._cond:
            while True:
                out = [e for e in self._buf if e["seq"] > since]
                if out:
                    return {"events": out, "last": out[-1]["seq"], "now": self._seq}
                remaining = deadline - time.time()
                if remaining <= 0:
                    return {"events": [], "last": since, "now": self._seq}
                self._cond.wait(min(remaining, 0.5))

    # ------------------------------------------------------------- 订阅
    def subscribe(self, name: str, interval: float = 1.0) -> dict:
        if name in VIRTUAL_EVENTS:
            if name == "timer":
                self._start_timer(interval)
            return {"event": name, "installed": True, "interval": interval}

        attr = HANDLER_MAP.get(name)
        if attr is None:
            # 不在内置表里的名字 = 用户自定义事件（由 event.emit 触发）。
            # 这是刻意允许的：工作室可以自造「质检」「交付」这类业务触发器。
            self._installed[name] = None
            return {"event": name, "installed": True, "custom": True}
        if name in self._installed:
            return {"event": name, "installed": True}
        if bpy is None:
            self._installed[name] = lambda *a: None
            return {"event": name, "installed": True, "mock": True}

        bus = self

        def _cb(scene=None, depsgraph=None, _name=name):  # bpy handler 签名
            try:
                data: dict[str, Any] = {}
                sc = scene if scene is not None else getattr(bpy.context, "scene", None)
                if sc is not None:
                    data["frame"] = int(getattr(sc, "frame_current", 0))
                    data["scene"] = getattr(sc, "name", "")
                bus.emit(_name, data)
            except Exception:  # noqa: BLE001 —— handler 里绝不能抛
                pass

        getattr(bpy.app.handlers, attr).append(_cb)
        self._installed[name] = _cb
        return {"event": name, "installed": True, "handler": attr}

    def unsubscribe(self, name: str) -> dict:
        cb = self._installed.pop(name, None)
        if cb is None:
            self._timers.pop(name, None)
            return {"event": name, "installed": False}
        if name == "timer":
            self._timers.pop("timer", None)
        if cb is not None and bpy is not None:
            attr = HANDLER_MAP.get(name)
            if attr:
                lst = getattr(bpy.app.handlers, attr)
                if cb in lst:
                    lst.remove(cb)
        return {"event": name, "installed": False}

    def installed(self) -> list[str]:
        return sorted(set(self._installed) | set(self._timers))

    def clear(self) -> None:
        for name in list(self._installed):
            self.unsubscribe(name)
        self._timers.clear()

    # ------------------------------------------------------------- 定时器
    def _start_timer(self, interval: float) -> None:
        interval = max(0.05, float(interval))
        self._timers["timer"] = {"interval": interval}
        if bpy is None:
            return
        bus = self

        def _tick():
            cfg = bus._timers.get("timer")
            if cfg is None:
                return None  # 注销
            bus.emit("timer", {"interval": cfg["interval"]})
            return cfg["interval"]

        try:
            bpy.app.timers.register(_tick, first_interval=interval, persistent=True)
        except Exception:  # noqa: BLE001
            pass


BUS = EventBus()

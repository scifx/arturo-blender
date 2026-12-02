"""主线程调度器
================

bpy 只能在 Blender 主线程上调用，而解释器跑在工作线程。所有操作调用
都经由这里排队，由 ``bpy.app.timers`` 在主线程上取出执行，调用方阻塞等待结果。

无 Blender 环境（离线测试）时，由测试主线程调用 :meth:`Dispatcher.serve`
充当"主线程泵"，行为完全一致。
"""

from __future__ import annotations

import queue
import threading
import traceback
from typing import Any, Callable

try:  # pragma: no cover - 只有在 Blender 里才成立
    import bpy  # type: ignore
except Exception:  # noqa: BLE001
    bpy = None  # type: ignore


class _Job:
    __slots__ = ("fn", "done", "started", "result", "error", "tb")

    def __init__(self, fn: Callable[[], Any]):
        self.fn = fn
        self.done = threading.Event()
        #: 主线程已经把这活儿接走了。超时只看「有没有人接」，不看「干多久」——
        #: 渲染、重修改器这类操作本来就能跑几分钟，不该被掐。
        self.started = threading.Event()
        self.result: Any = None
        self.error: BaseException | None = None
        self.tb: str = ""

    def run(self) -> None:
        self.started.set()
        try:
            self.result = self.fn()
        except BaseException as exc:  # noqa: BLE001
            self.error = exc
            self.tb = traceback.format_exc()
        finally:
            self.done.set()


class Dispatcher:
    def __init__(self, timeout: float = 30.0, interval: float = 0.02):
        self.timeout = timeout
        self.interval = interval
        self._q: "queue.Queue[_Job]" = queue.Queue()
        self._main_thread = threading.main_thread()
        self._installed = False

    # --------------------------------------------------------- 提交(任意线程)
    def submit(self, fn: Callable[[], Any], timeout: float | None = None) -> Any:
        """把活儿交给主线程并等结果。

        `timeout` 限的是**排队时间**（没人泵队列 = 真出事了），
        一旦主线程接走就不再计时 —— 渲染这种几分钟的操作是正常的。
        """
        if threading.current_thread() is self._main_thread:
            return fn()  # 已在主线程：直接执行
        job = _Job(fn)
        self._q.put(job)
        limit = timeout or self.timeout
        if not job.done.wait(limit) and not job.started.is_set():
            raise TimeoutError(f"{limit}")
        job.done.wait()
        if job.error is not None:
            raise job.error
        return job.result

    # --------------------------------------------------------- 主线程泵
    def pump(self, max_jobs: int = 32) -> int:
        n = 0
        while n < max_jobs:
            try:
                job = self._q.get_nowait()
            except queue.Empty:
                break
            job.run()
            n += 1
        return n

    def install_timer(self) -> None:
        """在 Blender 里注册主线程定时器。"""
        if bpy is None or self._installed:
            return

        def _tick():
            self.pump()
            return self.interval

        bpy.app.timers.register(_tick, persistent=True)
        self._installed = True

    def remove_timer(self) -> None:
        self._installed = False

    def serve(self, stop_event: threading.Event, interval: float = 0.005) -> None:
        """离线/无头模式：把当前线程当作主线程来跑泵循环。"""
        while not stop_event.is_set():
            if self.pump() == 0:
                stop_event.wait(interval)


DISPATCHER = Dispatcher()

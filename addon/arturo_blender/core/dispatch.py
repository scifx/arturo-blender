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


#: 任务状态机：QUEUED ──接走──> RUNNING ──> DONE
#:                └──撤回──> CANCELLED
#: 「已经被主线程接走」之后就不能再撤回了 —— bpy 调用没有中途喊停这回事。
QUEUED = "queued"
RUNNING = "running"
DONE = "done"
CANCELLED = "cancelled"


class JobCancelled(Exception):
    """任务在排队期间被撤回（脚本停止 / 排队超时）。"""


class _Job:
    __slots__ = ("fn", "done", "started", "result", "error", "tb", "state", "_lock")

    def __init__(self, fn: Callable[[], Any]):
        self.fn = fn
        self.done = threading.Event()
        #: 主线程已经把这活儿接走了。超时只看「有没有人接」，不看「干多久」——
        #: 渲染、重修改器这类操作本来就能跑几分钟，不该被掐。
        self.started = threading.Event()
        self.result: Any = None
        self.error: BaseException | None = None
        self.tb: str = ""
        self.state: str = QUEUED
        #: 守护状态翻转。撤回发生在脚本线程，接活发生在主线程，必须互斥 ——
        #: 否则「刚判断完没取消」和「正要执行」之间会漏进一次撤回。
        self._lock = threading.Lock()

    @property
    def cancelled(self) -> bool:
        return self.state == CANCELLED

    def cancel(self) -> bool:
        """撤回这个任务。只有还在排队的才撤得掉，返回是否撤回成功。

        撤回成功后 `done` 会被置位，等在上面的人立刻醒来（拿到 `JobCancelled`）。
        """
        with self._lock:
            if self.state != QUEUED:
                return False
            self.state = CANCELLED
            self.error = JobCancelled()
        self.done.set()
        return True

    def run(self) -> None:
        with self._lock:
            if self.state != QUEUED:
                return  # 已撤回，或已经跑过了
            self.state = RUNNING
        self.started.set()
        try:
            self.result = self.fn()
        except BaseException as exc:  # noqa: BLE001
            self.error = exc
            self.tb = traceback.format_exc()
        finally:
            self.state = DONE
            self.done.set()


class Dispatcher:
    def __init__(self, timeout: float = 30.0, interval: float = 0.02):
        self.timeout = timeout
        self.interval = interval
        self._q: "queue.Queue[_Job]" = queue.Queue()
        self._main_thread = threading.main_thread()
        self._installed = False
        #: 存着注册进 bpy 的那个闭包。不存引用就永远 unregister 不掉。
        self._tick: Callable[[], float] | None = None

    # --------------------------------------------------------- 提交(任意线程)
    def submit(self, fn: Callable[[], Any], timeout: float | None = None) -> Any:
        """把活儿交给主线程并等结果。

        `timeout` 限的是**排队时间**（没人泵队列 = 真出事了），
        一旦主线程接走就不再计时 —— 渲染这种几分钟的操作是正常的。
        """
        if threading.current_thread() is self._main_thread:
            return fn()  # 已在主线程：直接执行
        job = self.enqueue(fn)
        limit = timeout or self.timeout
        if not job.done.wait(limit) and not job.started.is_set():
            # 排队超时：必须先撤回再抛，否则这活儿过会儿还是会被泵出来执行。
            job.cancel()
            raise TimeoutError(f"{limit}")
        job.done.wait()
        if job.error is not None:
            raise job.error
        return job.result

    def enqueue(self, fn: Callable[[], Any]) -> _Job:
        """只排队、不等待，把 `_Job` 交回给调用方自己盯着（含撤回权）。"""
        job = _Job(fn)
        self._q.put(job)
        return job

    # --------------------------------------------------------- 主线程泵
    def pump(self, max_jobs: int = 32) -> int:
        """执行排队的任务，返回**真正跑了几个**（撤回的不算）。"""
        n = 0
        seen = 0
        while seen < max_jobs:
            try:
                job = self._q.get_nowait()
            except queue.Empty:
                break
            seen += 1
            if job.cancelled:
                continue  # 已撤回：丢掉，绝不执行
            job.run()
            n += 1
        return n

    def cancel_all(self) -> int:
        """撤回队列里所有还没被接走的任务，返回撤回了几个。

        脚本停止 / 超时后调用，保证「停止」之后场景不再被改动。
        """
        n = 0
        drained: list[_Job] = []
        while True:
            try:
                job = self._q.get_nowait()
            except queue.Empty:
                break
            if job.cancel():
                n += 1
            else:
                drained.append(job)  # 已经在跑或跑完了，原样放回
        for job in drained:
            self._q.put(job)
        return n

    def install_timer(self) -> None:
        """在 Blender 里注册主线程定时器。"""
        if bpy is None or self._installed:
            return

        def _tick():
            self.pump()
            return self.interval

        self._tick = _tick  # 必须留引用，否则注销时找不到这个函数对象
        bpy.app.timers.register(_tick, persistent=True)
        self._installed = True

    def remove_timer(self) -> None:
        """真的把定时器注销掉（光改标志位的话它会一直跑到 Blender 关闭）。"""
        self._installed = False
        tick, self._tick = self._tick, None
        if bpy is None or tick is None:
            return
        try:
            timers = bpy.app.timers
            if timers.is_registered(tick):
                timers.unregister(tick)
        except Exception:  # noqa: BLE001 —— 注销失败不该拖垮插件卸载
            pass

    def serve(self, stop_event: threading.Event, interval: float = 0.005) -> None:
        """离线/无头模式：把当前线程当作主线程来跑泵循环。"""
        while not stop_event.is_set():
            if self.pump() == 0:
                stop_event.wait(interval)


DISPATCHER = Dispatcher()

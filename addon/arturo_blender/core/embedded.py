# SPDX-License-Identifier: GPL-3.0-or-later
"""嵌入式运行时（方案 B）：在 Blender 自己的 Python 里跑 Arturo 脚本。

和方案 A 的分工完全一样，只是不再有子进程和 HTTP：

* 脚本跑在**工作线程**上，Blender 界面照样能动；
* 碰到需要 bpy 的操作，经 `DISPATCHER` 弹回**主线程**执行再把结果送回来
  （bpy 不是线程安全的，这条红线不能破）；
* 输出通过 `Interpreter(out=...)` 直接拿到，一次 `print` 就是一次 `write`，
  所以信息面板里的分段是**天然准确**的，不需要靠猜。

对外暴露的 `EmbeddedRun` 提供（`running` / `returncode` /
`stop()` / `wait()` / `lines`），所以 UI 和测试不用关心当前用的是哪个后端。
"""
from __future__ import annotations

import ctypes
import os
import threading
import time

from . import artwords, vocab
from .dispatch import DISPATCHER
from .events import BUS
from .registry import REGISTRY, invoke as registry_invoke

#: 单个 bpy 操作在主线程上的最长等待时间（秒）
#: 一个操作在队列里**无人认领**多久算出事（主线程的泵停了）。
#: 注意这不是操作本身的耗时上限：接走之后想跑多久跑多久。
QUEUE_TIMEOUT = 30.0


class ScriptStopped(BaseException):
    """用户按了停止。

    **故意从 BaseException 派生**（和 KeyboardInterrupt 一个道理）：
    解释器内部到处都有 `except Exception` 把错误包成语言级错误，
    如果停止信号是普通 Exception，就会被这些地方吃掉，停止按钮失灵。
    """


class _LineWriter:
    """pyart 的输出口。按行切开喂给 logger，不完整的行留在缓冲里。"""

    def __init__(self, emit):
        self._emit = emit
        self._buf = ""

    def write(self, text):
        if not text:
            return 0
        self._buf += text
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            self._emit(line)
        return len(text)

    def flush(self):
        if self._buf:
            self._emit(self._buf)
            self._buf = ""

    # pyart 偶尔会探测这些
    def isatty(self):
        return False

    @property
    def encoding(self):
        return "utf-8"


class _Runtime:
    """事件词要用到的东西：订阅、发事件、事件循环。"""

    def __init__(self, run):
        self.run = run
        self.handlers: dict = {}
        self.seq = 0
        self.stop_listening = False

    def subscribe(self, name: str, interval: float):
        return self.run.main(lambda: BUS.subscribe(name, interval))

    def unsubscribe(self, name: str):
        return self.run.main(lambda: BUS.unsubscribe(name))

    def emit(self, name: str, data: dict):
        return self.run.main(lambda: BUS.emit(name, data))

    def listen(self, seconds: float, interp) -> dict:
        """事件循环：轮询 → 派发给 Arturo 处理块，直到超时或被停止。"""
        deadline = time.time() + max(0.0, seconds)
        total = 0
        while True:
            if self.run.stopping or self.stop_listening:
                break
            left = deadline - time.time()
            if left <= 0:
                break
            reply = BUS.poll(self.seq, timeout=min(left, 1.0))
            events = reply.get("events") or []
            if not events:
                continue
            self.seq = reply.get("last", self.seq)
            for event in events:
                if self.run.stopping:
                    break
                handler = self.handlers.get(event.get("name"))
                if handler is None:
                    continue
                interp.evaluator.call(handler, [artwords.to_art(event)])
                total += 1
        return {"dispatched": total, "until": self.seq}


class EmbeddedRun:
    """一次脚本运行。"""

    def __init__(self, source: str, name: str, locale: str, logger=None,
                 verbose: bool = False):
        self.source = source
        self.script = name
        self.locale = locale
        self.logger = logger
        self.verbose = verbose
        self.lines: list[str] = []
        self.returncode: int | None = None
        self.stopping = False
        self._runtime = _Runtime(self)
        self._thread = threading.Thread(target=self._run, name="arturo-script",
                                        daemon=True)
        self._done = threading.Event()
        self._thread.start()

    # ---------------------------------------------------------------- 输出
    def _emit(self, line: str) -> None:
        self.lines.append(line)
        del self.lines[:-800]
        if self.logger:
            self.logger("script", line)
        else:
            print(f"[arturo] {line}")

    # ------------------------------------------------------ 主线程往返
    def main(self, fn):
        """在 Blender 主线程上执行 fn 并取回结果。

        不能直接用 `DISPATCHER.submit()` 干等：`Event.wait()` 是个 C 调用，
        等在里面时**收不到异步异常**，于是主线程一忙（比如正在渲染），
        停止按钮就失灵了。这里改成小步轮询，每一步都看一眼停止位。
        """
        if self.stopping:
            raise ScriptStopped()
        if threading.current_thread() is threading.main_thread():
            return fn()

        from .dispatch import _Job  # noqa: PLC0415
        job = _Job(fn)
        DISPATCHER._q.put(job)
        deadline = time.time() + QUEUE_TIMEOUT
        while not job.done.wait(0.05):
            if self.stopping:
                raise ScriptStopped()
            # 只在「还没人接这活儿」的时候算超时。已经在主线程上跑起来的
            # 操作（渲染、烘焙、重修改器）跑几分钟都是正常的，不能掐。
            if not job.started.is_set() and time.time() > deadline:
                raise TimeoutError(f"{QUEUE_TIMEOUT}")
        if job.error is not None:
            raise job.error
        return job.result

    def _invoke(self, op_id: str, params: dict, opts: dict):
        if self.stopping:
            raise ScriptStopped()
        op = REGISTRY.get(op_id)
        call = lambda: registry_invoke(op_id, params, opts)  # noqa: E731
        if self.verbose and self.logger:
            self.logger("op", f"{op_id} {params} {opts}")
        if op is not None and not getattr(op, "main_thread", True):
            return call()
        return self.main(call)

    # ---------------------------------------------------------------- 执行
    def _run(self) -> None:
        code = 0
        if self.logger:
            self.logger("run", f"{os.path.basename(self.script)} ({self.locale})")
        try:
            arturo = artwords.load_pyart()
            writer = _LineWriter(self._emit)
            interp = arturo.Interpreter(out=writer)
            n_ops = artwords.register_ops(interp, self.locale, self._invoke)
            artwords.register_events(interp, self.locale, self._runtime)
            if self.verbose and self.logger:
                self.logger("op", f"解释器就绪，注册了 {n_ops} 个操作词")
            interp.exec(self.source)
            writer.flush()
        except ScriptStopped:
            code = 130
            self._emit("--- 脚本被用户停止 ---")
        except BaseException as exc:  # noqa: BLE001 —— 脚本的任何错都不该带崩 Blender
            code = 1
            try:
                self._emit(artwords.translate_error(exc))
            except Exception:  # noqa: BLE001
                self._emit(str(exc))
        finally:
            self.returncode = code
            if self.logger:
                self.logger("script", f"--- 脚本结束，退出码 {code} ---")
            self._done.set()

    # ---------------------------------------------------------------- 控制
    @property
    def running(self) -> bool:
        return not self._done.is_set()

    def stop(self) -> None:
        """先礼：置停止位，脚本下一次调用操作时就会退出。
        后兵：还赖着不走就往那个线程里丢一个异常（纯计算死循环只能这么办）。
        """
        if not self.running:
            return
        self.stopping = True
        self._runtime.stop_listening = True
        if self._done.wait(timeout=1.5):
            return
        ident = self._thread.ident
        if ident is None:
            return
        # 异步异常可能正好落在解释器的 try 块里被接住，所以多敲几次。
        for _ in range(10):
            ctypes.pythonapi.PyThreadState_SetAsyncExc(
                ctypes.c_ulong(ident), ctypes.py_object(ScriptStopped))
            if self._done.wait(timeout=0.3):
                return

    def wait(self, timeout: float | None = None) -> int:
        """等脚本跑完。在主线程上等的话，顺便帮它泵调度队列，否则会互相死等。"""
        deadline = None if timeout is None else time.time() + timeout
        on_main = threading.current_thread() is threading.main_thread()
        while self.running:
            if on_main:
                DISPATCHER.pump()
                self._done.wait(0.005)
            else:
                self._done.wait(0.05)
            if deadline is not None and time.time() > deadline:
                break
        if on_main:          # 把收尾阶段排进来的活儿也做完
            DISPATCHER.pump()
        return self.returncode if self.returncode is not None else -1


def available() -> bool:
    return artwords.pyart_available()


def describe() -> str:
    """给首选项面板看的一行说明。"""
    if not available():
        return "未随插件分发"
    try:
        artwords.load_pyart()
    except Exception as exc:  # noqa: BLE001
        return f"不可用：{exc}"
    return f"就绪（{len(REGISTRY)} 个操作词，{len(vocab.available())} 种语言）"

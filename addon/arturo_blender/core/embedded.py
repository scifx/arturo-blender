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

from . import artwords, attrlint, vocab
from .dispatch import DISPATCHER
from .events import BUS
from .registry import REGISTRY, invoke as registry_invoke

#: 单个 bpy 操作在主线程上的最长等待时间（秒）
#: 一个操作在队列里**无人认领**多久算出事（主线程的泵停了）。
#: 注意这不是操作本身的耗时上限：接走之后想跑多久跑多久。
QUEUE_TIMEOUT = 30.0


class _EmptySource(BaseException):
    """源码是空的。单独立一个类，免得被当成脚本自己的错。"""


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
        self.subscriptions: set[str] = set()
        # 只消费本次运行开始后的事件，避免新脚本收到旧运行留下的队列内容。
        self.seq = BUS.sequence()
        self.stop_listening = False

    def subscribe(self, name: str, interval: float):
        result = self.run.main(lambda: BUS.subscribe(name, interval))
        self.subscriptions.add(name)
        return result

    def unsubscribe(self, name: str):
        result = self.run.main(lambda: BUS.unsubscribe(name))
        self.handlers.pop(name, None)
        self.subscriptions.discard(name)
        return result

    def cleanup(self, direct: bool = False) -> None:
        """移除本次运行安装的全部侦听；停止收尾时允许主线程直接调用。"""
        names = sorted(self.subscriptions | set(self.handlers))
        self.handlers.clear()
        for name in names:
            try:
                if direct or threading.current_thread() is threading.main_thread():
                    BUS.unsubscribe(name)
                else:
                    self.run.main(lambda event_name=name: BUS.unsubscribe(event_name))
            except BaseException:  # noqa: BLE001 —— 收尾继续处理其余事件
                # 保留失败项，stop() 在主线程上还有一次直接清扫机会。
                continue
            self.subscriptions.discard(name)

    def emit(self, name: str, data: dict):
        return self.run.main(lambda: BUS.emit(name, data))

    def listen(self, seconds: float, interp) -> dict:
        """轮询并派发事件；退出（包括超时）时自动清理本次运行的侦听。"""
        deadline = time.monotonic() + max(0.0, seconds)
        total = 0
        try:
            while True:
                if self.run.stopping or self.stop_listening:
                    raise ScriptStopped()
                left = deadline - time.monotonic()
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
        finally:
            self.cleanup()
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
        # 「这次运行到底干了点什么」的两个计数器。两个都是 0 就说明脚本
        # 解析通过了却什么也没做 —— 见 _run() 末尾的告警。
        self.n_ops_run = 0
        self.n_emitted = 0
        self._runtime = _Runtime(self)
        self._thread = threading.Thread(target=self._run, name="arturo-script",
                                        daemon=True)
        self._done = threading.Event()
        self._thread.start()

    # ---------------------------------------------------------------- 输出
    def _emit(self, line: str) -> None:
        self.n_emitted += 1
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

        job = DISPATCHER.enqueue(fn)
        deadline = time.time() + QUEUE_TIMEOUT
        try:
            while not job.done.wait(0.05):
                if self.stopping:
                    # 撤回成功 = 这活儿还没动过，直接走人。
                    # 撤回失败 = 主线程已经接走了，bpy 调用没法中途喊停，
                    # 只能等它干完再退出 —— 否则会留下改了一半的场景。
                    if not job.cancel():
                        job.done.wait()
                    raise ScriptStopped()
                # 只在「还没人接这活儿」的时候算超时。已经在主线程上跑起来的
                # 操作（渲染、烘焙、重修改器）跑几分钟都是正常的，不能掐。
                if not job.started.is_set() and time.time() > deadline:
                    raise TimeoutError(f"{QUEUE_TIMEOUT}")
        finally:
            # 不管是正常退出、超时，还是 stop() 丢进来的异步异常正好
            # 落在上面的等待里 —— 都要确保这活儿不会在「脚本已结束」之后
            # 才被泵出来执行。已经跑过的 cancel() 会返回 False，无副作用。
            job.cancel()
        if job.error is not None:
            raise job.error
        return job.result

    def _invoke(self, op_id: str, params: dict, opts: dict):
        if self.stopping:
            raise ScriptStopped()
        self.n_ops_run += 1
        op = REGISTRY.get(op_id)
        call = lambda: registry_invoke(op_id, params, opts)  # noqa: E731
        if self.verbose and self.logger:
            self.logger("op", f"{op_id} {params} {opts}")
        if op is not None and not getattr(op, "main_thread", True):
            return call()
        return self.main(call)

    # ---------------------------------------------------------------- 执行
    def _run(self) -> None:
        # 这个函数里**不许有任何语句待在 try 外面**。
        # stop() 是靠往线程里丢异步异常来打断纯计算的，异常可以落在任意一条
        # 字节码上 —— 包括开头那行日志。一旦落在 try 之外，异常就直接穿出
        # _run()，finally 不执行，`_done` 永远不置位：这个 run 会永远报告
        # 「在跑」，停止按钮点了没反应，新脚本也起不来。
        code = 0
        try:
            if self.logger:
                # 带上字符数：脚本「跑了却什么都没发生」时，一眼就能分清
                # 是源码压根没传进来，还是解释器没执行。
                self.logger("run", f"{os.path.basename(self.script)} "
                                   f"({self.locale}, {len(self.source)} 字符)")
            if not self.source.strip():
                self._safe_emit("--- 脚本是空的，没有可执行的内容 ---")
                raise _EmptySource()
            arturo = artwords.load_pyart()
            writer = _LineWriter(self._emit)
            interp = arturo.Interpreter(out=writer)
            n_ops = artwords.register_ops(interp, self.locale, self._invoke)
            artwords.register_events(interp, self.locale, self._runtime)
            n_std = self._preload_stdlib(interp)
            self._check_attrs(arturo, interp)
            if self.verbose and self.logger:
                self.logger("op", f"解释器就绪，注册了 {n_ops} 个操作词")
            interp.exec(self.source)
            writer.flush()
            self._warn_if_nothing_happened()
        except _EmptySource:
            code = 0
        except ScriptStopped:
            code = 130
            # 没人要求停，却收到了停止信号 = 这发异步异常不是冲我来的
            # （上一个 run 的 stop() 打偏了）。如实说，别冒充用户操作。
            self._safe_emit("--- 脚本被用户停止 ---" if self.stopping
                            else "--- 脚本被中断：收到了不属于本次运行的停止信号 ---")
        except BaseException as exc:  # noqa: BLE001 —— 脚本的任何错都不该带崩 Blender
            code = 1
            try:
                self._safe_emit(artwords.translate_error(exc))
            except Exception:  # noqa: BLE001
                self._safe_emit(str(exc))
        finally:
            # 即使脚本没有进入事件循环，也不能把运行期间注册的 Blender handler
            # 留给下一次运行。监听事件自己的 finally 已清过一次，这里是幂等兜底。
            try:
                self._runtime.cleanup()
            except BaseException:  # noqa: BLE001 —— 清理失败也不能阻止 _done.set()
                pass
            # 收尾本身也可能被异步异常打断，所以 `_done.set()` 必须待在
            # 最内层的 finally 里 —— 它是「这个 run 结束了」的唯一凭据。
            try:
                self.returncode = code
                if self.logger:
                    self.logger("script", f"--- 脚本结束，退出码 {code} ---")
            except BaseException:  # noqa: BLE001
                pass
            finally:
                self.returncode = code
                self._done.set()

    def _preload_stdlib(self, interp) -> int:
        """先加载成品词（`stdlib/<语言>.art`），再跑用户脚本。

        成品词是用 Arturo 写的 —— 原子词管「能做」，它管「顺手」。
        没有这个文件是正常的（一种语言可以只有原子词），
        但**有而加载不了**必须说出来，否则用户只会看到「找不到这个词」。
        """
        from pathlib import Path  # noqa: PLC0415
        path = Path(__file__).resolve().parent.parent / "stdlib" / f"{self.locale}.art"
        if not path.is_file():
            return 0
        try:
            interp.exec(path.read_text(encoding="utf-8"))
        except BaseException as exc:  # noqa: BLE001
            # 自成一条消息：这是词库的毛病，不是用户脚本的毛病
            self._safe_emit(f"--- 成品词加载失败（{path.name}）：{exc} ---")
            self._safe_emit("    用户脚本照常运行，但 .art 里定义的词这次用不了。")
            return 0
        return 1

    def _check_attrs(self, arturo, interp) -> None:
        """跑之前先体检属性位置。

        属性写在位置参数后面是个三段式的静默故障：本句拿不到、污染下一句、
        然后出栈消失。运行时分不出来（调用发生时属性还没进池），
        但 token 流里看得一清二楚 —— 所以在这里拦。
        """
        try:
            from arturo import parser as _parser  # noqa: PLC0415
            found = attrlint.check(self.source, _parser.parse,
                                   attrlint.known_words(interp))
            for line in attrlint.describe(found):
                self._safe_emit(line)
        except Exception:  # noqa: BLE001 —— 体检本身绝不能挡住脚本
            pass

    def _warn_if_nothing_happened(self) -> None:
        """脚本跑完了、没报错，却一个操作也没执行、一行也没输出。

        语法没错但整份源码没能变成「要干的事」，最常见的就是源码被改坏了：
        开头那行 `; ----` 的分号一旦没了，`----` 就成了一个普通的词，它会
        把后面整份脚本都当成自己的操作数吞进去 —— 解析通过、不报错、
        一个操作都不执行、安安静静退出码 0。

        而分号最容易这么没的：**鼠标停在文本编辑器上按了 Delete 或 X**。
        Blender 按鼠标悬停的区域派发按键，在 3D 视图里那是「删物体」，
        在文本编辑器里那是「删掉光标处的一个字符」。光标默认就在第 1 行
        开头，删掉的正好是那个分号。
        """
        if self.n_ops_run or self.n_emitted:
            return
        self._safe_emit(
            f"--- 注意：脚本跑完了，但一个操作也没执行，也没有任何输出 "
            f"（源码 {len(self.source)} 字符）---")
        self._safe_emit(
            "    语法是通的，但整份源码没变成可执行的内容，"
            "最常见的原因是源码被误删了字符。")
        first = self.source.lstrip().split("\n", 1)[0].strip()
        if first and not first.startswith(";") and set(first) <= set("-—=*#/ "):
            self._safe_emit(
                f"    第一行是 {first[:30]!r}，它不是注释 —— "
                "开头的分号 ';' 没了，这一行会把整份脚本都吞掉。")
        self._safe_emit(
            "    提示：鼠标停在文本编辑器上按 Delete / X 删的是光标处的字符，"
            "不是场景里的物体。请在文本编辑器里按 Ctrl+Z 撤销。")

    # ---------------------------------------------------------------- 控制
    def _safe_emit(self, line: str) -> None:
        """收尾阶段的输出：再出错也不能把 finally 带崩。"""
        try:
            self._emit(line)
        except BaseException:  # noqa: BLE001
            pass

    @property
    def running(self) -> bool:
        if self._done.is_set():
            return False
        # 安全网：线程都没了，却没走到收尾代码（异步异常落在 try 之外是
        # 典型原因）。不在这里兜住的话，这个 run 会永远报告「在跑」——
        # 停止按钮点了没反应，新脚本也起不来，只能重启 Blender。
        if not self._thread.is_alive():
            if self.returncode is None:
                self.returncode = 130 if self.stopping else 1
            self._done.set()
            return False
        return True

    def stop(self) -> None:
        """先礼：置停止位，脚本下一次调用操作时就会退出。
        后兵：还赖着不走就往那个线程里丢一个异常（纯计算死循环只能这么办）。
        """
        if not self.running:
            return
        self.stopping = True
        self._runtime.stop_listening = True
        try:
            if self._done.wait(timeout=1.5):
                return
            ident = self._thread.ident
            if ident is None:
                return
            # 异步异常可能正好落在解释器的 try 块里被接住，所以多敲几次。
            for _ in range(10):
                # 每一发之前都要重新确认线程还活着。线程 ident 在它结束后会被
                # **复用**，往一个已死的 ident 上打异步异常，很可能打到刚好
                # 接手这个 ident 的新 arturo-script 线程上 —— 那个脚本会在
                # 莫名其妙的位置被打断，一次用户都没按过停止。
                if not self._thread.is_alive():
                    break
                ctypes.pythonapi.PyThreadState_SetAsyncExc(
                    ctypes.c_ulong(ident), ctypes.py_object(ScriptStopped))
                if self._done.wait(timeout=0.3):
                    return
        finally:
            # 兜底清扫：脚本线程自己来不及撤回的残留任务，在这里一次清干净。
            # 不做这一步，「停止」之后定时器还会把它们泵出来改场景。
            DISPATCHER.cancel_all()
            # stop() 通常由 Blender 主线程调用；工作线程若正卡在 dispatcher
            # 回合里，不能指望它自己清场，主线程再直接拆一次本次运行的侦听。
            if threading.current_thread() is threading.main_thread():
                self._runtime.cleanup(direct=True)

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


def describe(locale: str = "") -> str:
    """给首选项面板看的一行说明。

    报的是**这个语言下真正能用的词数**。过去报 `len(REGISTRY)`（注册表大小），
    于是译了 9 条的 pt-BR 也显示「95 个操作词」—— 纯属误导。
    """
    if not available():
        return "未随插件分发"
    try:
        artwords.load_pyart()
    except Exception as exc:  # noqa: BLE001
        return f"不可用：{exc}"
    n = artwords.count_ops(locale) if locale else len(REGISTRY)
    extra = ""
    if locale:
        missing = artwords.count_untranslated(locale)
        if missing:
            extra = f"，其中 {missing} 个未译（用英文名）"
    return f"就绪（{n} 个操作词{extra}，{len(vocab.available())} 种语言）"

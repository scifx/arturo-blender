"""把解释器、调度器、日志串成一个单例。

UI、离线测试、未来的 CLI 都通过它工作，保证行为完全一致。

脚本跑在**内置的 pyart 解释器**里（`vendor/pyart`，随插件分发）：
解释器在工作线程上跑，碰 `bpy` 的时候经 `dispatch.py` 回主线程执行。
插件不需要任何外部可执行文件，也不开任何网络端口。

> 0.4.0 之前还有一条「外部 arturo 二进制 + JSON-RPC」的路子（方案 A），
> 已经退役。代码和说明存在 `docs/归档-方案A-JSONRPC/`。
"""

from __future__ import annotations

import os
import tempfile
import time

from . import embedded, vocab
from .dispatch import DISPATCHER
from .events import BUS


class Service:
    def __init__(self):
        self.session_dir = os.path.join(tempfile.gettempdir(),
                                        f"arturo-blender-{os.getpid()}")
        self.log_lines: list[str] = []
        self.locale = "zh-Hans"
        self.current: embedded.EmbeddedRun | None = None
        self._ready = False
        # 日志旁路：UI 把自己挂进来，就能把日志转进 Blender 的信息面板。
        self._sinks: list = []

    # ------------------------------------------------------------- 日志
    def add_sink(self, fn) -> None:
        """注册一个日志接收者，签名 fn(tag, message)。可能被工作线程调用。"""
        if fn not in self._sinks:
            self._sinks.append(fn)

    def remove_sink(self, fn) -> None:
        if fn in self._sinks:
            self._sinks.remove(fn)

    def log(self, tag: str, message: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} [{tag}] {message}"
        self.log_lines.append(line)
        del self.log_lines[:-400]
        print(f"[arturo-blender] {line}")
        for fn in list(self._sinks):
            try:
                fn(tag, message)
            except Exception:  # noqa: BLE001 —— 旁路永远不能影响主流程
                pass

    def tail(self, n: int = 18) -> list[str]:
        return self.log_lines[-n:]

    # ----------------------------------------------------------- 解释器
    @property
    def running(self) -> bool:
        return self._ready

    def describe(self, locale: str = "") -> str:
        """一行话说明解释器状态，给 UI 用。默认按当前语言统计。"""
        return embedded.describe(locale or self.locale)

    def start(self, locale: str = "zh-Hans", extra_vocab_dir: str = "") -> None:
        if extra_vocab_dir:
            vocab.add_search_dir(os.path.expanduser(extra_vocab_dir))
        self.locale = locale
        if not embedded.available():
            raise RuntimeError(
                "内置解释器不可用：插件里的 vendor/pyart 缺失或损坏，"
                "请重新安装插件。")
        DISPATCHER.install_timer()
        self._ready = True
        self.log("服务", f"解释器就绪（语言：{locale}）—— {embedded.describe(locale)}")

    def stop(self) -> None:
        if self.current is not None:
            self.current.stop()
            self.current = None
        BUS.clear()
        # 定时器必须在这里注销。漏掉的话它会一直泵到 Blender 关闭，
        # 而且下次 start() 还会再叠一个上去。
        DISPATCHER.remove_timer()
        if self._ready:
            self._ready = False
            self.log("服务", "解释器已停止")

    # ------------------------------------------------------------- 脚本
    def run_script(self, path: str, locale: str = "",
                   verbose: bool = False) -> embedded.EmbeddedRun:
        with open(path, encoding="utf-8") as fh:
            source = fh.read()
        return self.run_source(source, locale=locale,
                               name=os.path.basename(path), verbose=verbose)

    def run_source(self, source: str, locale: str = "",
                   name: str = "snippet.art",
                   verbose: bool = False) -> embedded.EmbeddedRun:
        if not self.running:
            raise RuntimeError("解释器没有启动")
        if self.current is not None and self.current.running:
            self.current.stop()
            # stop() 是「尽力而为」：纯计算死循环靠异步异常打断，有可能敲不动。
            # 不在这里确认就直接覆盖 self.current 的话，旧 run 的引用就此丢失，
            # 它会继续在后台改场景，而且再也停不掉了。
            if self.current.running:
                raise RuntimeError(
                    "上一个脚本停不下来（可能卡在不响应中断的操作里）。"
                    "请等它结束再运行新脚本。")
        self.current = embedded.EmbeddedRun(
            source, name=name, locale=locale or self.locale,
            logger=self.log, verbose=verbose)
        return self.current


SERVICE = Service()

"""把服务端、调度器、运行器、日志串成一个单例。

UI、离线测试、未来的 CLI 都通过它工作，保证行为完全一致。
"""

from __future__ import annotations

import os
import secrets
import tempfile
import time

from . import embedded, vocab
from .dispatch import DISPATCHER
from .events import BUS
from .runner import Runner, ScriptRun, probe
from .server import RPCServer

#: 两种后端。
#:   "rpc"       —— 方案 A：官方 arturo 可执行文件 + 本机 HTTP/JSON（独立进程）
#:   "embedded"  —— 方案 B：随插件分发的 pyart，在 Blender 进程内直接跑
BACKENDS = ("embedded", "rpc")


class Service:
    def __init__(self):
        self.token = secrets.token_hex(16)
        self.session_dir = os.path.join(tempfile.gettempdir(),
                                        f"arturo-blender-{os.getpid()}")
        self.server: RPCServer | None = None
        self.runner = Runner(self.session_dir, logger=self.log)
        self.log_lines: list[str] = []
        self.locale = "zh-Hans"
        self.locales: list[str] = ["zh-Hans"]
        self.backend = "embedded" if embedded.available() else "rpc"
        self.current: ScriptRun | None = None
        self.last_probe = None
        self._embedded_ready = False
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

    # ------------------------------------------------------------- 服务
    @property
    def running(self) -> bool:
        if self.backend == "embedded":
            return self._embedded_ready
        return self.server is not None and self.server.running

    @property
    def url(self) -> str:
        if self.backend == "embedded":
            return "embedded://pyart" if self._embedded_ready else ""
        return self.server.url if self.server else ""

    def start(self, port: int = 7321, locale: str = "zh-Hans",
              locales: list[str] | None = None, extra_vocab_dir: str = "",
              backend: str = "") -> str:
        if extra_vocab_dir:
            vocab.add_search_dir(os.path.expanduser(extra_vocab_dir))
        self.locale = locale
        self.locales = locales or [locale]
        if backend:
            self.backend = backend
        if self.backend == "embedded":
            if not embedded.available():
                raise RuntimeError(
                    "内置解释器不可用（vendor/pyart 缺失），"
                    "请在首选项里把运行方式改成「外部 arturo」")
            DISPATCHER.install_timer()
            # 嵌入式下词已经是原生的，不需要词汇库；但脚本里那句
            # `import (get env "ARTURO_BLENDER_LIB")!` 必须照样能跑 ——
            # 同一个脚本要能在两个后端上原样运行，这是差分测试的前提。
            os.environ["ARTURO_BLENDER_LIB"] = self._embedded_stub()
            os.environ["ARTURO_BLENDER_LOCALE"] = locale
            self._embedded_ready = True
            self.log("服务", f"内置解释器就绪（语言：{locale}）—— {embedded.describe()}")
            return "embedded://pyart"
        if self.server is None:
            self.server = RPCServer(port=port, token=self.token, locale=locale,
                                    logger=self.log)
        self.server.set_locale(locale)
        url = self.server.start()
        DISPATCHER.install_timer()
        self.runner.build_library(self.locales)
        self.log("服务", f"桥接已启动 {url}（语言：{locale}）")
        return url

    def _embedded_stub(self) -> str:
        """给 `import (get env "ARTURO_BLENDER_LIB")!` 用的空库。

        嵌入式后端里 95 个词是直接注册进解释器的，不经过这个文件；
        它存在的唯一理由是让**同一份脚本**在两种后端下都能原样跑。
        """
        os.makedirs(self.session_dir, exist_ok=True)
        path = os.path.join(self.session_dir, "embedded-lib.art")
        if not os.path.exists(path):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(";; arturo-blender · 嵌入式后端占位库\n"
                         ";; 词汇已由插件直接注册进解释器，这里不需要定义任何东西。\n"
                         ";; 保留这个 import 是为了让同一份脚本也能在「外部 arturo」\n"
                         ";; 后端上原样运行。\n")
        return path

    def stop(self) -> None:
        if self.current is not None:
            self.current.stop()
            self.current = None
        BUS.clear()
        if self._embedded_ready:
            self._embedded_ready = False
            self.log("服务", "内置解释器已停止")
        if self.server is not None:
            self.server.stop()
            self.log("服务", "桥接已停止")

    # ------------------------------------------------------------- 脚本
    def check(self, binary: str = ""):
        self.last_probe = probe(binary)
        p = self.last_probe
        if p.ok:
            uni = "支持中文标识符" if p.unicode_identifiers else "不支持中文标识符（建议用 en 词汇包）"
            self.log("检查", f"{p.version} @ {p.binary} —— {uni}")
        else:
            self.log("检查", p.detail)
        return p

    def run_script(self, path: str, binary: str = "", locale: str = "") -> ScriptRun:
        if not self.running:
            raise RuntimeError("桥接服务没有启动")
        if self.current is not None and self.current.running:
            self.current.stop()
        if self.backend == "embedded":
            with open(path, encoding="utf-8") as fh:
                source = fh.read()
            return self.run_source(source, locale=locale,
                                   name=os.path.basename(path))
        self.current = self.runner.run(
            path, binary=binary, url=self.url, token=self.token,
            locale=locale or self.locale,
        )
        return self.current

    def run_source(self, source: str, binary: str = "", locale: str = "",
                   name: str = "snippet.art", verbose: bool = False) -> ScriptRun:
        if not self.running:
            raise RuntimeError("桥接服务没有启动")
        if self.current is not None and self.current.running:
            self.current.stop()
        if self.backend == "embedded":
            self.current = embedded.EmbeddedRun(
                source, name=name, locale=locale or self.locale,
                logger=self.log, verbose=verbose)
            return self.current
        self.current = self.runner.run_source(
            source, name=name, binary=binary, url=self.url, token=self.token,
            locale=locale or self.locale,
        )
        return self.current


SERVICE = Service()

"""运行器：把 .art 脚本交给官方 arturo 可执行文件去跑
=====================================================

* 脚本跑在**独立进程**里，不占 Blender 主线程，卡死也不会拖垮界面；
* 通过环境变量把桥接地址 / token / 语言 / 词汇库路径交给脚本；
* 包一层 ``__run__.art``（两行标准 Arturo）引入词汇库，再 import 用户脚本，
  这样报错信息里仍然是**用户脚本自己的文件名和行号**。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
from dataclasses import dataclass

from . import codegen, vocab

WRAPPER = """\
; 由 arturo-blender 生成的会话入口（标准 Arturo）
; 末尾的 ! 让导入的词对后续代码的「解析」也可见 —— 这是 Arturo 的官方写法。
import (get env "ARTURO_BLENDER_LIB")!
import (get env "ARTURO_BLENDER_SCRIPT")!
"""

UNICODE_PROBE = 'print size [\u4f60\u597d]'


def find_binary(preferred: str = "") -> str:
    for cand in (preferred, os.environ.get("ARTURO_BIN", ""), "arturo"):
        if not cand:
            continue
        path = shutil.which(os.path.expanduser(cand)) or (
            os.path.expanduser(cand) if os.path.isfile(os.path.expanduser(cand)) else ""
        )
        if path:
            return path
    return ""


@dataclass
class Probe:
    ok: bool
    binary: str = ""
    version: str = ""
    unicode_identifiers: bool = False
    detail: str = ""


def probe(binary: str) -> Probe:
    exe = find_binary(binary)
    if not exe:
        return Probe(False, detail="找不到 arturo 可执行文件，请在插件首选项里指定路径")
    try:
        ver = subprocess.run([exe, "--version"], capture_output=True, text=True,
                             timeout=20).stdout.strip().splitlines()
        version = ver[0] if ver else "?"
        out = subprocess.run([exe, "--no-color", "-e", UNICODE_PROBE],
                             capture_output=True, text=True, timeout=20).stdout.strip()
        return Probe(True, exe, version, out.startswith("1"))
    except Exception as exc:  # noqa: BLE001
        return Probe(False, exe, detail=f"{type(exc).__name__}: {exc}")


class ScriptRun:
    """一次脚本运行。stdout/stderr 实时抽到 logger 里。"""

    def __init__(self, proc: subprocess.Popen, script: str, logger=None):
        self.proc = proc
        self.script = script
        self.logger = logger
        self.lines: list[str] = []
        self._t = threading.Thread(target=self._pump, daemon=True)
        self._t.start()

    def _pump(self):
        assert self.proc.stdout is not None
        for raw in self.proc.stdout:
            line = raw.rstrip("\n")
            self.lines.append(line)
            del self.lines[:-800]
            if self.logger:
                self.logger("script", line)
            else:
                print(f"[arturo] {line}")
        self.proc.wait()
        if self.logger:
            self.logger("script", f"--- 脚本结束，退出码 {self.proc.returncode} ---")

    @property
    def running(self) -> bool:
        return self.proc.poll() is None

    @property
    def returncode(self):
        return self.proc.returncode

    def stop(self):
        if self.running:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                self.proc.kill()

    def wait(self, timeout: float | None = None) -> int:
        self.proc.wait(timeout=timeout)
        self._t.join(timeout=2)
        return self.proc.returncode


class Runner:
    def __init__(self, session_dir: str, logger=None):
        self.session_dir = session_dir
        self.logger = logger
        self.lib_paths: dict[str, str] = {}

    # ------------------------------------------------------------ 词汇库
    def build_library(self, locales: list[str]) -> dict[str, str]:
        os.makedirs(self.session_dir, exist_ok=True)
        self.lib_paths = codegen.write_library(os.path.join(self.session_dir, "lib"),
                                               locales)
        if self.logger:
            for loc in locales:
                self.logger("gen", f"{vocab.load(loc).get('name', loc)} → {self.lib_paths[loc]}")
        return self.lib_paths

    def library_path(self, locale: str) -> str:
        return self.lib_paths.get(locale, "")

    # ------------------------------------------------------------ 运行
    def run(self, script: str, *, binary: str, url: str, token: str,
            locale: str, extra_env: dict | None = None) -> ScriptRun:
        script = os.path.abspath(os.path.expanduser(script))
        if not os.path.isfile(script):
            raise FileNotFoundError(script)
        exe = find_binary(binary)
        if not exe:
            raise FileNotFoundError("arturo")
        lib = self.library_path(locale) or self.build_library([locale])[locale]

        env = dict(os.environ)
        env.update({
            "ARTURO_BLENDER_URL": url,
            "ARTURO_BLENDER_TOKEN": token,
            "ARTURO_BLENDER_LOCALE": locale,
            "ARTURO_BLENDER_LIB": lib,
            "ARTURO_BLENDER_SCRIPT": script,
        })
        env.update(extra_env or {})

        wrapper = os.path.join(self.session_dir, "__run__.art")
        with open(wrapper, "w", encoding="utf-8") as fh:
            fh.write(WRAPPER)

        if self.logger:
            self.logger("run", f"{os.path.basename(script)} ({locale})")
        proc = subprocess.Popen(
            [exe, "--no-color", wrapper],
            cwd=os.path.dirname(script), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
        )
        return ScriptRun(proc, script, self.logger)

    def run_source(self, source: str, *, name: str = "snippet.art", **kw) -> ScriptRun:
        """直接跑一段源码（面板里的文本块 / REPL 片段）。"""
        os.makedirs(self.session_dir, exist_ok=True)
        path = os.path.join(self.session_dir, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(source)
        return self.run(path, **kw)

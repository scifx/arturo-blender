"""本机 RPC 服务：Arturo 进程 ⇄ Blender
=======================================

协议刻意选成"最笨但最通用"的 HTTP + JSON，因为 Arturo 标准库自带
``request.post.json``——不需要给 Arturo 写任何 C/FFI 扩展。

端点::

    POST /rpc     {"op": "mesh.cube", "params": {...}, "opts": {...}}
    POST /batch   {"calls": [ {...}, {...} ]}            一次往返跑多步
    GET  /events?since=N&timeout=20                      长轮询事件
    GET  /ping

只监听 127.0.0.1，并要求 ``Authorization: Bearer <token>``（token 每次
会话随机生成，通过环境变量交给 Arturo 子进程）。
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import vocab
from .dispatch import DISPATCHER
from .events import BUS
from .registry import OpError, REGISTRY, invoke


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ArturoBlender/0.1"

    # -------------------------------------------------------------- 工具
    def _authorized(self) -> bool:
        token = getattr(self.server, "token", "")
        if not token:
            return True
        got = self.headers.get("Authorization", "")
        return got.strip() == f"Bearer {token}"

    def _send(self, payload: dict, code: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:  # 客户端提前断开（例如脚本被中止）
            pass

    def _read_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return {}
        raw = self.rfile.read(n).decode("utf-8")
        return json.loads(raw)

    def log_message(self, fmt, *args):  # 静默，改走插件自己的日志
        logger = getattr(self.server, "logger", None)
        if logger:
            logger("http", fmt % args)

    # -------------------------------------------------------------- 路由
    def do_GET(self):  # noqa: N802
        if not self._authorized():
            return self._send({"ok": False, "error": {"code": "unauthorized",
                                                      "message": "bad token"}}, 401)
        url = urlparse(self.path)
        if url.path == "/ping":
            return self._send({"ok": True, "result": {
                "service": "arturo-blender",
                "ops": len(REGISTRY),
                "locale": self.server.locale,
            }})
        if url.path == "/events":
            q = parse_qs(url.query)
            since = int((q.get("since") or ["0"])[0])
            timeout = float((q.get("timeout") or ["20"])[0])
            timeout = max(0.0, min(timeout, 60.0))
            return self._send({"ok": True, "result": BUS.poll(since, timeout)})
        return self._send({"ok": False, "error": {"code": "not_found",
                                                  "message": url.path}}, 404)

    def do_POST(self):  # noqa: N802
        if not self._authorized():
            return self._send({"ok": False, "error": {"code": "unauthorized",
                                                      "message": "bad token"}}, 401)
        url = urlparse(self.path)
        try:
            payload = self._read_json()
        except Exception as exc:  # noqa: BLE001
            return self._send({"ok": False, "error": {"code": "bad_json",
                                                      "message": str(exc)}}, 400)

        if url.path == "/rpc":
            return self._send(self._one(payload))
        if url.path == "/batch":
            results = []
            for call in payload.get("calls", []):
                out = self._one(call)
                if not out.get("ok"):
                    return self._send({"ok": False, "error": out["error"],
                                       "results": results})
                results.append(out["result"])
            return self._send({"ok": True, "result": results})
        return self._send({"ok": False, "error": {"code": "not_found",
                                                  "message": url.path}}, 404)

    # -------------------------------------------------------------- 执行
    def _one(self, payload: dict) -> dict:
        locale = payload.get("locale") or self.server.locale
        op_id = payload.get("op") or ""
        params = payload.get("params") or {}
        opts = payload.get("opts") or {}
        logger = getattr(self.server, "logger", None)
        try:
            opts = vocab.canonical_opts(locale, op_id, opts)
            params = {k: vocab.canonical_fields(locale, v) if isinstance(v, dict) else v
                      for k, v in params.items()}
            result = DISPATCHER.submit(lambda: invoke(op_id, params, opts))
            if logger:
                logger("rpc", f"{op_id} {params} {opts}")
            return {"ok": True, "result": vocab.localize_fields(locale, result)}
        except OpError as exc:
            msg = vocab.error_text(locale, exc.code, exc.ctx)
            if logger:
                logger("error", f"{op_id}: {msg}")
            return {"ok": False, "error": {"code": exc.code, "message": msg, "op": op_id}}
        except TimeoutError as exc:
            msg = vocab.error_text(locale, "timeout", {"seconds": str(exc)})
            return {"ok": False, "error": {"code": "timeout", "message": msg, "op": op_id}}
        except Exception as exc:  # noqa: BLE001
            msg = vocab.error_text(locale, "blender_error", {"detail": f"{type(exc).__name__}: {exc}"})
            if logger:
                logger("error", f"{op_id}: {msg}")
            return {"ok": False, "error": {"code": "blender_error", "message": msg,
                                           "op": op_id}}


class RPCServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 7321,
                 token: str = "", locale: str = "en", logger=None):
        self.host, self.port, self.token = host, port, token
        self.locale = locale
        self.logger = logger
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._httpd is not None

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self) -> str:
        if self._httpd is not None:
            return self.url
        ThreadingHTTPServer.allow_reuse_address = True
        httpd = ThreadingHTTPServer((self.host, self.port), _Handler)
        httpd.daemon_threads = True
        httpd.token = self.token          # type: ignore[attr-defined]
        httpd.locale = self.locale        # type: ignore[attr-defined]
        httpd.logger = self.logger        # type: ignore[attr-defined]
        self.port = httpd.server_address[1]
        self._httpd = httpd
        self._thread = threading.Thread(target=httpd.serve_forever,
                                        name="arturo-blender-rpc", daemon=True)
        self._thread.start()
        return self.url

    def stop(self) -> None:
        if self._httpd is None:
            return
        self._httpd.shutdown()
        self._httpd.server_close()
        self._httpd = None
        self._thread = None

    def set_locale(self, locale: str) -> None:
        self.locale = locale
        if self._httpd is not None:
            self._httpd.locale = locale  # type: ignore[attr-defined]

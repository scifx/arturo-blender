"""
Net.nim - port of the Arturo `Net` library module.

Upstream source : `src/library/Net.nim` (arturo-lang/arturo, pinned revision
recorded in PROGRESS.md)
Documentation   : https://arturo-lang.io/documentation/library/net

Implemented here:

* ``request`` - synchronous HTTP(S) requests (urllib-based, stdlib only).
  Mirrors upstream semantics: ``.get`` (default) / ``.post`` / ``.patch`` /
  ``.put`` / ``.delete``, ``.json`` (send/receive JSON), ``.headers:``,
  ``.agent:``, ``.timeout:`` (milliseconds), ``.proxy:``, ``.certificate:``,
  ``.raw``. Errors are caught and ``null`` is returned, exactly like
  upstream's ``CatchableError`` handler.

Not yet implemented (loud ``Not Implemented`` errors at the call site, or
tracked in docs/BUILTIN_STATUS.md as MISSING):

* ``request.async`` / ``serve`` / ``download`` / ``mail`` / ``browse`` -
  these need the tasks/event runtime or a browser/mail stack, which are
  out of scope for the Python-stdlib-only pass.
"""

from __future__ import annotations
from ..py import pymeta

import json
import secrets
from typing import Dict

from .. import values as V
from . import (VOID, attr, attr_true, builtin, fail)
from ._http import USER_AGENT, http_request, response_dictionary, urlencode_value
from ._paths import _to_python

__all__: list[str] = []


def _multipart(data: Dict[str, V.Value]) -> tuple[bytes, str]:
    boundary = "arturo-boundary-" + secrets.token_hex(16)
    parts = []
    for key, value in data.items():
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{key}"\r\n\r\n'
            f"{V.to_string(value)}\r\n"
        )
    parts.append(f"--{boundary}--\r\n")
    body = "".join(parts).encode("utf-8")
    return body, f"multipart/form-data; boundary={boundary}"


def _timeout_seconds(ev):
    raw = attr(ev, "timeout", None)
    if raw is None:
        return None
    if isinstance(raw, V.Integer):
        # upstream takes the timeout in milliseconds
        return raw.data / 1000 if raw.data >= 0 else None
    try:
        return float(V.to_string(raw))
    except (TypeError, ValueError):
        return None


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .stream .events .lines .buffer
@pymeta(args={"url": [":string"], "data": [":null", ":string", ":dictionary"]}, returns=[":null", ":dictionary", ":task"],
        doc="perform HTTP request to url with given data and get response",
        example=[
            "print request \"https://httpbin.org/get\" #[some:\"arg\" another: 123]\n; [version:1.1 body:{\n;     \"args\": {\n;          \"another\": \"123\", \n;          \"some\": \"arg\"\n;     }, \n;     \"headers\": {\n;          \"Content-Length\": \"0\", \n;          \"Host\": \"httpbin.org\", \n;          \"User-Agent\": \"Arturo HTTP Client / 0.9.75\", \n;          \"X-Amzn-Trace-Id\": \"Root=1-608fd4b2-6b8a34291cc2fbd17a678b0f\"\n;     }, \n;     \"origin\": \"92.59.209.80\", \n;     \"url\": \"https://httpbin.org/get?some=arg&another=123\"\n; } headers:[server:gunicorn/19.9.0 content-length:341 access-control-allow-credentials:true content-type:application/json date:2021-05-03T10:47:14+02:00 access-control-allow-origin:* connection:keep-alive] status:200]",
            "r: request \"https://httpbin.org/get\" #[some:\"arg\" another: 123]\nbody: read.json r\\body\ninspect body\\headers\n; [ :dictionary\n;       Content-Length   :\t0 :string\n;       Host             :\thttpbin.org :string\n;       User-Agent       :\tArturo HTTP Client / 0.9.75 :string\n;       X-Amzn-Trace-Id  :\tRoot=1-608fd5f3-7e47203117863c111a3aef3b :string\n; ]",
            "print (request \"https://httpbin.org/get\" #[]) \\ 'status\n; 200",
            "print request.post \"https://httpbin.org/post\" #[some:\"arg\" another: 123]\n; ...same as above...",
            "; stream a large response: we get the headers immediately,\n; and `\\body` is a lazy iterator of lines\nr: request.stream \"https://example.com/big.txt\" ø\nprint r\\status\nloop r\\body 'line -> print line",
            "; consume an AI/SSE token stream as it is generated.\n; a `text/event-stream` response is decoded into events\n; automatically, and JSON payloads land ready-made in `\\json`\nr: request.stream.post.json\n     \"https://api.openai.com/v1/chat/completions\"\n     #[model: \"gpt-4o\" stream: true messages: @[#[role:\"user\" content:\"hi\"]]]\n\nloop r\\body 'ev [\n    if ev\\data <> \"[DONE]\" ->\n        prints ev\\json\\choices\\0\\delta\\content\n]",
            "; each event is #[event: data: id: retry: json:]\n; `data` is always the raw string, `json` is :null if it isn't JSON\nloop r\\body 'ev ->\n    print [ev\\event \"->\" ev\\json\\type]",
            "; opt out of the automatic decoding and get raw lines back\nr: request.stream.lines \"https://example.com/sse\" ø",
            "; stop early - the connection is closed for us\nr: request.stream \"https://example.com/endless\" ø\nprint take r\\body 5\nunplug r\\body",
        ],
        attrs={"get": {"types": [":logical"], "description": "perform a GET request (default)"}, "post": {"types": [":logical"], "description": "perform a POST request"}, "patch": {"types": [":logical"], "description": "perform a PATCH request"}, "put": {"types": [":logical"], "description": "perform a PUT request"}, "delete": {"types": [":logical"], "description": "perform a DELETE request"}, "json": {"types": [":logical"], "description": "send data as Json"}, "headers": {"types": [":dictionary"], "description": "send custom HTTP headers"}, "agent": {"types": [":string"], "description": "use given user agent"}, "proxy": {"types": [":string"], "description": "use given proxy url"}, "certificate": {"types": [":string"], "description": "use SSL certificate at given path"}, "raw": {"types": [":logical"], "description": "return raw response without processing"}, "async": {"types": [":logical"], "description": "perform request asynchronously and return a `:task`"}, "timeout": {"types": [":integer"], "description": "set a timeout"}})
@builtin("request", arity=2)
def _request(ev, args):
    # upstream enforces the typed-argument set in the VM before the builtin
    # implementation runs (so no attribute is popped on failure) - keep the
    # same checks first, so attributes leak past a rejected call identically
    url = V.to_string(args[0])
    data = args[1]
    if data.kind not in ("dictionary", "string", "null"):
        fail("Expected :null, :string, :dictionary", "Type Error")

    if attr_true(ev, "async"):
        fail("request.async needs the tasks runtime - not implemented yet",
             "Not Implemented")

    method = "GET"
    if attr_true(ev, "get"):
        method = "GET"
    if attr_true(ev, "post"):
        method = "POST"
    if attr_true(ev, "patch"):
        method = "PATCH"
    if attr_true(ev, "put"):
        method = "PUT"
    if attr_true(ev, "delete"):
        method = "DELETE"

    send_json = attr_true(ev, "json")
    raw = attr_true(ev, "raw")
    is_get = method == "GET"

    headers: Dict[str, str] = {}
    header_attr = attr(ev, "headers", None)
    if isinstance(header_attr, V.Dictionary):
        for key, value in header_attr.data.items():
            headers[key] = V.to_string(value)

    agent = attr(ev, "agent", None)
    if isinstance(agent, V.String):
        headers["User-Agent"] = agent.data
    else:
        headers.setdefault("User-Agent", USER_AGENT)

    proxy = attr(ev, "proxy", None)
    proxy_url = V.to_string(proxy) if isinstance(proxy, V.String) else None

    certificate = attr(ev, "certificate", None)
    cert_path = V.to_string(certificate) if certificate is not None else None

    body = None
    if is_get:
        # upstream appends "?" unconditionally (never "&"); empty dict sends
        # no query at all, an empty string sends a trailing "?"
        if isinstance(data, V.Dictionary) and len(data.data) != 0:
            query = "&".join(f"{k}={urlencode_value(V.to_string(v))}"
                             for k, v in data.data.items())
            url = url + "?" + query
        elif isinstance(data, V.String) and data.data != "":
            # (the reference binary sends no "?" at all for an empty string,
            # despite what the upstream source suggests)
            url = url + "?" + data.data
    elif send_json:
        # upstream: body = jsonFromValue(y) - null -> "null", a string is
        # JSON-encoded as a JSON string; dictionaries via jsonFromValue
        headers.setdefault("Content-Type", "application/json")
        if data.kind == "null":
            body = b"null"
        elif isinstance(data, V.Dictionary):
            payload = _to_python(data)
            body = json.dumps(payload, ensure_ascii=False,
                              separators=(",", ":")).encode("utf-8")
        else:
            body = json.dumps(data.data, ensure_ascii=False,
                              separators=(",", ":")).encode("utf-8")
    elif isinstance(data, V.String):
        body = data.data.encode("utf-8")
    elif isinstance(data, V.Dictionary):
        if len(data.data) == 0:
            # upstream builds an empty multipart; the HTTP client then
            # sends no body and no content type at all (matches a null)
            body = None
        else:
            body, content_type = _multipart(data.data)
            headers.setdefault("Content-Type", content_type)
    else:
        body = None

    try:
        version, status, reason, pairs, text = http_request(
            url, method, body=body, headers=headers,
            timeout=_timeout_seconds(ev), proxy=proxy_url,
            certificate=cert_path)
    except Exception:
        # upstream swallows CatchableError and pushes null
        return V.NULL
    return response_dictionary(version, status, reason, pairs, text, raw=raw)

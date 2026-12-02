"""
_http.py - shared HTTP helpers.

Port of ``src/helpers/net.nim`` (``httpResponseToValue``) and the datasource
helpers (``isUrl``) from upstream Arturo (pinned revision recorded in
PROGRESS.md). Everything here is built on the Python standard library
(``urllib`` / ``http.client`` / ``ssl`` / ``email``) - no third-party deps.

Deliberate, documented divergences from upstream:

* TLS verification is disabled, mirroring upstream's permissive client
  (``newContext(verifyMode = CVerifyNone)`` in ``helpers/datasource.nim``).
* The ``User-Agent`` identifies pyart as itself instead of echoing a
  released upstream version.
* Response header values follow upstream's typing rules (``age`` /
  ``content-length`` -> integer, ``access-control-allow-credentials`` ->
  logical, ``date`` / ``expires`` / ``last-modified`` -> date, everything
  else -> string; repeated headers -> block of strings).
"""
from __future__ import annotations

import http.client
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, List, Optional, Tuple

from .. import values as V
from ..evaluator import ArturoError

USER_AGENT = "Arturo HTTP Client / pyart"

_URL_RE = re.compile(r"^(https?)://", re.IGNORECASE)
_LOCALHOST_RE = re.compile(r"^localhost:\d", re.IGNORECASE)


def is_url(text: str) -> bool:
    """True if the string is an HTTP(S) URL (or ``localhost:<port>``)."""
    if not isinstance(text, str):
        return False
    return bool(_URL_RE.match(text)) or bool(_LOCALHOST_RE.match(text))


def _ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def urlencode_value(value) -> str:
    """``urlencoding`` of ``$(v)`` like upstream's ``urlencode($(v))``."""
    return urllib.parse.quote(str(value), safe="-_.~")


def http_request(url: str, method: str = "GET", body: Optional[bytes] = None,
                 headers: Optional[Dict[str, str]] = None,
                 timeout: Optional[float] = None,
                 proxy: Optional[str] = None,
                 certificate: Optional[str] = None):
    """Perform a synchronous HTTP request.

    Returns ``(version, status, reason, header_pairs, body_text)`` where
    ``header_pairs`` is a list of ``(lowercased_name, [values...])``.
    Raises on any failure - callers translate that to ``null`` to match
    upstream's ``CatchableError`` handling.
    """
    if url.startswith("localhost:"):
        url = "http://" + url

    if certificate:
        ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ctx.load_cert_chain(certfile=certificate)
    else:
        ctx = _ssl_context()
    # urllib's pre-request hook injects Content-Type:
    # application/x-www-form-urlencoded for body requests that don't set one
    # explicitly (upstream sends none). The hook is dispatched through the
    # ``http_request``/``https_request`` *aliases* (bound at class creation),
    # so overriding ``do_request_`` would never run - override the aliases.
    class _DropImplicitCT(urllib.request.HTTPHandler):
        def http_request(self, request):
            request = super().do_request_(request)
            if (request.unredirected_hdrs.get("Content-type")
                    == "application/x-www-form-urlencoded"
                    and "Content-type" not in request.headers):
                del request.unredirected_hdrs["Content-type"]
            return request

    class _DropImplicitCTHTTPS(urllib.request.HTTPSHandler):
        def https_request(self, request):
            request = super().do_request_(request)
            if (request.unredirected_hdrs.get("Content-type")
                    == "application/x-www-form-urlencoded"
                    and "Content-type" not in request.headers):
                del request.unredirected_hdrs["Content-type"]
            return request

    class _NoAutoAcceptEncodingHTTP(http.client.HTTPConnection):
        def putrequest(self, method, url, skip_host=False,
                       skip_accept_encoding=False):
            # upstream never sends Accept-Encoding unless explicitly set
            super().putrequest(method, url, skip_host=skip_host,
                               skip_accept_encoding=True)

    class _NoAutoAcceptEncodingHTTPS(http.client.HTTPSConnection):
        def putrequest(self, method, url, skip_host=False,
                       skip_accept_encoding=False):
            super().putrequest(method, url, skip_host=skip_host,
                               skip_accept_encoding=True)

    class _NoAcceptEncodingHTTPHandler(_DropImplicitCT):
        def http_open(self, req):
            return self.do_open(_NoAutoAcceptEncodingHTTP, req)

    class _NoAcceptEncodingHTTPSHandler(_DropImplicitCTHTTPS):
        def https_open(self, req):
            return self.do_open(_NoAutoAcceptEncodingHTTPS, req, context=ctx)

    handlers = [_NoAcceptEncodingHTTPHandler(),
                _NoAcceptEncodingHTTPSHandler(context=ctx)]
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    else:
        # deterministic: ignore environment proxies (upstream does too)
        handlers.append(urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)

    req = urllib.request.Request(url, data=body, method=method.upper())
    sent = dict(headers or {})
    if not any(k.lower() == "user-agent" for k in sent):
        sent["User-Agent"] = USER_AGENT
    for key, value in sent.items():
        req.add_header(key, value)

    with opener.open(req, timeout=timeout) as resp:
        version = {9: "0.9", 10: "1.0", 11: "1.1"}.get(resp.version, "1.1")
        status = resp.status
        reason = resp.reason or ""
        pairs: List[Tuple[str, List[str]]] = []
        for key in dict.fromkeys(k.lower() for k in resp.headers.keys()):
            values = resp.headers.get_all(key) or []
            pairs.append((key, list(values)))
        raw = resp.read()
    text = raw.decode("utf-8", errors="replace")
    return version, status, reason, pairs, text


_HTTP_DATE_FORMAT = "%a, %d %b %Y %H:%M:%S"


def _parse_http_date(value: str):
    # upstream drops the trailing timezone token before parsing
    parts = value.split()
    clean = " ".join(parts[:-1]) if len(parts) >= 6 else value
    try:
        stamp = time.strptime(clean, _HTTP_DATE_FORMAT)
    except (ValueError, OverflowError):
        return None
    import datetime

    # HTTP dates are GMT; parse as UTC then convert to local aware time,
    # matching how pyart represents :date values (aware, local)
    parsed = datetime.datetime(*stamp[:6], tzinfo=datetime.timezone.utc)
    return V.Date(parsed.astimezone())


def _typed_header_value(name: str, values: List[str]):
    if len(values) > 1:
        return V.Block([V.String(v) for v in values])
    value = values[0]
    lower = name.lower()
    if lower in ("age", "content-length"):
        try:
            return V.Integer(int(value))
        except ValueError:
            return V.String(value)
    if lower == "access-control-allow-credentials":
        return V.Logical(value.strip().lower() == "true")
    if lower in ("date", "expires", "last-modified"):
        parsed = _parse_http_date(value)
        if parsed is not None:
            return parsed
        return V.String(value)
    return V.String(value)


def response_dictionary(version: str, status: int, reason: str,
                        header_pairs: List[Tuple[str, List[str]]],
                        body: str, raw: bool = False) -> V.Dictionary:
    """Build the response dictionary exactly like ``httpResponseToValue``."""
    if raw:
        # upstream raw mode: every header value is a block of strings
        headers = V.Dictionary(
            {name: V.Block([V.String(v) for v in vals]) for name, vals in header_pairs})
        result = {
            "version": V.String(version),
            "body": V.String(body),
            "headers": headers,
            "status": V.String(f"{status} {reason}".strip()),
        }
    else:
        headers = V.Dictionary(
            {name: _typed_header_value(name, vals) for name, vals in header_pairs})
        result = {
            "version": V.String(version),
            "body": V.String(body),
            "headers": headers,
            "status": V.Integer(int(status)),
        }
    return V.Dictionary(result)


def fetch_text(url: str, timeout: Optional[float] = None) -> str:
    """GET ``url`` and return the body as text (upstream ``getSource``)."""
    _version, _status, _reason, _pairs, body = http_request(url, "GET", timeout=timeout)
    return body

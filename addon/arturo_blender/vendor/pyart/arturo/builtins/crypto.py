"""
crypto.py - hashing and encoding builtins.

Port of ``src/library/Crypto.nim`` (upstream Arturo, pinned revision
``c39990de95b7bdc0b99ad58bc072bafa33b9f43f``): ``crc``, ``decode``,
``digest``, ``encode`` and ``hash``.

``hash`` matches the pinned build's algorithm exactly (Wang Yi integer/enum
scrambling, wyhash strings, ``!&``/``!$`` combining -- see ``nimhash.py``).
"""
from __future__ import annotations
from ..py import pymeta

import binascii
import hashlib
import urllib.parse

from .. import values as V
from .. import nimhash
from . import attr, attr_true, builtin, inplace


@pymeta(args={"value": [":string", ":literal", ":pathliteral"]}, returns=[":string", ":nothing"],
        doc="get digest for given value (default: MD5)",
        example=[
            "print digest \"Hello world\"\n; 3e25960a79dbc69b674cd4ec67a72c62",
            "print digest.sha \"Hello world\"\n; 7b502c3a1f48c8609ae212cdfb639dee39673f5e",
        ],
        attrs={"sha": {"types": [":logical"], "description": "use SHA1"}, "sha1": {"types": [":logical"], "description": "use SHA1"}, "md5": {"types": [":logical"], "description": "use MD5"}, "sha256": {"types": [":logical"], "description": "use SHA256"}, "sha512": {"types": [":logical"], "description": "use SHA512"}})
@builtin("digest", arity=1)
def _digest(ev, args):
    value, setter = inplace(ev, args[0])
    text = value.data if value.kind == "string" else V.to_string(value)
    algorithm = "md5"
    if attr_true(ev, "sha") or attr_true(ev, "sha1"):
        algorithm = "sha1"
    for name in ("md5", "sha256", "sha512"):
        if attr_true(ev, name):
            algorithm = name
            break
    result = V.String(hashlib.new(algorithm, text.encode()).hexdigest())
    if setter:
        setter(result)
    return result


@pymeta(args={"value": [":any"]}, returns=[":integer", ":string"],
        doc="get hash for given value",
        example=[
            "print hash \"hello\"      ; 613153351\nprint hash [1 2 3]      ; 645676735036410\nprint hash 123          ; 123\n\na: [1 2 3]\nb: [1 2 3]\nprint (hash a)=(hash b) ; true",
        ],
        attrs={"string": {"types": [":logical"], "description": "get as a string"}})
@builtin("hash", arity=1)
def _hash(ev, args):
    value = args[0]
    digest = nimhash.hash_value(value)
    if attr_true(ev, "string"):
        return V.String(str(digest))
    return V.Integer(digest)


@pymeta(args={"value": [":string", ":literal", ":pathliteral"]}, returns=[":string", ":nothing"],
        doc="calculate the CRC32 polynomial of given string",
        example=[
            "print crc \"The quick brown fox jumps over the lazy dog\"\n; 414FA339",
        ],
        attrs={})
@builtin("crc", arity=1)
def _crc(ev, args):
    value, setter = inplace(ev, args[0])
    text = value.data if value.kind == "string" else V.to_string(value)
    result = V.String(f"{binascii.crc32(text.encode()) & 0xFFFFFFFF:08X}")
    if setter:
        setter(result)
    return result


# ---------------------------------------------------------------------------
# url / base64 / hex encodings (moved from strings.py; upstream Crypto.nim)
# ---------------------------------------------------------------------------
_UNRESERVED = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.~")


def _url_encode(text: str, encode_spaces: bool = False,
                encode_slashes: bool = False) -> str:
    # upstream keeps alphanumerics and - . _ ~ ; spaces become '+', slashes
    # stay, everything else is %XX of its *byte* value
    out = []
    for byte in text.encode("utf-8"):
        c = chr(byte)
        if (c in _UNRESERVED and byte < 128) or (c.isascii() and c.isalnum()):
            out.append(c)
        elif byte == 0x20:
            out.append("%20" if encode_spaces else "+")
        elif byte == 0x2F:  # '/'
            out.append("%2F" if encode_slashes else "/")
        else:
            out.append("%%%02X" % byte)
    return "".join(out)


def _b64(value, codec, encode):
    import base64

    text = value.data if value.kind == "string" else V.to_string(value)
    if codec in ("base64",):
        return base64.b64encode(text.encode()).decode() if encode else base64.b64decode(text).decode()
    if codec in ("hex",):
        return text.encode().hex().upper() if encode else bytes.fromhex(text).decode()
    if codec in ("url",):
        return urllib.parse.quote(text) if encode else urllib.parse.unquote(text)
    if codec in ("utf-8", "utf8"):
        return text
    return text


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .from .to
@pymeta(args={"value": [":string", ":literal", ":pathliteral"]}, returns=[":string", ":nothing"],
        doc="encode given value (default: base-64)",
        example=[
            "print encode \"Numquam fugiens respexeris\"\n; TnVtcXVhbSBmdWdpZW5zIHJlc3BleGVyaXM=",
            "print encode.url \"http://foo bar/\"\n; http%3A%2F%2Ffoo+bar%2F",
        ],
        attrs={"url": {"types": [":logical"], "description": "encode URL based on RFC3986"}, "spaces": {"types": [":logical"], "description": "also encode spaces"}, "slashes": {"types": [":logical"], "description": "also encode slashes"}, "codec": {"types": [":logical"], "description": ""}})
@builtin("encode", arity=1)
def _encode(ev, args):
    value, setter = inplace(ev, args[0])
    if attr_true(ev, "url"):
        result = V.String(_url_encode(_str(value),
                                      attr_true(ev, "spaces"),
                                      attr_true(ev, "slashes")))
    else:
        codec = attr(ev, "codec", None)
        name = codec.data if isinstance(codec, V.String) else "base64"
        result = V.String(_b64(value, name, True))
    if setter:
        setter(result)
    return result


@pymeta(args={"value": [":string", ":literal", ":pathliteral"]}, returns=[":string", ":nothing"],
        doc="decode given value (default: base-64)",
        example=[
            "print decode \"TnVtcXVhbSBmdWdpZW5zIHJlc3BleGVyaXM=\"\n; Numquam fugiens respexeris",
            "print decode.url \"http%3A%2F%2Ffoo+bar%2F\"\n; http://foo bar/",
        ],
        attrs={"url": {"types": [":logical"], "description": "decode URL based on RFC3986"}, "codec": {"types": [":logical"], "description": ""}})
@builtin("decode", arity=1)
def _decode(ev, args):
    value, setter = inplace(ev, args[0])
    if attr_true(ev, "url"):
        result = V.String(urllib.parse.unquote_plus(_str(value)))
    else:
        codec = attr(ev, "codec", None)
        name = codec.data if isinstance(codec, V.String) else "base64"
        result = V.String(_b64(value, name, False))
    if setter:
        setter(result)
    return result


def _str(value: V.Value) -> str:
    return V.to_string(value) if value.kind != "string" else value.data

"""Nim-compatible hashing used by Arturo's ``hash`` builtin.

Upstream Arturo is built such that:

* ``hash(x: Ordinal|enum)`` is scrambled with ``hashWangYi1`` (Wang Yi's
  64-bit mixer),
* ``hash(x: string)`` is ``hashFarm`` (a wyhash-64 variant),
* ``hash(v: Value)`` seeds with ``hash(v.kind)`` (the ``ValueKind`` enum
  ordinal scrambled with ``hashWangYi1``), mixes the payload with the
  ``!&`` operator and finishes with ``!$``.

This module reproduces those primitives bit-exactly (all arithmetic is
mod 2**64) for the common value kinds. Kinds without a direct counterpart
fall back to a deterministic structural mix. Note that upstream hashes
dictionaries/objects in the VM's internal (hash-based) table order, while
Pyart uses insertion order -- two logically equal dictionaries may hash
differently between the two runtimes.
"""
from __future__ import annotations

import struct

MASK64 = (1 << 64) - 1
_INT64_MIN = -(1 << 63)


def _signed(r: int) -> int:
    r &= MASK64
    return r - (1 << 64) if r >= (1 << 63) else r


def mix(h: int, val: int) -> int:
    """Nim's ``h !& val`` (uint64 arithmetic)."""
    res = ((h & MASK64) + (val & MASK64)) & MASK64
    res = (res + ((res << 10) & MASK64)) & MASK64
    res = res ^ (res >> 6)
    return res


def finish(h: int) -> int:
    """Nim's ``!$ h`` (uint64 arithmetic)."""
    res = h & MASK64
    res = (res + ((res << 3) & MASK64)) & MASK64
    res = res ^ (res >> 11)
    res = (res + ((res << 15) & MASK64)) & MASK64
    return res


# ---------------------------------------------------------------------------
# hashWangYi1
# ---------------------------------------------------------------------------
_P0 = 0xA0761D6478BD642F
_P1 = 0xE7037ED1A0B428DB
_P58 = 0xEB44ACCAB455D165 ^ 8


def _hixor_lo(a: int, b: int) -> int:
    p = (a & MASK64) * (b & MASK64)
    return ((p >> 64) ^ p) & MASK64


def hash_wang_yi(x: int) -> int:
    return _hixor_lo(_hixor_lo(_P0, (x & MASK64) ^ _P1), _P58)


# ---------------------------------------------------------------------------
# hashFarm (wyhash-64 variant)
# ---------------------------------------------------------------------------
_K0 = 0xC3A5C85C97CB3127
_K1 = 0xB492B66FBE98F273
_K2 = 0x9AE16A3B2F90404F


def _rotR(v: int, bits: int) -> int:
    return ((v >> bits) | (v << (64 - bits))) & MASK64


def _shiftMix(v: int) -> int:
    return (v ^ (v >> 47)) & MASK64


def _len16(u: int, v: int, mul: int) -> int:
    a = ((u ^ v) * mul) & MASK64
    a = (a ^ (a >> 47)) & MASK64
    b = ((v ^ a) * mul) & MASK64
    b = (b ^ (b >> 47)) & MASK64
    return (b * mul) & MASK64


def _load8(s: bytes, o: int = 0) -> int:
    return int.from_bytes(s[o:o + 8], "little")


def _load4(s: bytes, o: int = 0) -> int:
    return int.from_bytes(s[o:o + 4], "little")


def _len0_16(s: bytes) -> int:
    n = len(s)
    if n >= 8:
        mul = (_K2 + 2 * n) & MASK64
        a = (_load8(s, 0) + _K2) & MASK64
        b = _load8(s, n - 8)
        c = (_rotR(b, 37) * mul + a) & MASK64
        d = ((_rotR(a, 25) + b) * mul) & MASK64
        return _len16(c, d, mul)
    if n >= 4:
        mul = (_K2 + 2 * n) & MASK64
        a = _load4(s, 0)
        return _len16((n + (a << 3)) & MASK64, _load4(s, n - 4), mul)
    if n > 0:
        a, b, c = s[0], s[n >> 1], s[n - 1]
        y = (a + (b << 8)) & MASK64
        z = (n + (c << 2)) & MASK64
        return (_shiftMix((y * _K2) ^ (z * _K0)) * _K2) & MASK64
    return _K2


def _len17_32(s: bytes) -> int:
    n = len(s)
    mul = (_K2 + 2 * n) & MASK64
    a = (_load8(s, 0) * _K1) & MASK64
    b = _load8(s, 8)
    c = (_load8(s, n - 8) * mul) & MASK64
    d = (_load8(s, n - 16) * _K2) & MASK64
    return _len16((_rotR((a + b) & MASK64, 43) + _rotR(c, 30) + d) & MASK64,
                  (a + _rotR((b + _K2) & MASK64, 18) + c) & MASK64,
                  mul)


def _len33_64(s: bytes) -> int:
    n = len(s)
    mul = (_K2 + 2 * n) & MASK64
    a = (_load8(s, 0) * _K2) & MASK64
    b = _load8(s, 8)
    c = (_load8(s, n - 8) * mul) & MASK64
    d = (_load8(s, n - 16) * _K2) & MASK64
    y = (_rotR((a + b) & MASK64, 43) + _rotR(c, 30) + d) & MASK64
    z = _len16(y, (a + _rotR((b + _K2) & MASK64, 18) + c) & MASK64, mul)
    e = (_load8(s, 16) * mul) & MASK64
    f = _load8(s, 24)
    g = ((y + _load8(s, n - 32)) * mul) & MASK64
    h = ((z + _load8(s, n - 24)) * mul) & MASK64
    return _len16((_rotR((e + f) & MASK64, 43) + _rotR(g, 30) + h) & MASK64,
                  (e + _rotR((f + a) & MASK64, 18) + g) & MASK64,
                  mul)


def _weak_len_32_with_seeds2(w, x, y, z, a, b):
    a = (a + w) & MASK64
    b = _rotR((b + a + z) & MASK64, 21)
    c = a
    a = (a + x) & MASK64
    a = (a + y) & MASK64
    b = (b + _rotR(a, 44)) & MASK64
    return ((a + z) & MASK64, (b + c) & MASK64)


def _weak_len_32_with_seeds(s: bytes, o: int, a: int, b: int):
    return _weak_len_32_with_seeds2(_load8(s, o), _load8(s, o + 8),
                                    _load8(s, o + 16), _load8(s, o + 24),
                                    a, b)


def hash_farm(data: bytes) -> int:
    n = len(data)
    if n <= 16:
        return _len0_16(data)
    if n <= 32:
        return _len17_32(data)
    if n <= 64:
        return _len33_64(data)
    seed = 81
    x = seed
    y = (seed * _K1 + 113) & MASK64
    z = (_shiftMix((y * _K2 + 113) & MASK64) * _K2) & MASK64
    o = 0
    x = (x * _K2 + _load8(data, 0)) & MASK64
    eos = ((n - 1) // 64) * 64
    last64 = eos + ((n - 1) & 63) - 63
    v = (0, 0)
    w = (0, 0)
    while True:
        x = (_rotR((x + y + v[0] + _load8(data, o + 8)) & MASK64, 37) * _K1) & MASK64
        y = (_rotR((y + v[1] + _load8(data, o + 48)) & MASK64, 42) * _K1) & MASK64
        x = x ^ w[1]
        y = (y + v[0] + _load8(data, o + 40)) & MASK64
        z = (_rotR((z + w[0]) & MASK64, 33) * _K1) & MASK64
        v = _weak_len_32_with_seeds(data, o + 0, (v[1] * _K1) & MASK64, (x + w[0]) & MASK64)
        w = _weak_len_32_with_seeds(data, o + 32, (z + w[1]) & MASK64, (y + _load8(data, o + 16)) & MASK64)
        z, x = x, z
        o += 64
        if o == eos:
            break
    mul = (_K1 + ((z & 0xFF) << 1)) & MASK64
    o = last64
    w0 = (w[0] + ((n - 1) & 63)) & MASK64
    v0 = (v[0] + w0) & MASK64
    w0 = (w0 + v0) & MASK64
    x = (_rotR((x + y + v0 + _load8(data, o + 8)) & MASK64, 37) * mul) & MASK64
    y = (_rotR((y + v[1] + _load8(data, o + 48)) & MASK64, 42) * mul) & MASK64
    x = x ^ ((w[1] * 9) & MASK64)
    y = (y + v0 * 9 + _load8(data, o + 40)) & MASK64
    z = (_rotR((z + w0) & MASK64, 33) * mul) & MASK64
    v = _weak_len_32_with_seeds(data, o + 0, (v[1] * mul) & MASK64, (x + w0) & MASK64)
    w = _weak_len_32_with_seeds(data, o + 32, (z + w[1]) & MASK64, (y + _load8(data, o + 16)) & MASK64)
    z, x = x, z
    return _len16((_len16(v[0], w[0], mul) + _shiftMix(y) * _K0 + z) & MASK64,
                  (_len16(v[1], w[1], mul) + x) & MASK64,
                  mul)


# ---------------------------------------------------------------------------
# Value hashing (ValueKind ordinals from upstream vm/values/types.nim)
# ---------------------------------------------------------------------------
_KIND_ORD = {
    "null": 0, "logical": 1, "integer": 2, "floating": 3, "complex": 4,
    "rational": 5, "version": 6, "type": 7, "char": 8, "string": 9,
    "word": 10, "literal": 11, "label": 12, "attribute": 13,
    "attributelabel": 14, "path": 15, "pathlabel": 16, "pathliteral": 17,
    "symbol": 18, "symbolliteral": 19, "unit": 20, "quantity": 21,
    "error": 22, "errorkind": 23, "regex": 24, "color": 25, "date": 26,
    "binary": 27, "dictionary": 28, "object": 29, "store": 30,
    "function": 31, "method": 32, "inline": 33, "block": 34, "module": 35,
    "range": 36, "database": 37, "socket": 38, "bytecode": 39, "task": 40,
    "event": 41, "channel": 42, "nothing": 43,
}


def _cast_int64(f: float) -> int:
    return struct.unpack("<q", struct.pack("<d", f))[0]


def _hash_float(f: float) -> int:
    y = f + 0.0
    if y != y:  # denormalize NaN, matching Nim's `x + 0.0`
        y = float("nan")
    return hash_wang_yi(_cast_int64(y) & MASK64)


def _hash_rational(fr) -> int:
    h = 0
    h = mix(h, hash_wang_yi(fr.numerator & MASK64))
    h = mix(h, hash_wang_yi(fr.denominator & MASK64))
    return finish(h)


def _hash_string(s: str) -> int:
    return hash_farm(s.encode("utf-8"))


def hash_value(v) -> int:
    """Hash an arturo value, mirroring upstream's ``hash*(v: Value)``."""
    kind = v.kind
    h = hash_wang_yi(_KIND_ORD.get(kind, _KIND_ORD.get(kind.lower(), 0)))
    if kind in ("null", "nothing", "date", "binary"):
        pass
    elif kind == "logical":
        data = v.data
        h = mix(h, 1 if data is True else (0 if data is False else 2))
    elif kind == "integer":
        h = mix(h, v.data & MASK64)
    elif kind == "floating":
        h = mix(h, _hash_float(v.data))
    elif kind == "complex":
        h = mix(h, _hash_float(v.data.real))
        h = mix(h, _hash_float(v.data.imag))
    elif kind == "rational":
        h = mix(h, _hash_rational(v.data))
    elif kind == "version":
        parts = str(v.data).replace("+", "-").split("-")
        nums = parts[0].split(".")
        nums = (nums + ["0", "0", "0"])[:3]
        for p in nums:
            try:
                h = mix(h, hash_wang_yi(int(p) & MASK64))
            except ValueError:
                pass
        for p in parts[1:]:
            h = mix(h, _hash_string(p))
    elif kind == "char":
        h = mix(h, ord(v.data) & MASK64)
    elif kind in ("string", "word", "literal", "label", "attribute", "attributelabel",
                  "pathlabel", "pathliteral", "symbolliteral", "symbol"):
        h = mix(h, _hash_string(str(v.data)))
    elif kind in ("path",):
        for part in v.data:
            h = mix(h, hash_value(part) if hasattr(part, "kind") else _hash_string(str(part)))
    elif kind == "unit":
        h = mix(h, _hash_string(str(v.data)))
    elif kind == "quantity":
        q = v.value
        if q.kind == "rational":
            h = mix(h, _hash_rational(q.data))
        elif q.kind == "integer":
            h = mix(h, q.data & MASK64)
        elif q.kind == "floating":
            h = mix(h, _hash_float(q.data))
        h = mix(h, _hash_string(str(v.unit if isinstance(v.unit, str) else v.data[1])))
    elif kind == "regex":
        h = mix(h, _hash_string(getattr(v.data, "pattern", str(v.data))))
    elif kind == "color":
        try:
            packed = int(str(v.data).lstrip("#"), 16)
        except ValueError:
            packed = 0
        h = mix(h, packed & MASK64)
    elif kind in ("inline", "block"):
        h = 1  # upstream overwrites the kind seed for blocks
        for item in v.data:
            h = mix(h, hash_value(item))
    elif kind in ("dictionary", "object"):
        for k, val in v.data.items():
            h = mix(h, hash_value(k))
            h = mix(h, hash_value(val))
    return _signed(finish(h))

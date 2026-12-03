"""
bitwise.py - Bitwise.nim port (upstream Arturo standard library).

Upstream source : `src/library/Bitwise.nim` (arturo-lang/arturo, revision
``c39990de95b7bdc0b99ad58bc072bafa33b9f43f``).
Documentation   : https://arturo-lang.io/documentation/library/bitwise
Tracking        : docs/ARTURO_PORT_PLAN.md
"""
from __future__ import annotations
from ..py import pymeta

import math
import re as _re
from fractions import Fraction
from typing import Dict, List

from .. import values as V
from .. import reflection as R
from ..evaluator import ArturoError, BreakSignal, ContinueSignal, ReturnSignal
from . import *
from . import inplace, is_plain_num
from . import (VOID, attr, attr_true, builtin, collection_size, compare,
               fail, impl, is_num, num_result, print_value, seq_of, to_float,
               to_int, to_number, write_out)
@pymeta(args={"valueA": [":integer", ":literal", ":pathliteral", ":binary"], "valueB": [":integer", ":binary"]}, returns=[":integer", ":binary", ":nothing"],
        doc="calculate the binary AND for the given values",
        example=[
            "print and 2 3      ; 2",
            "a: 2\nand 'a 3           ; a: 2",
        ],
        attrs={})
@impl("and")
def _and(ev, args):
    return _bitwise_binary(ev, args, lambda x, y: x & y,
                           lambda x, y: x and y, lambda x, y: x & y)

@pymeta(args={"valueA": [":integer", ":literal", ":pathliteral", ":binary"], "valueB": [":integer", ":binary"]}, returns=[":integer", ":binary", ":nothing"],
        doc="calculate the binary OR for the given values",
        example=[
            "print or 2 3       ; 3",
            "a: 2\nor 'a 3            ; a: 3",
        ],
        attrs={})
@impl("or")
def _or(ev, args):
    return _bitwise_binary(ev, args, lambda x, y: x | y,
                           lambda x, y: x or y, lambda x, y: x | y)

@pymeta(args={"value": [":integer", ":literal", ":pathliteral", ":binary"]}, returns=[":integer", ":binary", ":nothing"],
        doc="calculate the binary complement of the given value",
        example=[
            "print not 123      ; -124",
            "a: 123\nnot 'a             ; a: -124",
        ],
        attrs={})
@impl("not")
def _not(ev, args):
    raw = args[0]
    setter = None
    if isinstance(raw, (V.Literal, V.PathLiteral)):
        value, setter = inplace(ev, raw)
    else:
        value = raw
    if value.kind == "integer":
        result = V.Integer(~value.data)
    elif value.kind == "binary":
        # upstream: `not` of a :binary complements every byte
        result = V.Binary(bytes((~b) & 0xFF for b in value.data))
    else:
        result = V.Logical(not V.is_true(value))
    if setter is not None:
        setter(result)
        return V.NOTHING
    return result

@pymeta(args={"valueA": [":integer", ":literal", ":pathliteral", ":binary"], "valueB": [":integer", ":binary"]}, returns=[":integer", ":binary", ":nothing"],
        doc="calculate the binary XOR for the given values",
        example=[
            "print xor 2 3      ; 1",
            "a: 2\nxor 'a 3           ; a: 1",
        ],
        attrs={})
@impl("xor")
def _xor(ev, args):
    return _bitwise_binary(ev, args, lambda x, y: x ^ y,
                           lambda x, y: x != y, lambda x, y: x ^ y)

@pymeta(args={"valueA": [":integer", ":literal", ":pathliteral", ":binary"], "valueB": [":integer", ":binary"]}, returns=[":integer", ":binary", ":nothing"],
        doc="calculate the binary NAND for the given values",
        example=[
            "print nand 2 3     ; -3",
            "a: 2\nnand 'a 3          ; a: -3",
        ],
        attrs={})
@impl("nand")
def _nand(ev, args):
    return _bitwise_binary(ev, args, lambda x, y: ~(x & y),
                           lambda x, y: not (x and y),
                           lambda x, y: (~(x & y)) & 0xFF)

@pymeta(args={"valueA": [":integer", ":literal", ":pathliteral", ":binary"], "valueB": [":integer", ":binary"]}, returns=[":integer", ":binary", ":nothing"],
        doc="calculate the binary NOR for the given values",
        example=[
            "print nor 2 3      ; -4",
            "a: 2\nnor 'a 3           ; a: -4",
        ],
        attrs={})
@impl("nor")
def _nor(ev, args):
    return _bitwise_binary(ev, args, lambda x, y: ~(x | y),
                           lambda x, y: not (x or y),
                           lambda x, y: (~(x | y)) & 0xFF)

@pymeta(args={"valueA": [":integer", ":literal", ":pathliteral", ":binary"], "valueB": [":integer", ":binary"]}, returns=[":integer", ":binary", ":nothing"],
        doc="calculate the binary XNOR for the given values",
        example=[
            "print xnor 2 3     ; -2",
            "a: 2\nxnor 'a 3          ; a: -2",
        ],
        attrs={})
@impl("xnor")
def _xnor(ev, args):
    return _bitwise_binary(ev, args, lambda x, y: ~(x ^ y),
                           lambda x, y: x == y,
                           lambda x, y: (~(x ^ y)) & 0xFF)

# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .safe
@pymeta(args={"value": [":integer", ":literal", ":pathliteral"], "bits": [":integer"]}, returns=[":integer", ":nothing"],
        doc="shift-left first value bits by second value",
        example=[
            "print shl 2 3      ; 16",
            "a: 2\nshl 'a 3           ; a: 16",
        ],
        attrs=[])
@builtin("shl", arity=2)
def _shl(ev, args):
    a, setter = inplace(ev, args[0])
    result = V.Integer(to_int(a) << to_int(args[1]))
    if setter:
        setter(result)
    return result

@pymeta(args={"value": [":integer", ":literal", ":pathliteral"], "bits": [":integer"]}, returns=[":integer", ":nothing"],
        doc="shift-right first value bits by second value",
        example=[
            "print shr 16 3     ; 2",
            "a: 16\nshr 'a 3           ; a: 2",
        ],
        attrs={})
@builtin("shr", arity=2)
def _shr(ev, args):
    a, setter = inplace(ev, args[0])
    result = V.Integer(to_int(a) >> to_int(args[1]))
    if setter:
        setter(result)
    return result


def _binary_bytes(v: V.Value):
    """``numberToBinary`` for the operands of a binary bitwise operation."""
    if v.kind == "binary":
        return bytes(v.data)
    if v.kind == "integer":
        from .core import int_to_binary

        return int_to_binary(v.data)
    return None


def _byte_wise(a, b, fn):
    """Byte-wise bitwise operation, truncated to the shorter operand."""
    n = min(len(a), len(b))
    return bytes(fn(x, y) for x, y in zip(a[:n], b[:n]))


def _bitwise_binary(ev, args, fn_int, fn_bool, fn_bytes=None):
    raw, b = args
    setter = None
    if isinstance(raw, (V.Literal, V.PathLiteral)):
        # in-place form: the result is stored back and nothing is pushed
        # (upstream `ensureInPlace()` + `inPlaceDo`)
        a, setter = inplace(ev, raw)
    else:
        a = raw
    if a.kind == "integer" and b.kind == "integer":
        result = V.Integer(fn_int(a.data, b.data))
    elif fn_bytes is not None and (a.kind == "binary" or b.kind == "binary"):
        # upstream operators.nim: `&&` / `||` / `^^` also work on :binary
        # values, byte by byte, against a binary or integer operand
        x, y = _binary_bytes(a), _binary_bytes(b)
        result = V.Binary(_byte_wise(x, y, fn_bytes))
    else:
        result = V.Logical(fn_bool(V.is_true(a), V.is_true(b)))
    if setter is not None:
        setter(result)
        return V.NOTHING
    return result

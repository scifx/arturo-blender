"""
marshal.py - public conversion between Python objects and Arturo values.

This module powers the ``@arturo.pyword`` extension decorator, but it is a
public API on its own for embedders that want to move values across the
language boundary::

    from arturo import marshal

    blk = marshal.to_value([1, "two", None])   # Block [1 "two" null]
    data = marshal.from_value(blk)             # [1, 'two', None]

Conversion rules
----------------
``to_value`` (Python -> Arturo):

* ``bool`` -> :class:`~arturo.values.Logical` (checked before ``int``)
* ``int`` -> :class:`~arturo.values.Integer`, ``float`` -> Floating,
  ``str`` -> String, ``bytes``/``bytearray`` -> Binary
* ``datetime.datetime`` -> Date, ``datetime.date`` -> Date
* ``list``/``tuple`` -> Block, ``dict`` -> Dictionary (keys are stringified)
* ``None`` -> null
* a :class:`~arturo.values.Value` passes through unchanged

``from_value`` (Arturo -> Python), optionally guided by an annotation
(``hint``). Without a hint the kind is inferred:

* null / void / nothing -> ``None``; logical -> ``bool`` (strict ``true``);
  integer -> ``int``; floating -> ``float``; rational -> ``float``
* string/char -> ``str``; block/inline -> ``list``; dictionary/environment
  -> ``dict``; binary -> ``bytes``; date -> :class:`datetime.datetime`
* anything else (functions, words, ranges, quantities...) passes through as
  the raw :class:`~arturo.values.Value`

With a hint (``str``, ``int``, ``float``, ``bool``, ``list``, ``dict``,
``bytes``, ``Optional[...]``, ``List[...]``, ``Dict[...]``, a ``Value``
subclass, or ``Any``) the value is coerced to that type; ``None``/``Any``
falls back to the inferred conversion. Unknown hints raise ``TypeError``
instead of silently guessing.
"""

from __future__ import annotations

import datetime as _dt
import typing as _t

from . import values as V

_MISSING = object()


def to_value(data) -> V.Value:
    if isinstance(data, V.Value):
        return data
    if data is None:
        return V.NULL
    if isinstance(data, bool):
        return V.Logical(bool(data))
    if isinstance(data, int):
        return V.Integer(int(data))
    if isinstance(data, float):
        return V.Floating(float(data))
    if isinstance(data, str):
        return V.String(data)
    if isinstance(data, (bytes, bytearray)):
        return V.Binary(bytes(data))
    if isinstance(data, _dt.datetime):
        return V.Date(data)
    if isinstance(data, _dt.date):
        return V.Date(_dt.datetime(data.year, data.month, data.day))
    if isinstance(data, (list, tuple)):
        return V.Block([to_value(item) for item in data])
    if isinstance(data, dict):
        return V.Dictionary({str(key): to_value(item) for key, item in data.items()})
    raise TypeError(
        f"cannot convert Python object of type {type(data).__name__} to an Arturo value; "
        "wrap it in a block/dictionary or return an arturo.values.Value yourself"
    )


def _infer(value: V.Value):
    k = value.kind
    if k in ("null", "void", "nothing"):
        return None
    if k == "logical":
        return V.is_true(value)
    if k == "integer":
        return value.data
    if k == "floating":
        return value.data
    if k == "rational":
        try:
            return float(value.data)
        except Exception:
            return value.data
    if k in ("string", "char", "word", "literal", "label"):
        return value.data
    if k in ("block", "inline"):
        return [_infer(item) for item in value.data]
    if k in ("dictionary", "environment", "object"):
        return {key: _infer(item) for key, item in value.data.items()}
    if k == "binary":
        return bytes(value.data)
    if k == "date":
        return value.data
    return value


def _origin_args(hint):
    origin = _t.get_origin(hint)
    if origin is None:
        return hint, None
    if origin is _t.Union:
        args = [a for a in _t.get_args(hint)]
        if type(None) in args:
            args.remove(type(None))
            if len(args) == 1:
                return args[0], "optional"
        return _t.Union, args
    return origin, _t.get_args(hint)


def _to_bool(value: V.Value) -> bool:
    return V.is_true(value)


NoneType = type(None)


def from_value(value: V.Value, hint=None):
    """Convert an Arturo value to Python, optionally coercing to ``hint``."""
    if hint is None or hint is _t.Any or hint is object:
        return _infer(value)

    base, args = _origin_args(hint)
    if args == "optional":
        if value.kind in ("null", "void", "nothing"):
            return None
        return from_value(value, base)
    if base is _t.Union:
        for candidate in args:
            try:
                return from_value(value, candidate)
            except TypeError:
                continue
        raise TypeError(f"cannot convert {value.kind} to any of {args}")

    if base is str:
        return value.data if value.kind in ("string", "char") else V.to_string(value)
    if base is int:
        if value.kind == "integer":
            return value.data
        if value.kind == "floating":
            return int(value.data)
        if value.kind == "rational":
            return int(value.data)
        if value.kind == "logical":
            return 1 if V.is_true(value) else 0
        if value.kind == "string":
            try:
                return int(value.data.strip(), 0)
            except ValueError:
                return int(float(value.data.strip()))
        raise TypeError(f"cannot convert {value.kind} to int")
    if base is float:
        if value.kind in ("integer", "floating", "rational"):
            return float(value.data)
        if value.kind == "string":
            return float(value.data.strip())
        raise TypeError(f"cannot convert {value.kind} to float")
    if base is bool:
        return _to_bool(value)
    if base is bytes:
        if value.kind == "binary":
            return bytes(value.data)
        if value.kind in ("string", "char"):
            return value.data.encode("utf-8", "surrogateescape")
        raise TypeError(f"cannot convert {value.kind} to bytes")
    if base is list:
        if value.kind not in ("block", "inline", "range"):
            raise TypeError(f"cannot convert {value.kind} to list")
        item_hint = args[0] if args else None
        if value.kind == "range":
            from .builtins import range_values

            return [from_value(V.Integer(item), item_hint) for item in range_values(value)]
        return [from_value(item, item_hint) for item in value.data]
    if base is dict:
        if value.kind not in ("dictionary", "environment", "object"):
            raise TypeError(f"cannot convert {value.kind} to dict")
        item_hint = args[1] if args and len(args) > 1 else None
        return {str(key): from_value(item, item_hint) for key, item in value.data.items()}
    if base is _dt.datetime or base is _dt.date:
        if value.kind == "date":
            return value.data
        raise TypeError(f"cannot convert {value.kind} to {getattr(base, '__name__', base)}")
    if isinstance(base, type) and issubclass(base, V.Value):
        if isinstance(value, base):
            return value
        raise TypeError(f"expected {base.__name__}, got {type(value).__name__}")
    if base is NoneType:
        return None
    raise TypeError(f"unsupported annotation {base!r} for Arturo conversion")


def coerce_return(result, hint):
    """Convert a Python return value to an Arturo value per the annotation."""
    if isinstance(result, V.Value):
        return result
    if result is None:
        base, args = _origin_args(hint)
        if args == "optional" or base is _t.Union:
            # Optional[X]/Union[...] returning None pushes Arturo's null
            return V.NULL
        # everything else pushes nothing (procedure semantics), like the
        # builtins that return void
        return V.VOID
    try:
        return to_value(result)
    except TypeError:
        return V.String(str(result))


def infer_all(value: V.Value):
    """Public alias of the untyped inference (used by the REPL and docs)."""
    return _infer(value)

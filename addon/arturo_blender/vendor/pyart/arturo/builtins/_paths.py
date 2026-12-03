"""
_paths.py - pyart-internal helpers shared by the file/path/system modules.

Mirrors the role of upstream ``src/helpers/*.nim`` (``io.nim``,
``jsonobject.nim``, ``csv.nim``): shared implementation details that are
*not* part of the standard library. Nothing in this module is registered
as a builtin.
"""
from __future__ import annotations

import os

from .. import values as V
from ..evaluator import ArturoError
from . import attr, attr_true


def path_of(value: V.Value) -> str:
    """Resolve a string-ish value to a filesystem path."""
    if value.kind == "string":
        return value.data
    return V.to_string(value)


def base_dir(ev) -> str:
    """The directory the current module was loaded from (or the cwd)."""
    if getattr(ev, "ctx", None) is not None and ev.ctx.path:
        return os.path.dirname(os.path.abspath(ev.ctx.path[-1]))
    return os.getcwd()


# ---------------------------------------------------------------------------
# JSON round-trip helpers (upstream: ``helpers/jsonobject.nim``)
# ---------------------------------------------------------------------------
def json_to_value(text: str) -> V.Value:
    import json

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ArturoError("JSON Error", str(exc))
    return _from_python(data)


def _from_python(data) -> V.Value:
    if data is None:
        return V.NULL
    if isinstance(data, bool):
        return V.Logical(data)
    if isinstance(data, int):
        return V.Integer(data)
    if isinstance(data, float):
        return V.Floating(data)
    if isinstance(data, str):
        return V.String(data)
    if isinstance(data, list):
        return V.Block([_from_python(x) for x in data])
    if isinstance(data, dict):
        return V.Dictionary({k: _from_python(v) for k, v in data.items()})
    return V.String(str(data))


def value_to_json(value: V.Value, indent=None, compact=False) -> str:
    import json

    # upstream `.compact` uses md4c-style tight separators: `{"a":1,"b":2}`,
    # while the default writer matches `json.dumps(indent=...)` spacing
    separators = (",", ":") if compact else None
    return json.dumps(_to_python(value), indent=indent, ensure_ascii=False,
                      separators=separators)


def _to_python(value: V.Value):
    k = value.kind
    if k == "null" or k == "void":
        return None
    if k == "logical":
        return value.data is True
    if k == "integer":
        return value.data
    if k == "floating":
        return value.data
    if k in ("string", "char", "word", "literal", "version"):
        return value.data
    if k in ("block", "inline"):
        return [_to_python(x) for x in value.data]
    if k in ("dictionary", "object"):
        return {key: _to_python(val) for key, val in value.data.items()}
    if k in ("function", "block"):
        # upstream's JSON writer emits `null` for anything it has no JSON form
        # for (`write.json.compact @[... function [x][x]]` -> `...,null]`)
        if k == "function":
            return None
    return V.to_string(value)


def parse_csv_text(ev, text: str):
    """Split CSV text into a block of blocks (or dictionaries).

    Shared by ``read .csv`` (upstream: ``helpers/csv.nim``).
    """
    delimiter = ","
    d = attr(ev, "delimiter", None)
    if d is not None:
        delimiter = V.to_string(d)
    rows = [line.split(delimiter) for line in text.splitlines() if line != ""]
    with_headers = attr_true(ev, "withHeaders")
    if not with_headers:
        return V.Block([V.Block([V.String(c) for c in row]) for row in rows])
    if not rows:
        return V.Block([])
    headers = rows[0]
    out = []
    for row in rows[1:]:
        d = {}
        for i, h in enumerate(headers):
            d[h] = V.String(row[i]) if i < len(row) else V.String("")
        out.append(V.Dictionary(d))
    return V.Block(out)

"""
codify.py - render values back into Arturo source code.

Port of the ``codify`` procedure in ``src/vm/values/printable.nim`` from the
reference implementation.  ``express`` (see ``builtins/core.py``) is a thin
wrapper around :func:`codify`.

Layout of the generated code mirrors the original exactly:

* ``pretty=False`` puts everything on one line, tokens separated by single
  spaces (and dictionary pairs by ``": "``).
* ``pretty=True`` indents with 4 spaces per level and puts each item on its
  own line; a trailing newline is emitted for every item but the last one,
  unless it is the top-level value.
* ``unwrapped=True`` removes the brackets of the top-level block and splices
  its items in at the same level (only together with ``pretty``).
* ``safe_strings=True`` emits ``««...»»`` for strings that cannot contain
  ``»»`` and a plain ``"..."`` (with escapes) otherwise.

Circular containers raise :class:`arturo.evaluator.ArturoError` with the same
message as upstream (``Value Error``).
"""
from __future__ import annotations

import datetime
import re
from fractions import Fraction
from typing import List

from . import values as V
from .evaluator import ArturoError

INDENT = "    "

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def is_identifier(s: str) -> bool:
    return bool(s) and bool(_IDENT_RE.match(s))


def _negated(s: str) -> str:
    # there is no literal for negative numbers:
    # `-5` would be parsed as the symbol `-`, followed by `5`
    return "neg " + s[1:] if s.startswith("-") else s


def _num_str(f: float) -> str:
    return V.format_float(f)


def _rational_pair(r: Fraction):
    return r.numerator, r.denominator


def _rational_code(r: Fraction) -> str:
    num, den = _rational_pair(r)
    if num < 0:
        return f"to :rational @[neg {-num} {den}]"
    return f"to :rational [{num} {den}]"


def _rational_print(r: Fraction) -> str:
    # upstream `$(VRational)`: always `num/den`
    return f"{r.numerator}/{r.denominator}"


def _escape(s: str) -> str:
    out = ['"']
    for ch in s:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ord(ch) < 32:
            out.append(f"\\u{ord(ch):04X}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _count_lines(s: str) -> int:
    return s.count("\n") + 1


def _fits_in_curlies(s: str) -> bool:
    # whether a string can be written as a `{..}` block and still
    # be read back intact: curly blocks get stripped & unindented,
    # and their curly brackets have to be balanced
    if s != s.strip():
        return False

    depth = 0
    for c in s:
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth < 0:
                return False
        elif c in "\t\r":
            return False
    if depth != 0:
        return False

    for line in s.split("\n"):
        if line and line.strip() == "":
            return False

    return True


# the blocks, dictionaries & objects we are currently generating code for,
# so that we can spot a value that contains itself
_Codifying: List[int] = []


def codify(v: V.Value, pretty: bool = False, unwrapped: bool = False,
           level: int = 0, is_last: bool = True, is_key_val: bool = False,
           safe_strings: bool = False, library=None) -> str:
    result = ""

    # when unwrapping, the top-level block loses its brackets
    # and its contents take its place, at the very same level
    unwrap = pretty and unwrapped and level == 0
    child_level = level if unwrap else level + 1

    # empty blocks & dictionaries stay in one line
    is_empty = ((v.kind in ("inline", "block") and len(v.data) == 0)
                or (v.kind == "dictionary" and len(v.data) == 0))
    multiline = pretty and not unwrap and not is_empty

    container = None
    if v.kind in ("inline", "block"):
        container = id(v.data)
    elif v.kind == "dictionary":
        container = id(v.data)
    elif v.kind == "object":
        container = id(v.data)

    if container is not None:
        if container in _Codifying:
            _Codifying.clear()
            raise ArturoError("Value Error",
                              "Cannot generate code for a value that contains itself")
        _Codifying.append(container)

    try:
        return _codify_value(v, result, pretty, unwrap, child_level, multiline,
                             level, is_last, is_key_val, safe_strings, library)
    finally:
        if container is not None and container in _Codifying:
            _Codifying.remove(container)


def _codify_value(v, result, pretty, unwrap, child_level, multiline,
                  level, is_last, is_key_val, safe_strings, library=None):
    if pretty:
        if is_key_val:
            result += " "
        else:
            result += INDENT * level

    k = v.kind

    if k == "null":
        result += "null"
    elif k == "nothing":
        result += "nothing"
    elif k == "logical":
        if v.data == "maybe":
            result += "maybe"
        else:
            result += "true" if v.data else "false"
    elif k == "integer":
        result += _negated(str(v.data))
    elif k == "floating":
        if v.data == float("inf"):
            result += "infinite"
        elif v.data == float("-inf"):
            result += "neg infinite"
        else:
            result += _negated(_num_str(v.data))
    elif k == "complex":
        re_, im_ = v.data.real, v.data.imag
        if re_ < 0 and im_ < 0:
            result += f"to :complex @[neg {_num_str(re_ * -1)} neg {_num_str(im_ * -1)}]"
        elif re_ < 0:
            result += f"to :complex @[neg {_num_str(re_ * -1)} {_num_str(im_)}]"
        elif im_ < 0:
            result += f"to :complex @[{_num_str(re_)} neg {_num_str(im_ * -1)}]"
        else:
            result += f"to :complex [{_num_str(re_)} {_num_str(im_)}]"
    elif k == "rational":
        result += _rational_code(v.data)
    elif k == "version":
        result += str(v.data)
    elif k == "type":
        result += ":" + str(v.data)
    elif k == "char":
        result += "'"
        case = {"'": "\\'", "\\": "\\\\", "\n": "\\n", "\r": "\\r", "\t": "\\t"}
        result += case.get(v.data, v.data)
        result += "'"
    elif k == "string":
        s = v.data
        if safe_strings and ("»»" not in s) and not s.endswith("»"):
            result += "««" + s + "»»"
        elif safe_strings:
            # it would close the safe string too early
            result += _escape(s)
        else:
            if (_count_lines(s) > 1 or '"' in s) and _fits_in_curlies(s):
                splitl = ("\n" + INDENT * (level + 1)).join(s.split("\n"))
                result += "{\n" + INDENT * (level + 1) + splitl + "\n" + INDENT * level + "}"
            else:
                result += _escape(s)
    elif k == "word":
        result += v.data
    elif k == "literal":
        result += "'" + v.data
    elif k == "label":
        result += v.data + ":"
    elif k == "attribute":
        result += "." + v.data
    elif k == "attributelabel":
        result += "." + v.data + ":"
    elif k in ("path", "pathlabel", "pathliteral"):
        if k == "pathliteral":
            result += "'"
        parts = []
        for item in v.data:
            ik = item.kind
            if ik in ("word", "literal"):
                parts.append(item.data)
            elif ik in ("integer", "floating", "block"):
                parts.append(codify(item, pretty=False, safe_strings=safe_strings, library=library))
            else:
                # anything else can only be read back as a computed field
                parts.append("[" + codify(item, pretty=False, safe_strings=safe_strings, library=library) + "]")
        result += "\\".join(parts)
        if k == "pathlabel":
            result += ":"
    elif k == "symbol":
        result += v.data
    elif k == "unit":
        result += "`" + v.data
    elif k == "quantity":
        from . import units as _units
        try:
            unit_code = _units.codify_atoms(v.atoms)
        except Exception:
            unit_code = str(v.unit)
        result += _negated(_quantity_code(v).replace("/", ":") + "`" + unit_code)
    elif k == "binary":
        result += "to :binary [" + " ".join(str(b) for b in v.data) + "]"
    elif k == "color":
        result += V.color_str(v.data)
    elif k == "date":
        iso = v.data.isoformat() if isinstance(v.data, datetime.datetime) else str(v.data)
        result += f'to :date "{iso}"'
    elif k == "range":
        result += _range_code(v)

    elif k in ("inline", "block"):
        if not unwrap:
            result += "(" if k == "inline" else "["

        if multiline:
            result += "\n"

        parts = []
        after_label = False
        items = list(v.data)
        for i, child in enumerate(items):
            # labels stay in the same line with their value
            child_is_label = (child.kind in ("label", "pathlabel", "attributelabel")
                              and i != len(items) - 1)
            parts.append(codify(child, pretty, False, child_level,
                                child_is_label or i == len(items) - 1,
                                is_key_val=after_label, safe_strings=safe_strings,
                                library=library))
            after_label = child_is_label

        # when prettifying, every item already comes with its own indentation
        result += "".join(parts) if pretty else " ".join(parts)

        if multiline:
            result += "\n"
            result += INDENT * level

        if not unwrap:
            result += ")" if k == "inline" else "]"

    elif k == "dictionary":
        if not unwrap:
            result += "#["

        if multiline:
            result += "\n"

        keys = list(v.data.keys())
        for idx, (key, value) in enumerate(v.data.items()):
            # under `safeStrings`, quote keys so dicts with non-identifier
            # keys can round-trip through the parser
            if safe_strings:
                key_str = '"' + str(key) + '"'
            elif is_identifier(str(key)):
                key_str = str(key)
            else:
                key_str = _escape(str(key))
            if pretty:
                result += INDENT * child_level
                result += key_str + ":"
            else:
                if idx > 0:
                    result += " "
                result += key_str + ": "

            # the last key/value pair of an unwrapped dictionary is also the
            # last item overall: it must not emit a trailing newline
            # (upstream passes `unwrap and idx==keys.len` as `isLast`)
            result += codify(value, pretty, False, child_level,
                             (not unwrap) or idx == len(keys) - 1,
                             is_key_val=True, safe_strings=safe_strings,
                             library=library)

        if multiline:
            result += "\n"
            result += INDENT * level

        if not unwrap:
            result += "]"

    elif k == "object":
        fields = dict(v.data.items())
        proto = v.proto.data if isinstance(getattr(v, "proto", None), V.Type) else "object"

        result += "to :" + str(proto)
        if not pretty:
            result += " "
        result += codify(V.Dictionary(fields), pretty, False, level, True,
                         is_key_val=True, safe_strings=safe_strings,
                         library=library)

    elif k == "function":
        if getattr(v, "impl", None) is not None:
            # builtin: look up its symbol (mirrors upstream's Syms scan)
            name = _lookup_builtin_symbol(v, library)
            if name:
                result += "var'" + name
        else:
            result += "function "
            params = V.Block(_params_block(v.params))
            result += codify(params, safe_strings=safe_strings, library=library)
            if v.inline:
                result += ".inline"
            if v.memoize:
                result += ".memoize"
            if v.imports:
                result += ".import:"
                result += codify(V.Block([V.Word(str(k)) for k in v.imports]),
                                 safe_strings=safe_strings, library=library)
            if v.exports:
                exports = v.exports if isinstance(v.exports, V.Block) else V.Block(v.exports)
                result += ".export:"
                result += codify(exports, safe_strings=safe_strings, library=library)
            if not pretty:
                result += " "
            body = v.body if isinstance(v.body, V.Block) else V.Block([])
            result += codify(body, pretty, False, level, True,
                             is_key_val=True, safe_strings=safe_strings,
                             library=library)

    else:
        result += ""

    if pretty and not is_last:
        result += "\n"

    return result


def _quantity_code(v: V.Quantity) -> str:
    value = v.value
    if isinstance(value, V.Integer):
        num, den = value.data, 1
    elif isinstance(value, V.Rational):
        num, den = value.data.numerator, value.data.denominator
    elif isinstance(value, V.Floating):
        fr = Fraction(value.data)
        num, den = fr.numerator, fr.denominator
    else:  # pragma: no cover - defensive
        fr = Fraction(V.to_number(value)).limit_denominator(10**18)
        num, den = fr.numerator, fr.denominator
    return f"{num}/{den}"


def _range_code(v: V.Range) -> str:
    numeric = isinstance(v.start, (int, float))
    if numeric:
        start = str(v.start)
        stop = str(v.stop)
    else:
        start = f"'{v.start}'"
        stop = f"'{v.stop}'"
    out = f"{start} .. "
    if v.step != 1:
        out += f".step: {v.step} "
    out += stop
    return out


def _params_block(params) -> List[V.Value]:
    items: List[V.Value] = []
    for p in params:
        if isinstance(p, V.Value):
            items.append(p)
        else:
            items.append(V.Word(str(p)))
    return items


def _lookup_builtin_symbol(v: V.Function, library):
    if library is None:
        return None
    # the library registers its builtins; find the name pointing at `v`
    for name, fn in library.items():
        if fn is v:
            return name
    return None

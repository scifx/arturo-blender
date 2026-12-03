"""
values.py - Arturo value types.

Arturo is a dynamically typed language whose runtime values are the same
objects the parser produces: "code is data".  This module defines those
value types together with the helpers used to compare, copy, convert and
print them.

Design notes
------------
* Every value derives from :class:`Value` and carries a ``kind`` string that
  matches Arturo's own ``:kind`` names (``:integer``, ``:block``, ...).
* Blocks, dictionaries and objects are **mutable and passed by reference**,
  exactly like in Arturo: ``b: a`` aliases ``a``; ``new a`` makes a copy.
* Functions are values too (:class:`Function`), with either a Python
  implementation (builtins) or a body block (user functions).
"""
from __future__ import annotations

import math
import os
import re
from collections.abc import MutableMapping
from fractions import Fraction
from typing import Any, Callable, Dict, List, Optional


# ---------------------------------------------------------------------------
# Kinds
# ---------------------------------------------------------------------------
# Arturo reports types as `:type` values.  We keep the canonical names in a
# table so `type`, `is?` and error messages stay consistent.
TYPES = {
    "null", "logical", "integer", "floating", "complex", "rational", "string",
    "char", "block", "inline", "dictionary", "environment", "object", "range", "word",
    "literal", "label", "path", "pathliteral", "pathlabel", "symbol", "symbolliteral", "type",
    "function", "regex", "version", "color", "unit", "quantity", "date",
    "binary", "attribute", "attributelabel", "nothing", "store", "error",
    "bytecode", "socket", "any", "errorkind",
}


class Value:
    """Base class for every Arturo value."""

    kind = "nothing"
    # Arbitrary annotation values (`.function` metadata) live here.
    ann: Optional[Dict[str, "Value"]] = None

    #: Line in the source it was parsed from (0 = unknown).  Kept on the
    #: parsed values so errors can point at the statement that raised them.
    ln: int = 0

    # -- introspection ----------------------------------------------------
    def set_kind(self, kind):
        return self

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<{self.kind} {self.data!r}>"

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Value):
            return NotImplemented
        return self.kind == other.kind and same_value(self, other)

    def __hash__(self) -> int:
        return hash((self.kind, _hashable(getattr(self, "data", None))))


def _hashable(v):
    if isinstance(v, list):
        return tuple(_hashable(x) for x in v)
    if isinstance(v, dict):
        return tuple(sorted(((k, _hashable(x)) for k, x in v.items())))
    if isinstance(v, Value):
        return (v.kind, _hashable(getattr(v, "data", None)))
    return v


# ---------------------------------------------------------------------------
# Scalar values
# ---------------------------------------------------------------------------
class Null(Value):
    kind = "null"
    data = None

    def __repr__(self):
        return "<null>"

    __hash__ = Value.__hash__


class Logical(Value):
    kind = "logical"

    def __init__(self, data=False):
        # True / False / "maybe"
        self.data = data

    def __bool__(self):
        return self.data is True

    __hash__ = Value.__hash__


class Integer(Value):
    kind = "integer"

    def __init__(self, data=0):
        self.data = int(data)

    def __int__(self):
        return self.data

    __hash__ = Value.__hash__


class Floating(Value):
    kind = "floating"

    def __init__(self, data=0.0):
        self.data = float(data)

    def __float__(self):
        return self.data

    __hash__ = Value.__hash__


class Rational(Value):
    kind = "rational"

    def __init__(self, num=0, den=1):
        if isinstance(num, Fraction):
            self.data = num
        else:
            self.data = Fraction(int(num), int(den))

    __hash__ = Value.__hash__


class Complex(Value):
    kind = "complex"

    def __init__(self, real=0.0, imag=0.0):
        if isinstance(real, complex):
            self.data = real
        else:
            self.data = complex(real, imag)

    __hash__ = Value.__hash__


class String(Value):
    kind = "string"

    def __init__(self, data=""):
        self.data = str(data)

    def __hash__(self):
        return hash(("string", self.data))


class Char(Value):
    kind = "char"

    def __init__(self, data=" "):
        self.data = data

    __hash__ = Value.__hash__


class Version(Value):
    kind = "version"

    def __init__(self, data="0.0.0"):
        self.data = str(data)

    __hash__ = Value.__hash__


class Color(Value):
    kind = "color"

    def __init__(self, data="#000000"):
        self.data = normalize_color(str(data))

    __hash__ = Value.__hash__


class Unit(Value):
    kind = "unit"

    def __init__(self, data="", atoms=None):
        self._atoms = atoms
        if atoms is None:
            try:
                from . import units as _units

                resolved = _units.parse_unit(str(data))
                self.data = _units.codify_atoms(resolved)
                self._atoms = tuple(resolved)
            except Exception:
                self.data = str(data)
        else:
            from . import units as _units

            self.data = _units.codify_atoms(atoms)

    @property
    def atoms(self):
        if self._atoms is None:
            from . import units as _units

            self._atoms = tuple(_units.parse_unit(self.data))
        return self._atoms

    __hash__ = Value.__hash__


class Quantity(Value):
    kind = "quantity"

    def __init__(self, value=None, unit="", atoms=None):
        self.value = value if value is not None else Integer(0)
        self.unit = str(unit)
        self.data = (self.value, self.unit)
        self._atoms = atoms

    @property
    def atoms(self):
        """Resolved unit atoms (tuple of ``(prefix, unit, exponent)``).

        Raises ``ArturoError`` (Value Error) on unknown units; user-defined
        units are registered in :mod:`arturo.units` and resolve like any
        other atom.
        """
        if self._atoms is None:
            from . import units as _units

            atoms = _units.parse_unit(self.unit)
            self._atoms = atoms
        return self._atoms

    __hash__ = Value.__hash__


def _translate_pcre(pattern: str) -> str:
    """Best-effort translation of PCRE-ish syntax (as used by Arturo regexes)
    into Python ``re`` syntax.

    Supported: named groups ``(?<name>...)`` / ``(?'name'...)`` -> ``(?P<name>...)``,
    named back-references ``\\k<name>`` -> ``(?P=name)``, atomic groups
    ``(?>...)`` -> ``(?:...)`` and possessive quantifiers (``*+``, ``++``,
    ``?+``, ``{n,m}+``) -> their greedy equivalents.
    """
    out = []
    i, n = 0, len(pattern)
    in_class = False
    while i < n:
        ch = pattern[i]
        if ch == "\\" and i + 1 < n:
            nxt = pattern[i + 1]
            if nxt == "k" and i + 2 < n and pattern[i + 2] == "<":
                j = pattern.find(">", i + 3)
                if j != -1:
                    out.append("(?P=" + pattern[i + 3:j] + ")")
                    i = j + 1
                    continue
            out.append(pattern[i:i + 2])
            i += 2
            continue
        if ch == "[" and not in_class:
            in_class = True
            out.append(ch)
            i += 1
            continue
        if ch == "]" and in_class:
            in_class = False
            out.append(ch)
            i += 1
            continue
        if not in_class and ch == "+" and out and out[-1] in "*+?}":
            # possessive quantifier marker: drop the trailing '+'
            i += 1
            continue
        if not in_class and ch == "(" and i + 2 < n and pattern[i + 1] == "?":
            third = pattern[i + 2]
            if third == "<" and i + 3 < n and pattern[i + 3] not in "=!":
                j = pattern.find(">", i + 3)
                if j != -1:
                    out.append("(?P<" + pattern[i + 3:j] + ">")
                    i = j + 1
                    continue
            elif third == "'":
                j = pattern.find("'", i + 3)
                if j != -1:
                    out.append("(?P<" + pattern[i + 3:j] + ">")
                    i = j + 1
                    continue
            elif third == ">":  # atomic group
                out.append("(?:")
                i += 3
                continue
        out.append(ch)
        i += 1
    return "".join(out)


class Regex(Value):
    kind = "regex"

    def __init__(self, data="", flags=""):
        self.data = str(data)
        self.flags = flags
        try:
            self.compiled = re.compile(_translate_pcre(self.data), _re_flags(flags))
        except re.error:
            try:
                self.compiled = re.compile(self.data, _re_flags(flags))
            except re.error:
                self.compiled = None

    __hash__ = Value.__hash__


class Binary(Value):
    kind = "binary"

    def __init__(self, data=b""):
        self.data = bytes(data)

    def __hash__(self):
        return hash(("binary", self.data))


class Bytecode(Value):
    """``to :bytecode [..]`` - a block compiled to constants + instructions.

    Upstream keeps a ``Translation`` (a constant pool plus the byte stream
    that refers to it by index).  The two are exposed as the ``data`` and
    ``code`` fields of the value, exactly like ``vm/values/value.nim``.
    """

    kind = "bytecode"

    def __init__(self, data=(), code=b""):
        self.data = BlockData(data)
        self.code = bytes(code)

    def __hash__(self):
        return hash(("bytecode", tuple(map(id, self.data)), self.code))


class Store(Value):
    """``store "name"`` - a persistent dictionary kept in a file on disk.

    Mirrors upstream ``helpers/stores.nim``: the data is an ordered
    dictionary that is loaded lazily from ``path`` and written back
    according to ``kind`` (``native`` Arturo code, or ``json``).  An
    autosaved store writes the changed key after every assignment; a
    *deferred* store (``store.deferred``) only marks itself pending and is
    flushed when the program ends.  Every store created in a process is
    tracked in :data:`STORES` for that final flush.
    """

    kind = "store"
    frozen = False

    def __init__(self, path="", kind="native", autosave=True,
                 global_store=False, data=None):
        self.path = path
        self.store_kind = kind
        #: name of the attribute that created it (native/json), kept apart
        #: from ``kind`` which every value uses for its :type
        self.autosave = autosave
        self.global_store = global_store
        self.data: Dict[str, Value] = dict(data) if data else OrderedDefault()
        self.loaded = data is not None
        self.pending = False

    __hash__ = Value.__hash__


#: every store opened by the running program (upstream's global ``Stores``)
STORES: List["Store"] = []


class Event(Value):
    """``event 'name`` - a named event handlers can subscribe to."""

    kind = "event"

    def __init__(self, name=""):
        self.data = str(name)

    def __hash__(self):
        return hash(("event", self.data))


class Date(Value):
    kind = "date"

    def __init__(self, data=None):
        self.data = data  # datetime.datetime

    __hash__ = Value.__hash__


class Void(Value):
    """Internal marker: a builtin that leaves nothing on the stack.

    Arturo's VM is stack based: ``if false [1]`` pushes *nothing*, which is
    why ``print if false [1]`` reports "not enough parameters".  The Python
    port reproduces that with this sentinel.
    """

    kind = "void"
    data = None

    __hash__ = Value.__hash__


class Nothing(Value):
    """Placeholder for an as-yet-unassigned value (Arturo's ``nothing``)."""

    kind = "nothing"
    data = None

    __hash__ = Value.__hash__


class AnyValue(Value):
    """The ``:any`` placeholder value.

    Arturo's VM has a dedicated ``Any`` kind (VANY) used as a wildcard: it
    compares equal to *everything* (``x == any`` is always true) and prints
    as the empty string.  ``case``/``when`` rely on that wildcard semantics.
    """

    kind = "any"
    data = None

    def __repr__(self):
        return "<any>"

    __hash__ = Value.__hash__


# ---------------------------------------------------------------------------
# Structural values
# ---------------------------------------------------------------------------
def freeze(value: "Value") -> "Value":
    """Mark a value (and its nested containers) as a frozen literal."""
    stack = [value]
    while stack:
        item = stack.pop()
        if getattr(item, "frozen", None) is True:
            continue
        if item.kind in ("block", "inline", "dictionary", "environment", "object", "string"):
            try:
                item.frozen = True
            except AttributeError:  # pragma: no cover - defensive
                continue
            if item.kind in ("dictionary", "environment", "object"):
                stack.extend(item.data.values())
            elif item.kind in ("block", "inline"):
                stack.extend(item.data)
    return value


class BlockData(list):
    """The item storage of a :class:`Block`.

    A plain ``list`` that bumps a monotonically increasing ``version`` on every
    in-place modification.  Derived caches (membership tables, index tables,
    compiled AST trees) key on that version, so an in-place edit - even one
    that keeps the length unchanged - invalidates them.

    ``version`` is a *class* attribute until the first mutation, so building a
    ``BlockData`` costs exactly as much as building a ``list``.
    """

    version = 0

    def __setitem__(self, key, value):
        list.__setitem__(self, key, value)
        self.version = self.version + 1

    def __delitem__(self, key):
        list.__delitem__(self, key)
        self.version = self.version + 1

    def __iadd__(self, other):
        result = list.__iadd__(self, other)
        self.version = self.version + 1
        return result

    def __imul__(self, other):
        result = list.__imul__(self, other)
        self.version = self.version + 1
        return result

    def append(self, value):
        list.append(self, value)
        self.version = self.version + 1

    def extend(self, values):
        list.extend(self, values)
        self.version = self.version + 1

    def insert(self, index, value):
        list.insert(self, index, value)
        self.version = self.version + 1

    def pop(self, index=-1):
        value = list.pop(self, index)
        self.version = self.version + 1
        return value

    def remove(self, value):
        list.remove(self, value)
        self.version = self.version + 1

    def clear(self):
        list.clear(self)
        self.version = self.version + 1

    def sort(self, *args, **kwargs):
        list.sort(self, *args, **kwargs)
        self.version = self.version + 1

    def reverse(self):
        list.reverse(self)
        self.version = self.version + 1


class Block(Value):
    kind = "block"
    frozen = False

    # `;;` data comments are attached by the parser to function bodies; they
    # are documentation, not executable tokens.  Almost every block has none,
    # so the list is created on first use instead of in the constructor.
    doc_comments: List[str] = ()

    def __init__(self, data=None):
        self.data: List[Value] = BlockData(data) if data is not None else BlockData()
        self.frozen = False
        # `with [x][...]` closures carry the captured words here; evaluating
        # the block pre-stores them in the *ambient* scope (see Evaluator's
        # root-kind case and `_tree_for`), matching upstream's re-store prolog
        self.captured: Optional[Dict[str, Value]] = None

    def __len__(self):
        return len(self.data)

    def __iter__(self):
        return iter(self.data)

    def __getitem__(self, i):
        return self.data[i]

    def __hash__(self):
        return hash(("block", tuple(_hashable(x) for x in self.data)))


class Inline(Block):
    kind = "inline"


class _EnvironView(MutableMapping):
    """Live view of ``os.environ`` exposing Arturo values.

    Keys are the raw environment variable names (plain strings); values
    materialise as :class:`String` on every read so external changes (for
    example from a child process or from the host) are always visible.
    Writes serialise through :func:`to_string`, and setting a variable to
    ``null`` (or removing it) deletes it from the process environment -
    matching upstream's "setting to `null` removes it" behaviour.  Values
    in the process environment are always strings, so reads never fail
    once the key exists.
    """

    def __getitem__(self, key):
        try:
            return String(os.environ[key])
        except KeyError:
            raise KeyError(key) from None

    def __setitem__(self, key, value):
        key = str(key)
        if value is None:
            os.environ.pop(key, None)
            return
        if isinstance(value, Value):
            if value.kind in ("null", "nothing"):
                os.environ.pop(key, None)
                return
            if value.kind == "string":
                os.environ[key] = value.data
                return
            value = to_string(value)
        else:
            value = str(value)
        os.environ[key] = value

    def __delitem__(self, key):
        # removing an environment variable is forgiving: deleting one that
        # does not exist is not an error (like ``pop`` on a plain dict)
        os.environ.pop(str(key), None)

    def __iter__(self):
        # iterate over a snapshot so concurrent mutation of the real
        # environment does not corrupt the iterator
        return iter(list(os.environ))

    def __len__(self):
        return len(os.environ)

    def __repr__(self):
        return "<environment>"


class Dictionary(Value):
    kind = "dictionary"
    frozen = False

    def __init__(self, data=None):
        self.data: Dict[str, Value] = dict(data) if data is not None else OrderedDefault()
        self.frozen = False

    def __hash__(self):
        return hash(("dictionary", tuple((k, _hashable(v)) for k, v in self.data.items())))


class Environment(Dictionary):
    """``env`` - a live view of the process environment (upstream
    ``:environment``).

    Reads, writes and removals go straight through to :data:`os.environ`,
    so child processes spawned from Arturo see the changes - mirroring
    upstream's writable ``:environment``.  Missing keys yield :null (never
    a Key Error); the accessor builtins special-case this kind.
    """

    kind = "environment"

    def __init__(self, data=None):
        # ``Environment()`` is a live view of the process environment;
        # ``Environment(mapping)`` is a detached snapshot (used by ``new``)
        if data is None:
            self.data = _EnvironView()
        else:
            self.data = dict(data)
        self.frozen = False


class OrderedDefault(dict):
    """Plain dict keeps insertion order in modern Python - alias for clarity."""


class Object(Value):
    kind = "object"
    frozen = False

    def __init__(self, proto=None, data=None):
        self.proto = proto
        self.data: Dict[str, Value] = dict(data) if data else {}
        self.frozen = False

    __hash__ = Value.__hash__


class Range(Value):
    kind = "range"

    def __init__(self, start=0, stop=0, step=1, numeric=True, char=False):
        self.data = (start, stop, step)
        self.numeric = numeric
        #: True when the range was built from two :char bounds (``'a'..'c'``);
        #: iteration then yields :char values instead of integers
        self.char = char

    @property
    def start(self):
        return self.data[0]

    @property
    def stop(self):
        return self.data[1]

    @property
    def step(self):
        return self.data[2]

    __hash__ = Value.__hash__


# ---------------------------------------------------------------------------
# Parser-level values (words, literals, paths, attributes, symbols)
# ---------------------------------------------------------------------------
class Word(Value):
    kind = "word"

    def __init__(self, data=""):
        self.data = str(data)

    def __hash__(self):
        return hash(("word", self.data))


class Literal(Value):
    kind = "literal"

    def __init__(self, data=""):
        self.data = str(data)

    def __hash__(self):
        return hash(("literal", self.data))


class SymbolLiteral(Literal):
    """``'-->`` - a symbol literal (upstream ``:symbolLiteral``)."""

    kind = "symbolliteral"

    def __hash__(self):
        return hash(("symbolliteral", self.data))


class Label(Value):
    """``name:`` - an assignment target (VariableStore)."""

    kind = "label"

    def __init__(self, data=""):
        self.data = str(data)

    __hash__ = Value.__hash__


class Path(Value):
    """``a\\b\\0`` - resolved at evaluation time."""

    kind = "path"

    def __init__(self, data=None):
        self.data = list(data) if data else []

    def __hash__(self):
        return hash(("path", tuple(_hashable(x) for x in self.data)))


class PathLiteral(Value):
    kind = "pathliteral"

    def __init__(self, data=None):
        self.data = list(data) if data else []

    __hash__ = Value.__hash__


class PathLabel(Value):
    kind = "pathlabel"

    def __init__(self, data=None):
        self.data = list(data) if data else []

    __hash__ = Value.__hash__


class Symbol(Value):
    kind = "symbol"

    def __init__(self, data=""):
        self.data = str(data)

    def __hash__(self):
        return hash(("symbol", self.data))


class Type(Value):
    kind = "type"

    def __init__(self, data=""):
        name = str(data)
        # upstream `newType(string)`: builtin type names resolve
        # case-insensitively (``:STRING`` -> ``:string``); anything else is a
        # user type and keeps its spelling verbatim
        if name.lower() in TYPES:
            name = name.lower()
        self.data = name

    def __hash__(self):
        return hash(("type", self.data))


class Attribute(Value):
    kind = "attribute"

    def __init__(self, data=""):
        self.data = str(data)

    __hash__ = Value.__hash__


class AttributeLabel(Value):
    kind = "attributelabel"

    def __init__(self, data="", value=None):
        self.data = str(data)
        self.value = value

    __hash__ = Value.__hash__


class ErrorKind(Value):
    """`:errorkind` - a named runtime error category (`runtimeError`, ...).

    Upstream keeps these as constants; the label is both the printed form and
    what ``errorkind?`` / ``\label`` see.
    """

    kind = "errorkind"

    def __init__(self, label="Runtime Error", description=""):
        self.data = str(label)
        self.description = str(description)

    __hash__ = Value.__hash__


class Error(Value):
    kind = "error"

    def __init__(self, data=None):
        self.data: Dict[str, Value] = data or {}

    __hash__ = Value.__hash__


class Function(Value):
    """A user function (``function [x][...]``) or a builtin."""

    kind = "function"

    def __init__(self, name="<closure>", params=None, body=None, arity=0,
                 impl: Optional[Callable] = None, attrs=None, inline=False,
                 exports=None, imports=None, memoize=False, pure=False,
                 doc=None):
        self.name = name
        self.params = list(params or [])      # list[Word | Literal | Block | Type]
        self.body = body                      # Block / Inline for user functions
        if params:
            self.arity = len([p for p in self.params if getattr(p, "kind", "") != "type"])
        else:
            self.arity = arity
        self.impl = impl                      # callable for builtins
        self.attrs = set(attrs or ())         # accepted attribute names
        self.inline = inline
        self.exports = exports
        self.imports = imports or {}
        self.memoize = memoize
        self.pure = pure
        self.doc = doc or {}
        self.data = name
        # cached call plan for the evaluator's compact call path
        self._fast_plan = None
        self._fast_plan_done = False

    @property
    def is_builtin(self) -> bool:
        return self.impl is not None

    def __hash__(self):
        return hash(("function", self.name, id(self)))

    def __eq__(self, other):
        return self is other


# ---------------------------------------------------------------------------
# Singletons
# ---------------------------------------------------------------------------
NULL = Null()
NOTHING = Nothing()
VOID = Void()
ANY = AnyValue()


def new_true():
    return Logical(True)


TRUE = Logical(True)
FALSE = Logical(False)
MAYBE = Logical("maybe")


# ---------------------------------------------------------------------------
# Type helpers
# ---------------------------------------------------------------------------
def kind_of(v: Value) -> str:
    return v.kind


def is_stringy(v: Value) -> bool:
    return v.kind in ("string", "char")


def is_number(v: Value) -> bool:
    return v.kind in ("integer", "floating", "rational", "complex")


def is_collection(v: Value) -> bool:
    return v.kind in ("block", "inline", "dictionary", "environment", "object", "range", "string")


def new_value_like(v: Value):
    if v.kind in ("block", "inline"):
        return v.__class__([])
    return Block([])


# ---------------------------------------------------------------------------
# Equality
# ---------------------------------------------------------------------------
def value_key(v: Value):
    """A hashable, value-based key (used for function memoization)."""
    k = v.kind
    if k in ("integer", "floating", "rational", "logical", "string", "char",
             "word", "literal", "symbolliteral", "label", "symbol", "type", "version", "color",
             "null", "nothing", "any", "errorkind"):
        return (k, v.data)
    if k in ("block", "inline"):
        return (k, tuple(value_key(x) for x in v.data))
    if k in ("dictionary", "environment", "object"):
        return (k, tuple(sorted((name, value_key(val)) for name, val in v.data.items())))
    if k == "range":
        return (k, v.start, v.stop, v.step)
    if k == "date":
        return (k, str(v.data))
    if k == "function":
        return ("function", id(v))
    return (k, id(v))


_EQ_SCALAR_TAGS = {
    "logical": "l", "word": "w", "literal": "lt", "symbolliteral": "slt", "label": "lb", "symbol": "sym",
    "type": "ty", "version": "v", "color": "c", "unit": "u",
}


def eq_key(v: Value):
    """A hashable key that is *consistent with* :func:`same_value`.

    ``value_key`` is fine for memoisation but it does **not** follow Arturo's
    equality rules: ``Integer(1)`` and ``Floating(1.0)`` compare equal yet get
    different keys, and so do a one-character string and a char.  Caches that
    answer questions like ``contains?``/``index``/``unique`` must use this key
    instead, or they return answers a linear scan would not.

    Raises :class:`TypeError` for values that cannot be keyed; callers then
    fall back to a linear ``same_value`` scan.
    """
    k = v.kind
    if k == "integer":
        return ("n", v.data)
    if k == "floating":
        data = v.data
        if data != data:  # NaN: same_value(nan, nan) is False unless identical
            return ("nan", id(v))
        if data in (float("inf"), float("-inf")):
            return ("ninf", data)
        from .nimrational import nim_to_rational_float
        return ("n", nim_to_rational_float(data))
    if k == "rational":
        return ("n", v.data)
    if k == "string" or k == "char":
        return ("s", v.data)
    if k in _EQ_SCALAR_TAGS:
        return (_EQ_SCALAR_TAGS[k], v.data)
    if k == "null":
        return ("null",)
    if k == "nothing":
        return ("nothing",)
    if k == "any":
        return ("any",)
    if k in ("block", "inline"):
        return ("blk", tuple(eq_key(x) for x in v.data))
    if k == "dictionary" or k == "environment":
        return ("dict", tuple(sorted((name, eq_key(val)) for name, val in v.data.items())))
    if k == "store":
        # upstream: two stores are equal when they point at the same file
        # with the same kind - their contents are irrelevant
        return ("store", v.path, v.store_kind)
    if k == "event":
        return ("event", v.data)
    if k == "object":
        return ("obj", tuple(sorted((name, eq_key(val)) for name, val in v.data.items())),
                None if v.proto is None else eq_key(v.proto))
    if k == "range":
        return ("rng",) + tuple(v.data)
    if k == "binary":
        return ("bin", v.data)
    if k == "date":
        return ("date", v.data)
    if k == "regex":
        return ("re", v.data, v.flags)
    if k == "quantity":
        try:
            from .quantities import canonical_key
            sig, scaled = canonical_key(v)
            if sig is not None:
                return ("q", sig, scaled)
        except Exception:
            pass
        return ("q", eq_key(v.value), v.unit)
    if k in ("path", "pathliteral", "pathlabel"):
        return (k, tuple(eq_key(x) for x in v.data))
    if k == "errorkind":
        return ("ek", v.data)
    if k == "error":
        return ("err", tuple(sorted((name, eq_key(val)) for name, val in v.data.items())))
    if k == "function":
        return ("fn", id(v))
    raise TypeError(f"cannot key a {k} value")


def same_value(a: Value, b: Value) -> bool:
    """Structural equality used by ``=`` / ``equal?``."""
    if a is b:
        return True

    ka, kb = a.kind, b.kind

    if ka == "any" or kb == "any":
        # Arturo's VANY wildcard compares equal to everything
        return True

    if ka in ("integer", "floating", "rational") or kb in ("integer", "floating", "rational"):
        if ka in ("integer", "floating", "rational") and kb in ("integer", "floating", "rational"):
            for v in (a, b):
                if v.kind == "floating":
                    if v.data != v.data:  # NaN is never equal
                        return False
                    if v.data in (float("inf"), float("-inf")):
                        # infinity has no rational image; compare as floats
                        if a.kind == "floating" and b.kind == "floating":
                            return a.data == b.data
                        return False
            return _num(a) == _num(b)
        # quantity vs plain number: compare the underlying values,
        # unit ignored (35 = 30`N + 5)
        if ka == "quantity" or kb == "quantity":
            q, n = (a, b) if ka == "quantity" else (b, a)
            return same_value(q.value, n)
        return False

    if ka != kb:
        # blocks and inlines compare equal (Arturo is lenient here)
        if {ka, kb} <= {"block", "inline"}:
            return _seq_eq(a.data, b.data)
        # upstream: a :char never equals a :string, even a 1-char one
        # (`"A" = 'A'` => false, `"A" <> 'A'` => true)
        return False

    if ka == "version":
        # upstream vversion.nim: compare major/minor/patch/prerelease; the
        # `+build` metadata is not part of the comparison
        from .builtins import compare_versions

        return compare_versions(a.data, b.data) == 0
    if ka == "string" or ka == "char" or ka == "word" or ka == "literal" \
            or ka == "symbolliteral" \
            or ka == "symbol" or ka == "type" or ka == "label" \
            or ka == "unit" or ka == "color" or ka == "errorkind":
        return a.data == b.data
    if ka == "null" or ka == "nothing":
        return True
    if ka == "logical":
        return a.data == b.data
    if ka in ("block", "inline"):
        return _seq_eq(a.data, b.data)
    if ka == "dictionary" or ka == "environment":
        if len(a.data) != len(b.data):
            return False
        for k in a.data:
            if k not in b.data:
                return False
            if not same_value(a.data[k], b.data[k]):
                return False
        return True
    if ka == "store":
        return a.path == b.path and a.store_kind == b.store_kind
    if ka == "event":
        return a.data == b.data
    if ka == "object":
        return same_value(Dictionary(a.data), Dictionary(b.data)) and a.proto == b.proto
    if ka == "range":
        return a.data == b.data
    if ka in ("path", "pathliteral", "pathlabel"):
        return _seq_eq(a.data, b.data) if len(a.data) != len(b.data) else all(
            same_value(x, y) for x, y in zip(a.data, b.data))
    if ka == "quantity":
        from .quantities import quantity_eq
        return quantity_eq(a, b)
    if ka == "complex":
        return a.data == b.data
    if ka == "regex":
        return a.data == b.data and a.flags == b.flags
    if ka == "date":
        return a.data == b.data
    if ka == "binary":
        return a.data == b.data
    if ka == "error":
        return a.data == b.data
    if ka == "function":
        return a is b
    return a is b


def _seq_eq(x, y) -> bool:
    if len(x) != len(y):
        return False
    return all(same_value(i, j) for i, j in zip(x, y))


def _num(v: Value) -> Fraction:
    """Canonical exact fraction for numeric equality, mirroring upstream's
    ``toRational(float)`` (continued-fraction) semantics for floats."""
    if v.kind == "integer":
        return Fraction(v.data, 1)
    if v.kind == "floating":
        from .nimrational import nim_to_rational_float
        return nim_to_rational_float(v.data)
    return v.data  # Fraction


# ---------------------------------------------------------------------------
# Copying
# ---------------------------------------------------------------------------
def copy_value(v: Value, deep: bool = True) -> Value:
    """``new`` semantics: a structurally independent copy."""
    k = v.kind
    if k in ("block", "inline"):
        b = v.__class__([copy_value(x) if deep else x for x in v.data])
        b.captured = v.captured if v.captured is None else dict(v.captured)
        return b
    if k == "dictionary" or k == "environment":
        if k == "environment":
            # upstream `new env` yields a detached :environment snapshot
            # (it does not track later writes) - never the live view
            return Environment({key: (copy_value(val) if deep else val) for key, val in v.data.items()})
        d = Dictionary()
        for key, val in v.data.items():
            d.data[key] = copy_value(val) if deep else val
        return d
    if k == "object":
        o = Object(v.proto)
        for key, val in v.data.items():
            o.data[key] = copy_value(val) if deep else val
        return o
    if k == "quantity":
        return Quantity(copy_value(v.value), v.unit)
    if k == "range":
        return Range(*v.data, numeric=getattr(v, "numeric", True), char=getattr(v, "char", False))
    if k == "string":
        return String(v.data)
    return v


# ---------------------------------------------------------------------------
# Printing
# ---------------------------------------------------------------------------
_COLOR_NAMES = {
    "red": "#FF0000", "green": "#008000", "blue": "#0000FF", "black": "#000000",
    "white": "#FFFFFF", "yellow": "#FFFF00", "cyan": "#00FFFF",
    "magenta": "#FF00FF", "gray": "#808080", "grey": "#808080",
    "orange": "#FFA500", "purple": "#800080", "pink": "#FFC0CB",
    "brown": "#A52A2A", "gold": "#FFD700", "silver": "#C0C0C0",
    "navy": "#000080", "teal": "#008080", "olive": "#808000",
    "lime": "#00FF00", "maroon": "#800000", "aqua": "#00FFFF",
    "fuchsia": "#FF00FF", "violet": "#EE82EE", "indigo": "#4B0082",
    "coral": "#FF7F50", "salmon": "#FA8072", "khaki": "#F0E68C",
    "lavender": "#E6E6FA", "beige": "#F5F5DC", "crimson": "#DC143C",
    "crimson": "#DC143C", "darkred": "#8B0000", "darkgreen": "#006400",
    "darkblue": "#00008B", "lightgray": "#D3D3D3", "lightgrey": "#D3D3D3",
}


def normalize_color(name: str) -> str:
    n = name.strip()
    low = n.lower()
    if low in _COLOR_NAMES:
        return _COLOR_NAMES[low]
    if n.startswith("#"):
        hexpart = n[1:]
        if re.fullmatch(r"[0-9a-fA-F]{3}", hexpart):
            return "#" + "".join(c * 2 for c in hexpart).upper()
        if re.fullmatch(r"[0-9a-fA-F]{6}", hexpart):
            return "#" + hexpart.upper()
        return "#" + hexpart.upper()
    return "#" + n.upper()


def color_to_int(color: str) -> int:
    """Internal 0xRRGGBBAA layout (upstream ``VColor``)."""
    h = color.lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    if len(h) == 6:
        h = h + "FF"
    return int(h[:8].ljust(8, "F"), 16)


def int_to_color(value: int) -> str:
    a = value & 0xFF
    if a == 0xFF:
        return f"#{(value >> 8) & 0xFFFFFF:06X}"
    return f"#{value & 0xFFFFFFFF:08X}"


def color_str(color: str) -> str:
    """Print like upstream: drop the alpha byte when it is FF."""
    h = color.lstrip("#")
    if len(h) == 8:
        value = int(h, 16)
        return int_to_color(value)
    return "#" + h.upper()


def _re_flags(flags: str) -> int:
    f = 0
    for ch in flags:
        if ch == "i":
            f |= re.IGNORECASE
        elif ch == "m":
            f |= re.MULTILINE
        elif ch == "s":
            f |= re.DOTALL
        elif ch == "x":
            f |= re.VERBOSE
    return f


def _nim_float_str(s: str) -> str:
    """Nim prints float exponents without zero padding (``1e-8``, ``1e+300``);
    Python zero-pads (``1e-08``).  Normalize the exponent."""
    if "e" not in s and "E" not in s:
        return s
    mant, exp = s.split("e") if "e" in s else s.split("E")
    sign = ""
    if exp[0] in "+-":
        sign, exp = exp[0], exp[1:]
    exp = exp.lstrip("0") or "0"
    return f"{mant}e{sign}{exp}"


def format_float(f: float) -> str:
    if f != f:
        return "nan"
    if f == float("inf"):
        return "∞"
    if f == float("-inf"):
        return "-∞"
    if f == int(f) and abs(f) < 1e16:
        return f"{f:.1f}"
    return _nim_float_str(repr(f))


def _quantity_mode(v: Value) -> str:
    """'currency' | 'temperature' | 'regular' for the value mode of a quantity."""
    try:
        atoms = v.atoms
    except Exception:
        return "regular"
    if len(atoms) == 1 and atoms[0][2] == 1 and atoms[0][1] in ("K", "degC", "degF", "degR"):
        return "temperature"
    from . import units as _units
    table = _units.table()
    if table.signature_of(atoms) == table.defs["USD"].signature:
        return "currency"
    return "regular"


def _float_fixed(f: float, digits: int) -> str:
    out = format(f, f".{digits}f")
    return out


def _quantity_stringify(v: Value) -> str:
    """Upstream `stringify(original, mode)` for quantity values."""
    mode = _quantity_mode(v)
    value = v.value
    if value.kind == "floating":
        f = value.data
        fr = Fraction(f)
    elif value.kind == "integer":
        fr = Fraction(value.data)
    else:
        fr = value.data
    if mode == "currency":
        return _float_fixed(fr.numerator / fr.denominator, 2)
    if mode == "temperature":
        if fr.denominator == 1:
            return str(fr.numerator)
        return _float_fixed(fr.numerator / fr.denominator, 1)
    if fr.denominator == 1:
        return str(fr.numerator)
    quotient = fr.numerator / fr.denominator
    if round(quotient, 10) == quotient:
        return _num_like_float(quotient)
    return f"{fr.numerator}/{fr.denominator}"


def _num_like_float(f: float) -> str:
    return format_float(f)


def _quantity_str(v: "Quantity") -> str:
    """What `print` writes: `stringify(value)` + space + unit atoms."""
    from . import units as _units
    base = _quantity_stringify(v)
    try:
        atoms = v.atoms
        unit = _units.atoms_str(atoms)
    except Exception:
        unit = str(v.unit)
        return f"{base} {unit}" if unit else base
    if not unit:
        return base
    mode = _quantity_mode(v)
    if mode == "temperature":
        single = len(atoms) == 1 and atoms[0][2] == 1 and atoms[0][1] in ("degC", "degF", "degR")
        if single:
            return f"{base}{unit}"  # 20°C - no space, like upstream
    return f"{base} {unit}"


# Hook allowing the evaluator to print objects that define a ``string``
# method in their prototype (upstream's ToStringM magic). values.py cannot
# call back into the interpreter itself, so Evaluator installs this hook.
_object_print_hook = None


def set_object_print_hook(fn) -> None:
    global _object_print_hook
    _object_print_hook = fn


def to_string(v: Value) -> str:
    """Literal string form (used by ``to :string`` and inside blocks)."""
    k = v.kind
    if k == "string":
        return v.data
    if k == "char":
        return v.data
    if k == "integer":
        return str(v.data)
    if k == "floating":
        return format_float(v.data)
    if k == "logical":
        if v.data == "maybe":
            return "maybe"
        return "true" if v.data else "false"
    if k == "null":
        return "null"
    if k == "nothing":
        return "nothing"
    if k == "any":
        return ""
    if k in ("block", "inline"):
        return "[" + " ".join(block_item_str(x) for x in strip_newlines(v.data)) + "]"
    if k == "dictionary" or k == "environment":
        return "[" + " ".join(f"{key}:{block_item_str(val)}" for key, val in v.data.items()) + "]"
    if k == "store":
        return "[" + " ".join(f"{key}:{block_item_str(val)}" for key, val in v.data.items()) + "]"
    if k == "event":
        return f"<event>({v.data})"
    if k == "object":
        if _object_print_hook is not None:
            hooked = _object_print_hook(v)
            if hooked is not None:
                return hooked
        return "[" + " ".join(f"{key}:{block_item_str(val)}" for key, val in v.data.items()) + "]"
    if k == "range":
        if getattr(v, "char", False):
            bounds = (f"'{chr(v.start)}'" if isinstance(v.start, int) else str(v.start),
                      f"'{chr(v.stop)}'" if isinstance(v.stop, int) else str(v.stop))
            if v.step == 1:
                return f"{bounds[0]}..{bounds[1]}"
            return f"{bounds[0]}..{bounds[1]} ({v.step})"
        if v.step == 1:
            return f"{v.start}..{v.stop}"
        # upstream spells a stepped range as `1..5 (2)`
        return f"{v.start}..{v.stop} ({v.step})"
    if k == "type":
        return ":" + v.data
    if k == "unit":
        try:
            from . import units as _units
            return _units.atoms_str(_units.parse_unit(v.data))
        except Exception:
            return v.data
    if k in ("word", "literal", "symbol", "symbolliteral", "label"):
        return v.data
    if k == "version":
        return v.data
    if k == "color":
        return color_str(v.data)
    if k == "rational":
        fr = v.data
        # mirror upstream's VRational kind split: big iff the denominator
        # or numerator is out of int64 range, or the numerator is low(int)
        # itself (it can't be negated back, so it stays big). Big
        # rationals print via GMP's mpq_get_str (plain integer when the
        # denominator is 1); normal rationals always print num/den.
        big = (fr.denominator > 2**63 - 1
               or fr.numerator > 2**63 - 1
               or fr.numerator <= -2**63)
        if big and fr.denominator == 1:
            return str(fr.numerator)
        return f"{fr.numerator}/{fr.denominator}"
    if k == "complex":
        return _complex_str(v.data)
    if k == "regex":
        return f"/{v.data}/"
    if k == "binary":
        return " ".join(f"{b:02X}" for b in v.data)
    if k == "date":
        return v.data.isoformat(timespec="seconds") if v.data else "null"
    if k == "quantity":
        return _quantity_str(v)
    if k == "function":
        if v.impl is not None:
            return "<function:builtin>"
        params = " ".join(p.data for p in v.params
                          if getattr(p, "kind", "") != "type")
        target = v.body if v.body is not None else v
        return f"<function>[{params}](0x{abs(id(target)):x})"
    if k == "path":
        return "\\".join(to_string(p) for p in v.data)
    if k == "pathliteral":
        return "'" + "\\".join(to_string(p) for p in v.data)
    if k == "errorkind":
        return v.data
    if k == "error":
        return (
            (v.data.get("message").data if isinstance(v.data.get("message"), String) else "")
        )
    # upstream `stringify` returns the bare name for attributes (the dot
    # only appears in `codify`, which pyart mirrors in codify.py)
    if k == "attribute":
        return v.data
    if k == "attributelabel":
        return v.data + ":"
    return ""


def _complex_str(c: complex) -> str:
    real = format_float(c.real)
    imag = format_float(abs(c.imag))
    sign = "+" if c.imag >= 0 else "-"
    return f"{real}{sign}{imag}i"


def strip_newlines(items: List[Value]) -> List[Value]:
    return [i for i in items if not isinstance(i, Symbol) or i.data not in ("\n",)]


def block_item_str(v: Value) -> str:
    """How a value looks when printed as an element of a block."""
    k = v.kind
    if k in ("string", "char"):
        return v.data
    if k in ("block", "inline"):
        return "[" + " ".join(block_item_str(x) for x in strip_newlines(v.data)) + "]"
    return to_string(v)


def print_str(v: Value) -> str:
    """What ``print`` writes for a single (non-block) argument."""
    if v.kind in ("block", "inline"):
        if not v.data:
            return ""
        return "".join(block_item_str(x) + " " for x in strip_newlines(v.data))
    return to_string(v)


# ---------------------------------------------------------------------------
# Truthiness
# ---------------------------------------------------------------------------
def is_truthy(v: Value) -> bool:
    """Arturo's "not false and not null" test (used by ``if``/``while``).

    Anything that is not a logical ``false``/``null`` counts as true, even
    ``0``, ``""``, an empty block or ``maybe`` - this mirrors the VM check
    ``not (kind == Null or isFalse(x))`` where the ``IsFalse`` flag only ever
    belongs to logical ``false``.
    """
    k = v.kind
    if k == "logical":
        return v.data is not False
    if k in ("null", "nothing"):
        return False
    return True


def is_true(v: Value) -> bool:
    """Upstream's ``isTrue``: is the value's ``IsTrue`` *flag* set?

    Only a :logical value carries these flags (``flags.nim``: ``LogicalF`` is
    ``{IsTrue, IsFalse, IsMaybe}``), so - unlike :func:`is_truthy` - every
    non-logical value is *not* true here, not even ``1`` or a non-empty
    string, and neither is ``maybe`` (that value only has the ``IsMaybe``
    flag).  This is the test the iterator predicates use (``select``,
    ``enumerate``, ``some?``, ``collect``, ``case``), which is why
    ``select 1..3 [x][x]`` returns nothing.
    """
    # note: `maybe` carries only the IsMaybe flag, so it is neither true
    # (`select` skips it) nor false (`filter` skips it)
    return v.kind == "logical" and v.data is True


def is_false(v: Value) -> bool:
    """Upstream's ``isFalse``: is the value's ``IsFalse`` flag set?

    Only a :logical ``false`` qualifies; ``null``, ``0``, ``""`` and an empty
    block are *not* false (``filter`` therefore keeps none of them).
    """
    return v.kind == "logical" and v.data is False

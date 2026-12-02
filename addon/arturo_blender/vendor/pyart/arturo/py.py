"""
py.py - the extension paradigm: expose Python functions as Arturo words.

One decorator turns a typed Python function into a first-class Arturo word
with honest reflection (``info.get``, ``arity``, ``symbols``) for free::

    from arturo import Interpreter, pyword

    @pyword
    def slugify(text: str) -> str:
        # convert TEXT to a url-safe slug
        import re
        return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")

    interp = Interpreter()          # picks up every pending @pyword
    interp.exec('print slugify "Hello, World!"')

Or register explicitly (optionally under another name)::

    interp.register_python(slugify)
    interp.register_python(slugify, name="to-slug")

Design rules
------------
* **positional parameters** map to Arturo's positional arguments; their count
  is the word's arity, cross-checked at decoration time
* **keyword-only parameters** map to Arturo *attributes* and must have
  defaults: ``def f(x, *, lines: bool = False)``  ->  ``f.lines`` is a flag
  attribute; ``def f(x, *, chunk: int = 8)``  ->  ``f.chunk:4`` binds 4
* a default of ``False``/``True`` gives a presence-flag attribute checked
  with ``attr_true``; any other default is a valued attribute
* **annotations** drive conversion (see :mod:`arturo.marshal`) and the
  reflection metadata: parameter kinds, attribute kinds, return type
* an unannotated parameter receives the raw :class:`arturo.values.Value`
* the first parameter may be annotated ``ev``/:class:`arturo.evaluator.Evaluator`
  to get raw evaluator access instead of an argument (escape hatch, identical
  to what the builtins in ``arturo/builtins/`` do by hand)
* ``None`` returns become ``void`` (prints nothing), matching how the
  builtins signal "no value pushed"; wrap in ``Optional[...]`` to get ``null``

Deliberate limitations (``**kwargs``, ``*args`` and positional defaults are
rejected with an explanatory error) keep the mapping unambiguous: Arturo has
no variadic positional parameters and no optional positional arguments.
"""

from __future__ import annotations

import inspect
import typing as _t
from dataclasses import dataclass, field

from . import marshal as _marshal
from . import values as V
from .evaluator import ArturoError as _ArturoError
from . import builtins as _builtins

_attr = _builtins.attr
_MISSING = _builtins.MISSING


@dataclass
class PyWordSpec:
    name: str
    positional: list = field(default_factory=list)     # inspect.Parameter, annotation kept
    keyword_only: list = field(default_factory=list)   # inspect.Parameter with .default
    ev_passthrough: bool = False
    description: str = ""
    example: list = field(default_factory=list)
    return_annotation: object = None

    @property
    def arity(self) -> int:
        return len(self.positional)


_PENDING: list = []


def _kind_name(annotation) -> str:
    """Annotation -> Arturo type name (used for reflection metadata)."""
    if annotation is None or annotation is inspect.Parameter.empty:
        return "any"
    base, args = _origin(annotation)
    table = {str: "string", int: "integer", float: "floating", bool: "logical",
             list: "block", dict: "dictionary", bytes: "binary",
             _t.Mapping: "dictionary", _t.Sequence: "block",
             V.Value: "any", type(None): "nothing"}
    if base in table:
        return table[base]
    if isinstance(base, type):
        if issubclass(base, (V.Block,)):
            return "block"
        if issubclass(base, (V.Dictionary,)):
            return "dictionary"
        if issubclass(base, V.Value):
            return "any"
    return "any"


def _origin(annotation):
    origin = _t.get_origin(annotation)
    if origin is None:
        return annotation, None
    if origin is _t.Union:
        args = list(_t.get_args(annotation))
        optional = type(None) in args
        args = [a for a in args if a is not type(None)]
        return (args[0] if len(args) == 1 else _t.Union), ("optional" if optional else args)
    return origin, _t.get_args(annotation)


def _resolve_hints(fn) -> dict:
    """``typing.get_type_hints`` with a per-parameter fallback.

    One unresolvable annotation must not poison the whole signature: fall
    back to evaluating names individually in the function's module, and keep
    unresolvable ones as strings (``ev: "Evaluator"`` is recognised either
    way, ``x: "SomeType"`` degrades to the raw-Value pass-through below)."""
    try:
        return _t.get_type_hints(fn)
    except Exception:
        import sys

        module = sys.modules.get(getattr(fn, "__module__", "") or "")
        namespace = dict(vars(module)) if module else {}
        hints = {}
        for key, value in (getattr(fn, "__annotations__", None) or {}).items():
            if isinstance(value, str):
                try:
                    hints[key] = eval(value, namespace)  # noqa: S307 - trusted module namespace
                except Exception:
                    hints[key] = value
            else:
                hints[key] = value
        return hints


def _is_ev_annotation(annotation) -> bool:
    if annotation is None:
        return False
    if isinstance(annotation, str):
        return annotation.lower() in ("evaluator", "ev", "arturoevaluator")
    return getattr(annotation, "__name__", "") == "Evaluator"


def _check_word_name(name: str) -> str:
    """Validate that ``name`` lexes as exactly one Arturo word.

    The only trustworthy check is the real lexer (``-`` is infix minus,
    ``.`` trails an attribute onto the previous word, ``:`` makes a label,
    ...), so round-trip ``name`` through the parser instead of guessing
    with a regex.
    """
    if not isinstance(name, str) or not name.strip():
        raise ValueError("pyword: the word name must be a non-empty string")
    from .parser import Parser

    try:
        items = list(Parser(name).parse().data)
    except Exception:
        raise ValueError(f"pyword: {name!r} does not lex as an Arturo word") from None
    if len(items) != 1 or items[0].kind != "word" or items[0].data != name:
        raise ValueError(
            f"pyword: {name!r} does not lex as a single Arturo word "
            "(a dotted name like 'read.json' is a word plus an attribute, "
            "and '-' is infix minus) - pick a simple word, e.g. 'tailLog' or 'tail_log'"
        )
    return name


def _split_doc(docstring: str):
    lines = (docstring or "").strip().splitlines()
    description = lines[0].strip() if lines else ""
    example_lines = [line.rstrip() for line in lines[1:]]
    while example_lines and not example_lines[0].strip():
        example_lines.pop(0)
    while example_lines and not example_lines[-1].strip():
        example_lines.pop()
    example = [line.strip() for line in example_lines] if example_lines else []
    return description, example


def build_spec(fn, name=None) -> PyWordSpec:
    """Inspect a Python callable and build its (validated) word spec."""
    if not callable(fn):
        raise TypeError("pyword expects a callable")
    signature = inspect.signature(fn)
    hints = _resolve_hints(fn)
    params = list(signature.parameters.values())

    ev_passthrough = False
    if params:
        first = params[0]
        if first.name == "ev" and _is_ev_annotation(hints.get("ev")):
            ev_passthrough = True
            params = params[1:]

    positional = [p for p in params if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    keyword_only = [p for p in params if p.kind is p.KEYWORD_ONLY]
    if any(p.kind is p.VAR_POSITIONAL for p in params):
        raise ValueError(f"pyword: {fn.__name__} uses *args; Arturo has no variadic positional "
                         "parameters - take a block parameter instead")
    if any(p.kind is p.VAR_KEYWORD for p in params):
        raise ValueError(f"pyword: {fn.__name__} uses **kwargs; declare keyword-only "
                         "parameters instead (they become Arturo attributes)")
    for p in positional:
        if p.default is not inspect.Parameter.empty:
            raise ValueError(f"pyword: positional parameter {p.name!r} of {fn.__name__} has a "
                             "default; Arturo has no optional positional arguments - "
                             "make it keyword-only (an attribute) or required")
    for p in keyword_only:
        if p.default is inspect.Parameter.empty:
            raise ValueError(f"pyword: keyword-only parameter {p.name!r} of {fn.__name__} "
                             "needs a default (attributes are always optional in Arturo)")

    # attach resolved annotations for the conversion layer
    def annotated(param):
        ann = hints.get(param.name, param.annotation)
        return param.replace(annotation=ann)

    spec = PyWordSpec(
        name=_check_word_name(name or fn.__name__),
        positional=[annotated(p) for p in positional],
        keyword_only=[annotated(p) for p in keyword_only],
        ev_passthrough=ev_passthrough,
        return_annotation=hints.get("return", signature.return_annotation),
    )
    description, example = _split_doc(fn.__doc__ or "")
    spec.description = description
    spec.example = example
    return spec


def _wrap(spec: PyWordSpec, fn):
    positional = spec.positional
    keyword_only = spec.keyword_only

    def impl(ev, args):
        if len(args) != len(positional):
            raise _ArturoError("Value Error",
                               f"Not enough parameters\nCannot perform: {spec.name}")
        values = []
        for index, param in enumerate(positional):
            annotation = None if param.annotation is inspect.Parameter.empty else param.annotation
            values.append(_marshal.from_value(args[index], annotation))
        kwargs = {}
        for param in keyword_only:
            default = param.default
            annotation = None if param.annotation is inspect.Parameter.empty else param.annotation
            val = _attr(ev, param.name, _MISSING)
            if val is _MISSING:
                kwargs[param.name] = default
                continue
            if isinstance(default, bool) and (annotation is None or annotation is bool):
                kwargs[param.name] = V.is_true(val)
            else:
                kwargs[param.name] = _marshal.from_value(val, annotation)
        try:
            if spec.ev_passthrough:
                result = fn(ev, *values, **kwargs)
            else:
                result = fn(*values, **kwargs)
        except _ArturoError:
            raise
        except KeyError as exc:
            raise _ArturoError("Key Error", str(exc).strip("'")) from None
        except IndexError as exc:
            raise _ArturoError("Index Error", str(exc)) from None
        except TypeError as exc:
            raise _ArturoError("Type Error", str(exc)) from None
        except ValueError as exc:
            raise _ArturoError("Value Error", str(exc)) from None
        except OSError as exc:
            raise _ArturoError("File Error", str(exc)) from None
        except Exception as exc:  # extension boundary: never leak a bare traceback
            raise _ArturoError("Python Error", f"{type(exc).__name__}: {exc}") from None
        return_annotation = spec.return_annotation
        if return_annotation is inspect.Signature.empty:
            return_annotation = None
        return _marshal.coerce_return(result, return_annotation)

    impl.__name__ = spec.name
    return impl


def _make_function(spec: PyWordSpec, fn) -> V.Function:
    wrapped = _wrap(spec, fn)
    function = V.Function(name=spec.name,
                          params=[V.Word(p.name) for p in spec.positional],
                          arity=spec.arity,
                          impl=wrapped,
                          attrs={p.name for p in spec.keyword_only})
    kinds = {p.name: _kind_name(p.annotation) for p in spec.positional}
    function.param_types = {name: [":" + kind] for name, kind in kinds.items()}
    _, ret_args = _origin(spec.return_annotation)
    returns = [":" + _kind_name(spec.return_annotation)]
    if ret_args == "optional" and ":null" not in returns:
        returns.append(":null")
    attr_options = []
    for param in spec.keyword_only:
        kind = _kind_name(param.annotation)
        if isinstance(param.default, bool):
            kind = "logical"
        attr_options.append({"name": param.name, "types": [":" + kind], "description": ""})
    function.doc = {
        "description": spec.description,
        "example": spec.example,
        "returns": returns,
        "options": attr_options,
    }
    function.pyword_spec = spec
    return function


def register_python(library, fn, name=None) -> V.Function:
    """Register ``fn`` as a word on ``library``; return the created Function."""
    spec = getattr(fn, "_pyword_spec", None)
    if spec is None:
        spec = build_spec(fn, name=name)
    elif name is not None and name != spec.name:
        spec = build_spec(fn, name=name)
    function = _make_function(spec, fn)
    library.register_value(function.name, function)
    return function


def register_pending(library) -> int:
    """Register every ``@pyword``-decorated function seen so far."""
    for fn in list(_PENDING):
        register_python(library, fn)
    return len(_PENDING)


def pyword(_fn=None, *, name=None):
    """Decorator: turn a typed Python function into an Arturo word."""
    def deco(fn):
        spec = build_spec(fn, name=name)
        fn._pyword_spec = spec
        _PENDING.append(fn)
        return fn

    return deco(_fn) if _fn is not None else deco


# ---------------------------------------------------------------------------
# pymeta - metadata-only annotation for raw (ev, args) implementations
# ---------------------------------------------------------------------------
def _kinds(spec):
    """Normalize a type spec (``':integer'``, ``'integer'``, ``[':a', ':b']``)
    into a list of colon-prefixed Arturo type names."""
    if spec is None:
        return []
    if isinstance(spec, str):
        if "," in spec or " " in spec:
            parts = spec.replace(",", " ").split()
            return [p if p.startswith(":") else ":" + p for p in parts]
        return [spec if spec.startswith(":") else ":" + spec]
    out = []
    for item in spec:
        out.extend(_kinds(item))
    return out


def pymeta(_fn=None, *, args=None, returns=":any", doc="",
           example=None, attrs=None, module=None):
    """Attach reflection metadata to a raw ``(ev, args)`` builtin without
    changing how it is called.

    ``args`` is a mapping ``{param: type}`` (type like ``':integer'`` or
    ``[':string', ':block']``); ``returns`` a type spec or list of them;
    ``attrs`` either a list of flag attribute names or a mapping. Passing
    ``attrs=[]`` explicitly hides every attribute of the word from ``info.get``
    (upstream docs must not leak into a port that does not implement them);
    omitting ``attrs`` keeps the caller's existing declared-attribute set.
    ``{name: ({"types": [...], "description": ...} | type-spec | str)}``;
    ``example`` a string or list of strings; ``doc`` the one-line description
    (defaults to the function's first docstring line). ``module`` optionally
    overrides the ``module:`` shown by ``info.get`` (by default it is derived
    from the implementing ``arturo.builtins`` submodule); used by the stub
    factory to record the pinned upstream module of an unimplemented word.

    This is the cheap path for words whose implementation genuinely needs the
    evaluator (control flow, factories, in-place mutation): the description
    honesty problem is solved the same way for all of them.
    """
    def deco(fn):
        description = doc or (fn.__doc__ or "").strip().splitlines()[0].strip() if (doc or fn.__doc__) else ""
        if isinstance(example, str):
            examples = [line for line in example.strip().splitlines() if line.strip()]
        else:
            examples = list(example or [])
        options = []
        declared = set()
        if isinstance(attrs, dict):
            for attr_name, spec in attrs.items():
                declared.add(attr_name)
                if isinstance(spec, dict):
                    options.append({"name": attr_name,
                                    "types": _kinds(spec.get("types", ":logical")),
                                    "description": spec.get("description", "")})
                else:
                    options.append({"name": attr_name,
                                    "types": _kinds(spec),
                                    "description": spec if isinstance(spec, str) else ""})
        elif attrs:
            for attr_name in attrs:
                declared.add(attr_name)
                options.append({"name": attr_name,
                                "types": [":logical"],
                                "description": ""})
        fn.param_types = {aname: _kinds(aspec) for aname, aspec in (args or {}).items()}
        if attrs is not None:
            fn.attrs_explicit = True
        fn.doc = {
            "description": description,
            "returns": _kinds(returns),
            "options": options,
        }
        if module:
            fn.doc["module"] = str(module)
        if examples:
            fn.doc["example"] = examples
        # picked up by builtins.install() when the library entry is created;
        # the impl function object itself is not what reflection reads
        fn._arturo_meta = {
            "attrs": declared,
            "attrs_explicit": getattr(fn, "attrs_explicit", False),
            "param_types": fn.param_types,
            "doc": fn.doc,
        }
        if declared:
            fn.attrs = declared
        return fn

    return deco(_fn) if _fn is not None else deco

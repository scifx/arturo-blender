"""
reflection.py - reflection & introspection builtins.

Port of ``src/library/Reflection.nim`` (upstream Arturo, pinned revision
``c39990de95b7bdc0b99ad58bc072bafa33b9f43f``): ``arity``, ``attr``,
``attr?``, ``attrs``, ``benchmark``, ``info``, ``inspect``, ``methods``,
``stack``, ``standalone?`` and ``symbols``.
"""
from __future__ import annotations
from ..py import pymeta

from .. import reflection as R
from .. import values as V
from . import VOID, attr, builtin, fail, impl, write_out


def _type_name(v: V.Value) -> str:
    if v.kind == "object":
        proto = getattr(v, "proto", None)
        name = getattr(proto, "data", None)
        if name:
            return name
    return v.kind


# ---------------------------------------------------------------------------
# inspect - port of upstream's ``dump`` (src/vm/values/printable.nim)
# ---------------------------------------------------------------------------
_INDENT = "    "


def _oneline(value: V.Value) -> str:
    """One-line rendering used by inspect's compact shortcut (upstream ``$``)."""
    k = value.kind
    if k in ("string", "char", "word", "literal", "label", "attribute",
             "attributelabel", "symbol", "symbolliteral"):
        text = V.to_string(value)
        return ("." + text) if k.startswith("attribute") else text
    return V.to_string(value)


def _dump_primitive(out: list, text: str, v: V.Value, compact: bool) -> None:
    out.append(text)
    if not compact:
        out.append(" :" + _kind_suffix(v))


def _kind_suffix(v: V.Value) -> str:
    if v.kind == "object":
        proto = getattr(v, "proto", None)
        return getattr(proto, "data", None) or "object"
    return v.kind


def _dump_block_start(out: list, v: V.Value, compact: bool) -> None:
    if compact:
        out.append("[")
    else:
        out.append("[ :" + _kind_suffix(v))
    out.append("\n")


def _dump_block_end(out: list, level: int, compact: bool) -> None:
    out.append(_INDENT * level + "]")


def _date_items(dt, nanosecond=None):
    """Arturo's date dump view (see ``newDate`` in upstream values/value.nim)."""
    import calendar
    if dt is None:
        return []
    offset = dt.utcoffset()
    utc = int(offset.total_seconds()) if offset is not None else 0
    if nanosecond is None:
        nanosecond = dt.microsecond * 1000
    try:
        timestamp = int(dt.timestamp())
    except (OverflowError, OSError, ValueError):
        timestamp = 0
    items = [
        ("hour", V.Integer(dt.hour)),
        ("minute", V.Integer(dt.minute)),
        ("second", V.Integer(dt.second)),
        ("nanosecond", V.Integer(nanosecond)),
        ("day", V.Integer(dt.day)),
        ("Day", V.String(calendar.day_name[dt.weekday()])),
        ("days", V.Integer(dt.timetuple().tm_yday - 1)),
        ("month", V.Integer(dt.month)),
        ("Month", V.String(calendar.month_name[dt.month])),
        ("year", V.Integer(dt.year)),
        ("utc", V.Integer(utc)),
        ("timestamp", V.Integer(timestamp)),
    ]
    return items


def _dump(value: V.Value, level: int, is_last: bool, compact: bool,
          indexed: bool, out: list, prepend: str = "", inline: bool = False,
          ev=None) -> None:
    k = value.kind
    if not inline:
        out.append(_INDENT * level)
    if prepend:
        out.append(prepend)

    if compact and not indexed and k in ("inline", "block", "dictionary", "environment", "object", "store"):
        one = _oneline(value)
        if len(one) + level * len(_INDENT) <= 60:
            out.append(one)
            if not is_last:
                out.append("\n")
            return

    if k in ("null", "logical", "integer", "floating", "complex", "rational",
             "version", "type", "char", "string", "unit", "quantity", "color",
             "regex", "error", "range"):
        text = V.to_string(value)
        _dump_primitive(out, text, value, compact)
    elif k in ("word", "literal", "label", "attribute", "attributelabel"):
        text = V.to_string(value)
        if k.startswith("attribute"):
            text = "." + text
        _dump_primitive(out, text, value, compact)
    elif k in ("symbol", "symbolliteral"):
        _dump_primitive(out, value.data, value, compact)
    elif k in ("path", "pathliteral", "pathlabel"):
        _dump_block_start(out, value, compact)
        parts = list(value.data)
        for i, child in enumerate(parts):
            _dump(child, level + 1, i == len(parts) - 1, compact, indexed, out, ev=ev)
        if parts:
            out.append("\n")
        _dump_block_end(out, level, compact)
    elif k == "binary":
        _dump_block_start(out, value, compact)
        out.append(_INDENT * (level + 1))
        for i, b in enumerate(bytes(value.data)):
            out.append(f"{b:02X} ")
            if (i + 1) % 20 == 0:
                out.append("\n" + _INDENT * (level + 1))
        out.append("\n")
        _dump_block_end(out, level, compact)
    elif k in ("inline", "block"):
        _dump_block_start(out, value, compact)
        items = list(value.data)
        for i, child in enumerate(items):
            prep = f"[{i}] " if indexed else ""
            _dump(child, level + 1, i == len(items) - 1, compact, indexed,
                  out, prepend=prep, ev=ev)
        if items:
            out.append("\n")
        _dump_block_end(out, level, compact)
    elif k in ("dictionary", "environment", "object", "store"):
        if k == "store":
            from .databases import store_loaded

            store_loaded(value, ev)
        if k == "object" and not compact:
            proto = getattr(value, "proto", None)
            tag = getattr(proto, "data", None) or "object"
            out.append("[ :" + tag + "\n")
        else:
            _dump_block_start(out, value, compact)
        items = list(value.data.items()) if hasattr(value.data, "items") else []
        if items:
            max_len = 0 if compact else max(len(str(key)) for key, _ in items) + 1
            for key, val in items:
                out.append(_INDENT * (level + 1))
                key = str(key)
                if compact:
                    out.append(key + ": ")
                else:
                    out.append((key + " ").ljust(max_len) + ": ")
                _dump(val, level + 1, False, compact, indexed, out, inline=True, ev=ev)
        _dump_block_end(out, level, compact)
    elif k == "date":
        _dump_block_start(out, value, compact)
        items = _date_items(value.data, getattr(value, "nanosecond", None))
        if items:
            max_len = 0 if compact else max(len(key) for key, _ in items) + 1
            for key, val in items:
                out.append(_INDENT * (level + 1))
                if compact:
                    out.append(key + ": ")
                else:
                    out.append((key + " ").ljust(max_len) + ": ")
                _dump(val, level + 1, False, compact, indexed, out, inline=True, ev=ev)
        _dump_block_end(out, level, compact)
    elif k == "function":
        _dump_block_start(out, value, compact)
        if getattr(value, "impl", None) is not None:
            out.append(_INDENT * (level + 1) + "(builtin)")
        else:
            params_block = V.Block(list(value.params))
            body = value.body if isinstance(value.body, (V.Block, V.Inline)) else V.Block([])
            _dump(params_block, level + 1, False, compact, indexed, out, ev=ev)
            _dump(body, level + 1, True, compact, indexed, out, ev=ev)
        out.append("\n")
        _dump_block_end(out, level, compact)
    else:
        _dump_primitive(out, V.to_string(value), value, compact)

    if not is_last:
        out.append("\n")


def _inspect_str(value: V.Value, level: int = 0, compact: bool = False,
                 indexed: bool = False, ev=None) -> str:
    out: list = []
    _dump(value, level, False, compact, indexed, out, ev=ev)
    return "".join(out)


@pymeta(args={"symbol": [":string", ":word", ":literal", ":pathliteral", ":symbolliteral"]}, returns=[":dictionary", ":nothing"],
        doc="print info for given symbol",
        example=[
            "info 'print\n\n; |--------------------------------------------------------------------------------\n; |          print  :function                                                   Io\n; |--------------------------------------------------------------------------------\n; |                 print given value to screen with newline\n; |--------------------------------------------------------------------------------\n; |          usage  print value :any\n; |\n; |        options  .lines -> print each value in block in a new line\n; |\n; |        returns  :nothing\n; |--------------------------------------------------------------------------------",
            "info '++\n\n; |--------------------------------------------------------------------------------\n; |         append  :function                                          0x107555A10\n; |          alias  ++\n; |--------------------------------------------------------------------------------\n; |                 append value to given collection\n; |--------------------------------------------------------------------------------\n; |          usage  append collection :char :string :literal :block\n; |                        value :any\n; |\n; |        returns  :string :block :nothing\n; |--------------------------------------------------------------------------------",
            "print info.get 'print\n; [name:print address:0x1028B3410 type::function module:Io args:[value:[:any]] attrs:[] returns:[:nothing] description:print given value to screen with newline example:print \"Hello world!\"          ; Hello world!]",
        ],
        attrs={"get": {"types": [":logical"], "description": "get information as dictionary"}})
@impl("info")
def _info(ev, args):
    try:
        requested, canonical, target = R.resolve_info_target(ev, args[0])
    except ValueError as exc:
        fail(str(exc), "Type Error")
    if target is None:
        fail(f"symbol not found: {requested}", "Name Error")
    metadata = R.metadata_for(canonical, requested, target)
    get_attr = attr(ev, "get", None)
    if get_attr is not None:
        return metadata
    write_out(ev, R.format_info(metadata))
    return VOID


@pymeta(args={}, returns=":dictionary",
        doc="get index of function arities",
        example=[
            "print arity\\print   ; 1",
        ],
        attrs={})
@builtin("arity", arity=0)
def _arity_table(ev, args):
    """Return the arities of all currently bound builtin and user functions."""
    out = {}
    for name in ev.ctx.library.names():
        fn = ev.ctx.library.lookup(name)
        if isinstance(fn, V.Function):
            out[name] = V.Integer(fn.arity)
    for name, value in ev.ctx.syms.items():
        if isinstance(value, V.Function):
            out[name] = V.Integer(value.arity)
    return V.Dictionary(out)


@pymeta(args={"value": [":any"]}, returns=":nothing",
        doc="print detailed structure and type information of given value",
        example=[
            "inspect 3                 ; 3 :integer\n\na: \"some text\"\ninspect a                 ; some text :string",
        ],
        attrs={"muted": {"types": [":logical"], "description": "don't use color output"}, "compact": {"types": [":logical"], "description": "omit type annotations and key alignment"}, "index": {"types": [":logical"], "description": "show [i] index prefix for block items"}})
@builtin("inspect", arity=1)
def _inspect(ev, args):
    # Arturo's inspect is an output operation and returns nothing. The muted
    # flag only controls terminal colouring; this port's printer is plain text.
    compact = attr(ev, "compact", None) is not None
    indexed = attr(ev, "index", None) is not None
    attr(ev, "muted", None)
    write_out(ev, _inspect_str(args[0], compact=compact, indexed=indexed, ev=ev))
    return VOID


@pymeta(args={"object": [":object", ":module"]}, returns=":block",
        doc="get list of methods for given object or module",
        example=[
            "define :cat [\n    init: method [nick][\n        this\\nick: join.with: \" \" @[\"Mr.\" capitalize nick]\n    ]\n\n    meow: method [][\n        print [this\\nick \":\" \"'meow!'\"]\n    ]\n]\n\nsnowflake: to :cat [\"snowflake\"]\nmethods snowflake\n; => [init meow]",
        ],
        attrs={})
@impl("methods")
def _methods(ev, args):
    """Return method names attached to a user-defined object type."""
    value = args[0]
    if not isinstance(value, V.Object):
        fail("methods expects an object", "Type Error")
    names = []
    if isinstance(value.proto, V.Type):
        spec = ev.ctx.library.lookup_type(value.proto.data) or {}
        names.extend(name for name, method in (spec.get("methods") or {}).items()
                     if isinstance(method, V.Function))
    names.extend(name for name, member in value.data.items()
                 if isinstance(member, V.Function) and name not in names)
    return V.Block([V.String(name) for name in names])


@pymeta(args={"name": [":string", ":literal"]}, returns=[":null", ":any"],
        doc="get given attribute, if it exists",
        example=[
            "multiply: function [x][\n    switch attr? \"with\" \n        -> x * attr \"with\"\n        -> 2*x \n]\n\nprint multiply 5\n; 10\n\nprint multiply.with: 6 5\n; 30",
        ],
        attrs={})
@impl("attr")
def _attr_builtin(ev, args):
    name = args[0]
    key = name.data if isinstance(name, (V.Literal, V.Word)) else V.to_string(name)
    value = ev.ctx.pop_attr(key, V.NULL)
    return value


@pymeta(args={}, returns=":dictionary",
        doc="get dictionary of set attributes",
        example=[
            "greet: function [x][\n    print [\"Hello\" x \"!\"]\n    print attrs\n]\n\ngreet.later \"John\"\n\n; Hello John!\n; [\n;    later:    true\n; ]",
        ],
        attrs={})
@impl("attrs")
def _attrs(ev, args):
    result = V.Dictionary({})
    for name, value in ev.ctx.attrs.items():
        result.data[name] = value
    ev.ctx.attrs = {}
    return result


@pymeta(args={"name": [":string", ":literal"]}, returns=":logical",
        doc="check if given attribute exists",
        example=[
            "greet: function [x][\n    switch attr? 'later\n      -> ~\"|x| I'm afraid, I'll greet you later\"\n      -> ~\"Hello, |x|!\"\n]\n\ngreet \"John\"\n; => Hello, John!\n\ngreet.later \"John\"\n; => John I'm afraid, I'll greet you later!\n\n; Have in mind that `attr?` won't pop your attribute's stack\n\ngreet \"Joe\"\n; => Joe I'm afraid, I'll greet you later!",
        ],
        attrs={})
@impl("attr?")
def _attr_q(ev, args):
    name = args[0]
    key = name.data if isinstance(name, (V.Literal, V.Word)) else V.to_string(name)
    # Unlike attr, the predicate is observational: checking must not consume
    # the pending attribute, so subsequent attr/attrs calls can still read it.
    return V.Logical(ev.ctx.has_attr(key))


@pymeta(args={}, returns=":dictionary",
        doc="get currently defined symbols",
        example=[
            "a: 2\nb: \"hello\"\n\nprint symbols\n\n; [\n;    a: 2\n;    b: \"hello\"\n;_]",
        ],
        attrs={})
@builtin("symbols", arity=0)
def _symbols(ev, args):
    # Arturo's symbol table includes callable library entries as well as local
    # bindings, but hides internal/uppercase names from this user-facing view.
    # upstream filters on `k[0] != toUpperAscii(k[0])`, i.e. ASCII a-z only
    result = V.Dictionary({})
    for name in ev.ctx.library.names():
        if name and name[0].isascii() and name[0].islower():
            value = ev.ctx.library.lookup(name)
            if value is not None:
                result.data[name] = value
    for name, value in ev.ctx.syms.items():
        if name and name[0].isascii() and name[0].islower():
            result.data[name] = value
    return result


@pymeta(args={}, returns=":dictionary",
        doc="get current stack",
        example=[
            "1 2 3 \"done\"\n\nprint stack\n; 1 2 3 done",
        ],
        attrs={})
@impl("stack")
def _stack(ev, args):
    return V.Block(list(ev.ctx.value_stack))


@pymeta(args={"action": [":block", ":bytecode"]}, returns=[":floating", ":nothing"],
        doc="benchmark given code",
        example=[
            "benchmark [ \n    ; some process that takes some time\n    loop 1..10000 => prime? \n]\n\n; [benchmark] time: 0.065s",
            "benchmark.get [\n    loop 1..10000 => prime?\n]\n; => 0.3237628936767578",
        ],
        attrs={"get": {"types": [":logical"], "description": "get benchmark time"}})
@impl("benchmark")
def _benchmark(ev, args):
    import time

    get_mode = ev.ctx.has_attr("get")
    ev.ctx.pop_attr("get", None)
    started = time.perf_counter_ns()
    ev.do_block_unscoped(args[0])
    elapsed_ms = (time.perf_counter_ns() - started) / 1_000_000
    if get_mode:
        return V.Quantity(V.Floating(elapsed_ms), "ms")
    write_out(ev, f"[benchmark] time: {elapsed_ms:.3f}ms\n")
    return VOID


@pymeta(args={}, returns=":logical",
        doc="checks if current script runs from the command-line",
        example=[
            "doSomething: function [x][\n    print [\"I'm doing something with\" x]\n]\n\nif standalone? [\n    print \"It's running from command line and not included.\"\n    print \"Nothing to do!\"\n]",
        ],
        attrs={})
@builtin("standalone?", arity=0)
def _standalone(ev, args):
    return V.Logical(getattr(ev.ctx, "standalone", True))

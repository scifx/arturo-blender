"""
core.py - arithmetic, comparison, logic, control flow, I/O and types.

This is the heart of the standard library: everything the examples corpus
uses on almost every line.
"""
from __future__ import annotations

import math
import re as _re
from fractions import Fraction
from typing import Dict, List

from .. import values as V
from .. import reflection as R
from ..py import pymeta, pyword
from ..evaluator import ArturoError, BreakSignal, ContinueSignal, ReturnSignal
from . import *
from . import inplace, is_plain_num
from . import (MISSING, VOID, attr, attr_present, attr_true, builtin,
               collection_size, compare,
               fail, impl, is_num, num_result, print_value, seq_of, to_float,
               to_int, to_number, write_out)


# ---------------------------------------------------------------------------
# Arithmetic
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Logic
# ---------------------------------------------------------------------------


@pymeta(args={"value": [":any"], "alternative": [":any"]}, returns=":any",
        doc="if first value is null or false, return second value; otherwise return the first one",
        example=[
            "; Note that 'attr returns null if it has no attribute          \nprint coalesce attr \"myAttr\" \"attr not found\"\nprint (attr \"myAttr\") ?? \"attr not found\"\n\nprint (myData) ?? defaultData",
        ],
        attrs={})
@impl("coalesce")
def _coalesce(ev, args):
    a, b = args
    if a.kind in ("null", "void") or (a.kind == "logical" and a.data is False):
        return b
    return a


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


@pyword(name="newline")
def newline(ev: "Evaluator") -> None:
    """print a newline"""
    write_out(ev, "\n")


# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------


#: opcode names produced by the encoder, for ``:bytecode`` mistakes
def _to_bytecode(ev, value: V.Value) -> V.Value:
    """``to :bytecode [..]`` -> compile the block to a translation.

    Upstream (``helpers/conversion.nim``) evaluates the block through
    ``doEval`` and wraps the resulting Translation: a constant pool plus the
    instruction stream.  A dictionary carrying ``data``/``code`` round-trips.
    """
    from ..bytecode import compile_block

    if value.kind == "bytecode":
        return value
    if value.kind in ("block", "inline"):
        tree = ev._tree_for(value)
        consts, code = compile_block(tree)
        return V.Bytecode(consts, code)
    if value.kind in ("dictionary", "object"):
        data = value.data
        if "data" in data and "code" in data:
            items = data["data"]
            raw = data["code"]
            constants = list(items.data) if isinstance(items, V.Block) else []
            stream = bytes(int(x.data) for x in raw.data) if isinstance(raw, V.Block) else b""
            return V.Bytecode(constants, stream)
    raise ArturoError(
        "Conversion Error",
        "Got value:\n    " + _conversion_preview(value)
        + "\n\nConversion to given type is not supported:\n    :bytecode")


def convert(ev, name: str, value: V.Value) -> V.Value:
    return _convert_one(ev, name, value)


def convert_elementwise(ev, types: V.Block, value: V.Value) -> V.Value:
    """`to [:char] "abc"` - convert every element to the given type."""
    names = [t.data if isinstance(t, V.Type) else V.to_string(t) for t in types.data]
    # attributes (e.g. `.format`) apply to every element, not just the first
    saved_attrs = dict(ev.ctx.attrs)

    def _conv(name, item):
        ev.ctx.attrs = {k: v for k, v in saved_attrs.items() if k == "format"}
        return convert(ev, name, item)

    def _restore():
        ev.ctx.attrs = {k: v for k, v in saved_attrs.items() if k != "format"}

    if value.kind in ("block", "inline"):
        out = []
        try:
            for i, item in enumerate(value.data):
                out.append(_conv(names[min(i, len(names) - 1)], item))
        finally:
            _restore()
        return V.Block(out)
    if len(names) == 1:
        name = names[0]
        if value.kind in ("string", "range", "dictionary"):
            items = seq_of(value)
            try:
                return V.Block([_conv(name, x) for x in items])
            finally:
                _restore()
        return convert(ev, name, value)
    return convert(ev, names[0], value)


def require_block_size(items, expected: int) -> None:
    """upstream ``requireBlockSize``: a conversion block must have N elements."""
    if len(items) != expected:
        fail(f"Incompatible block size: {len(items)}\nExpected: {expected}")


def require_numeric_element(item: V.Value) -> None:
    """upstream ``requireValue``: block conversion elements must be numbers."""
    if item.kind not in ("integer", "floating"):
        fail(f"Incompatible value inside block parameter: {V.to_string(item)}")


def _conversion_preview(value: V.Value) -> str:
    """`<value> :<type>`, the way upstream spells the offending value."""
    return f"{V.to_string(value)} :{value.kind}"


def _conversion_failed(value: V.Value, name: str, hint: str = ""):
    err = ArturoError(
        "Conversion Error",
        "Got value:\n    " + _conversion_preview(value)
        + "\n\nFailed while trying to convert to:\n    :" + name.lower())
    err.hint = hint
    return err


def _convert_one(ev, name: str, value: V.Value) -> V.Value:
    from .types import _build_object

    if value.kind == "error" and name.lower() in ("string", "literal"):
        # upstream conversion.nim: converting an error yields its kind label
        return V.String(V.to_string(value.data["kind"]))
    if name == "string":
        fmt = attr(ev, "format", None)
        if fmt is not None and value.kind == "complex":
            pattern = fmt.data
            if not pattern.startswith("%"):
                pattern = "%" + pattern
            re_part = pattern % value.data.real
            im_part = pattern % abs(value.data.imag)
            sign = "+" if value.data.imag >= 0 else "-"
            return V.String(f"{re_part}{sign}{im_part}i")
        if fmt is not None and value.kind == "date":
            from .. import nimtime

            return V.String(nimtime.format(value.data, fmt.data))
        if fmt is not None and is_num(value):
            pattern = fmt.data
            if "%" not in pattern and _re.match(
                    r"^[-+ 0#]*\d*(\.\d+)?[dxXobfeEgGsc]$", pattern):
                pattern = "%" + pattern
            try:
                number = to_number(value)
                bare = pattern[1:] if pattern.startswith("%") else pattern
                if bare in ("b", "o", "x", "X", "d", "i") and "." not in bare:
                    if bare == "b":
                        return V.String(format(int(number), "b"))
                    if bare == "o":
                        return V.String(format(int(number), "o"))
                    if bare == "x":
                        return V.String(format(int(number), "x"))
                    if bare == "X":
                        return V.String(format(int(number), "X"))
                    return V.String(format(int(number), "d"))
                if pattern.endswith(("d", "i", "x", "X", "o", "b")):
                    return V.String(pattern % int(number))
                return V.String(pattern % number)
            except (ValueError, TypeError):
                pass
        if value.kind in ("block", "inline"):
            # ``to :string [1 2 3]`` keeps the brackets ("[1 2 3]")
            return V.String(V.block_item_str(value))
        if value.kind == "binary":
            # upstream takes the raw bytes as-is (Nim strings are byte
            # sequences), i.e. ``to :string`` of a binary decodes UTF-8
            return V.String(bytes(value.data).decode("utf-8", errors="replace"))
        return V.String(V.to_string(value))
    if name == "integer":
        if value.kind == "string":
            text = value.data.strip()
            base = attr(ev, "base", None)
            digits = attr(ev, "digits", None)
            try:
                if base is not None:
                    return V.Integer(int(text, to_int(base)))
                if text.lower().startswith("0x"):
                    return V.Integer(int(text, 16))
                return V.Integer(int(float(text)) if ("." in text or "e" in text.lower()) else int(text))
            except ValueError:
                fail(f"cannot convert to integer: {text!r}", "Conversion Error")
        if value.kind == "char":
            return V.Integer(ord(value.data))
        if value.kind == "logical":
            return V.Integer(1 if value.data is True else 0)
        return V.Integer(to_int(value))
    if name == "floating":
        if value.kind == "string":
            try:
                return V.Floating(float(value.data.strip()))
            except ValueError:
                fail(f"cannot convert to floating: {value.data!r}", "Conversion Error")
        return V.Floating(to_float(value))
    if name == "rational":
        if value.kind == "string":
            text = value.data.strip()
            if "/" in text:
                a, b = text.split("/", 1)
                return V.Rational(int(a), int(b))
            return V.Rational(Fraction(text))
        if value.kind == "rational":
            return value
        if value.kind in ("block", "inline"):
            # upstream conversion.nim: exactly two elements, both numeric
            items = value.data
            require_block_size(items, 2)
            for item in items:
                require_numeric_element(item)
            return V.Rational(to_int(items[0]), to_int(items[1]))
        if value.kind in ("integer", "floating", "rational"):
            return V.Rational(Fraction(to_number(value)).limit_denominator(10**9))
        fail(f"cannot convert {value.kind} to rational", "Conversion Error")
    if name == "logical":
        if value.kind == "string":
            # upstream: only the three literal spellings convert
            text = value.data.strip()
            if text == "true":
                return V.TRUE
            if text == "false":
                return V.FALSE
            if text == "maybe":
                return V.Logical("maybe")
            raise _conversion_failed(
                value, name,
                "Make sure the passed string contains one of the\n"
                "supported values: `true`, `false`, or `maybe`.")
        return V.Logical(V.is_true(value))
    if name == "complex":
        if value.kind == "complex":
            return value
        if is_num(value):
            return V.Complex(complex(to_number(value), 0))
        if value.kind in ("block", "inline"):
            # upstream conversion.nim: exactly two elements, both numeric
            items = value.data
            require_block_size(items, 2)
            for item in items:
                require_numeric_element(item)
            return V.Complex(complex(to_number(items[0]), to_number(items[1])))
        fail("cannot convert to :complex", "Conversion Error")
    if name == "char":
        if value.kind == "integer":
            return V.Char(chr(value.data))
        return V.Char(V.to_string(value)[:1])
    if name == "block":
        if value.kind == "string":
            from ..parser import Parser

            return V.Block(Parser(value.data).parse())
        return V.Block(seq_of(value) if value.kind not in ("null", "void") else [])
    if name == "inline":
        return V.Inline(seq_of(value))
    if name == "dictionary":
        if value.kind == "dictionary":
            return value
        if value.kind == "store":
            from .databases import store_loaded

            store_loaded(value, ev)
            return V.Dictionary(dict(value.data))
        if value.kind == "object":
            return V.Dictionary(dict(value.data))
        if value.kind in ("block", "inline"):
            items = value.data
            out = {}
            i = 0
            while i < len(items):
                key = items[i]
                if isinstance(key, V.Label):
                    name = key.data
                elif isinstance(key, (V.Literal, V.Word, V.String)):
                    name = key.data
                else:
                    name = V.to_string(key)
                out[name] = items[i + 1] if i + 1 < len(items) else V.NULL
                i += 2
            return V.Dictionary(out)
        return V.Dictionary({})
    if name == "range":
        if value.kind == "range":
            return value
        if value.kind == "integer":
            return V.Range(1, value.data, 1)
        items = seq_of(value)
        return V.Range(to_int(items[0]), to_int(items[-1]), 1)
    if name == "word":
        return V.Word(V.to_string(value))
    if name == "literal":
        return V.Literal(V.to_string(value))
    if name == "label":
        return V.Label(V.to_string(value))
    if name == "binary":
        if value.kind == "string":
            data = value.data
            if attr_true(ev, "hex"):
                try:
                    return V.Binary(bytes.fromhex(data))
                except ValueError:
                    fail("cannot convert to binary", "Conversion Error")
            encoding = attr(ev, "encoding", None)
            enc = encoding.data if isinstance(encoding, V.String) else "utf-8"
            return V.Binary(data.encode(enc))
        if value.kind == "integer":
            # upstream (numberToBinary): minimal big-endian bytes
            return V.Binary(int_to_binary(value.data))
        if value.kind == "floating":
            import struct

            # upstream: a :floating is always 8 bytes (IEEE-754, big-endian)
            return V.Binary(struct.pack(">d", float(value.data)))
        if value.kind == "block":
            return V.Binary(bytes(to_int(x) for x in value.data))
        return V.Binary(bytes(value.data))
    if name == "date":
        import datetime

        from .. import nimtime

        fmt = attr(ev, "format", None)
        if value.kind == "date":
            return value
        if value.kind == "string":
            try:
                return V.Date(nimtime.parse(value.data, fmt.data if fmt else None))
            except (ValueError, TypeError):
                fail("cannot parse date", "Conversion Error")
        if value.kind == "integer":
            return V.Date(datetime.datetime.fromtimestamp(value.data))
        if fmt is not None:
            try:
                return V.Date(nimtime.parse(V.to_string(value), fmt.data))
            except ValueError:
                fail("cannot parse date", "Conversion Error")
        # upstream only converts strings and integers: anything else is an
        # unsupported conversion (a bare float used to reach the Date writer)
        raise ArturoError(
            "Conversion Error",
            "Got value:\n    " + _conversion_preview(value)
            + "\n\nConversion to given type is not supported:\n    :date")
    if name == "quantity":
        unit = attr(ev, "unit", None)
        if value.kind == "block" and len(value.data) >= 2:
            return V.Quantity(value.data[0], V.to_string(value.data[1]))
        if unit is not None:
            return V.Quantity(value, unit.data)
        return V.Quantity(value, "")
    if name == "regex":
        return V.Regex(V.to_string(value))
    if name == "version":
        return V.Version(V.to_string(value))
    if name == "color":
        return V.Color(V.to_string(value))
    if name == "function":
        return value
    if name.lower() == "errorkind":
        if value.kind in ("errorkind", "error"):
            return value if value.kind == "errorkind" else value.data["kind"]
        return V.ErrorKind(V.to_string(value))

    if name == "bytecode":
        return _to_bytecode(ev, value)
    if name == "string":
        return V.String(V.to_string(value))
    spec = ev.ctx.library.lookup_type(name)
    if spec is not None:
        return _build_object(ev, name, spec, value)
    raise ArturoError(
        "Conversion Error",
        "Got value:\n    " + _conversion_preview(value)
        + "\n\nConversion to given type is not supported:\n    :" + name.lower())


# --- reflection / code generation -------------------------------------------
@pymeta(args={"value": [":any"]}, returns=":string",
        doc="convert given value to Arturo code",
        example=[
            "example: \"Hello, world\"\nexample                 ; => Hello, world\nexpress example         ; => \"Hello, world\"",
            "d: #[name: \"John\"]\nd\\surname: \"Doe\"\n\nexpress d\n; => #[name: \"John\" surname: \"Doe\" ]",
            "express.pretty #[name: \"John\" surname: \"Doe\"]\n; => #[\n;         name: \"John\"\n;         surname: \"Doe\"\n; ]",
        ],
        attrs={"pretty": {"types": [":logical"], "description": "prettify generated code"}, "unwrapped": {"types": [":logical"], "description": "omit external block notation"}, "safe": {"types": [":logical"], "description": "use safe strings"}})
@builtin("express", arity=1)
def _express(ev, args):
    """`express x` - render a value as Arturo source code."""
    from ..codify import codify

    return V.String(codify(args[0],
                           pretty=attr_true(ev, "pretty"),
                           unwrapped=attr_true(ev, "unwrapped"),
                           safe_strings=attr_true(ev, "safe"),
                           library=ev.ctx.library))


# --- stack / reflection helpers -------------------------------------------
@pymeta(args={"value": [":any"]}, returns=":nothing",
        doc="discard given value, without pushing it onto the stack",
        example=[
            "validInteger?: function [str][\n    not? throws? [\n        discard to :integer str\n        ; we don't really need the value here -\n        ; we just want to see if the operation throws an error\n    ]\n]\n\nprint validInteger? \"123\"\n; true",
        ],
        attrs={})
@builtin("discard", arity=1)
def _discard(ev, args):
    """`discard x` - evaluate x for its side effects, push nothing (Core)."""
    return V.VOID


@pymeta(args={"value": [":any"]}, returns=":any",
        doc="duplicate the top of the stack and convert non-returning call to a do-return call",
        example=[
            "; a label normally consumes its inputs\n; and returns nothing\n\n; using dup before a call, the non-returning function\n; becomes a returning one\n\na: b: <= 3\n\nprint a         ; 3\nprint b         ; 3",
        ],
        attrs={})
@builtin("dup", arity=1)
def _dup(ev, args):
    """Duplicate the given value (and make non-returning calls return)."""
    return args[0]


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .external .expect
@pymeta(args={"function": [":string", ":word", ":literal", ":pathliteral", ":function", ":method"], "params": [":block"]}, returns=":any",
        doc="call function with given list of parameters",
        example=[
            "multiply: function [x y][\n    x * y\n]\n\ncall 'multiply [3 5]          ; => 15",
            "call $[x][x+2] [5]            ; 7",
            "; Calling external (C code) functions\n\n; compile with:\n; clang -c -w mylib.c\n; clang -shared -o libmylib.dylib mylib.o\n; \n; NOTE:\n; * If you're using GCC, just replace `clang` by `gcc`\n; * If you're not on MacOS, replace your `dylib` by the right extension\n;   normally they can be `.so` or `.dll` in other Operational Systems.\n\n; #include <stdio.h>\n;\n; void sayHello(char* name){\n;    printf(\"Hello %s!\\n\", name);\n; }\n;\n; int doubleNum(int num){\n;    return num * 2;\n;}\n\n; call an external function directly\ncall.external: \"mylib\" 'sayHello [\"John\"]\n\n; map an external function to a native one\ndoubleNum: function [num][\n    ensure -> integer? num\n    call .external: \"mylib\"\n        .expect:   :integer\n        'doubleNum @[num]\n]\n\nloop 1..3 'x [\n    print [\"The double of\" x \"is\" doubleNum x]\n]",
        ],
        attrs=[])
@builtin("call", arity=2)
def _call(ev, args):
    target, params = args
    if isinstance(target, V.Literal):
        fn = ev.ctx.get(target.data)
    elif isinstance(target, (V.Word, V.String)):
        fn = ev.ctx.get(V.to_string(target))
    else:
        fn = target
    if not isinstance(fn, V.Function):
        fail(f"function not found: {V.to_string(target)}", "Name Error")
    items = list(params.data) if isinstance(params, V.Block) else [params]
    return ev.call(fn, items, name=fn.name)


def _eval_conditions(ev, block) -> List[V.Value]:
    """Evaluate a block of conditions (block items are executed)."""
    out: List[V.Value] = []
    items = block.data if isinstance(block, V.Block) else [block]
    for item in items:
        if isinstance(item, V.Block):
            out.append(ev.do_block(item))
        else:
            out.append(item)
    return out


def _single_expr(value, ev):
    return value


# ---------------------------------------------------------------------------
# Predicates
# ---------------------------------------------------------------------------


@pyword(name="maybe?")
def maybe_q(x: V.Value) -> bool:
    """check whether VALUE is the logical `maybe`"""
    return x.kind == "logical" and x.data == "maybe"


@pymeta(args={"symbol": [":string", ":literal"]}, returns=":logical",
        doc="check if given variable is defined",
        example=[
            "boom: 12\nprint set? 'boom          ; true\n\nprint set? 'zoom          ; false",
        ],
        attrs={})
@impl("set?")
def _set_q(ev, args):
    value = args[0]
    name = value.data if isinstance(value, (V.Literal, V.String, V.Word)) else V.to_string(value)
    return V.Logical(ev.ctx.has(name))


# ---------------------------------------------------------------------------
# Control flow
# ---------------------------------------------------------------------------
def _condition_value(ev, cond):
    if isinstance(cond, V.Block):
        ctx = ev.ctx
        saved = ctx.no_push
        ctx.no_push = True
        try:
            return ev.do_block(cond)
        except (BreakSignal, ContinueSignal):
            raise
        finally:
            ctx.no_push = saved
    return cond


@pymeta(args={"condition": [":any"], "action": [":block", ":bytecode"]}, returns=":nothing",
        doc="perform action, if given condition is not false or null",
        example=[
            "x: 2\n\nif x=2 -> print \"yes, that's right!\"\n; yes, that's right!",
        ],
        attrs={})
@impl("if")
def _if(ev, args):
    cond, body = args[0], args[1]
    value = _condition_value(ev, cond)
    if V.is_truthy(value):
        return ev.do_block(body) if isinstance(body, V.Block) else body
    return VOID


# --- Arturo 0.9 style `if?` / `else` -------------------------------------
@pyword(name="if?")
def if_q(ev: "Evaluator", cond: V.Value, body: V.Value) -> V.Value:
    """`if?` runs the action *and* pushes the condition result (0.9 syntax)."""
    truth = V.is_truthy(_condition_value(ev, cond))
    if truth:
        ev.do_block(body) if isinstance(body, V.Block) else body
    return V.Logical(truth)


@pyword(name="unless?")
def unless_q(ev: "Evaluator", cond: V.Value, body: V.Value) -> V.Value:
    """`unless?` runs the action when the condition is falsy, pushing the (negated) result"""
    truth = not V.is_truthy(_condition_value(ev, cond))
    if truth:
        ev.do_block(body) if isinstance(body, V.Block) else body
    return V.Logical(truth)


@pyword(name="else")
def else_w(ev: "Evaluator", body: V.Value) -> V.Value:
    """run the block when the previous statement's value is false/null"""
    previous = ev.ctx.prev_pushed
    if previous is None or not V.is_truthy(previous):
        return ev.do_block(body)
    return VOID


@pyword(name="switch?")
def switch_q(ev: "Evaluator", cond: V.Value, then_branch: V.Value, else_branch: V.Value) -> V.Value:
    """evaluate THEN or ELSE branch by condition, pushing the condition result when the branch yields void"""
    truth = V.is_truthy(_condition_value(ev, cond))
    branch = then_branch if truth else else_branch
    result = ev.do_block(branch) if isinstance(branch, V.Block) else branch
    return result if result is not V.VOID else V.Logical(truth)


@pymeta(args={"condition": [":any"], "action": [":block", ":bytecode"]}, returns=":nothing",
        doc="perform action, if given condition is false or null",
        example=[
            "x: 2\n\nunless x=1 -> print \"yep, x is not 1!\"\n; yep, x is not 1!",
        ],
        attrs={})
@impl("unless")
def _unless(ev, args):
    cond, body = args[0], args[1]
    value = _condition_value(ev, cond)
    if not V.is_truthy(value):
        return ev.do_block(body) if isinstance(body, V.Block) else body
    return VOID


@pymeta(args={"condition": [":any"], "action": [":block"], "alternative": [":block"]}, returns=":any",
        doc="if condition is not false or null perform given action, otherwise perform alternative action",
        example=[
            "x: 2\n\nswitch x=2 -> print \"yes, that's right!\"\n           -> print \"nope, that's not right!\"\n; yes, that's right!",
        ],
        attrs={})
@impl("switch")
def _switch(ev, args):
    cond, then_branch, else_branch = args[0], args[1], args[2]
    value = _condition_value(ev, cond)
    branch = then_branch if V.is_truthy(value) else else_branch
    if isinstance(branch, V.Block):
        return ev.do_block(branch)
    return branch


def _loop_plan(ev, cond, body, until: bool):
    """Compiled ``while``/``until`` plan, or ``None`` when not applicable."""
    if not isinstance(cond, V.Block) or not isinstance(body, V.Block):
        return None
    if ev.ctx.collectors:
        return None
    if getattr(cond, "captured", None) is not None or getattr(body, "captured", None) is not None:
        return None
    return ev.ast_module.while_plan(ev._tree_for(cond), ev._tree_for(body), until,
                                    ev._tree_for)


@pymeta(args={"condition": [":null", ":block", ":bytecode"], "action": [":block", ":bytecode"]}, returns=":nothing",
        doc="execute action while the given condition is is not false or null",
        example=[
            "i: 0 \nwhile [i<10][\n    print [\"i =>\" i] \n    i: i + 1\n]\n\n; i => 0 \n; i => 1 \n; i => 2 \n; i => 3 \n; i => 4 \n; i => 5 \n; i => 6 \n; i => 7 \n; i => 8 \n; i => 9 \n\nwhile ø [\n    print \"something\"   ; infinitely\n]",
        ],
        attrs={})
@impl("while")
def _while(ev, args):
    cond, body = args[0], args[1]
    from ..evaluator import BreakSignal, ContinueSignal

    plan = _loop_plan(ev, cond, body, False)
    if plan is not None:
        return plan(ev)

    result: V.Value = V.NULL
    count = 0
    always = isinstance(cond, V.Block) is False and cond.kind == "null"
    while True:
        if not always:
            value = _condition_value(ev, cond)
            if not V.is_truthy(value):
                break
        count += 1
        if count > 5_000_000:
            fail("loop limit exceeded")
        try:
            result = ev.do_block_unscoped(body)
        except BreakSignal:
            break
        except ContinueSignal:
            continue
    return result


@pymeta(args={"action": [":block", ":bytecode"], "condition": [":block", ":bytecode"]}, returns=":nothing",
        doc="execute action until the given condition is not false or null",
        example=[
            "i: 0 \nuntil [\n    print [\"i =>\" i] \n    i: i + 1\n][i = 10]\n\n; i => 0 \n; i => 1 \n; i => 2 \n; i => 3 \n; i => 4 \n; i => 5 \n; i => 6 \n; i => 7 \n; i => 8 \n; i => 9",
        ],
        attrs={})
@impl("until")
def _until(ev, args):
    # Arturo's ``until`` takes the *action* first, then the condition
    body, cond = args[0], args[1]
    from ..evaluator import BreakSignal, ContinueSignal

    plan = _loop_plan(ev, cond, body, True)
    if plan is not None:
        return plan(ev)

    result: V.Value = V.NULL
    while True:
        try:
            result = ev.do_block_unscoped(body)
        except BreakSignal:
            break
        except ContinueSignal:
            pass
        if V.is_truthy(_condition_value(ev, cond)):
            break
    return result


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .async .isolated .lazy .as .timeout
@pymeta(args={"code": [":string", ":block", ":bytecode", ":task"]}, returns=[":task", ":any"],
        doc="evaluate and execute given code",
        example=[
            "do \"print 123\"                ; 123",
            "do [\n    x: 3\n    print [\"x =>\" x]          ; x => 3\n]",
            "print do \"https://raw.githubusercontent.com/arturo-lang/arturo/master/examples/projecteuler/euler1.art\"\n; 233168",
            "do.times: 3 [\n    print \"Hello!\"\n]\n; Hello!\n; Hello!\n; Hello!",
            "; Importing modules\n\n; let's say you have a 'module.art' with  this code:\n;\n; pi: 3.14\n;\n; hello: $[name :string] [\n;    print [\"Hello\" name]\n;]\n\ndo relative \"module.art\"\n\nprint pi\n; 3.14\n\ndo [\n    hello \"John Doe\"\n    ; Hello John Doe\n]\n\n; Note: always use imported functions inside a 'do block\n; since they need to be evaluated beforehand.\n; On the other hand, simple variables can be used without\n; issues, as 'pi in this example",
            "; concurrent evaluation, returns a `:task`\nx: 10\nt: do.async [ x + 32 ]\nprint wait t                  ; 42",
            "; ⚠ closure capture is shallow-copy: writes do NOT leak back\nu: 1\nwait do.async [ u: 99 ]\nprint u                       ; 1",
            "; subprocess flavor: fresh VM, no closure capture\nt: do.async.isolated [ print \"fresh VM\" ]\nwait t",
        ],
        attrs={"times": {"types": [":integer"], "description": "repeat block execution given number of times"}})
@impl("do")
def _do(ev, args):
    value = args[0]
    times = attr(ev, "times", None)
    count = 1
    if times is not None:
        if not isinstance(times, V.Integer):
            fail("'times' attribute must be an integer", "Type Error")
        count = max(0, times.data)

    if value.kind in ("string", "path"):
        text = V.to_string(value)
        import os
        from ._http import is_url, fetch_text

        if is_url(text):
            try:
                source = fetch_text(text)
            except Exception as exc:
                raise ArturoError("File Error", f"cannot fetch {text}: {exc}")
            from ..parser import Parser

            ev.ctx.path.append(text)
            saved_standalone = getattr(ev.ctx, "standalone", True)
            ev.ctx.standalone = False
            try:
                block = V.Block(Parser(source).parse())
                result = V.NULL
                for _ in range(count):
                    result = ev.do_block_unscoped(block)
                return result
            finally:
                ev.ctx.standalone = saved_standalone
                ev.ctx.path.pop()

        if os.path.isfile(text) and not text.count("\n"):
            from ..parser import Parser

            with open(text, encoding="utf-8", errors="replace") as fh:
                source = fh.read()
            ev.ctx.path.append(text)
            saved_standalone = ev.ctx.standalone
            ev.ctx.standalone = False
            try:
                block = V.Block(Parser(source).parse())
                result = V.NULL
                for _ in range(count):
                    result = ev.do_block_unscoped(block)
                return result
            finally:
                ev.ctx.standalone = saved_standalone
                ev.ctx.path.pop()
        from ..parser import Parser

        value = V.Block(Parser(text).parse())

    result = V.NULL
    for _ in range(count):
        result = ev.do_block_unscoped(value)
    return result


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .data
@pymeta(args={"code": [":string", ":block"]}, returns=":any",
        doc="parse given string as an Arturo value",
        example=[
            "parse \"123\"         ; 123 (:integer)\nparse \"3.14\"        ; 3.14 (:floating)\nparse \"true\"        ; true (:logical)\nparse \"[1 2 3]\"     ; [1 2 3] (:block)",
        ],
        attrs=[])
@impl("parse")
def _parse(ev, args):
    # upstream Core.nim ``parse``: parse the given string as Arturo code and
    # return the first top-level value of the parsed block. When the string
    # names an existing file, the file is read instead. Undeclared attributes
    # (like ``.json``) are ignored - matching the reference binary.
    target = args[0]
    if target.kind == "string":
        text = target.data
        import os

        if os.path.isfile(text) and not text.count("\n"):
            with open(text, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        from ..parser import parse as _parse_source

        tree = _parse_source(text)
        if tree.data:
            return tree.data[0]
        return V.NULL
    return target


@pymeta(args={"value": [":any"]}, returns=":nothing",
        doc="return given value from current function",
        example=[
            "f: function [x][ \n    loop 1..x 'y [ \n        if y=5 [ return y*2 ] \n    ] \n    return x*2\n]\n\nprint f 3         ; 6\nprint f 6         ; 10",
        ],
        attrs={})
@impl("return")
def _return(ev, args):
    value = args[0] if args else V.NULL
    # reference VM: `return X` leaves X on the shared stack (verified: after
    # `f` with body [return 42], `unstack 1` yields 42)
    ev.ctx.value_stack.append(value)
    raise ReturnSignal(value)


@pymeta(args={}, returns=":nothing",
        doc="break out of current block or loop",
        example=[
            "loop 1..5 'x [\n    print [\"x:\" x]\n    if x=3 -> break\n    print \"after check\"\n]\nprint \"after loop\"\n\n; x: 1\n; after check\n; x: 2\n; after check\n; x: 3\n; after loop",
        ],
        attrs={})
@impl("break")
def _break(ev, args):
    raise BreakSignal()


@pymeta(args={}, returns=":nothing",
        doc="immediately continue with next iteration",
        example=[
            "loop 1..5 'x [\n    print [\"x:\" x]\n    if x=3 -> continue\n    print \"after check\"\n]\nprint \"after loop\"\n\n; x: 1 \n; after check\n; x: 2 \n; after check\n; x: 3 \n; x: 4 \n; after check\n; x: 5 \n; after check\n; after loop",
        ],
        attrs={})
@impl("continue")
def _continue(ev, args):
    raise ContinueSignal()


# attribute audit (pyart, hand-verified 2026-11-30): `.that` implemented (custom
# failure message); upstream declares no other attribute and neither do we.
@pymeta(args={"condition": [":block"]}, returns=":nothing",
        doc="assert given condition is true, or exit",
        example=[
            "num: input \"give me a positive number\"\n\nensure [num > 0]\n\nprint \"good, the number is positive indeed. let's continue...\"",
            "ensure.that: \"Wrong calc\" ->  0 = 1 + 1\n; >> Assertion | \"Wrong calc\": [0 = 1 + 1]\n;        error |",
        ],
        attrs={"that": {"types": [":string"], "description": "prints a custom message when ensure fails"}})
@impl("ensure")
def _ensure(ev, args):
    from ..codify import codify

    # upstream's attribute is `.that`; `.message` was never a thing
    message = attr(ev, "that", None)
    action = args[0]
    # upstream is `execUnscoped(x)` then `if isFalse(stack.pop())`: the block
    # runs unscoped so every statement leaves its value on the VM stack, and
    # the *last* one decides.  Running it scoped (the old `do_block`) both
    # swallowed statement side effects and turned a valueless block into a
    # silent pass - `ensure [print "x"]` never failed.
    if isinstance(action, V.Block):
        value = ev.do_block_unscoped(action)
    else:
        value = action
    # anything that is not a logical false (`false`) fails the assertion:
    # a block whose last statement produced no value is `nothing`, which is
    # NOT false, so upstream fails there too (`isFalse(nothing)` is true only
    # for the flag-carrying false)
    if value is V.VOID or value is None or V.is_false(value):
        tried = codify(action) if isinstance(action, V.Block) else V.to_string(action)
        if isinstance(message, V.String):
            text = ("Unable to ensure:\n    " + message.data + "\n\n"
                    "Tried: \n    " + tried)
        else:
            text = "Tried:\n    " + tried
        raise ArturoError("Assertion Error", text)
    return VOID


def _looks_like_code(block: V.Block) -> bool:
    return False


@pymeta(args={"argument": [":any"], "matches": [":dictionary", ":block"]}, returns=":logical",
        doc="match given argument against different values and execute corresponding block",
        example=[
            "x: 2\n\n; the main block is always evaluated!\ncase x [\n    1   -> print \"x is one!\"\n    2   -> print \"x is two!\"\n    any -> print \"x is none of the above\"\n]\n; x is two!",
            "key: \"one\"\ncase key [\n    \"one\" 1,        ; we can also return\n    \"two\" 2         ; simple constant values directly\n]\n; => 2",
            "case \"hello\" #[\n    hello: \"hola\"\n    adios: \"goodbye\"\n]\n; => \"hola\"",
        ],
        attrs={})
@impl("case")
def _case(ev, args):
    value, matches = args
    if isinstance(matches, V.Dictionary):
        key = V.to_string(value)
        if key in matches.data:
            result = matches.data[key]
            return ev.do_block(result) if isinstance(result, V.Block) else result
        if "any" in matches.data:
            result = matches.data["any"]
            return ev.do_block(result) if isinstance(result, V.Block) else result
        return VOID
    if not isinstance(matches, V.Block):
        fail("cannot use non-block as case matches", "Type Error")

    values = _eval_collect(ev, matches)
    i = 0
    while i < len(values) - 1:
        candidate = values[i]
        if _case_matches(candidate, value):
            result = values[i + 1]
            if isinstance(result, V.Block):
                return ev.do_block(result)
            return result
        i += 2
    return VOID


def _case_matches(candidate: V.Value, value: V.Value) -> bool:
    if candidate.kind == "word" and candidate.data == "any":
        return True
    if candidate.kind == "logical" and candidate.data is True:
        return V.is_true(value)
    return V.same_value(candidate, value)


def _eval_collect(ev, block: V.Block) -> List[V.Value]:
    """Evaluate a block and collect one value per statement (no newlines)."""
    tree = ev._tree_for(block)
    captured = getattr(block, "captured", None)
    if captured is not None:
        for name, value in captured.items():
            ev.ctx.set(name, value)
    out: List[V.Value] = []
    for child in tree.children:
        value = ev.eval_node(child)
        if value is V.VOID:
            continue
        # upstream pops *everything* left on the stack after an unscoped
        # block evaluation - so every statement value is collected, *except*
        # stores (upstream's store opcode leaves the stack untouched). This
        # keeps `y: "x"` from leaking its assigned value into `print blk`
        is_store = child.kind == "store" or (
            child.kind == "call" and getattr(child, "name", None) == "let")
        if is_store:
            continue
        out.append(value)
    return out


def _when_pairs(ev, block):
    """Shared ``when`` machinery, mirroring the VM's ``execUnscoped`` +
    ``sTopsFrom`` protocol: the block is evaluated for its side effects and
    every non-void statement value it emits becomes a stack entry. A
    ``:block`` item is a *lazy condition* that is only evaluated once the
    pair scan reaches it (the ``.has:`` attribute prepends its value to that
    block first); any other kind of item is taken as the condition value
    itself."""
    # the VM uses ``hadAttr``/``checkAttr``: presence (after popping) is
    # what counts, not the attribute's value
    with_any = attr_present(ev, "any") is not MISSING
    has_val = attr_present(ev, "has")
    has = None if has_val is MISSING else has_val
    values = _eval_collect(ev, block)

    def condition_of(cond):
        if isinstance(cond, V.Block):
            items = list(cond.data)
            if has is not None:
                items.insert(0, has)
            return ev.do_block_unscoped(V.Block(items))
        return cond

    def run():
        report = {"matched": False, "value": VOID}
        i = 0
        while i < len(values) - 1:
            cond = condition_of(values[i])
            if cond is not None and V.is_truthy(cond):
                report["matched"] = True
                action = values[i + 1]
                if isinstance(action, V.Block):
                    # the VM leaves the action block's stack pushes behind,
                    # which is how ``when`` acts as an expression; the last
                    # value left is what the caller pops
                    report["value"] = ev.do_block_unscoped(action)
                if not with_any:
                    break
            i += 2
        return report

    return run


@pyword(name="when?")
def when_q(ev: "Evaluator", block: V.Value) -> V.Value:
    """`when?` evaluates to a logical telling whether any pair matched"""
    if not isinstance(block, V.Block):
        attr_present(ev, "any")
        attr_present(ev, "has")
        return V.Logical(False)
    return V.Logical(_when_pairs(ev, block)()["matched"])


@pymeta(args={"conditions": [":block"]}, returns=":logical",
        doc="check conditions one by one and execute corresponding block accordingly",
        example=[
            "; the main block is always evaluated!\nwhen [\n    prime? 4 -> print \"yes, 4 is prime - wait, what?!\"\n    prime? 5 -> print \"yes, 5 is prime\"\n    prime? 7 -> print \"yes, 6 is prime\"\n    true     -> print \"none of the above was true\"\n]\n; yes, 5 is prime",
            "when.any [\n    prime? 4 -> print \"yes, 4 is prime - wait, what?!\"\n    prime? 5 -> print \"yes, 5 is prime\"\n    prime? 7 -> print \"yes, 7 is prime\"\n]\n; yes, 5 is prime\n; yes, 7 is prime",
            "x: 2\nwhen.has: x [\n    [=0] -> print \"x is zero!\"\n    [<1] -> print \"x is less than 1\"\n    [<4] -> print \"x is less than 4\"\n    true -> print \"x is >= 4\"\n]\n; x is less than 4",
            "f: function [x][\n    print [\"called F with:\" x]\n    return odd? x\n]\n; short-circuiting:\n; conditions are not evaluated unless needed\nwhen [\n    [f 10]-> print \"F 10\"\n    [f 11]-> print \"F 11\"\n    [f 12]-> print \"F 12\"\n]\n; called F with: 10 \n; called F with: 11 \n; F 11",
        ],
        attrs={"any": {"types": [":logical"], "description": "check all conditions, without breaking, regardless of success"}, "has": {"types": [":any"], "description": "prepend given value to each of the conditions"}})
@impl("when")
def _when(ev, args):
    block = args[0]
    if not isinstance(block, V.Block):
        attr_present(ev, "any")
        attr_present(ev, "has")
        return VOID
    report = _when_pairs(ev, block)()
    if not report["matched"]:
        # nothing was pushed: callers see "not enough parameters", exactly
        # like the VM
        return VOID
    return report["value"]


# ---------------------------------------------------------------------------
# Functions
# ---------------------------------------------------------------------------
def make_function(ev, params_block, body_block, name="<closure>", method=False):
    params: List[V.Value] = []
    param_types: Dict[str, List[str]] = {}
    current_param = None
    if isinstance(params_block, V.Literal):
        params = [V.Word(params_block.data)]
    elif isinstance(params_block, V.Block):
        for item in params_block.data:
            if isinstance(item, V.Type):
                if current_param is not None:
                    param_types.setdefault(current_param, []).append(item.data)
                continue
            if isinstance(item, V.Label):
                param = V.Word(item.data)
            elif isinstance(item, (V.Word, V.Literal)):
                param = item
            else:
                current_param = None
                continue
            params.append(param)
            current_param = param.data
    elif isinstance(params_block, V.Word):
        params = [params_block]

    fn = V.Function(name=name, params=params, body=body_block,
                    arity=len([p for p in params if not isinstance(p, V.Type)]))
    fn.is_method = method
    fn.is_public = bool(attr_true(ev, "public"))
    # include every parameter (bare "any" for untyped ones) so reflection can
    # show them all; the evaluator skips entries containing bare "any"
    fn.param_types = {p.data: param_types.get(p.data, ["any"])
                      for p in params if isinstance(p, (V.Word, V.Literal))}
    fn._all_any = all("any" in v for v in fn.param_types.values())
    fn.doc = R.parse_user_doc_comments(body_block) if isinstance(body_block, V.Block) else {}
    fn.doc["args"] = dict(fn.param_types)
    fn.attrs = {item["name"] for item in fn.doc.get("options", [])}
    fn.inline = attr_true(ev, "inline")
    exports = attr(ev, "export", None)
    if exports is not None:
        fn.exports = exports if isinstance(exports, V.Block) else V.Block([exports])
    imports = attr(ev, "import", None)
    if imports is not None:
        captured = {}
        items = imports.data if isinstance(imports, V.Block) else [imports]
        for item in items:
            key = item.data if isinstance(item, (V.Literal, V.Word)) else V.to_string(item)
            if key in ev.ctx.syms:
                captured[key] = ev.ctx.syms[key]
            else:
                lib_fn = ev.ctx.library.lookup(key)
                if lib_fn is not None:
                    captured[key] = lib_fn
        fn.imports = captured
    if attr_true(ev, "memoize"):
        fn.memoize = True
    if attr_true(ev, "pure"):
        fn.pure = True
    return fn

# attribute audit (pyart, hand-verified 2026-11-30): hidden, accepted but no consumer: .pure
@pymeta(args={"arguments": [":literal", ":block"], "body": [":block"]}, returns=":function",
        doc="create function with given arguments and body",
        example=[
            "f: function [x][ x + 2 ]\nprint f 10                ; 12\n\nf: $[x][x+2]\nprint f 10                ; 12",
            "multiply: function [x,y][\n    x * y\n]\nprint multiply 3 5        ; 15",
            "; forcing typed parameters\naddThem: function [\n    x :integer\n    y :integer :floating\n][\n    x + y\n]",
            "; adding complete documentation for user function\n; using data comments within the body\naddThem: function [\n    x :integer :floating\n    y :integer :floating\n][\n    ;; description: « takes two numbers and adds them up\n    ;; options: [\n    ;;      mul: :integer « also multiply by given number\n    ;; ]\n    ;; returns: :integer :floating\n    ;; example: {\n    ;;      addThem 10 20\n    ;;      addThem.mult:3 10 20\n    ;; }\n\n    mult?: attr 'mult\n    switch not? null? mult? \n        -> return mult? * x + y\n        -> return x + y\n]\n\ninfo'addThem\n\n; |--------------------------------------------------------------------------------\n; |        addThem  :function                                          0x10EF0E528\n; |--------------------------------------------------------------------------------\n; |                 takes two numbers and adds them up\n; |--------------------------------------------------------------------------------\n; |          usage  addThem x :integer :floating\n; |                         y :integer :floating\n; |\n; |        options  .mult :integer -> also multiply by given number\n; |\n; |        returns  :integer :floating\n; |--------------------------------------------------------------------------------",
            "publicF: function .export:['x] [z][\n    print [\"z =>\" z]\n    x: 5\n]\n\npublicF 10\n; z => 10\n\nprint x\n; 5",
            "; memoization\nfib: $[x].memoize[\n    switch x<2 -> 1\n               -> (fib x-1) + (fib x-2)\n]\n\nloop 1..25 [x][\n    print [\"Fibonacci of\" x \"=\" fib x]\n]",
        ],
        attrs={"import": {"types": [":block"], "description": "import/embed given list of symbols from current environment"}, "export": {"types": [":block"], "description": "export given symbols to parent"}, "memoize": {"types": [":logical"], "description": "store results of function calls"}, "inline": {"types": [":logical"], "description": "execute function without scope"}, "public": {"types": [":logical"], "description": "export the function from the enclosing module"}})
@impl("function")
def _function(ev, args):
    params, body = args
    return make_function(ev, params, body)


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .distinct; hidden, accepted but no consumer: .pure
@pymeta(args={"arguments": [":literal", ":block"], "body": [":block"]}, returns=":method",
        doc="create type method with given arguments and body",
        example=[
            "define :cat [\n    init: method [nick :string age :integer][\n        this\\nick: join.with: \" \" @[\"Mr.\" capitalize nick]\n        this\\age: age\n    ]\n\n    ; Function overloading\n    add: method [years :integer][\n        this\\age: age + this\\age\n    ]\n\n    meow: method [][\n        print [~\"|this\\nick|:\" \"'meow!'\"]\n    ]\n]\n\na: to :cat [15 15]\n; >> Assertion | [is? :string nick]\n;        error |  \n\nsnowflake: to :cat [\"snowflake\" 3]\n\nsnowflake\\meow\n; Mr. Snowflake: 'meow!'\n\n; use `do -> snowflake\\meow` instead \n; when running the above code from a file\n\nadd snowflake 3\nsnowflake\\age\n; => 6\n\nsnowflake\\add 3\nprint snowflake\\age\n; => 9\n\n; use `do [snowflake\\add 3]` instead\n; when running the above code from a file",
        ],
        attrs={"public": {"types": [":logical"], "description": "make method public (relevant only in modules!)"}, "import": {"types": [":block"], "description": "import/embed given list of symbols from current environment"}, "export": {"types": [":block"], "description": "export given symbols to parent"}, "memoize": {"types": [":logical"], "description": "store results of function calls"}, "inline": {"types": [":logical"], "description": "execute function without scope"}})
@builtin("method", arity=2)
def _method(ev, args):
    return make_function(ev, args[0], args[1], method=True)


@pymeta(args={"symbol": [":string", ":word", ":literal", ":pathliteral"]}, returns=":any",
        doc="get symbol value by given name",
        example=[
            "a: 2\nprint var 'a            ; 2\n\nf: function [x][x+2]\nprint f 10              ; 12\n\ng: var 'f               \nprint g 10              ; 12",
        ],
        attrs={})
@impl("var")
def _var(ev, args):
    a = args[0]
    if isinstance(a, V.Literal):
        return ev.ctx.get(a.data)
    if isinstance(a, V.PathLiteral):
        getter, _ = ev.inplace_target(a)
        return getter()
    if isinstance(a, (V.Word, V.String)):
        return ev.ctx.get(a.data)
    # upstream's argument set is {String,Literal,PathLiteral,Word}; the VM
    # rejects anything else before this runs
    fail("cannot use value as a literal", "Type Error")


def _destructure(ev, target: V.Block, value: V.Value) -> V.Value:
    """`[a b c]: [1 2 3]` - multiple assignment (upstream ``Core\\let``).

    Mirrors upstream's algorithm, including the rules for the single allowed
    "slice" block in the pattern (``[a [b] d c]: [1 2 3 4 5]`` binds
    ``b`` to the middle items) and its error cases.
    """
    items = value.data if isinstance(value, V.Block) else None
    if items is None:
        for el in target.data:
            if el.kind != "word":
                fail("Can't assign unknown type.", "Type Error")
        for el in target.data:
            ev.ctx.set(el.data, value)
        return value

    x, y = list(target.data), list(items)
    if len(x) > len(y):
        # Example: [a b]: [1]
        fail("Missing values to unpack", "Type Error")
    diff = len(y) - len(x)
    left_items = 0
    block_found = False
    for idx, el in enumerate(x):
        if el.kind not in ("block", "word", "string", "literal"):
            fail("Can't assign unknown type.", "Type Error")
        if el.kind == "block":
            if block_found:
                # Example: [[a] [b]]: [1 2]
                fail("Can't unpack multiple slices.", "Type Error")
            inner = list(el.data)
            if len(inner) == 1:
                if inner[0].kind not in ("word", "string", "literal"):
                    fail("Can't assign unknown type.", "Type Error")
            elif len(inner) > 1:
                # Example: [[a b]]: [1 2]
                fail("Unpacking slice supports only one assignment", "Type Error")
            block_found = True
            left_items = idx

    if not block_found:
        if len(x) < len(y):
            # Example: [a]: [1 2]
            fail("Missing assign variables to unpack", "Type Error")
        for idx, el in enumerate(x):
            ev.ctx.set(el.data, y[idx])
        return value

    # left side (fixed prefix)
    for idx in range(left_items):
        ev.ctx.set(x[idx].data, y[idx])

    # the slice itself
    slice_block = x[left_items]
    if len(slice_block.data) != 0:
        symbol = slice_block.data[0]
        buffer = y[left_items:left_items + diff + 1]
        ev.ctx.set(symbol.data, V.Block(list(buffer)))

    # right side (fixed suffix, shifted by ``diff``); upstream also runs the
    # loop over the slice block index, but only writes a junk empty symbol
    # there, so it is skipped
    for idx in range(left_items + 1, len(x)):
        ev.ctx.set(x[idx].data, y[idx + diff])
    return value


@pymeta(args={"symbol": [":string", ":word", ":literal", ":block"], "value": [":any"]}, returns=":nothing",
        doc="set symbol to given value",
        example=[
            "let 'x 10               ; x: 10\nprint x                 ; 10",
            "; variable assignments\n\"a\": 2                  ; a: 2\n\n{_someValue}: 3\nprint var {_someValue}  ; 3",
            "; multiple assignments\n[a b]: [1 2]\nprint a                 ; 1\nprint b                 ; 2",
            "; multiple assignment to single value\n[a b c]: 5\nprint a                 ; 5\nprint b                 ; 5\nprint c                 ; 5",
            "; unpacking slices and multiple assignment\n[a [b] d c]: [1 2 3 4 5]\nprint a                 ; 1\nprint b                 ; [2 3]\nprint c                 ; 4\nprint d                 ; 5",
            "; tuple unpacking\ndivmod: function [x,y][\n    @[x/y x%y]\n]\n[d,m]: divmod 10 3      ; d: 3, m: 1",
        ],
        attrs={})
@impl("let")
def _let(ev, args):
    target, value = args
    if isinstance(target, V.Block):
        return _destructure(ev, target, value)
    if isinstance(target, (V.Literal, V.String)):
        # ``let 'name v`` / ``let "name" v`` - write DIRECTLY to the named
        # symbol slot, bypassing the current frame's undo log (upstream:
        # in-place symbol write keeps functioning when the slot does not
        # exist yet - the symbol is created).  Verified against the
        # reference binary: such writes persist past function return.
        ev.ctx.syms[target.data] = value
        return value
    if isinstance(target, V.PathLiteral):
        _, setter = ev.inplace_target(target)
        setter(value)
        return value
    if isinstance(target, V.Word):
        ev.ctx.set(target.data, value)
        return value
    fail("cannot assign to non-literal", "Type Error")


def _alias_symbol_arg(ev, value):
    """Resolve the ``symbol`` argument of ``alias`` the way upstream does.

    Returns the symbol name to bind, or ``None`` when the value parses to
    something that isn't a symbol (upstream then stores a junk binding that
    can never match a symbol token - the net effect is a no-op).  Raises a
    Type Error for the argument types upstream rejects.
    """
    if isinstance(value, (V.Symbol, V.SymbolLiteral)):
        return value.data
    if isinstance(value, V.Block):
        if len(value.data) == 0:
            fail("Incompatible value inside block parameter: [] Expected: :symbol :symbolliteral",
                 "Type Error")
        elem = value.data[0]
        if isinstance(elem, (V.Symbol, V.SymbolLiteral)):
            return elem.data
        fail("Incompatible value inside block parameter: "
             f"[:{elem.kind}...] Expected: :symbol :symbolliteral", "Type Error")
    if isinstance(value, V.String):
        from ..parser import parse

        try:
            block = parse(value.data)
        except Exception:
            # upstream would crash inside doParse; keep a clean failure
            fail(f"cannot parse alias target: {value.data!r}", "Parse Error")
        items = block.data
        if items and isinstance(items[0], (V.Symbol, V.SymbolLiteral)):
            return items[0].data
        return None
    fail("Wrong argument (at position 1): "
         f"{V.to_string(value)} :{value.kind} Expected: :string, :symbol, :symbolliteral, :block",
         "Type Error")


@pymeta(args={"symbol": [":string", ":symbol", ":symbolliteral", ":block"], "function": [":string", ":word", ":literal"]}, returns=":nothing",
        doc="assign symbol to given function",
        example=[
            "addThem: function [x, y][\n    x + y\n]\nalias '--> 'addThem!\n\nprint --> 2 3\n; 5",
            "multiplyThem: function [x, y][ x * y ]\nalias.infix {<=>} 'multiplyThem!\n\nprint 2 <=> 3\n; 6",
        ],
        attrs={"infix": {"types": [":logical"], "description": "use infix precedence"}})
@impl("alias")
def _alias(ev, args):
    name, target = args
    # argument checks happen in position order (upstream validates the
    # whole argument list before the body runs): the ``symbol`` first,
    # then the ``function``.
    sym = _alias_symbol_arg(ev, name)
    # the ``function`` argument: string, word or literal (a symbol literal
    # is not accepted upstream).  The target is *not* resolved here:
    # upstream stores the symbol under the given name and only later (at
    # the next AST build) checks whether it names a function.
    if isinstance(target, (V.Word, V.Literal, V.String)) and not isinstance(target, V.SymbolLiteral):
        target_name = target.data
    else:
        fail("Wrong argument (at position 2): "
             f"{V.to_string(target)} :{target.kind} Expected: :string, :word, :literal",
             "Type Error")
    if sym is not None:
        from .. import ast as A

        if attr_true(ev, "infix"):
            # upstream keeps a single binding per symbol; the last
            # registration wins, regardless of precedence
            A.DYNAMIC_INFIX[sym] = target_name
            A.DYNAMIC_PREFIX.pop(sym, None)
        else:
            A.DYNAMIC_PREFIX[sym] = target_name
            A.DYNAMIC_INFIX.pop(sym, None)
    return VOID


@pymeta(args={"value": [":any"]}, returns=":any",
        doc="create new value by cloning given one",
        example=[
            "c: \"Hello\"\nd: new c        ; make a copy of the older string\n\n; changing one string in-place\n; will change only the string in question\n\n'd ++ \"World\"\nprint d                 ; HelloWorld\nprint c                 ; Hello",
        ],
        attrs={})
@impl("new")
def _new(ev, args):
    return V.copy_value(args[0])


# ---------------------------------------------------------------------------
# Modules / imports (official Core.nim) - moved from misc.py
# ---------------------------------------------------------------------------
# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .version .min .branch .latest .lean .only .verbose
@pymeta(args={"package": [":string", ":literal", ":block"]}, returns=[":dictionary", ":block", ":nothing"],
        doc="import given package",
        example=[
            "import \"dummy\"                      ; import the package 'dummy'\ndo ::\n    print dummyFunc 10              ; and use it :)",
            "import.version:0.0.3 \"dummy\"        ; import a specific version\n\nimport.min.version:0.0.3 \"dummy\"    ; import at least the give version;\n                                    ; if there is a newer one, it will pull this one",
            "import.latest \"dummy\"               ; whether we already have the package or not\n                                    ; always try to pull the latest version",
            "import \"https://github.com/arturo-lang/dummy-package\"\n; we may also import user repositories directly\n\nimport.branch:\"main\" \"https://github.com/arturo-lang/dummy-package\"\n; even specifying the branch to pull",
            "import \"somefile.art\"               ; importing a local file is possible\n\nimport \"somepackage\"                ; the same works if we have a folder that\n                                    ; is actually structured like a package",
            "d: import.lean \"dummy\"              ; importing a package as a dictionary\n                                    ; for better namespace isolation\n\ndo [\n    print d\\dummyFunc 10            ; works fine :)\n]",
        ],
        attrs=[])
@builtin("import", arity=1)
def _import(ev, args):
    target = args[0]
    name = V.to_string(target)
    import os
    # resolve relative paths against the importing file's directory first,
    # falling back to the process cwd (mirrors upstream's ``ctx.path``)
    bases = [""]
    if ev.ctx.path:
        parent = os.path.dirname(ev.ctx.path[-1])
        if parent:
            bases.append(parent + os.sep)
    from ._http import is_url, fetch_text

    if is_url(name):
        try:
            source = fetch_text(name)
        except Exception as exc:
            raise ArturoError("Import Error", f"cannot fetch {name}: {exc}")
        from ..parser import parse
        from ..ast import build

        block = parse(source)
        tree = build(block, ev.ctx.library)
        ev.ctx.path.append(name)
        saved_standalone = getattr(ev.ctx, "standalone", True)
        ev.ctx.standalone = False
        try:
            result = ev.eval_node(tree)
        finally:
            ev.ctx.standalone = saved_standalone
            ev.ctx.path.pop()
        return result if result is not V.VOID else V.NULL
    import os.path as _osp
    for base in bases:
        # absolute paths (and bare drive letters) stay as-is; only relative
        # names are joined against the importing file's directory / cwd
        if _osp.isabs(name):
            base = ""
        candidate = base + name
        for path in (candidate, candidate + ".art"):
            if os.path.isfile(path):
                with open(path, encoding="utf-8") as fh:
                    source = fh.read()
                from ..parser import parse
                from ..ast import build

                block = parse(source)
                tree = build(block, ev.ctx.library)
                ev.ctx.path.append(path)
                saved_standalone = getattr(ev.ctx, "standalone", True)
                ev.ctx.standalone = False
                try:
                    result = ev.eval_node(tree)
                finally:
                    ev.ctx.standalone = saved_standalone
                    ev.ctx.path.pop()
                return result if result is not V.VOID else V.NULL
    raise ArturoError("Import Error", f"cannot import: {name}")


# ---------------------------------------------------------------------------
# Stack and scope (Core) - implemented 2026-12-01
# ---------------------------------------------------------------------------

@pymeta(args={"symbol": [":string", ":word", ":literal"]}, returns=":nothing",
        doc="undefine given symbol, if already defined",
        example=[
            "a: 2\nprint a\n; 2\n\nunset 'a\nprint a\n; will throw an error",
        ],
        attrs={})
@impl("unset")
def _unset(ev, args):
    a = args[0]
    if isinstance(a, (V.Literal, V.String, V.Word)):
        name = a.data
    else:
        fail("cannot use value as a literal", "Type Error")
    ctx = ev.ctx
    # Arturo undefines the symbol in the current scope chain.  The reference
    # VM keeps an undo log per call frame: unbinding is recorded exactly like
    # a write (first touch of the symbol in that frame wins, the recorded
    # value being the pre-call binding) and the frame pop then restores it -
    # or deletes the symbol again when there was no previous binding.  The
    # innermost non-inline frame is the only one that records, mirroring
    # Context.set; inline frames roll nothing back.  Recording only when the
    # name is not already present keeps an earlier recorded binding (e.g. a
    # parameter's previous global value) intact for the pop to restore.
    if ctx.frames and not ctx.inline_frames[-1]:
        frame = ctx.frames[-1]
        if name not in frame:
            frame[name] = ctx.syms.get(name, MISSING)
    ctx.syms.pop(name, None)
    return V.VOID


@pymeta(args={"number": [":integer"]}, returns=":any",
        doc="pop top N values from stack",
        example=[
            "1 2 3\na: unstack 1        ; a: 3\n\n1 2 3\nb: unstack 2        ; b: [3 2]",
            "; You can also discard the values using `discard`\n1 2 3\ndiscard unstack 1   ; popped 3 from the stack",
        ],
        attrs={})
@impl("unstack")
def _unstack(ev, args):
    arg = args[0]
    if not isinstance(arg, V.Integer):
        fail("unstack expects an :integer argument", "Type Error")
    n = arg.data
    stack = ev.ctx.value_stack
    if n < 0:
        # upstream does not error for negative counts; treat as 0
        n = 0
    if len(stack) < n:
        raise ArturoError("VM Error", "Stack underflow")
    if n == 1:
        return stack.pop()
    return V.Block([stack.pop() for _ in range(n)])


@pymeta(args={"this": [":any"], "body": [":block"]}, returns=":nothing",
        doc="execute block with a pre-defined given `this` value",
        example=[
            'p: #[name: "John" surname: "Doe" age: 38]\nusing p [\n    print \\name             ; access our\n    print \\age              ; fields directly\n\n    \\surname: "Smith"       ; or change their value\n]\n; John\n; 38',
        ],
        attrs={})
@impl("using")
def _using(ev, args):
    value, body = args
    if not isinstance(body, V.Block):
        fail("using expects a block as its second argument", "Type Error")
    prev = ev.ctx.this_obj
    ev.ctx.this_obj = value
    try:
        ev.do_block(body)
        return V.VOID
    finally:
        ev.ctx.this_obj = prev


@pymeta(args={"embed": [":string", ":word", ":literal", ":dictionary", ":block"], "body": [":block"]}, returns=":block",
        doc="create closure-style block by embedding given words",
        example=[
            'f: function [x][\n    with [x][\n        "the multiple of" x "is" 2*x\n    ]\n]\n\nmultiplier: f 10\n\nprint multiplier\n; the multiple of 10 is 20',
        ],
        attrs={})
@impl("with")
def _with(ev, args):
    names, body = args
    if not isinstance(body, V.Block):
        fail("with expects a block as its second argument", "Type Error")
    if isinstance(names, (V.Word, V.Literal)):
        items = [names]
    elif isinstance(names, V.Block):
        items = list(names.data)
    else:
        # upstream's arg list also admits :dictionary, but its meaning is
        # undocumented; only the block/word form is supported (documented)
        fail("with expects a block of words as its first argument", "Type Error")
    captured = {}
    for item in items:
        if not isinstance(item, (V.Word, V.Literal)):
            fail("with expects a block of words as its first argument", "Type Error")
        # resolve the value now - upstream errors at creation time for
        # unresolvable words, which is what ``ctx.get`` does here
        captured[item.data] = ev.ctx.get(item.data)
    new_block = V.Block(list(body.data))
    new_block.captured = captured
    return new_block


@pymeta(args={}, returns=[":dictionary", ":block", ":nothing"],
        doc="enable verbose output for package manager operations "
            "(upstream: sets the VerbosePackager VM flag). pyart has no "
            "package manager, so today the flag is recorded on the VM "
            "context and has no further effect",
        example=[],
        attrs={})
@impl("__VerbosePackager")
def _verbose_packager(ev, args):
    ev.ctx.verbose_packager = True
    return VOID

"""
types.py - Types.nim port (upstream Arturo standard library).

Upstream source : `src/library/Types.nim` (arturo-lang/arturo, revision
``c39990de95b7bdc0b99ad58bc072bafa33b9f43f``).
Documentation   : https://arturo-lang.io/documentation/library/types
Tracking        : docs/ARTURO_PORT_PLAN.md
"""
from __future__ import annotations
from ..py import pymeta

import math
import re as _re
from fractions import Fraction
import itertools
from typing import Any, Dict, List

from .. import values as V
from .. import reflection as R
from ..evaluator import ArturoError, BreakSignal, ContinueSignal, ReturnSignal
from . import *
from . import inplace, is_plain_num
from . import (VOID, attr, attr_true, builtin, collection_size, compare,
               fail, impl, is_num, num_result, print_value, seq_of, to_float,
               to_int, to_number, write_out)

from .core import convert, convert_elementwise, make_function
@pymeta(args={"value": [":any"]}, returns=":type",
        doc="get type of given value",
        example=[
            "print type 18966          ; :integer\nprint type \"hello world\"  ; :string",
        ],
        attrs={})
@impl("type")
def _type(ev, args):
    return V.Type(_type_name(args[0]))

@pymeta(args={"value": [":any"]}, returns=":logical",
        doc="checks if given value is of type :type",
        example=[
            "print type? :string         ; true\nprint type? \"string\"        ; false\nprint type? 123             ; false",
        ],
        attrs={})
@impl("type?")
def _type_q(ev, args):
    # upstream: `type? x` - true when x is itself a :type value
    return V.Logical(args[0].kind == "type")

@pymeta(args={"type": [":type", ":block"], "value": [":any"]}, returns=":logical",
        doc="check whether value is of given type",
        example=[
            "is? :string \"hello\"       ; => true\nis? :block [1 2 3]        ; => true\nis? :integer \"boom\"       ; => false\n\nis? [:string] [\"one\" \"two\"]     ; => true\nis? [:integer] [1 \"two]         ; => false",
        ],
        attrs={})
@impl("is?")
def _is(ev, args):
    expected, value = args
    name = expected.data if isinstance(expected, V.Type) else V.to_string(expected)
    return V.Logical(_type_name(value) == name)

# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .intrepid .hsl .hsv
@pymeta(args={"type": [":type", ":block"], "value": [":any"]}, returns=":any",
        doc="convert value to given type",
        example=[
            "to :integer \"2020\"            ; 2020\n\nto :integer 'A'               ; 65\nto :char 65                   ; 'A'\n\nto :integer 4.3               ; 4\nto :floating 4                ; 4.0\n\nto :complex [1 2]             ; 1.0+2.0i\n\n; make sure you're using the `array` (`@`) converter here, since `neg` must be evaluated first\nto :complex @[2.3 neg 4.5]    ; 2.3-4.5i\n\nto :rational [1 2]            ; 1/2\nto :rational @[neg 3 5]       ; -3/5\n\nto :boolean 0                 ; false\nto :boolean 1                 ; true\nto :boolean \"true\"            ; true\n\nto :literal \"symbol\"          ; 'symbol",
            "to :string 2020               ; \"2020\"\nto :string 'symbol            ; \"symbol\"\nto :string :word              ; \"word\"\n\nto :string .format:\"dd/MM/yy\" now\n; 22/03/21\n\nto :string .format:\".2f\" 123.12345\n; 123.12",
            "to :block \"one two three\"       ; [one two three]\n\ndo to :block \"print 123\"        ; 123",
            "to :date 0          ; => 1970-01-01T01:00:00+01:00\n\nprint now           ; 2021-05-22T07:39:10+02:00\nto :integer now     ; => 1621661950\n\nto :date .format:\"dd/MM/yyyy\" \"22/03/2021\"\n; 2021-03-22T00:00:00+01:00",
            "to [:string] [1 2 3 4]\n; [\"1\" \"2\" \"3\" \"4\"]\n\nto [:char] \"hello\"\n; ['h' 'e' 'l' 'l' 'o']",
            "define :person [name surname age][]\n\nto :person [\"John\" \"Doe\" 35]\n; [name:John surname:Doe age:35]",
            "to :color [255 0 10]\n; => #FF000A\n\nto :color .hsl [255 0.2 0.4]\n; => #5C527A",
        ],
        attrs={"format": {"types": [":string"], "description": "use given format (for dates or floating-point numbers)"}, "unit": {"types": [":string", ":literal"], "description": "use given unit (for quantities)"}})
@impl("to")
def _to(ev, args):
    target, value = args
    if isinstance(target, V.Type):
        name = target.data
    elif isinstance(target, V.Block) and target.data and all(isinstance(t, V.Type) for t in target.data):
        return convert_elementwise(ev, target, value)
    else:
        name = V.to_string(target)
    return convert(ev, name, value)

@pymeta(args={"type": [":type"], "prototype": [":type", ":dictionary", ":block"]}, returns=":nothing",
        doc="define new type with given prototype",
        example=[
            "; define a simple type\ndefine :person [name surname]\n\n; and create an object\nsomeone: to :person [\"John\" \"Doe\"]\nprint someone       ; [name:John surname:Doe]",
            "; define a simple type\ndefine :person [name surname]\n\n; and create an object\n; using a dictionary with field values\nsomeone: to :person #[surname: \"Doe\", name: \"John\"]\nprint someone       ; [name:John surname:Doe]",
            "; define a new type\n; with custom constructor\n\ndefine :person [\n    init: method [name, surname, age][\n        this\\name: name\n        this\\surname: surname\n        this\\dob: now\\year - age\n    ]\n]\n\n; create an object\njd: to :person [\"John\" \"Doe\" 38]\nprint jd            ; [name:John surname:Doe dob:1986]",
            "; define type with overloaded\n; magic methods\ndefine :natural [\n    init: constructor [value]\n\n    ; custom `+` overload\n    add: method [x :integer :natural][\n        (integer? x)? -> this\\value + x\n                      -> to :natural @[this\\value + x\\value]\n    ]\n\n    ; custom `to :string` overload\n    string: method [][\n        to :string this\\value\n    ]\n]\n\n; create two new 'natural' numbers\nn1: to :natural @[3]\nn2: to :natural @[5]\n\nprint n1 + n2           ; 8",
        ],
        attrs={})
@builtin("define", arity=2)
def _define(ev, args):
    """`define :person [name surname]` - register a user type (prototype).

    ``define :fish is :animal [...]`` reaches us with a *Type* prototype: the
    ``is`` builtin has already merged the parent's fields/methods/defaults
    into a temporary spec and handed it over (upstream does the same with a
    throw-away ``tid``).

    A block with no labels is the "list of field names" sugar: upstream turns
    it into a ``generatedConstructor`` (``this\\name: name`` for each), which
    is why ``define :person [name surname]`` can be built with
    ``to :person ["John" "Doe"]``.
    """
    target, prototype = args
    name = target.data if isinstance(target, V.Type) else V.to_string(target)

    derived: Dict[str, Any] = {}
    if isinstance(prototype, V.Type):
        # an `is` result: adopt its merged spec, drop the temporary entry
        derived = dict(ev.ctx.library.lookup_type(str(prototype.data)) or {})
        ev.ctx.library.forget_type(str(prototype.data))
        spec: Dict[str, Any] = dict(derived)
        spec.pop("name", None)
        child_block = derived.get("_block", V.Block([]))
        spec["prototype"] = child_block
    else:
        extra, bare_fields = _child_definitions(ev, prototype)
        fields: List[str] = list(bare_fields)
        methods: Dict[str, V.Value] = {}
        defaults: Dict[str, V.Value] = {}
        for key, value in extra.items():
            if isinstance(value, V.Function):
                methods[key] = value
            else:
                if key not in fields:
                    fields.append(key)
                defaults[key] = value
        spec = {"fields": fields, "methods": methods, "defaults": defaults,
                "prototype": prototype, "inherits": None}

    # no explicit constructor?  `define :person [name surname]` builds one
    # from the field list (upstream's generatedConstructor)
    if "init" not in spec["methods"] and spec["fields"]:
        spec["methods"]["init"] = _generated_constructor(ev, spec["fields"])

    spec["name"] = name
    ev.ctx.library.register_type(name, spec)
    return V.Type(name)


def _derived_spec(ev, parent_name: str, child_block: V.Value,
                  extra: Dict[str, V.Value] | None = None) -> Dict[str, Any]:
    """Merge a parent prototype with a child prototype (upstream's ``is``).

    Keeps the parent's fields/methods/defaults, remembers the parent as
    ``inherits`` and keeps ``_super`` = the parent methods unbound from
    ``this``; the child's own definitions override what they redefine.
    """
    parent = ev.ctx.library.lookup_type(str(parent_name))
    if parent is None:
        fail(f"cannot use undefined type as parent: :{parent_name}", "Type Error")

    fields: List[str] = list(parent.get("fields") or [])
    methods: Dict[str, V.Value] = dict(parent.get("methods") or {})
    defaults: Dict[str, V.Value] = dict(parent.get("defaults") or {})
    super_methods: Dict[str, V.Value] = dict(parent.get("_super") or {})
    super_methods.update(parent.get("methods") or {})
    # a constructor's parameters ARE the fields (upstream's getFieldTable)
    init = methods.get("init")
    for param in getattr(init, "params", None) or []:
        pname = V.to_string(param)
        if pname and pname != "this" and pname not in fields:
            fields.append(pname)

    for key, value in (extra or {}).items():
        if isinstance(value, V.Function):
            methods[key] = value
        else:
            if key not in fields:
                fields.append(key)
            defaults[key] = value

    return {"fields": fields, "methods": methods, "defaults": defaults,
            "prototype": child_block, "inherits": parent_name,
            "_super": super_methods, "_block": child_block}


def _child_definitions(ev, prototype):
    """The child prototype of an `is`/`define` call as a plain dict."""
    if isinstance(prototype, V.Block):
        if not any(isinstance(item, V.Label) for item in prototype.data):
            return {}, [V.to_string(i) for i in prototype.data]
        from .collections import _dictionary

        return dict(_dictionary(ev, [prototype]).data), []
    return dict(prototype.data), []


@pymeta(args={"type": [":type"], "prototype": [":dictionary", ":block"]}, returns=":type",
        doc="get derivative type with given prototype",
        example=[
            "define :animal [\n    init: constructor [nick :string age :integer]\n\n    speak: method [][\n        print \"...\"\n    ]\n]\n\ndefine :fish is :animal []\n\ndefine :cat is :animal [\n    speak: method [][\n        print [~\"|this\\nick|:\" \"'meow!'\"]\n    ] \n]                                                   \n\na: to :cat []\n; >> Runtime | cannot initialize object of type :cat\n;      error | wrong number of parameters: 0\n;            | expected: 2 (nick, age)\n\nscooby: to :animal [\"Scooby\" 7]\nscooby\\speak\n; ...\n\nbubble: to :fish [\"Bubble\" 1]            \nbubble\\speak\n; ...\n\nsnowflake: to :cat [\"Snowflake\" 3]\nsnowflake\\speak\n; Snowflake: 'meow!'",
        ],
        attrs={})
@impl("is")
def _is_derivative(ev, args):
    """Port of upstream's ``is`` (Types.nim): get a derivative prototype.

    Upstream files the merged prototype under a throw-away type id
    (``:animal_<oid>``) and pushes it as the return value, which ``define``
    then registers under the child's real name. pyart does the same: the
    merged spec goes into the type table under a temporary name and the
    returned Type carries that name.
    """
    target, prototype = args
    parent_name = target.data if isinstance(target, V.Type) else V.to_string(target)

    extra, bare_fields = _child_definitions(ev, prototype)
    spec = _derived_spec(ev, str(parent_name), prototype, extra)
    for fname in bare_fields:
        if fname not in spec["fields"]:
            spec["fields"].append(fname)

    tmp = f"_derived_{next(_DERIVED_IDS)}"
    spec["name"] = tmp
    ev.ctx.library.register_type(tmp, spec)
    return V.Type(tmp)


_DERIVED_IDS = itertools.count()


def _generated_constructor(ev, fields: List[str]):
    """Upstream's ``generatedConstructor`` as a real method: assign every
    argument to the member of the same name."""
    from .. import parser as P
    from .core import make_function

    params = V.Block([V.Word(f) for f in fields])
    body = P.parse("\n".join(f"this\\{f}: {f}" for f in fields) or "discard")
    return make_function(ev, params, body, name="init", method=True)


_PREDICATE_META = {
    'attribute?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :attribute',
        'example': [
            'attribute? first [.something x]\n; => true',
        ],
    },
    'binary?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :binary',
        'example': [
            'binary? to :binary "string"\n; => true',
        ],
    },
    'date?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :date',
        'example': [
            'print date? now             ; true\nprint date? "hello"         ; false',
        ],
    },
    'null?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :null',
        'example': [
            'print null? null            ; true\nprint null? ø               ; true\n\nprint null? 123             ; false',
        ],
    },
    'logical?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :logical',
        'example': [
            'print logical? true         ; true\nprint logical? false        ; true\nprint logical? maybe        ; true',
            'print logical? 1=1          ; true\nprint logical? 123          ; false',
        ],
    },
    'floating?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :floating',
        'example': [
            'print floating? 3.14        ; true\nprint floating? 123         ; false\nprint floating? "hello"     ; false',
        ],
    },
    'string?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :string',
        'example': [
            'print string? "x"           ; true\nprint string? \'x            ; false\nprint string? 123           ; false',
        ],
    },
    'char?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :char',
        'example': [
            "print char? 'a'         ; true\nprint char? 123         ; false",
        ],
    },
    'block?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :block',
        'example': [
            'print block? [1 2 3]            ; true\nprint block? #[name: "John"]    ; false\nprint block? "hello"            ; false\nprint block? 123                ; false',
        ],
    },
    'dictionary?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :dictionary',
        'example': [
            'print dictionary? #[name: "John"]   ; true\nprint dictionary? 123               ; false',
        ],
    },
    'object?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is a custom-type object',
        'example': [
            'define :person [name,surname][]\n\nx: to :person ["John","Doe"]\n\nprint object? x             ; true\nprint object? "hello"       ; false',
        ],
    },
    'function?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :function',
        'example': [
            'print function? $[x][2*x]       ; true\nprint function? var \'print      ; true\nprint function? "print"         ; false\nprint function? 123             ; false',
            "f: function [x][x+2]\n\nfunction? var'f                 ; => true\nfunction? var'print             ; => true\nfunction?.builtin var'f         ; => false\nfunction?.builtin var'print     ; => true",
        ],
    },
    'word?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :word',
        'example': [
            'word? first [something x]\n; => true',
        ],
    },
    'literal?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :literal',
        'example': [
            'print literal? \'x           ; true\nprint literal? "x"          ; false\nprint literal? 123          ; false',
        ],
    },
    'path?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :path',
        'example': [
            'path? first [a\\b\\c x]\n; => true',
        ],
    },
    'range?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :range',
        'example': [
            'r: 1..3                     ; r: [1 2 3]\n\nprint range? r              ; true\nprint range? [1 2 3]        ; false',
        ],
    },
    'complex?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :complex',
        'example': [
            'c: to :complex [1 2]\nprint complex? c            ; true\n\nprint complex? 123          ; false',
        ],
    },
    'symbol?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :symbol',
        'example': [
            'symbol? first [+ x]\n; => true',
        ],
    },
    'regex?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :regex',
        'example': [
            'print regex? {/[a-z]+/}     ; true\nprint regex? "[a-z]+"       ; false\nprint regex? 123            ; false',
        ],
    },
    'version?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :version',
        'example': [
            'print version? 1.0.2        ; true\nprint version? "1.0.2"      ; false',
        ],
    },
    'color?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :color',
        'example': [
            'print color? #FF0000        ; true\nprint color? #green         ; true\n\nprint color? 123            ; false',
        ],
    },
    'unit?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :unit',
        'example': [
            'unit? `m\n; => true',
        ],
    },
    'error?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :error',
        'example': [
            'error? try -> throw "Some Error"\n; => true',
        ],
    },
    'inline?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :inline',
        'example': [
            'inline? first [(something) x]\n; => true',
        ],
    },
    'label?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :label',
        'example': [
            'label? first [something: x]\n; => true',
        ],
    },
    'pathLabel?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :pathLabel',
        'example': [
            'pathLabel? first [a\\b\\c: x]\n; => true',
        ],
    },
    'symbolLiteral?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :symbolLiteral',
        'example': [
            "symbolLiteral? '++\n; => true",
        ],
    },
    'pathLiteral?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :pathLiteral',
        'example': [
            "pathLiteral? 'a\\b\\c\n; => true",
        ],
    },
    'attributeLabel?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :attributeLabel',
        'example': [
            'attributeLabel? first [.something: x]\n; => true',
        ],
    },
}

_PREDICATES = {
    "null?": ("null",), "logical?": ("logical",),
    "floating?": ("floating",), "string?": ("string",), "char?": ("char",),
    "block?": ("block", "inline"), "dictionary?": ("dictionary",),
    "object?": ("object",), "function?": ("function",), "word?": ("word",),
    "literal?": ("literal",), "path?": ("path", "pathliteral"),
    "attribute?": ("attribute",), "binary?": ("binary",), "date?": ("date",),
    "range?": ("range",), "complex?": ("complex",),
    "symbol?": ("symbol",), "regex?": ("regex",), "version?": ("version",),
    "color?": ("color",), "unit?": ("unit",),
    "error?": ("error",), "inline?": ("inline",), "nothing?": ("nothing",),
    "label?": ("label",), "pathLabel?": ("pathlabel",),
    "symbolLiteral?": ("symbolliteral",), "pathLiteral?": ("pathliteral",),
    "attributeLabel?": ("attributelabel",),
    "store?": ("store",),
    "bytecode?": ("bytecode",),
}

_PREDICATE_META.setdefault("bytecode?", {
    "doc": "checks if given value is of type :bytecode",
    "example": ["code: [print 1 + 2]\nbcode: to :bytecode code\n\n"
                "print bytecode? bcode      ; true\nprint bytecode? code       ; false"],
})

_I64_MAX = 2**63 - 1

_I64_MIN = -2**63

@pymeta(args={"value": [":any"]}, returns=":logical",
        doc="checks if given value is of type :errorKind",
        example=[
            "errorKind? to :errorKind \"Some error kind\"\n; => true\nerrorKind? genericError\n; => true",
        ],
        attrs={})
@impl("errorKind?")
def _error_kind_q(ev, args):
    return V.Logical(args[0].kind == "errorkind")

@pymeta(args={"value": [":any"]}, returns=":logical",
        doc="checks if given value is of type :integer",
        example=[
            "print integer? 123                  ; true\nprint integer? \"hello\"              ; false",
            "integer?.big 123                    ; => false\ninteger?.big 12345678901234567890   ; => true",
        ],
        attrs={"big": {"types": [":logical"], "description": "check if, internally, it's a bignum"}})
@impl("integer?")
def _integer_q(ev, args):
    v = args[0]
    if _big_attr_present(ev):
        return V.Logical(v.kind == "integer" and not _int64_fits(v.data))
    return V.Logical(v.kind == "integer")

@pymeta(args={"value": [":any"]}, returns=":logical",
        doc="checks if given value is of type :rational",
        example=[
            "r: to :rational 3.14        ; r: 157/50\n\nprint rational? r           ; true\nprint rational? 3.14        ; false",
        ],
        attrs={"big": {"types": [":logical"], "description": "check if, internally, it's a bignum"}})
@impl("rational?")
def _rational_q(ev, args):
    v = args[0]
    if _big_attr_present(ev):
        if v.kind != "rational":
            return V.Logical(False)
        fr = v.data
        return V.Logical(not _int64_fits(fr.numerator) or not _int64_fits(fr.denominator))
    return V.Logical(v.kind == "rational")

@pymeta(args={"value": [":any"]}, returns=":logical",
        doc="checks if given value is of type :quantity",
        example=[
            "print quantity? 1:m         ; true\nprint quantity? 2:yd2       ; true    \n\nprint quantity? 3           ; false",
        ],
        attrs={"big": {"types": [":logical"], "description": "check if, internally, it's a bignum"}})
@impl("quantity?")
def _quantity_q(ev, args):
    v = args[0]
    if _big_attr_present(ev):
        if v.kind != "quantity" or v.value.kind != "rational":
            return V.Logical(False)
        fr = v.value.data
        return V.Logical(not _int64_fits(fr.numerator) or not _int64_fits(fr.denominator))
    return V.Logical(v.kind == "quantity")

for _name, _kinds in _PREDICATES.items():
    if _name in ("nothing?",):
        continue

    def _pred(ev, args, _kinds=_kinds):
        return V.Logical(args[0].kind in _kinds)

    _meta = _PREDICATE_META.get(_name, {})
    impl(_name)(pymeta(
                  args=_meta.get("args", {"value": [":any"]}),
                  returns=":logical",
                  doc=_meta.get("doc", f"checks if given value is of type {'/'.join(_kinds)}"),
                  example=_meta.get("example"),
                  attrs={})(_pred))

@pymeta(args={"type": [":type", ":string", ":word", ":literal"]}, returns=":logical",
        doc="checks if given type is defined",
        example=[
            "defined? :cat\n; => false\ndefined? \"cat\"\n; => false\ndefined? 'cat\n; => false\n\ndefine :cat [\n    init: constructor [name :string age :integer]\n]\n\ndefined? :cat\n; => true\ndefined? \"cat\"\n; => true\ndefined? 'cat\n; => true\n\ndefined? :dog\n; => false",
        ],
        attrs={})
@impl("defined?")
def _defined(ev, args):
    # upstream Types.nim: checks if a given *type* is defined - not whether a
    # symbol exists. A :type argument asks about that builtin/custom type; a
    # String/Literal/Word argument first looks for a builtin value kind of
    # that name, then for a custom type registered with ``define``.
    a = args[0]
    if a.kind == "type":
        name = str(a.data)
        if name.lower() in V.TYPES:
            return V.Logical(True)
        return V.Logical(ev.ctx.library.lookup_type(name) is not None)
    name = a.data if isinstance(a, (V.Literal, V.Word, V.String)) else V.to_string(a)
    lowered = str(name).lower()
    if lowered in V.TYPES:
        return V.Logical(True)
    return V.Logical(ev.ctx.library.lookup_type(str(name)) is not None)

# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .builtin
@pymeta(args={"value": [":any"]}, returns=":logical",
        doc="checks if given value is of type :function",
        example=[
            "print function? $[x][2*x]       ; true\nprint function? var 'print      ; true\nprint function? \"print\"         ; false\nprint function? 123             ; false",
            "f: function [x][x+2]\n\nfunction? var'f                 ; => true\nfunction? var'print             ; => true\nfunction?.builtin var'f         ; => false\nfunction?.builtin var'print     ; => true",
        ],
        attrs=[])
@impl("function?")
def _function_q(ev, args):
    return V.Logical(args[0].kind == "function")


def _type_name(v: V.Value) -> str:
    if v.kind == "object":
        proto = getattr(v, "proto", None)
        name = getattr(proto, "data", None)
        if name:
            return name
    return v.kind


def _build_object(ev, name: str, spec: dict, value: V.Value) -> V.Value:
    """Create an instance of a user type from a block/dictionary of values."""
    fields = spec.get("fields") or []
    methods = spec.get("methods") or {}
    defaults = spec.get("defaults") or {}
    obj = V.Object(proto=V.Type(name))
    # prototype default values are copied into the instance (upstream copies
    # the prototype content into every object)
    for key, value in defaults.items():
        obj.data[key] = value
    # Methods live on the (library-registered) prototype, not in the
    # instance's member table - upstream keeps instances data-only, which is
    # why printing an object never shows its methods. Member lookup falls
    # back to the spec (see collections.get_value).
    if isinstance(value, V.Dictionary):
        ordered = {}
        for field in fields:
            if field in value.data:
                ordered[field] = value.data[field]
        for key, item in value.data.items():
            if key not in ordered:
                ordered[key] = item
        obj.data.update(ordered)
    elif isinstance(value, (V.Block, V.Inline)):
        items = value.data
        # initializer method?
        init = (spec.get("methods") or {}).get("init")
        if isinstance(init, V.Function):
            for key in fields:
                obj.data.setdefault(key, V.NULL)
            previous_this = ev.ctx.this_obj
            ev.ctx.this_obj = obj
            try:
                ev.call(init, list(items), name="init")
            finally:
                ev.ctx.this_obj = previous_this
            return obj
        for i, field in enumerate(fields):
            if i < len(items):
                obj.data[field] = items[i]
            else:
                obj.data.setdefault(field, V.NULL)
    else:
        if fields:
            obj.data[fields[0]] = value
    return obj


def _int64_fits(n: int) -> bool:
    return _I64_MIN <= n <= _I64_MAX


def _big_attr_present(ev):
    from . import attr_present, MISSING
    return attr_present(ev, "big") is not MISSING


@pymeta(args={"field": [":literal"]}, returns=":method",
        doc="create a sort descriptor method automatically using given type field",
        example=[
            "define :cat [\n    init: constructor [name :string age :integer]\n    compare: sortable 'age\n]\n\nsnowflake: to :cat [\"Snowflake\" 3]\nsmith: to :cat [\"Smith\" 6]\n\ncompare snowflake smith\n; => -1\nsnowflake < smith\n; => true",
        ],
        attrs={})
@builtin("sortable", arity=1)
def _sortable(ev, args):
    """Port of upstream's ``sortable 'field`` (Types.nim): create a ``compare``
    method that orders objects by the given field - the same comparison body
    upstream generates (``1`` / ``0`` / ``neg 1``)."""
    from .. import parser as P
    from .core import make_function

    field = args[0]
    name = field.data if isinstance(field, (V.Literal, V.Word, V.String)) else V.to_string(field)
    body = P.parse(
        f"if this\\{name} > that\\{name} [return 1]\n"
        f"if this\\{name} = that\\{name} [return 0]\n"
        f"return neg 1\n"
    )
    return make_function(ev, V.Block([V.Word("that")]), body,
                         name="compare", method=True)


@pymeta(args={"arguments": [":literal", ":block"]}, returns=":method",
        doc="create a type constructor method automatically using given arguments",
        example=[
            "define :cat [\n    init: constructor [nick :string]\n\n    meow: method [][\n        print [this\\nick \":\" \"'meow!'\"\n    ]\n]\n\nsnowflake: to :cat [15]\n; Assertion | [is? :string nick]\n;     error |\n\nsnowflake: to :cat [\"Snowflake\"]\nsnowflake\\meow\n; Snowflake: 'meow!'",
        ],
        attrs={})
@builtin("constructor", arity=1)
def _constructor(ev, args):
    """Port of upstream's ``constructor [nick :string]`` (Types.nim): generate
    an implicit constructor method assigning every parameter to a member of
    the same name (``\\nick: nick`` ...). Upstream returns nothing when the
    parameter list is not made of words/literals/strings/types; pyart raises a
    clear error instead of silently registering no constructor."""
    from .. import parser as P
    from .core import make_function

    arg = args[0]
    if isinstance(arg, V.Literal):
        items = [arg]
    elif isinstance(arg, V.Block):
        items = list(arg.data)
    else:
        fail("constructor expects a block of parameters", "Type Error")
    if not all(isinstance(i, (V.Word, V.Literal, V.String, V.Type)) for i in items):
        fail("cannot generate constructor from given parameters", "Value Error")
    lines = []
    for i in items:
        if isinstance(i, V.Type):
            continue
        p = i.data
        lines.append(f"\\{p}: {p}")
    body = P.parse("\n".join(lines) + ("\n" if lines else ""))
    return make_function(ev, V.Block(list(items)), body,
                         name="init", method=True)

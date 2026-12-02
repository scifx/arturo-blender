"""
comparison.py - Comparison.nim port (upstream Arturo standard library).

Upstream source : `src/library/Comparison.nim` (arturo-lang/arturo, revision
``c39990de95b7bdc0b99ad58bc072bafa33b9f43f``).
Documentation   : https://arturo-lang.io/documentation/library/comparison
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
@pymeta(args={"valueA": [":any"], "valueB": [":any"]}, returns=":logical",
        doc="check if valueA = valueB (equality)",
        example=[
            "equal? 5 2            ; => false\nequal? 5 6-1          ; => true\n\nprint 3=3             ; true",
        ],
        attrs={})
@impl("equal?")
def _equal(ev, args):
    a, b = args
    if a.kind == b.kind:
        if a.kind in ("integer", "string", "logical", "char"):
            return V.TRUE if a.data == b.data else V.FALSE
    return V.Logical(V.same_value(a, b))

@pymeta(args={"valueA": [":any"], "valueB": [":any"]}, returns=":logical",
        doc="check if valueA <> valueB (not equal)",
        example=[
            "notEqual? 5 2         ; => true\nnotEqual? 5 6-1       ; => false\n\nprint 2<>3            ; true",
        ],
        attrs={})
@impl("notEqual?")
def _not_equal(ev, args):
    return V.Logical(not V.same_value(args[0], args[1]))

@pymeta(args={"valueA": [":any"], "valueB": [":any"]}, returns=":logical",
        doc="check if given values are exactly the same (identity)",
        example=[
            "same? 1 2           ; => false\nsame? 3 3           ; => true\nsame? 3 3.0         ; => false",
        ],
        attrs={})
@impl("same?")
def _same(ev, args):
    a, b = args
    # ``same?`` is stricter than ``=``: ``same? 1 1.0`` is false
    if a is b:
        return V.Logical(True)
    if a.kind != b.kind and not {a.kind, b.kind} <= {"block", "inline"}:
        return V.Logical(False)
    return V.Logical(V.same_value(a, b))

@pymeta(args={"valueA": [":any"], "valueB": [":any"]}, returns=":logical",
        doc="check if valueA < valueB (less than)",
        example=[
            "less? 5 2             ; => false\nless? 5 6+1           ; => true\n\nprint 2<3             ; true",
        ],
        attrs={})
@impl("less?")
def _less(ev, args):
    return V.Logical(compare(args[0], args[1], ev=ev) < 0)

@pymeta(args={"valueA": [":any"], "valueB": [":any"]}, returns=":logical",
        doc="check if valueA =< valueB (less than or equal)",
        example=[
            "lessOrEqual? 5 2      ; => false\nlessOrEqual? 5 6-1    ; => true\n\nprint 2=<3            ; true",
        ],
        attrs={})
@impl("lessOrEqual?")
def _less_eq(ev, args):
    return V.Logical(compare(args[0], args[1], ev=ev) <= 0)

@pymeta(args={"valueA": [":any"], "valueB": [":any"]}, returns=":logical",
        doc="check if valueA > valueB (greater than)",
        example=[
            "greater? 5 2          ; => true\ngreater? 5 6-1        ; => false\n\nprint 3>2             ; true",
        ],
        attrs={})
@impl("greater?")
def _greater(ev, args):
    return V.Logical(compare(args[0], args[1], ev=ev) > 0)

@pymeta(args={"valueA": [":any"], "valueB": [":any"]}, returns=":logical",
        doc="check if valueA >= valueB (greater than or equal)",
        example=[
            "greaterOrEqual? 5 2   ; => true\ngreaterOrEqual? 5 4-1 ; => false\n\nprint 2>=2            ; true",
        ],
        attrs={})
@impl("greaterOrEqual?")
def _greater_eq(ev, args):
    return V.Logical(compare(args[0], args[1], ev=ev) >= 0)

@pymeta(args={"value": [":any"], "rangeFrom": [":any"], "rangeTo": [":any"]}, returns=":logical",
        doc="check if given value is between the given values (inclusive)",
        example=[
            "between? 1 2 3      ; => false\nbetween? 2 0 3      ; => true\nbetween? 3 2 3      ; => true\nbetween? 3 3 2      ; => true\n\n1 <=> 2 3           ; => false\n1 <=> 3 2           ; => false\n2 <=> 0 3           ; => true\n2 <=> 3 0           ; => true\n3 <=> 2 3           ; => true",
        ],
        attrs={})
@impl("between?")
def _between(ev, args):
    x, a, b = args
    return V.Logical(compare(x, a, ev=ev) >= 0 and compare(x, b, ev=ev) <= 0)

@pymeta(args={"valueA": [":any"], "valueB": [":any"]}, returns=":integer",
        doc="compare given values and return -1, 0, or 1 based on the result",
        example=[
            "compare 1 2           ; => -1\ncompare 3 3           ; => 0\ncompare 4 3           ; => 1",
        ],
        attrs={})
@builtin("compare", arity=2)
def _compare(ev, args):
    from . import compare

    return V.Integer(compare(args[0], args[1], ev=ev))

"""
logic.py - Logic.nim port (upstream Arturo standard library).

Upstream source : `src/library/Logic.nim` (arturo-lang/arturo, revision
``c39990de95b7bdc0b99ad58bc072bafa33b9f43f``).
Documentation   : https://arturo-lang.io/documentation/library/logic
Tracking        : docs/ARTURO_PORT_PLAN.md
"""
from __future__ import annotations

import math
import re as _re
from fractions import Fraction
from typing import Dict, List

from .. import values as V
from ..py import pymeta, pyword
from .. import reflection as R
from ..evaluator import ArturoError, BreakSignal, ContinueSignal, ReturnSignal
from . import *
from . import inplace, is_plain_num
from . import (VOID, attr, attr_true, builtin, collection_size, compare,
               fail, impl, is_num, num_result, print_value, seq_of, to_float,
               to_int, to_number, write_out)
@pymeta(args={"valueA": [":logical", ":block"], "valueB": [":logical", ":block"]}, returns=":logical",
        doc="return the logical AND for the given values",
        example=[
            "x: 2\ny: 5\n\nif and? x=2 y>5 [\n    print \"yep, that's correct!\"]\n]\n\n; yep, that's correct!",
        ],
        attrs={})
@impl("and?")
def _and_q(ev, args):
    maybe = False
    for arg in args:
        value = _truth3(ev.do_block(arg) if isinstance(arg, V.Block) else arg)
        if value is False:
            return V.Logical(False)
        if value == "maybe":
            maybe = True
    return V.Logical("maybe") if maybe else V.Logical(True)

@pymeta(args={"valueA": [":logical", ":block"], "valueB": [":logical", ":block"]}, returns=":logical",
        doc="return the logical OR for the given values",
        example=[
            "x: 2\ny: 4\n\nif or? x=2 y>5 [\n    print \"yep, that's correct!\"\n]\n\n; yep, that's correct!",
        ],
        attrs={})
@impl("or?")
def _or_q(ev, args):
    maybe = False
    for arg in args:
        value = _truth3(ev.do_block(arg) if isinstance(arg, V.Block) else arg)
        if value is True:
            return V.Logical(True)
        if value == "maybe":
            maybe = True
    return V.Logical("maybe") if maybe else V.Logical(False)

@pymeta(args={"value": [":logical", ":block"]}, returns=":logical",
        doc="return the logical complement of the given value",
        example=[
            "ready: false\nif not? ready [\n    print \"we're still not ready!\"\n]\n\n; we're still not ready!",
        ],
        attrs={})
@impl("not?")
def _not_q(ev, args):
    value = args[0]
    if isinstance(value, V.Block):
        value = ev.do_block(value)
    truth = _truth3(value)
    if truth == "maybe":
        return V.Logical("maybe")
    return V.Logical(not truth)

@pymeta(args={"valueA": [":logical", ":block"], "valueB": [":logical", ":block"]}, returns=":logical",
        doc="return the logical NOR for the given values",
        example=[
            "x: 2\ny: 3\n\nswitch nor? x>2 y=3\n    -> print \"yep, that's correct!\"\n    -> print \"nope, that's not correct\n\n; nope, that's not correct",
        ],
        attrs={})
@impl("nor?")
def _nor_q(ev, args):
    return V.Logical(not (V.is_true(args[0]) or V.is_true(args[1])))

@pymeta(args={"valueA": [":logical", ":block"], "valueB": [":logical", ":block"]}, returns=":logical",
        doc="return the logical XNOR for the given values",
        example=[
            "x: 2\ny: 3\n\nswitch xnor? x=2 y=3\n    -> print \"yep, that's correct!\"\n    -> print \"nope, that's not correct\n\n; yep, that's correct!",
        ],
        attrs={})
@impl("xnor?")
def _xnor_q(ev, args):
    return V.Logical(V.is_true(args[0]) == V.is_true(args[1]))

@pymeta(args={"conditions": [":block"]}, returns=":logical",
        doc="check if any of the values in given block is true",
        example=[
            "if any? @[false 3=4 2>1] \n    -> print \"yes, one (or more) of the values is true\"\n; yes, one (or more) of the values is true",
            "print any? @[false false false]\n; false",
        ],
        attrs={})
@builtin("any?", arity=1)
def _any_q(ev, args):
    block = args[0]
    if not isinstance(block, V.Block):
        return V.Logical(V.is_true(block))
    for item in block.data:
        value = ev.do_block(item) if isinstance(item, V.Block) else item
        if value.kind == "logical" and value.data is True:
            return V.Logical(True)
    return V.Logical(False)

@pymeta(args={"conditions": [":block"]}, returns=":logical",
        doc="check if all values in given block are true",
        example=[
            "if all? @[2>1 \"DONE\"=upper \"done\" true] \n    -> print \"yes, all are true\"\n; yes, all are true",
            "print all? @[true false true true]\n; false",
            "all? []\n; => true",
        ],
        attrs={})
@builtin("all?", arity=1)
def _all_q(ev, args):
    block = args[0]
    if not isinstance(block, V.Block):
        return V.Logical(V.is_true(block))
    for item in block.data:
        value = ev.do_block(item) if isinstance(item, V.Block) else item
        if not (value.kind == "logical" and value.data is True):
            return V.Logical(False)
    return V.Logical(True)

@pymeta(args={"valueA": [":logical", ":block"], "valueB": [":logical", ":block"]}, returns=":logical",
        doc="return the logical XOR for the given values",
        example=[
            "x: 2\ny: 3\n\nswitch xor? x=2 y=3\n    -> print \"yep, that's correct!\"\n    -> print \"nope, that's not correct\n\n; nope, that's not correct",
        ],
        attrs={})
@builtin("xor?", arity=2)
def _xor_q(ev, args):
    left, right = _truth3(args[0]), _truth3(args[1])
    if left == "maybe" or right == "maybe":
        return V.Logical("maybe")
    return V.Logical(left != right)

@pymeta(args={"valueA": [":logical", ":block"], "valueB": [":logical", ":block"]}, returns=":logical",
        doc="return the logical NAND for the given values",
        example=[
            "x: 2\ny: 3\n\nswitch nand? x=2 y=3 \n    -> print \"yep, that's correct!\"\n    -> print \"nope, that's not correct\n\n; nope, that's not correct",
        ],
        attrs={})
@builtin("nand?", arity=2)
def _nand_q(ev, args):
    left, right = _truth3(args[0]), _truth3(args[1])
    if left is False or right is False:
        return V.Logical(True)
    if left == "maybe" or right == "maybe":
        return V.Logical("maybe")
    return V.Logical(False)

@pymeta(args={"value": [":any"]}, returns=":logical",
        doc="returns true if given value is true; otherwise, it returns false",
        example=[
            "print true? 1 = 2           ; false\nprint true? 1 <> 2          ; true\nprint true? even? 2         ; true\n\nprint true? [1 2 3]         ; false",
        ],
        attrs={})
@impl("true?")
def _true_q(ev, args):
    v = args[0]
    return V.Logical(v.kind == "logical" and v.data is True)

@pymeta(args={"value": [":any"]}, returns=":logical",
        doc="returns true if given value is false; otherwise, it returns false",
        example=[
            "print false? 1 = 2          ; true\nprint false? 1 <> 2         ; false\nprint false? odd? 2         ; true\n\nprint false? [1 2 3]        ; false",
        ],
        attrs={})
@impl("false?")
def _false_q(ev, args):
    v = args[0]
    return V.Logical(v.kind == "logical" and v.data is False)


def _truth3(v):
    """Three-valued truth: ``True`` / ``False`` / ``"maybe"``."""
    if v.kind == "logical" and v.data == "maybe":
        return "maybe"
    return V.is_true(v)


@pyword(name="none?")
def none_q(ev: "Evaluator", x: V.Value) -> V.Value:
    """check whether none of the items match (inverse of `any?`)"""
    result = _any_q(ev, [x])
    return V.Logical(not V.is_true(result))

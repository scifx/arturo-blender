"""
exceptions.py - Exceptions.nim port (upstream Arturo standard library).

Upstream source : `src/library/Exceptions.nim` (arturo-lang/arturo, revision
``c39990de95b7bdc0b99ad58bc072bafa33b9f43f``).
Documentation   : https://arturo-lang.io/documentation/library/exceptions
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
# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .verbose
@pymeta(args={"action": [":block", ":bytecode"]}, returns=[":null", ":error"],
        doc="perform action and catch possible errors",
        example=[
            "err: try [\n    ; let's try something dangerous\n    print 10 / 0\n]\n\ntype err\n; => :error\n\n; Tips: mixing errors and returned values\n\nf: $[][ throw \"some error\" ]\ng: $[][ return \"hi\" ]\n\n(genericError = err: <= try -> val: f)?\n    -> print err\n    -> print val\n; => Generic Error: some error\n\n(genericError = err: <= try -> val: g)?\n    -> print err\n    -> print val\n; => hi",
        ],
        attrs=[])
@impl("try")
def _try(ev, args):
    try:
        ev.do_block(args[0])
        # upstream pushes VNULL: `try` yields an error value or null, never the
        # action's result
        return V.NULL
    except ArturoError as err:
        return err.to_value()
    except (BreakSignal, ContinueSignal, ReturnSignal):
        raise
    except ZeroDivisionError:
        return ArturoError("Arithmetic Error", "Division by zero").to_value()
    except Exception as err:  # upstream: any CatchableError becomes an error value
        return ArturoError("Script Error", f"{type(err).__name__}: {err}").to_value()

@pymeta(args={"action": [":block", ":bytecode"]}, returns=":logical",
        doc="perform action, and return true if errors were thrown",
        example=[
            "throws? [\n    1 + 2\n] \n; => false\n\nthrows? -> 1/0\n; => true",
        ],
        attrs={})
@impl("throws?")
def _throws(ev, args):
    try:
        ev.do_block(args[0])
        return V.Logical(False)
    except ArturoError:
        return V.Logical(True)
    except Exception:  # upstream: any CatchableError counts as thrown
        return V.Logical(True)

@pymeta(args={"message": [":string", ":errorkind"]}, returns=":nothing",
        doc="throw an error with given message",
        example=[
            "err: try -> throw \"Page not found\"\nerr\\kind\n; => Generic Error\nerr\\message\n; => Page not found\n\n; or you can alternatively use custom errorKind\n\npageNotFound: to :errorKind \"404: Page not Found\"\n\nerr: try -> throw.as: pageNotFound \"Seems that the page does not exist\"\nerr\\kind\n; => 404: Page not Found\nerr\\message\n; => Seems that the page does not exist\n\n; Or even use the :errorKind's label as the message itself\n\nerr: try -> throw pageNotFound\nerr\\kind\n; => 404: Page not Found\nerr\\message\n; => 404: Page not Found",
        ],
        attrs={"as": {"types": [":errorkind"], "description": "consider the error as one of given subtype"}})
@impl("throw")
def _throw(ev, args):
    value = args[0]
    kind = attr(ev, "as", None)
    if isinstance(value, V.Error):
        raise ArturoError(V.to_string(value.data.get("kind", V.String("User Error"))),
                          V.to_string(value.data.get("message", V.String(""))) )
    # upstream (Exceptions.nim): `.as` wins, then an :errorKind argument,
    # otherwise the generic runtime error kind; an :errorKind also becomes
    # the message itself
    if isinstance(kind, V.ErrorKind):
        label = kind.data
    elif isinstance(value, V.ErrorKind):
        label = value.data
    else:
        label = "Runtime Error"
    if value.kind == "errorkind":
        message = value.data
    else:
        message = V.to_string(value)
    raise ArturoError(label, message)


@pyword(name="try?")
def try_q(ev: "Evaluator", block: V.Value) -> V.Value:
    """run BLOCK and answer whether it completed without an error"""
    result = _try(ev, [block])
    return V.Logical(not (result.kind == "error"))

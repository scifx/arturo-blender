"""
statistics.py - Statistics.nim port (upstream Arturo standard library).

Upstream source : `src/library/Statistics.nim` (arturo-lang/arturo, revision
``c39990de95b7bdc0b99ad58bc072bafa33b9f43f``).
Documentation   : https://arturo-lang.io/documentation/library/statistics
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
               to_int, to_number, write_out, range_values)

from . import _aggregate, _int_items
@pymeta(args={"collection": [":block", ":range"]}, returns=":floating",
        doc="get average from given collection of numbers",
        example=[
            "print average [2 4 5 6 7 2 3]\n; 4.142857142857143",
        ],
        attrs={})
@impl("average")
def _average(ev, args):
    value = args[0]
    if value.kind in ("block", "inline"):
        ints = _int_items(value.data)
        if ints:
            return num_result(sum(ints) / len(ints))
    elif value.kind == "range":
        start, stop, step = value.data
        if not isinstance(start, float) and not isinstance(stop, float):
            rng = range_values(value)
            if len(rng):
                return num_result(sum(rng) / len(rng))

    def mean(items):
        total = 0
        for item in items:
            total += to_number(item)
        return num_result(total / len(items)) if isinstance(total, int) else V.Floating(total / len(items))

    return _aggregate(ev, args, mean)

@pymeta(args={"collection": [":block"]}, returns=[":null", ":integer", ":floating"],
        doc="get median from given collection of numbers",
        example=[
            "print median [2 4 5 6 7 2 3]\n; 6\n\nprint median [1 5 2 3 4 7 9 8]\n; 3.5",
        ],
        attrs={})
@impl("median")
def _median(ev, args):
    values = sorted(_stats_values(args[0]))
    if not values:
        return V.NULL
    n = len(values)
    if n % 2:
        value = values[n // 2]
        return V.Integer(int(value)) if value == int(value) else V.Floating(value)
    # upstream divides with `//`, i.e. always yields a Floating value
    return V.Floating((values[n // 2 - 1] + values[n // 2]) / 2)

# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .sample
@pymeta(args={"collection": [":block"]}, returns=":floating",
        doc="get population variance of given collection of numbers",
        example=[
            "arr:  [1 2 3 4]\narr2: [3 120 4 7 87 2 6 34]\n\nprint variance arr          ; 1.25\nprint variance arr2         ; 1824.109375\n\nvariance.sample arr         ; => 1.666666666666667\nvariance.sample arr2        ; => 2084.696428571428",
        ],
        attrs=[])
@impl("variance")
def _variance(ev, args):
    values = _stats_values(args[0])
    if not values:
        return V.Floating(0.0)
    mean = sum(values) / len(values)
    return V.Floating(sum((x - mean) ** 2 for x in values) / len(values))

# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .sample
@pymeta(args={"collection": [":block"]}, returns=":floating",
        doc="get population standard deviation of given collection of numbers",
        example=[
            "arr:  [1 2 3 4]\narr2: [3 120 4 7 87 2 6 34]\n\nprint deviation arr         ; 1.118033988749895\nprint deviation arr2        ; 42.70959347734417\n\ndeviation.sample arr        ; => 1.290994448735806\ndeviation.sample arr2       ; => 45.65847597731914",
        ],
        attrs=[])
@impl("deviation")
def _deviation(ev, args):
    values = _stats_values(args[0])
    if not values:
        return V.Floating(0.0)
    mean = sum(values) / len(values)
    return V.Floating(math.sqrt(sum((x - mean) ** 2 for x in values) / len(values)))

# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .sample
@pymeta(args={"collection": [":block"]}, returns=":floating",
        doc="get population skewness of given collection of numbers",
        example=[
            "arr:  [1 2 3 4]\narr2: [3 120 4 7 87 2 6 34]\n\nprint skewness arr          ; 0.0\nprint skewness arr2         ; 1.127950016816592\n\nskewness.sample arr         ; => 0.0\nskewness.sample arr2        ; => 1.40680083744453",
        ],
        attrs=[])
@impl("skewness")
def _skewness(ev, args):
    values = _stats_values(args[0])
    n = len(values)
    if n < 2:
        return V.Floating(0.0)
    mean = sum(values) / n
    m2 = sum((x - mean) ** 2 for x in values) / n
    m3 = sum((x - mean) ** 3 for x in values) / n
    if m2 == 0:
        return V.Floating(0.0)
    return V.Floating(m3 / (m2 ** 1.5))

# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .sample
@pymeta(args={"collection": [":block"]}, returns=":floating",
        doc="get population kurtosis of given collection of numbers",
        example=[
            "arr:  [1 2 3 4]\narr2: [3 120 4 7 87 2 6 34]\n\nprint kurtosis arr          ; -1.36\nprint kurtosis arr2         ; -0.3863717894076322\n\nkurtosis.sample arr         ; => -1.200000000000001\nkurtosis.sample arr2        ; => 0.5886192422439724",
        ],
        attrs=[])
@impl("kurtosis")
def _kurtosis(ev, args):
    values = _stats_values(args[0])
    n = len(values)
    if n < 2:
        return V.Floating(0.0)
    mean = sum(values) / n
    m2 = sum((x - mean) ** 2 for x in values) / n
    m4 = sum((x - mean) ** 4 for x in values) / n
    if m2 == 0:
        return V.Floating(0.0)
    return V.Floating(m4 / (m2 ** 2) - 3)


def _stats_values(value: V.Value) -> List[float]:
    items = value.data if isinstance(value, V.Block) else list(seq_of(value))
    return [to_float(v) for v in items]

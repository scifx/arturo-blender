"""
nimrational.py - faithful port of Arturo's ``toRational(float)``.

The reference implementation (``src/vm/values/custom/vrational.nim``) does
NOT convert floats to the exact binary rational.  It runs a
continued-fraction (Stern-Brocot convergent) algorithm bounded by
``high(int) shr 32`` (i.e. 2**31 - 1 for int64) and yields the best
convergent found; when the reciprocal explodes past ``high(int32)`` the
original float is wrapped in a big rational (exact binary value) instead.
This is why e.g. ``0.0254`` becomes ``127//5000`` (a reparse-perfect
rational) while ``1.602176565e-19`` keeps its exact binary form.

Reproducing this bit-for-bit matters for quantity equality tests such as
``1`barn = 100`fm2``.
"""
from __future__ import annotations

from fractions import Fraction

_INT_SHR = 2**31 - 1          # high(int) shr (sizeof(int) div 2 * 8)
_INT32_MAX = float(2**31 - 1)
_BIG = float(2**63)           # abs(x) >= 2**63 -> exact big rational


def nim_to_rational_float(x: float) -> Fraction:
    if x != x:  # NaN
        return Fraction(0)
    when_gmp_big = abs(x) >= _BIG and abs(x) != float("inf")
    if when_gmp_big:
        # GMP builds wrap huge floats in an exact big rational
        return Fraction(x)

    n = _INT_SHR
    m11, m22 = 1, 1
    m12, m21 = 0, 0
    initial = x
    ai = int(x)
    while m21 * ai + m22 <= n:
        m12, m11 = m11, m12
        m22, m21 = m21, m22
        m11 = m12 * ai + m11
        m21 = m22 * ai + m21
        if x == float(ai):
            return Fraction(m11, m21)
        x = 1.0 / (x - float(ai))
        if x > _INT32_MAX:  # NB: positive-only, exactly like the Nim code
            if m11 == 0 or m21 == 0:
                return Fraction(initial)
            return Fraction(m11, m21)
        ai = int(x)
    return Fraction(m11, m21)


def nim_to_rational(x: float) -> Fraction:
    return nim_to_rational_float(x)

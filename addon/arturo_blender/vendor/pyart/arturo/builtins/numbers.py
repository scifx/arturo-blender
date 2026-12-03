"""
numbers.py - math, trigonometry, statistics and number predicates.
"""
from __future__ import annotations

import cmath
import math
import random as _random
from fractions import Fraction
from typing import List

from .. import values as V
from ..py import pyword, pymeta
from ..evaluator import ArturoError, MISSING
from . import *
from . import (attr, attr_true, fail, impl, is_num, num_result, seq_of,
               to_float, to_int, to_number, range_values)
from . import _aggregate, _concat, _int_items


_MATH_META = {
    'sin': {
        'doc': 'calculate the sine of given angle',
        'example': [
            'print sin 0                 ; 0.0\nprint sin 0.3               ; 0.2955202066613395\nprint sin 1.0               ; 0.8414709848078965',
            'sin to :complex [1 1]\n; => 0.4983370305551868-0.5910838417210451i',
        ],
    },
    'cos': {
        'doc': 'calculate the cosine of given angle',
        'example': [
            'print cos 0                 ; 1.0\nprint cos 0.3               ; 0.955336489125606\nprint cos 1.0               ; 0.5403023058681398',
            'cos to :complex [1 1]\n; => 0.8337300251311491-0.9888977057628651i',
        ],
    },
    'tan': {
        'doc': 'calculate the tangent of given angle',
        'example': [
            'print tan 0                 ; 0.0\nprint tan 0.3               ; 0.3093362496096232\nprint tan 1.0               ; 1.557407724654902',
            'tan to :complex [1 1]\n; => 0.2717525853195119+1.083923327338695i',
        ],
    },
    'sec': {
        'doc': 'calculate the secant of given angle',
        'example': [
            'print sec 0                 ; 1.0\nprint sec 0.3               ; 1.046751601538086\nprint sec 1.0               ; 1.850815717680925',
            'sec to :complex [1 1]\n; => 0.4983370305551868+0.591083841721045i',
        ],
    },
    'csec': {
        'doc': 'calculate the cosecant of given angle',
        'example': [
            'print csec 0                ; inf\nprint csec 0.3              ; 3.383863361824123\nprint csec 1.0              ; 1.188395105778121',
            'csec to :complex [1 1]  \n; => 0.6215180171704283-0.3039310016284264i',
        ],
    },
    'sinh': {
        'doc': 'calculate the hyperbolic sine of given angle',
        'example': [
            'print sinh 0                ; 0.0\nprint sinh 0.3              ; 0.3045202934471426\nprint sinh 1.0              ; 1.175201193643801',
            'sinh to :complex [1 1]\n; => 0.6349639147847361+1.298457581415977i',
        ],
    },
    'cosh': {
        'doc': 'calculate the hyperbolic cosine of given angle',
        'example': [
            'print cosh 0                ; 1.0\nprint cosh 0.3              ; 1.04533851412886\nprint cosh 1.0              ; 1.543080634815244',
            'cosh to :complex [2 1]\n; => 2.032723007019666+3.0518977991518i',
        ],
    },
    'tanh': {
        'doc': 'calculate the hyperbolic tangent of given angle',
        'example': [
            'print tanh 0            ; 0.0\nprint tanh 0.3          ; 0.2913126124515909\nprint tanh 1.0          ; 0.7615941559557649',
            'tanh to :complex [1 1]\n; => 1.083923327338695+0.2717525853195117i',
        ],
    },
    'sech': {
        'doc': 'calculate the hyperbolic secant of given angle',
        'example': [
            'print sech 0                ; 1.0\nprint sech 0.3              ; 0.9566279119002483\nprint sech 1.0              ; 0.6480542736638855',
            'sech to :complex [1 1]\n; => 0.4983370305551868-0.5910838417210451i',
        ],
    },
    'asin': {
        'doc': 'calculate the inverse sine of given angle',
        'example': [
            'print asin 0                ; 0.0\nprint asin 0.3              ; 0.3046926540153975\nprint asin 1.0              ; 1.570796326794897',
            'asin to :complex @[pi 1]\n; => 1.248543032813438+1.867114393160262i',
        ],
    },
    'acos': {
        'doc': 'calculate the inverse cosine of given angle',
        'example': [
            'print acos 0                ; 1.570796326794897\nprint acos 0.3              ; 1.266103672779499\nprint acos 1.0              ; 0.0',
            'acos to :complex @[pi 1]\n; => 0.3222532939814587-1.86711439316026i',
        ],
    },
    'atan': {
        'doc': 'calculate the inverse tangent of given angle',
        'example': [
            'print atan 0                ; 0.0\nprint atan 0.3              ; 0.2914567944778671\nprint atan 1.0              ; 0.7853981633974483',
            'atan to :complex @[pi 1]\n; => 1.287340574324392+0.08505998507745416i',
        ],
    },
    'asec': {
        'doc': 'calculate the inverse secant of given angle',
        'example': [
            'print asec 0                ; nan\nprint asec 45               ; 1.548572275176629\nprint asec 5                ; 1.369438406004566',
            'asec to :complex @[pi 1]\n; => 1.278970729150485+0.09591398081723231i',
        ],
    },
    'asinh': {
        'doc': 'calculate the inverse hyperbolic sine of given angle',
        'example': [
            'print asinh 0               ; 0.0\nprint asinh 0.3             ; 0.2956730475634224\nprint asinh 1.0             ; 0.881373587019543',
            'asinh to :complex @[pi 1]\n; => 1.904627686970658+0.2955850342116299i',
        ],
    },
    'acosh': {
        'doc': 'calculate the inverse hyperbolic cosine of given angle',
        'example': [
            'print acosh 1.0             ; 0.0\nprint acosh 2               ; 1.316957896924817\nprint acosh 5.0             ; 2.292431669561178',
            'acosh to :complex @[pi 1]\n; => 1.86711439316026+0.3222532939814587i',
        ],
    },
    'atanh': {
        'doc': 'calculate the inverse hyperbolic tangent of given angle',
        'example': [
            'print atanh 0               ; 0.0\nprint atanh 0.3             ; 0.3095196042031118\nprint atanh 1.0             ; inf',
            'atanh to :complex @[pi 1]\n; => 0.2946214403408571+1.470828825919461i',
        ],
    },
    'asech': {
        'doc': 'calculate the inverse hyperbolic secant of given angle',
        'example': [
            'print asech 0               ; inf\nprint asech 0.45            ; 1.436685652839686\nprint asech 1               ; 0.0',
            'asech to :complex @[pi 1]\n; => 0.09591398081723221-1.278970729150485i',
        ],
    },
    'actan': {
        'doc': 'calculate the inverse cotangent of given angle',
        'example': [
            'print actan 0                   ; 1.570796326794897\nprint actan 1                   ; 0.7853981633974483\nprint actan 10.0                ; 0.09966865249116204',
            'actan to :complex @[pi 1]\n; => 0.2834557524705047-0.08505998507745414i',
        ],
    },
    'actanh': {
        'doc': 'calculate the inverse hyperbolic cotangent of given angle',
        'example': [
            'print actanh 0                  ; nan\nprint actanh 1                  ; inf\nprint actanh 10.0               ; 0.1003353477310756',
            'actanh to :complex @[pi 1]\n; => 0.2946214403408572-0.09996750087543603i',
        ],
    },
    'acsec': {
        'doc': 'calculate the inverse cosecant of given angle',
        'example': [
            'print acsec 0               ; nan\nprint acsec 1.0             ; 1.570796326794897\nprint acsec 10              ; 0.1001674211615598',
            'acsec to :complex @[pi 1]\n; => 0.2918255976444114-0.0959139808172324i',
        ],
    },
    'acsech': {
        'doc': 'calculate the inverse hyperbolic cosecant of given angle',
        'example': [
            'print acsech 0              ; inf\nprint acsech 1.0            ; 0.0\nprint acsech 10             ; 0.09983407889920758',
            'acsech to :complex @[pi 1]\n; => 0.2862356627279947-0.08847073864038091i',
        ],
    },
    'ctan': {
        'doc': 'calculate the cotangent of given angle',
        'example': [
            'print ctan 0                ; inf\nprint ctan 0.3              ; 3.232728143765828\nprint ctan 1.0              ; 0.6420926159343308',
            'ctan to :complex [1 1]\n; => 0.2176215618544027-0.8680141428959249i',
        ],
    },
    'ctanh': {
        'doc': 'calculate the hyperbolic cotangent of given angle',
        'example': [
            'print ctanh 0               ; inf\nprint ctanh 0.3             ; 3.432738430321741\nprint ctanh 1.0             ; 1.313035285499331',
            'ctanh to :complex [1 1]\n; => 0.8680141428959249-0.2176215618544027i',
        ],
    },
    'csech': {
        'doc': 'calculate the hyperbolic cosecant of given angle',
        'example': [
            'print csech 0               ; inf\nprint csech 0.3             ; 3.283853396698424\nprint csech 1.0             ; 0.8509181282393216',
            'csech to :complex [1 1]\n; => 0.3039310016284264-0.6215180171704283i',
        ],
    },
    'gamma': {
        'doc': 'calculate the gamma function for given value',
        'example': [
            'print gamma 3.0         ; 2.0\nprint gamma 10.0        ; 362880.0\nprint gamma 15          ; 87178291199.99985',
        ],
    },
}

def _num(v: V.Value):
    return to_number(v)


def _wrap(x):
    if isinstance(x, float):
        return V.Floating(x)
    return V.Integer(int(x))


def _float_fn(name, fn):
    def impl_fn(ev, args):
        value = args[0]
        if value.kind == "quantity":
            return V.Quantity(_wrap(fn(_num(value.value))), value.unit)
        if value.kind == "complex":
            fail(f"cannot apply {name} to complex", "Type Error")
        return _wrap(fn(_num(value)))

    if name == "gamma":
        # upstream declares gamma's parameter as `value` :integer :floating :rational
        args = {"value": [":integer", ":floating", ":rational"]}
    else:
        # cbrt / log10 / exp10: pyart extensions, no upstream declaration
        args = {"value": [":integer", ":floating"]}
    _meta = _MATH_META.get(name, {})
    impl(name)(pymeta(
                      args=args,
                      returns=[":floating"],
                      doc=_meta.get("doc", f"{name} of the given number"),
                      example=_meta.get("example"))(impl_fn))


def _recip(x):
    """1/x that returns signed infinity instead of raising."""
    if x == 0.0:
        return math.copysign(math.inf, x) if math.copysign(1.0, x) >= 0 else -math.inf
    try:
        return 1.0 / x
    except ZeroDivisionError:
        return math.copysign(math.inf, x)


def _nan_on_domain(fn):
    def wrapper(x):
        try:
            return fn(x)
        except ValueError:
            return float("nan")
    return wrapper


def _atanh_fn(x):
    ax = abs(x)
    if ax == 1.0:
        return math.copysign(math.inf, x)
    if ax > 1.0 or x != x:
        return float("nan")
    return math.atanh(x)


def _inv(fn):
    """fn(1/x) with signed-infinity reciprocal."""
    return lambda x: fn(_recip(x))


_TRIG_FLOAT = {
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "cot": lambda x: _recip(math.tan(x)) if math.tan(x) != 0.0 else _recip(math.tan(x)),
    "sec": lambda x: _recip(math.cos(x)),
    "csec": lambda x: _recip(math.sin(x)),
    "sinh": math.sinh,
    "cosh": math.cosh,
    "tanh": math.tanh,
    "coth": lambda x: _recip(math.tanh(x)),
    "sech": lambda x: _recip(math.cosh(x)),
    "csch": lambda x: _recip(math.sinh(x)),
    "asin": _nan_on_domain(math.asin),
    "acos": _nan_on_domain(math.acos),
    "atan": math.atan,
    "acot": lambda x: math.atan(_recip(x)),
    "asec": _nan_on_domain(lambda x: math.acos(_recip(x))),
    "acsc": _nan_on_domain(lambda x: math.asin(_recip(x))),
    "asinh": math.asinh,
    "acosh": _nan_on_domain(lambda x: math.acosh(x) if x >= 1.0 or x != x else float("nan")),
    "atanh": _atanh_fn,
    "acoth": lambda x: _atanh_fn(_recip(x)),
    "asech": _nan_on_domain(lambda x: math.acosh(_recip(x)) if _recip(x) >= 1.0 else float("nan")),
    "acsch": lambda x: math.asinh(_recip(x)),
    # upstream alias names (actan = arccot, asec = arcsec, ...)
    "actan": lambda x: math.atan(_recip(x)),
    "actanh": lambda x: _atanh_fn(_recip(x)),
    "acsec": _nan_on_domain(lambda x: math.asin(_recip(x))),
    "acsech": lambda x: math.asinh(_recip(x)),
    "ctan": lambda x: _recip(math.tan(x)),
    "ctanh": lambda x: _recip(math.tanh(x)),
    "csech": lambda x: _recip(math.sinh(x)),
}


def _csqrt(z):
    return cmath.sqrt(z)


def _clog(z):
    return cmath.log(z)


_TRIG_COMPLEX = {
    "sin": cmath.sin,
    "cos": cmath.cos,
    "tan": cmath.tan,
    "cot": lambda z: cmath.cos(z) / cmath.sin(z),
    "sec": lambda z: 1.0 / cmath.cos(z),
    "csec": lambda z: 1.0 / cmath.sin(z),
    "sinh": cmath.sinh,
    "cosh": cmath.cosh,
    "tanh": cmath.tanh,
    "coth": lambda z: cmath.cosh(z) / cmath.sinh(z),
    "sech": lambda z: 2.0 / (cmath.exp(z) + cmath.exp(-z)),
    "csch": lambda z: 2.0 / (cmath.exp(z) - cmath.exp(-z)),
    "asin": lambda z: -1j * cmath.log(1j * z + _csqrt(1.0 - z * z)),
    "acos": lambda z: -1j * cmath.log(z + _csqrt(z * z - 1.0)),
    "atan": lambda z: 0.5j * (cmath.log(1.0 - 1j * z) - cmath.log(1.0 + 1j * z)),
    "acot": lambda z: 0.5j * (cmath.log(1.0 - 1j / z) - cmath.log(1.0 + 1j / z)),
    "asec": lambda z: -1j * cmath.log(1j * _csqrt(1.0 - 1.0 / (z * z)) + 1.0 / z),
    "acsc": lambda z: -1j * cmath.log(_csqrt(1.0 - 1.0 / (z * z)) + 1j / z),
    "asinh": lambda z: cmath.log(z + _csqrt(z * z + 1.0)),
    "acosh": lambda z: cmath.log(z + _csqrt(z * z - 1.0)),
    "atanh": lambda z: 0.5 * cmath.log((1.0 + z) / (1.0 - z)),
    "acoth": lambda z: 0.5 * (cmath.log(1.0 + 1.0 / z) - cmath.log(1.0 - 1.0 / z)),
    "asech": lambda z: cmath.log(1.0 / z + _csqrt(1.0 / z + 1.0) * _csqrt(1.0 / z - 1.0)),
    "acsch": lambda z: cmath.log(1.0 / z + _csqrt(1.0 / (z * z) + 1.0)),
    "actan": lambda z: 0.5j * (cmath.log(1.0 - 1j / z) - cmath.log(1.0 + 1j / z)),
    "actanh": lambda z: 0.5 * (cmath.log(1.0 + 1.0 / z) - cmath.log(1.0 - 1.0 / z)),
    "acsec": lambda z: -1j * cmath.log(_csqrt(1.0 - 1.0 / (z * z)) + 1j / z),
    "acsech": lambda z: cmath.log(1.0 / z + _csqrt(1.0 / (z * z) + 1.0)),
    "ctan": lambda z: cmath.cos(z) / cmath.sin(z),
    "ctanh": lambda z: cmath.cosh(z) / cmath.sinh(z),
    "csech": lambda z: 2.0 / (cmath.exp(z) - cmath.exp(-z)),
}


def _quantity_in_rad(value):
    from .. import units as _U
    from ..quantities import convert_to, frac_of_value
    atoms = _U.table().try_parse("rad")
    if atoms is None:
        fail("cannot convert quantity to radians", "Conversion Error")
    converted = convert_to(value, atoms)
    return float(frac_of_value(converted.value))


def _trig_fn(name):
    ff = _TRIG_FLOAT[name]
    cf = _TRIG_COMPLEX[name]

    def impl_fn(ev, args):
        value = args[0]
        if value.kind == "quantity":
            return V.Floating(ff(_quantity_in_rad(value)))
        if value.kind == "complex":
            return V.Complex(cf(value.data))
        if value.kind == "rational":
            from ..nimrational import nim_to_rational
            result = ff(float(value.data))
            return V.Rational(nim_to_rational(result))
        return V.Floating(ff(_num(value)))

    # matches upstream's pinned declarations (param `angle`)
    _meta = _MATH_META.get(name, {})
    impl(name)(pymeta(
                      args={"angle": [":integer", ":floating", ":complex",
                                   ":rational", ":quantity"]},
                      returns=[":floating", ":complex"],
                      doc=_meta.get("doc", f"{name} of the given number"),
                      example=_meta.get("example"))(impl_fn))


for _name in [
    "sin", "cos", "tan", "cot", "sec", "csec",
    "sinh", "cosh", "tanh", "coth", "sech", "csch",
    "asin", "acos", "atan", "acot", "asec", "acsc",
    "asinh", "acosh", "atanh", "acoth", "asech", "acsch",
    "actan", "actanh", "acsec", "acsech",
    "ctan", "ctanh", "csech",
]:
    _trig_fn(_name)


for _name, _fn in [
    ("cbrt", lambda x: math.copysign(abs(x) ** (1 / 3), x)),
    ("gamma", math.gamma), ("log10", math.log10), ("exp10", lambda x: 10 ** x),
]:
    _float_fn(_name, _fn)


@pymeta(args={"value": [":integer", ":floating", ":complex", ":rational"]}, returns=[":floating", ":complex"],
        doc="calculate the exponential function for given value",
        example=[
            "print exp 1.0           ; 2.718281828459045\nprint exp 0             ; 1.0\nprint exp neg 1.0       ; 0.3678794411714423",
            "exp to :complex @[pi 1]\n; => 12.50296958887651+19.47222141884161i",
        ],
        attrs={})
@impl("exp")
def _exp(ev, args):
    value = args[0]
    if value.kind == "complex":
        return V.Complex(cmath.exp(value.data))
    if value.kind == "quantity":
        return V.Quantity(_wrap(math.exp(_num(value.value))), value.unit)
    return _wrap(math.exp(_num(value)))


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .integer
@pymeta(args={"value": [":integer", ":floating", ":complex", ":rational"]}, returns=":floating",
        doc="get square root of given value",
        example=[
            "print sqrt 4                ; 2.0\nprint sqrt 16.0             ; 4.0\nprint sqrt 1.45             ; 1.20415945787923",
            "sqrt to :complex @[pi 1]\n; => 1.794226987182141+0.2786715413222365i",
        ],
        attrs=[])
@impl("sqrt")
def _sqrt(ev, args):
    value = args[0]
    if value.kind == "quantity":
        return V.Quantity(_wrap(math.sqrt(_num(value.value))), value.unit)
    if value.kind == "complex":
        return V.Complex(_csqrt(value.data))
    x = _num(value)
    if x < 0.0:
        return V.Floating(float("nan"))
    result = math.sqrt(x)
    return V.Floating(result)


@pymeta(args={"value": [":integer", ":floating", ":complex", ":rational"]}, returns=[":floating", ":complex"],
        doc="calculate the natural logarithm of given value",
        example=[
            "print ln 1.0                ; 0.0\nprint ln 0                  ; -inf\nprint ln neg 7.0            ; nan",
            "ln to :complex @[pi 1]\n; => 1.19298515341341+0.308169071115985i",
        ],
        attrs={})
@impl("ln")
def _ln(ev, args):
    value = args[0]
    if value.kind == "complex":
        return V.Complex(_clog(value.data))
    if value.kind == "quantity":
        x = _num(value.value)
        if x == 0.0:
            return V.Floating(float("-inf"))
        if x < 0.0:
            return V.Floating(float("nan"))
        return V.Quantity(_wrap(math.log(x)), value.unit)
    x = _num(value)
    if x == 0.0:
        return V.Floating(float("-inf"))
    if x < 0.0:
        return V.Floating(float("nan"))
    return V.Floating(math.log(x))


@pymeta(args={"value": [":integer", ":floating", ":rational"], "base": [":integer", ":floating", ":rational"]}, returns=":floating",
        doc="calculate the logarithm of value using given base",
        example=[
            "print log 9 3           ; 2.0\nprint log 32.0 2.0      ; 5.0\nprint log 0.0 2         ; -inf\nprint log 100.0 10.0    ; 2.0",
        ],
        attrs={})
@impl("log")
def _log(ev, args):
    x_val, base_val = args[0], args[1]
    if x_val.kind == "complex" or base_val.kind == "complex":
        x = x_val.data if x_val.kind == "complex" else complex(_num(x_val), 0.0)
        base = base_val.data if base_val.kind == "complex" else complex(_num(base_val), 0.0)
        return V.Complex(cmath.log(x, base))
    try:
        if _num(x_val) == 0:  # log(0) is -inf, like the reference binary
            return V.Floating(float("-inf"))
        return V.Floating(math.log(_num(x_val), _num(base_val)))
    except ValueError:
        return V.Floating(float("nan"))


@pymeta(args={"y": [":integer", ":floating", ":rational"], "x": [":integer", ":floating", ":rational"]}, returns=[":floating", ":complex"],
        doc="calculate the inverse tangent of y / x",
        example=[
            "atan2 1 1           ; 0.7853981633974483\natan2 1 1.5         ; 0.9827937232473291",
        ],
        attrs={})
@impl("atan2")
def _atan2(ev, args):
    return V.Floating(math.atan2(_num(args[0]), _num(args[1])))


@pymeta(args={"base": [":integer", ":floating", ":rational"], "height": [":integer", ":floating", ":rational"]}, returns=":floating",
        doc="calculate the hypotenuse of a right-angle triangle with given base and height",
        example=[
            "print hypot 3 4\n; 5.0\n\nprint hypot 4.0 5.0\n; 6.403124237432849",
        ],
        attrs={})
@impl("hypot")
def _hypot(ev, args):
    return V.Floating(math.hypot(_num(args[0]), _num(args[1])))


@pymeta(args={"value": [":integer", ":floating", ":rational"]}, returns=":integer",
        doc="calculate the largest integer not greater than given value",
        example=[
            "print floor 2.1                     ; 2\nprint floor 2.9                     ; 2\nprint floor neg 3.5                 ; -4\nprint floor 4                       ; 4\nprint floor to :rational @[neg 7 2] ; -4",
        ],
        attrs={})
@impl("floor")
def _floor(ev, args):
    value = args[0]
    return V.Integer(math.floor(_num(value)))


@pymeta(args={"value": [":integer", ":floating", ":rational"]}, returns=":integer",
        doc="calculate the smallest integer not smaller than given value",
        example=[
            "print ceil 2.1                      ; 3\nprint ceil 2.9                      ; 3\nprint ceil neg 3.5                  ; -3\nprint ceil 4                        ; 4\nprint ceil to :rational @[neg 7 2]  ; -3",
        ],
        attrs={})
@impl("ceil")
def _ceil(ev, args):
    value = args[0]
    return V.Integer(math.ceil(_num(value)))


@pymeta(args={"value": [":integer", ":floating", ":rational"]}, returns=":floating",
        doc="round given value",
        example=[
            "print round 2.1                     ; 2.0\nprint round 2.9                     ; 3.0\nprint round 6                       ; 6.0\n\nprint round to :rational [29 10]    ; 3.0\nprint round to :rational [21 10]    ; 2.0\nprint round to :rational [5 2]      ; 3.0\n\nprint round pi          ; 3.0",
            "print round.to:5 pi     ; 3.14159\nprint round.to:2 pi     ; 3.14",
        ],
        attrs={"to": {"types": [":integer"], "description": "round to given decimal places"}})
@impl("round")
def _round(ev, args):
    from decimal import Decimal, ROUND_HALF_UP

    value = args[0]
    to = attr(ev, "to", None)

    def _half_away_int(fr):
        """Round an exact Fraction to an integer, halves away from zero."""
        if fr >= 0:
            return math.floor(fr + Fraction(1, 2))
        return -math.floor(-fr + Fraction(1, 2))

    def _fraction_of(v):
        if v.kind == "rational":
            return v.data if isinstance(v.data, Fraction) else Fraction(v.data)
        return Fraction(_num(v)).limit_denominator(10**18) if v.kind == "floating" \
            else Fraction(to_int(v))

    if to is not None:
        digits = to_int(to)
        if value.kind == "rational":
            fr = _fraction_of(value)
            scaled = abs(fr) * (10 ** abs(digits)) if digits >= 0 else abs(fr) / (10 ** (-digits))
            q = _half_away_int(scaled)
            result = Fraction(q if fr >= 0 else -q, 10 ** digits) if digits >= 0 \
                else Fraction((q if fr >= 0 else -q) * (10 ** (-digits)), 1)
            return V.Floating(float(result))
        # decimal-aware half-away-from-zero (the VM does the same: 2.675 -> 2.68)
        d = Decimal(repr(_num(value)))
        quantum = Decimal(1).scaleb(-digits)
        return V.Floating(float(d.quantize(quantum, rounding=ROUND_HALF_UP)))

    if value.kind == "rational":
        return V.Floating(float(_half_away_int(_fraction_of(value))))
    x = _num(value)
    if x >= 0:
        return V.Floating(float(math.floor(x + 0.5)))
    return V.Floating(float(-math.floor(-x + 0.5)))


@pymeta(args={"base": [":integer"], "exponent": [":integer"], "divider": [":integer"]}, returns=[":null", ":integer"],
        doc="modular exponentiation: calculate the result of (base^exponent) % divider",
        example=[
            "powmod 1 10 3   ; => 1\npowmod 3 2 6    ; => 3\npowmod 5 5 15   ; => 5\npowmod 2 3 5    ; => 3\npowmod 2 4 5    ; => 1\n\nprint (powmod 2 168277 673109) = (2 ^ 168277) % 673109\n; true",
        ],
        attrs={})
@impl("powmod")
def _powmod(ev, args):
    a, b, m = to_int(args[0]), to_int(args[1]), to_int(args[2])
    return V.Integer(pow(a, b, m))


@pymeta(args={"numbers": [":block"]}, returns=":integer",
        doc="calculate greatest common divisor for given collection of integers",
        example=[
            "print gcd [48 60 120]         ; 12",
        ],
        attrs={})
@impl("gcd")
def _gcd(ev, args):
    values = args[0].data if isinstance(args[0], V.Block) else [args[0]]
    result = 0
    for v in values:
        result = math.gcd(result, to_int(v))
    return V.Integer(result)


@pymeta(args={"numbers": [":block"]}, returns=":integer",
        doc="calculate least common multiplier for given collection of integers",
        example=[
            "print lcm [48 60 120]         ; 240",
        ],
        attrs={})
@impl("lcm")
def _lcm(ev, args):
    values = args[0].data if isinstance(args[0], V.Block) else [args[0]]
    result = 1
    for v in values:
        result = abs(result * to_int(v)) // math.gcd(result, to_int(v)) if result else 0
    return V.Integer(result)


@pymeta(args={"value": [":integer"]}, returns=":integer",
        doc="calculate the factorial of given value",
        example=[
            "factorial 1         ; => 1\nfactorial 5         ; => 120\nfactorial 20        ; => 2432902008176640000",
        ],
        attrs={})
@impl("factorial")
def _factorial(ev, args):
    n = to_int(args[0])
    if n < 0:
        fail("factorial", "Invalid Operation")
    return V.Integer(math.factorial(n))


_PRIME_LIST_FACTOR_LIMIT = 10 ** 12


_primes = []            # cached primes, ascending
_primes_limit = 1       # ... up to and including this value


def _prime_list(limit: int):
    """Every prime ``<= limit`` (cached, backed by the shared sieve)."""
    global _primes_limit
    if limit > _primes_limit:
        if limit > _SIEVE_CAP:
            return _local_primes(limit)
        if _sieve_limit <= limit:
            _sieve_grow(max(limit + 1, _SIEVE_MIN))
        flags = _sieve_flags
        _primes.extend(i for i in range(_primes_limit + 1, limit + 1) if flags[i])
        _primes_limit = limit
    return _primes


def _local_primes(limit: int):
    flags = bytearray(b"\x01") * (limit + 1)
    flags[0:2] = b"\x00\x00"
    for i in range(2, math.isqrt(limit) + 1):
        if flags[i]:
            flags[i * i::i] = b"\x00" * len(flags[i * i::i])
    return [i for i in range(2, limit + 1) if flags[i]]


def _factorize(n: int):
    """Prime factorisation of ``n`` as ``[(prime, exponent), ...]``."""
    factors = []
    remaining = n
    for p in _prime_list(math.isqrt(n)):
        if p * p > remaining:
            break
        if remaining % p == 0:
            exponent = 0
            while remaining % p == 0:
                remaining //= p
                exponent += 1
            factors.append((p, exponent))
    if remaining > 1:
        factors.append((remaining, 1))
    return factors


def _all_divisors(n: int, prime_only: bool = False):
    """Divisors of ``n`` in ascending order (or its prime factors)."""
    if n < 1:
        return []
    if n > _PRIME_LIST_FACTOR_LIMIT:
        # trial division by every integer is the only option for huge inputs
        if prime_only:
            out = []
            d = 2
            while d * d <= n:
                while n % d == 0:
                    out.append(d)
                    n //= d
                d += 1 if d == 2 else 2
            if n > 1:
                out.append(n)
            return out
        out = []
        i = 1
        while i * i <= n:
            if n % i == 0:
                out.append(i)
                if i != n // i:
                    out.append(n // i)
            i += 1
        return sorted(out)
    factors = _factorize(n)
    if prime_only:
        out = []
        for prime, exponent in factors:
            out.extend([prime] * exponent)
        return out
    divisors = [1]
    for prime, exponent in factors:
        power = 1
        extension = []
        for _ in range(exponent):
            power *= prime
            extension.extend([d * power for d in divisors])
        divisors.extend(extension)
    divisors.sort()
    return divisors


@pymeta(args={"number": [":integer"]}, returns=":block",
        doc="get list of factors for given integer",
        example=[
            "factors 16                                  ; => [1 2 4 8 16]",
            "factors.prime 48                            ; => [2 2 2 2 3]\nunique factors.prime 48                     ; => [2 3]\n\nfactors.prime 18446744073709551615123120\n; => [2 2 2 2 3 5 61 141529 26970107 330103811]",
        ],
        attrs={"prime": {"types": [":logical"], "description": "prime factorization"}})
@builtin("factors", arity=1)
def _factors(ev, args):
    """``factors`` - all divisors; ``factors.prime`` - prime factorisation."""
    values = _all_divisors(abs(to_int(args[0])), attr_true(ev, "prime"))
    return V.Block([V.Integer(v) for v in values])


@pyword(name="divisors")
def divisors(x: int) -> list:
    """list the divisors of an integer in ascending order"""
    return _all_divisors(abs(x))


_MR_BASES_SMALL = (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37)


# ---------------------------------------------------------------------------
# Dense primality
# ---------------------------------------------------------------------------
# Programs that filter ranges with ``prime?`` ask the same question millions of
# times, always for (nearly) the same bounded domain.  Trial division is then
# the bottleneck, so once the queries look dense we answer them from a lazily
# grown segmented sieve instead.  Big/sparse queries keep using trial division
# and Miller-Rabin, so error semantics are untouched.
_SIEVE_CAP = 32_000_000     # largest number we are willing to keep flags for
_SIEVE_MIN = 1 << 16        # first block size
_SIEVE_EAGER = 1 << 20      # always sieve up to here (1 MiB of flags)
_SIEVE_DENSE_AFTER = 512    # ... and beyond it after this many queries

_sieve_flags = None         # bytearray: flags[n] is 1 when n is prime
_sieve_limit = 0            # exclusive upper bound of the sieved window
_sieve_calls = 0


def _sieve_grow(target: int) -> None:
    """Extend the sieve window to cover ``[0, target)``."""
    global _sieve_flags, _sieve_limit
    target = min(target, _SIEVE_CAP)
    limit = _sieve_limit
    flags = _sieve_flags
    if flags is None or limit == 0:
        flags = bytearray(b"\x01" * max(target, 2))
        flags[0] = 0
        if target > 1:
            flags[1] = 0
        root = math.isqrt(max(target, 2) - 1)
        for i in range(2, root + 1):
            if flags[i]:
                start = i * i
                flags[start:target:i] = b"\x00" * (((target - 1 - start) // i) + 1)
        _sieve_flags = flags
        _sieve_limit = target
        return
    if target <= limit:
        return
    flags.extend(b"\x01" * (target - limit))
    root = math.isqrt(target - 1)
    # every prime up to ``root`` is already flagged in the old window
    for p in range(2, root + 1):
        if flags[p]:
            start = max(p * p, ((limit + p - 1) // p) * p)
            if start < target:
                flags[start:target:p] = b"\x00" * (((target - 1 - start) // p) + 1)
    _sieve_limit = target


def _sieve_prime(n: int) -> bool:
    """``n`` within the sieved window, growing it when needed."""
    if n >= _sieve_limit:
        _sieve_grow(min(_SIEVE_CAP, max(n + 1, _SIEVE_MIN, _sieve_limit * 2)))
    if n >= _sieve_limit:  # pragma: no cover - capped
        return _trial_division_prime(n)
    return bool(_sieve_flags[n])


def _trial_division_prime(n: int) -> bool:
    if n < 2:
        return False
    for p in _MR_BASES_SMALL:
        if n % p == 0:
            return n == p
    if n < 1000000 * 1000000:
        i = 41
        while i * i <= n:
            if n % i == 0 or n % (i + 2) == 0:
                return False
            i += 6
        return True
    # write n-1 as d * 2**s
    d = n - 1
    s = 0
    while d % 2 == 0:
        d //= 2
        s += 1
    bases = list(_MR_BASES_SMALL)
    if n >= 3317044064679887385961981:  # deterministic bases are not enough
        import random
        rnd = random.Random(0xA47)
        bases += [rnd.randrange(41, n - 2) for _ in range(20)]
    for a in bases:
        a %= n
        if a < 2:
            continue
        x = pow(a, d, n)
        if x == 1 or x == n - 1:
            continue
        for _ in range(s - 1):
            x = x * x % n
            if x == n - 1:
                break
        else:
            return False
    return True


def _is_prime(n: int) -> bool:
    """Primality of ``n`` - dense small queries are answered by a sieve.

    The reference implementation switches to GMP's ``probablyPrime`` for big
    integers, so a probabilistic test above the sieve window is exactly what
    Arturo does.
    """
    global _sieve_calls
    if n < 2:
        return False
    if n < _SIEVE_CAP:
        if n < _sieve_limit:
            return bool(_sieve_flags[n])
        if n <= _SIEVE_EAGER or _sieve_calls >= _SIEVE_DENSE_AFTER:
            return _sieve_prime(n)
    _sieve_calls += 1
    return _trial_division_prime(n)


@pymeta(args={"number": [":integer"]}, returns=":logical",
        doc="check if given integer is prime",
        example=[
            "prime? 2          ; => true\nprime? 6          ; => false\nprime? 11         ; => true",
            "; let's check the 14th Mersenne:\n; 53113799281676709868958820655246862732959311772703192319944413\n; 82004035598608522427391625022652292856688893294862465010153465\n; 79337652707239409519978766587351943831270835393219031728127\n\nprime? (2^607)-1  ; => true",
        ],
        attrs={})
@impl("prime?")
def _prime_q(ev, args):
    return V.Logical(_is_prime(to_int(args[0])))


@pymeta(args={"number": [":complex"]}, returns=":floating",
        doc="calculate the phase angle of given number",
        example=[
            "a: to complex [1 1]     ; a: 1.0+1.0i\nprint angle a           ; 0.7853981633974483",
        ],
        attrs={})
@impl("angle")
def _angle(ev, args):
    value = args[0]
    if value.kind != "complex":
        fail(f"cannot get phase of {value.kind}", "Type Error")
    z = value.data
    return V.Floating(math.atan2(z.imag, z.real))


@pymeta(args={"number": [":integer", ":floating", ":rational"], "range": [":block", ":range"]}, returns=[":integer", ":floating", ":rational"],
        doc="force value within given range",
        example=[
            "clamp 2 1..3                        ; 2\nclamp 0 1..3                        ; 1\nclamp 4 1..3                        ; 3\nclamp 4 3..1                        ; 3\nclamp 5 range.step: 2 0 5           ; 4\n\nclamp 4.5 0..6                      ; 4.5\nclamp to :rational [1 5] 0..1       ; 1/5\n\nclamp 4.5 [1 2.5]                   ; 2.5\nclamp 2 [5 10]                      ; 5\nclamp 2 [10 5]                      ; 5\nclamp 2.5 @[1 to :rational [5 2]]   ; 2.5",
        ],
        attrs={})
@impl("clamp")
def _clamp(ev, args):
    value, bounds = args[0], args[1]
    _NUMERIC_KINDS = ("integer", "floating", "rational")
    if value.kind not in _NUMERIC_KINDS:
        fail(f"cannot clamp using {value.kind}", "Type Error")
    if bounds.kind == "range":
        if not getattr(bounds, "numeric", True):
            fail("cannot clamp using non-numeric range", "Type Error")
        start, stop, step = bounds.data
        # mirror upstream min()/max() over the arithmetic progression:
        # an infinite forward range is unbounded above, an infinite
        # backward one unbounded below; items are start, start +/- step, ...
        step = abs(step or 1)
        inf = float("inf")

        def _is_inf(x):
            return isinstance(x, float) and math.isinf(x)

        def _last_forward(s, e):
            return s + step * (abs(e - s) // step)

        if start <= stop:  # forward
            lo = start
            hi = inf if _is_inf(stop) else _last_forward(start, stop)
        else:  # backward
            hi = start
            if _is_inf(start):
                lo = -inf
            else:
                lo = start - step * (abs(stop - start) // step)
    elif bounds.kind in ("block", "inline"):
        if len(bounds.data) != 2:
            fail("block bounds must contain exactly 2 elements", "Type Error")
        first, second = bounds.data[0], bounds.data[1]
        for elem in (first, second):
            if elem.kind not in _NUMERIC_KINDS:
                fail(f"cannot clamp using {elem.kind}", "Type Error")
        try:
            _lo_v, _hi_v = to_number(first), to_number(second)
            lo, hi = (first, second) if _lo_v <= _hi_v else (second, first)
        except ArturoError:
            lo, hi = first, second
    else:
        fail(f"cannot clamp using {bounds.kind}", "Type Error")
    def _wrap(x):
        if isinstance(x, V.Value):
            return x
        return V.Integer(x) if isinstance(x, int) else V.Floating(float(x))

    lo, hi = _wrap(lo), _wrap(hi)
    lo_v, hi_v = to_number(lo), to_number(hi)
    val = to_number(value)
    if val < lo_v:
        return lo
    if val > hi_v:
        return hi
    return value


@pymeta(args={"number": [":complex"]}, returns=":complex",
        doc="calculate the complex conjugate of given number",
        example=[
            "b: to :complex [1 2]        ; b: 1.0+2.0i\nprint conj b                ; 1.0-2.0i",
        ],
        attrs={})
@impl("conj")
def _conj(ev, args):
    value = args[0]
    if value.kind != "complex":
        fail(f"cannot get conjugate of {value.kind}", "Type Error")
    return V.Complex(complex(value.data.real, -value.data.imag))


@pymeta(args={"number": [":integer", ":block"]}, returns=":block",
        doc="convert a number into an array of digits or an array of digits back into a number",
        example=[
            "digits 123\n; => [1 2 3]\n\ndigits [1 2 3]\n; => 123\n\ndigits 0\n; => [0]\n\ndigits neg 12345\n; => [1 2 3 4 5]\n\n; digits 1231231231231231231231231231023\n; => [1 2 3 1 2 3 1 2 3 1 2 3 1 2 3 1 2 3 1 2 3 1 2 3 1 2 3 1 0 2 3]",
        ],
        attrs={"base": {"types": [":integer"], "description": "use given based (default: 10)"}})
@impl("digits")
def _digits(ev, args):
    value = args[0]
    base = attr(ev, "base", None)
    if base is not None and value.kind == "integer":
        b = to_int(base)
        n = abs(value.data)
        if b > 1:
            out = []
            append = out.append
            while True:
                n, digit = divmod(n, b)
                append(digit)
                if n == 0:
                    break
            out.reverse()
            return V.Block([V.Integer(d) for d in out])
        out = []
        while True:
            out.append(V.Integer(n % b))
            n //= b
            if n == 0:
                break
        return V.Block(list(reversed(out)))
    if value.kind == "integer":
        return V.Block([V.Integer(int(c)) for c in str(abs(value.data))])
    if value.kind == "string":
        return V.Block([V.Integer(int(c)) for c in value.data if c.isdigit()])
    return V.Block([V.Integer(int(c)) for c in str(value.data) if c.isdigit()])


@pymeta(args={"number": [":integer", ":floating", ":rational"]}, returns=":integer",
        doc="get the numerator of given number",
        example=[
            "num: to :rational 12.4      ; num: 62/5\nprint numerator num\n; => 62",
            "print numerator 10\n; => 10",
        ],
        attrs={})
@impl("numerator")
def _numerator(ev, args):
    value = args[0]
    if value.kind == "rational":
        return V.Integer(value.data.numerator)
    return V.Integer(to_int(value))


@pymeta(args={"number": [":integer", ":floating", ":rational"]}, returns=":integer",
        doc="get the denominator of given number",
        example=[
            "num: to :rational 12.4      ; num: 62/5\nprint denominator num\n; => 5",
            "print denominator 10\n; => 1",
        ],
        attrs={})
@impl("denominator")
def _denominator(ev, args):
    value = args[0]
    if value.kind == "rational":
        return V.Integer(value.data.denominator)
    return V.Integer(1)


@pymeta(args={"value": [":integer", ":floating", ":rational"]}, returns=":rational",
        doc="calculate the reciprocal of given number",
        example=[
            "r: to :rational [3 2]\n\nprint reciprocal r\n; 2/3",
            "reciprocal 3        ; => 1/3\nreciprocal 3.2      ; => 5/16",
        ],
        attrs={})
@impl("reciprocal")
def _reciprocal(ev, args):
    value = args[0]
    if value.kind == "integer":
        return V.Rational(1, value.data)
    if value.kind == "rational":
        fr = value.data
        return V.Rational(fr.denominator, fr.numerator)
    return V.Floating(1.0 / to_float(value))


@pymeta(args={"lowerLimit": [":integer", ":floating", ":rational"], "upperLimit": [":integer", ":floating", ":rational"]}, returns=[":integer", ":floating"],
        doc="get a random number between given limits",
        example=[
            "rnd: random 0 60          ; rnd: (a random number between 0 and 60)",
        ],
        attrs={})
@impl("random")
def _random_fn(ev, args):
    a, b = args[0], args[1]
    if a.kind in ("block", "inline"):
        return _random.choice(a.data)
    if a.kind == "string":
        return V.Char(_random.choice(a.data))
    lo, hi = to_int(a), to_int(b)
    if lo > hi:
        lo, hi = hi, lo
    return V.Integer(_random.randint(lo, hi))


# -- predicates --------------------------------------------------------------
def _pred(name, fn, doc=None, example=None):
    def pred(ev, args):
        value = args[0]
        if value.kind in ("quantity",):
            value = value.value
        if not is_num(value):
            return V.Logical(False)
        return V.Logical(fn(to_number(value)))

    impl(name)(pymeta(
                      args={"number": [":integer", ":floating", ":complex", ":rational"]},
                      returns=":logical",
                      doc=doc or f"{name} of the given number",
                      example=example,
                      attrs={})(pred))


# even?/odd? are shadowed by the pymeta-decorated definitions below; the
# pymeta copies there declare upstream's :integer contract.
_pred("even?", lambda x: x % 2 == 0)
_pred("odd?", lambda x: x % 2 != 0)


_pred("positive?", lambda x: x > 0,
      doc="check if given number is positive",
      example=["positive? 5       ; => true\npositive? 6-7     ; => false"])
_pred("negative?", lambda x: x < 0,
      doc="check if given number is negative",
      example=["negative? 5       ; => false\nnegative? 6-7     ; => true"])


@pymeta(args={"number": [":integer"]}, returns=":logical",
        doc="check if given number is even",
        example=[
            "even? 4           ; => true\neven? 3           ; => false",
            "print select 1..10 => even?       ; 2 4 6 8 10",
        ],
        attrs={})
@impl("even?")
def _even(ev, args):
    value = args[0]
    return V.Logical(is_num(value) and to_number(value) % 2 == 0)


@pymeta(args={"number": [":integer"]}, returns=":logical",
        doc="check if given number is odd",
        example=[
            "odd? 4            ; => false\nodd? 3            ; => true",
            "print select 1..10 => odd?       ; 1 3 5 7 9",
        ],
        attrs={})
@impl("odd?")
def _odd(ev, args):
    value = args[0]
    return V.Logical(is_num(value) and to_number(value) % 2 != 0)


@pymeta(args={"value": [":any"]}, returns=":logical",
        doc="check whether given value is an infinite one",
        example=[
            "infinite? 4             ; false\ninfinite? infinite      ; true\ninfinite? ∞             ; true",
            "a: infinite\ninfinite? a             ; true\n\nb: 0\ninfinite? b             ; false",
        ],
        attrs={})
@impl("infinite?")
def _infinite(ev, args):
    value = args[0]
    if is_num(value):
        x = to_number(value)
        return V.Logical(x == float("inf") or x == float("-inf"))
    return V.Logical(False)


# -- statistics --------------------------------------------------------------


# -- constants ---------------------------------------------------------------
_ERROR_KINDS = {
    "arithmeticError": "Arithmetic Error",
    "assertionError": "Assertion Error",
    "conversionError": "Conversion Error",
    "indexError": "Index Error",
    "libraryError": "Library Error",
    "nameError": "Name Error",
    "packageError": "Package Error",
    "runtimeError": "Runtime Error",
    "syntaxError": "Syntax Error",
    "systemError": "System Error",
    "typeError": "Type Error",
    "uiError": "UI Error",
    "valueError": "Value Error",
    "vmError": "VM Error",
}

# upstream `VErrorKind.description` (``src/vm/values/custom/verror.nim``)
_ERROR_DESCRIPTIONS = {
    "Syntax Error": "Unable to parse input code",
    "Command-line Error": "Something went wrong while processing given command-line arguments",
    "Assertion Error": "Runtime check failed",
    "Conversion Error": "Problem when converting value to given type",
    "Index Error": "Cannot resolve requested index",
    "Name Error": "Cannot resolve requested value",
    "Type Error": "Erroneous type found",
}


_LABEL_TO_NAME = {label: name for name, label in _ERROR_KINDS.items()}


def errorkind_for(label: str) -> V.ErrorKind:
    """Resolve an error label back to its ``:errorkind`` value.

    Builtin labels keep their upstream ``VErrorKind`` description; anything
    else is a user-defined kind (``to :errorKind "Custom"``) and is carried
    through verbatim.  Labels pyart raises without an upstream counterpart
    (``Generic Error`` / ``User Error``) map to ``Runtime Error``, exactly like
    upstream's generic error kind.
    """
    if label in _LABEL_TO_NAME:
        return V.ErrorKind(label, _ERROR_DESCRIPTIONS.get(label, ""))
    if label in ("Generic Error", "User Error", "Script Error"):
        return V.ErrorKind("Runtime Error")
    return V.ErrorKind(label)


def register_constants(library) -> None:
    from ..builtins import quantities as _quantities

    library.constants = {
        **_quantities.CONSTANTS,
        # Arturo's numeric constants (``epsilon`` is Euler's number!)
        "pi": V.Floating(math.pi),
        "tau": V.Floating(math.tau),
        "epsilon": V.Floating(math.e),
        "infinite": V.Floating(float("inf")),
        "∞": V.Floating(float("inf")),
        # logic constants
        "true": V.TRUE,
        "false": V.FALSE,
        "maybe": V.Logical("maybe"),
        # nil-ish constants
        "null": V.NULL,
        "ø": V.NULL,
        "∅": V.NULL,
        "any": V.ANY,
        "_": V.ANY,
        # error kinds (used with ``try`` / ``panic``); labels from
        # upstream ``src/vm/values/custom/verror.nim``
        **{
            name: V.ErrorKind(label, _ERROR_DESCRIPTIONS.get(label, ""))
            for name, label in _ERROR_KINDS.items()
        },
    }

@pymeta(args={"value": [":integer", ":floating", ":complex", ":rational"]}, returns=[":integer", ":floating"],
        doc="get the absolute value for given integer",
        example=[
            "print abs 6                 ; 6\nprint abs 6-7               ; 1",
            "abs to :complex @[pi 1] \n; => 3.296908309475615",
        ],
        attrs={})
@impl("abs")
def _abs(ev, args):
    a = args[0]
    if is_num(a):
        return num_result(abs(to_number(a)))
    if a.kind == "quantity":
        from ..quantities import quantity_abs
        return quantity_abs(a)
    fail(f"cannot get absolute value of {a.kind}", "Type Error")

@pymeta(args={"number": [":integer", ":floating", ":complex", ":rational", ":quantity"]}, returns=":integer",
        doc="get the sign of given number",
        example=[
            "sign 5              ; => 1\nsign 0              ; => 0\nsign neg 3          ; => -1",
            "sign 2.5            ; => 1\nsign 0.0            ; => 0\nsign neg 1.7        ; => -1",
            "sign to :rational [3 4]          ; => 1\nsign to :rational @[neg 3 4]     ; => -1",
            "sign to :complex @[pi 1]         ; => 1\nsign to :complex @[0 neg 1]      ; => -1",
        ],
        attrs={})
@impl("sign")
def _sign(ev, args):
    a = args[0]
    if a.kind == "complex":
        z = a.data
        if z.real > 0.0 or (z.real == 0.0 and z.imag > 0.0):
            return V.Integer(1)
        if z.real < 0.0 or (z.real == 0.0 and z.imag < 0.0):
            return V.Integer(-1)
        return V.Integer(0)
    if a.kind == "quantity":
        from ..quantities import frac_of_value
        frac = frac_of_value(a.value)
        return V.Integer(1 if frac > 0 else (-1 if frac < 0 else 0))
    x = to_number(a)
    return num_result(1 if x > 0 else (-1 if x < 0 else 0))

@pymeta(args={"collection": [":block", ":range"]}, returns=[":integer", ":floating", ":rational"],
        doc="calculate the sum of all values in given list",
        example=[
            "print sum [3 4]           ; 7\nprint sum [1 2 4 6]       ; 13",
            "print sum 1..10           ; 55",
        ],
        attrs={})
@impl("sum")
def _sum(ev, args):
    value = args[0]
    kind = value.kind
    if kind == "range":
        start, stop, step = value.data
        if not isinstance(start, float) and not isinstance(stop, float):
            return V.Integer(sum(range_values(value)))
    elif kind in ("block", "inline"):
        ints = _int_items(value.data)
        if ints:
            return V.Integer(sum(ints))
    elif kind == "dictionary":
        ints = _int_items(list(value.data.values()))
        if ints:
            return V.Integer(sum(ints))

    def total(items):
        acc = items[0]
        for item in items[1:]:
            if is_num(acc) and is_num(item):
                acc = num_result(to_number(acc) + to_number(item))
            else:
                acc = _concat(acc, item)
        return acc

    return _aggregate(ev, args, total)

# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .cartesian
@pymeta(args={"collection": [":block", ":range"]}, returns=[":integer", ":floating", ":rational"],
        doc="calculate the product of all values in given list",
        example=[
            "print product [3 4]       ; 12\nprint product [1 2 4 6]   ; 48\nprint product []          ; 1",
            "print product 1..10       ; 3628800",
            "product.cartesian [[A B C][D E]]\n; => [[A D] [A E] [B D] [B E] [C D] [C E]]",
        ],
        attrs=[])
@impl("product")
def _product(ev, args):
    value = args[0]
    if value.kind in ("block", "inline"):
        ints = _int_items(value.data)
        if ints:
            result = 1
            for item in ints:
                result *= item
            return V.Integer(result)
    elif value.kind == "range":
        start, stop, step = value.data
        if not isinstance(start, float) and not isinstance(stop, float):
            result = 1
            for item in range_values(value):
                result *= item
            return V.Integer(result)

    def prod(items):
        acc = items[0]
        for item in items[1:]:
            acc = num_result(to_number(acc) * to_number(item))
        return acc

    return _aggregate(ev, args, prod, identity=V.Integer(1))

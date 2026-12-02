"""
quantities.py - Quantity semantics: conversion, arithmetic, comparison.

Port of ``src/vm/values/custom/vquantity.nim``. Values are kept as
:class:`fractions.Fraction` internally (exact); wrapper types
(Integer/Rational/Floating) decide printing.
"""
from __future__ import annotations

from fractions import Fraction
from typing import Optional, Tuple

from . import units as U
from . import values as V
from .evaluator import ArturoError


def frac_of_value(v: V.Value) -> Fraction:
    k = v.kind
    if k == "integer":
        return Fraction(v.data, 1)
    if k == "rational":
        return v.data
    if k == "floating":
        from .nimrational import nim_to_rational_float
        return nim_to_rational_float(v.data)
    raise ArturoError("Type Error", f"cannot use {k} as a quantity value")


def num_like_value(fr: Fraction) -> V.Value:
    """Wrap a quantity scalar exactly like upstream ``toQuantity(QuantityValue)``:
    integers stay integers, everything else stays a rational.  The float-like
    printing coercion (``canBeCoerced``) belongs to stringify() only, never
    to storage - coercing here used to lose the CF-derived exactness of
    quantities built from float literals (e.g. `1`kph/h - 1`mps/h` came out
    a hair off, breaking `=` comparisons)."""
    if fr.denominator == 1:
        return V.Integer(fr.numerator)
    return V.Rational(fr)


def _is_coerced(fr: Fraction) -> bool:
    """Upstream ``canBeCoerced``: num/den quotient matches when rounded to
    10 decimals."""
    quotient = fr.numerator / fr.denominator
    return quotient == round(quotient, 10)


def num_like_any(fr: Fraction, original_kind: str) -> V.Value:
    if original_kind == "floating":
        return V.Rational(fr) if False else num_like_value_float_aware(fr)
    return num_like_value(fr)


def num_like_value_float_aware(fr: Fraction) -> V.Value:
    return num_like_value(fr)


def _mk_quantity(fr: Fraction, atoms) -> V.Value:
    q = V.Quantity(num_like_value(fr), U.table().atoms_str(atoms), atoms=tuple(atoms))
    return q


def mk_quantity(value: V.Value, unit: str) -> V.Value:
    return V.Quantity(value, unit)


def q_atoms(q: V.Value):
    return q.atoms  # resolved + cached


def _temp_core(atoms) -> Optional[str]:
    if U.is_temperature_atoms(atoms):
        return atoms[0][1]
    return None


# ---------------------------------------------------------------------------
# Conversion
# ---------------------------------------------------------------------------
def convert_to(q: V.Value, target_atoms) -> V.Value:
    atoms = q_atoms(q)
    table = U.table()
    if table.signature_of(atoms) != table.signature_of(target_atoms):
        prop_from = U.property_of_signature(table.signature_of(atoms))
        prop_to = U.property_of_signature(table.signature_of(target_atoms))
        raise ArturoError(
            "Conversion Error",
            "Trying to convert quantity with property:\n"
            f"    {prop_from}\n\n"
            f"To:\n"
            f"    {prop_to}")
    src_temp = _temp_core(atoms)
    dst_temp = _temp_core(target_atoms)
    original = frac_of_value(q.value)
    if src_temp or dst_temp:
        if not (src_temp and dst_temp):
            raise ArturoError("Conversion Error",
                              "Cannot convert between temperature and other units")
        value = U.convert_temperature(original, src_temp, dst_temp)
        return _mk_quantity(value, target_atoms)
    if atoms == target_atoms:
        if q.atoms == atoms:  # rebuild with canonical string when needed
            return q
    get_value_src = table.factor_of(atoms)
    get_value_dst = table.factor_of(target_atoms)
    base = original * get_value_src
    return _mk_quantity(base / get_value_dst, target_atoms)


def convert_atoms_str(q: V.Value, target_atoms) -> V.Value:
    return convert_to(q, target_atoms)


# ---------------------------------------------------------------------------
# Arithmetic helpers (used by builtins/core.py)
# ---------------------------------------------------------------------------
def quantity_add(a: V.Value, b: V.Value) -> V.Value:
    if not quantities_conformable(a, b):
        raise _cannot_convert(a, b)
    atoms = q_atoms(a)
    conv = convert_to(b, atoms)
    return _mk_quantity(frac_of_value(a.value) + frac_of_value(conv.value), atoms)


def quantity_sub(a: V.Value, b: V.Value) -> V.Value:
    if not quantities_conformable(a, b):
        raise _cannot_convert(a, b)
    atoms = q_atoms(a)
    conv = convert_to(b, atoms)
    return _mk_quantity(frac_of_value(a.value) - frac_of_value(conv.value), atoms)


def quantity_mul(a: V.Value, b: V.Value) -> V.Value:
    atoms_a, atoms_b = q_atoms(a), q_atoms(b)
    table = U.table()
    if table.signature_of(atoms_a) == table.signature_of(atoms_b):
        conv = convert_to(b, atoms_a)
        atoms_b = conv.atoms
        b_value = frac_of_value(conv.value)
    else:
        b_value = frac_of_value(b.value)
    return _mk_quantity(frac_of_value(a.value) * b_value,
                        tuple(U.flatten_resolved(list(atoms_a) + list(atoms_b))))


def quantity_div(a: V.Value, b: V.Value) -> V.Value:
    atoms_a, atoms_b = q_atoms(a), q_atoms(b)
    table = U.table()
    if table.signature_of(atoms_b) == 0:
        # division by a plain number-like quantity with no units
        b_value = frac_of_value(b.value)
        return _mk_quantity(frac_of_value(a.value) / b_value, atoms_a)
    if table.signature_of(atoms_a) == table.signature_of(atoms_b):
        conv = convert_to(b, atoms_a)
        atoms_b = conv.atoms
        b_value = frac_of_value(conv.value)
    else:
        b_value = frac_of_value(b.value)
    new_atoms = tuple(U.flatten_resolved(list(atoms_a) + [(p, u, -e) for p, u, e in atoms_b]))
    return _mk_quantity(frac_of_value(a.value) / b_value, new_atoms)


def quantity_pow(a: V.Value, exponent: int) -> V.Value:
    atoms = q_atoms(a)
    value = frac_of_value(a.value)
    if exponent == 0:
        q = V.Quantity(V.Integer(1), "")
        return q
    if exponent > 0:
        result_value = value ** abs(exponent)
        new_atoms = tuple(U.flatten_resolved([(p, u, e * abs(exponent)) for p, u, e in atoms]))
        return _mk_quantity(result_value, new_atoms)
    if exponent < 0:
        n = -exponent
        result_value = value ** n
        new_atoms = tuple(U.flatten_resolved([(p, u, -e * n) for p, u, e in atoms]))
        return _mk_quantity(1 / result_value, new_atoms)
    return a


def quantity_neg(q: V.Value) -> V.Value:
    return V.Quantity(V.Rational(-frac_of_value(q.value)) if q.value.kind == "rational"
                      else (V.Integer(-q.value.data) if q.value.kind == "integer"
                            else V.Floating(-q.value.data)), q.unit)


def quantity_abs(q: V.Value) -> V.Value:
    v = abs(frac_of_value(q.value))
    return _mk_quantity(v, q_atoms(q))


def quantity_scale(q: V.Value, scalar: V.Value) -> V.Value:
    factor = frac_of_value(scalar)
    atoms = q_atoms(q)
    return _mk_quantity(frac_of_value(q.value) * factor, atoms)


def quantities_conformable(a: V.Value, b: V.Value) -> bool:
    return U.table().signature_of(q_atoms(a)) == U.table().signature_of(q_atoms(b))


def _cannot_convert(a: V.Value, b: V.Value) -> ArturoError:
    table = U.table()
    prop_a = U.property_of_signature(table.signature_of(q_atoms(a)))
    prop_b = U.property_of_signature(table.signature_of(q_atoms(b)))
    return ArturoError(
        "Conversion Error",
        "Trying to convert quantity with property:\n"
        f"    {prop_a}\n\n"
        f"To:\n"
        f"    {prop_b}")


def quantity_compare(a: V.Value, b: V.Value) -> int:
    """<=> on conformable quantities (temperature-aware)."""
    atoms_a, atoms_b = q_atoms(a), q_atoms(b)
    table = U.table()
    if table.signature_of(atoms_a) != table.signature_of(atoms_b):
        return 0  # incomparable: caller treats as false
    atom_type = None
    src_temp, dst_temp = _temp_core(atoms_a), _temp_core(atoms_b)
    a_value = frac_of_value(a.value)
    if src_temp and dst_temp:
        b_value = U.convert_temperature(frac_of_value(b.value), dst_temp, src_temp)
    else:
        b_value = frac_of_value(convert_to(b, atoms_a).value)
    return (a_value > b_value) - (a_value < b_value)


def canonical_key(q: V.Value):
    """Hashable signature+base-value key used by ``eq_key``.

    Temperatures are normalized to Kelvin; other units multiply by the
    factor into base atoms. Unparseable units return ``(None, ...)``.
    """
    atoms = q_atoms(q)
    table = U.table()
    sig = table.signature_of(atoms)
    if src_temp := _temp_core(atoms):
        return sig, U.convert_temperature(frac_of_value(q.value), src_temp, "K")
    return sig, frac_of_value(q.value) * table.factor_of(atoms)


def quantity_eq(a: V.Value, b: V.Value) -> bool:
    atoms_a, atoms_b = q_atoms(a), q_atoms(b)
    table = U.table()
    if table.signature_of(atoms_a) != table.signature_of(atoms_b):
        return False
    src_temp, dst_temp = _temp_core(atoms_a), _temp_core(atoms_b)
    if src_temp and dst_temp:
        b_value = U.convert_temperature(frac_of_value(b.value), dst_temp, src_temp)
    else:
        b_value = frac_of_value(convert_to(b, atoms_a).value)
    return frac_of_value(a.value) == b_value

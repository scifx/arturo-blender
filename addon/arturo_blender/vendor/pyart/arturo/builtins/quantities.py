"""
quantities.py - Quantities library (port of src/library/Quantities.nim).

Everything the reference implementation exposes from that file is here:
``convert`` (alias of ``-->``), the prefix ``in`` converter, ``property``,
``scalar``, ``specify``, ``units``, ``conforms?`` (alias of ``:=``), the
64 auto-generated property predicates and the 41 physical constants.
"""
from __future__ import annotations

from fractions import Fraction

from .. import quantities as Q
from .. import quantity_data as _data
from .. import units as U
from .. import values as V
from ..evaluator import ArturoError
from . import attr, attr_true, builtin, fail, impl
from ..py import pymeta


def _atoms_of_unit_arg(v: V.Value):
    """Resolve a Unit/Literal/String/Word argument to atoms."""
    if v.kind in ("unit", "literal", "string", "word", "label"):
        text = v.data
    else:
        raise ArturoError("Value Error", f"cannot use {v.kind} as a unit")
    table = U.table()
    atoms = table.try_parse(text)
    if atoms is None:
        # upstream creates a bare user unit on the fly; mirror that
        table.ala_carte(text)
        atoms = table.try_parse(text)
    return atoms


def _mk_unit(atoms) -> V.Value:
    unit = V.Unit(U.codify_atoms(atoms))
    unit._atoms = tuple(atoms)
    return unit


def _unit_atoms(v: V.Value):
    if v.kind == "unit":
        if getattr(v, "_atoms", None) is None:
            v._atoms = U.parse_unit(v.data)
        return v._atoms
    return _atoms_of_unit_arg(v)


def _value_as_quantity(v: V.Value) -> V.Value:
    if v.kind == "quantity":
        return v
    if v.kind in ("integer", "floating", "rational"):
        return V.Quantity(v, "")
    raise ArturoError("Value Error", f"cannot use {v.kind} as a quantity")


def _q_atoms(q: V.Value):
    return Q.q_atoms(q)


def _convert_to_unit(value, atoms):
    q = _value_as_quantity(value)
    if q.unit == "" and q.kind == "quantity" and getattr(q, "_atoms", None) is None:
        q = V.Quantity(q.value, "", atoms=())
    return Q.convert_to(q, atoms)


@pymeta(args={"value": [":integer", ":floating", ":rational", ":quantity"], "unit": [":string", ":word", ":literal", ":unit"]}, returns=":quantity",
        doc="convert quantity to given unit",
        example=[
            "print convert 3`m `cm\n; 300.0 cm\n\nprint 1`yd2 --> `m2\n; 0.836127 m²",
        ],
        attrs={})
@builtin("convert", arity=2)
def _convert(ev, args):
    target, value = args
    if _looks_like_unit(value) and target.kind in ("quantity", "integer", "floating", "rational"):
        # ``value --> `unit`` (upstream argument order)
        return _convert_to_unit(target, _atoms_of_unit_arg(value))
    if _looks_like_unit(target) and value.kind in ("quantity", "integer", "floating", "rational"):
        # unit first (prefix ``in`` syntax)
        return _convert_to_unit(value, _atoms_of_unit_arg(target))
    if isinstance(target, V.Type):
        name = target.data
    elif isinstance(target, V.Block) and target.data and all(isinstance(t, V.Type) for t in target.data):
        from .core import convert_elementwise
        return convert_elementwise(ev, target, value)
    else:
        name = target.data if target.kind == "type" else V.to_string(target)
    from .core import convert
    return convert(ev, name, value)


def _looks_like_unit(v: V.Value) -> bool:
    if v.kind == "unit":
        return True
    return v.kind in ("literal", "string", "word") and U.table().try_parse(v.data) is not None


@pymeta(args={"unit": [":string", ":word", ":literal", ":unit"], "value": [":integer", ":floating", ":rational", ":quantity"]}, returns=":quantity",
        doc="convert quantity to given unit",
        example=[
            "print in`cm 3`m\n; 300.0 cm\n\nprint in`m2 1`yd2\n; 0.836127 m²",
        ],
        attrs={})
@builtin("in", arity=2)
def _in(ev, args):
    unit, quantity = args
    return _convert_to_unit(quantity, _atoms_of_unit_arg(unit))


@pymeta(args={"quantity": [":unit", ":quantity"]}, returns=[":integer", ":literal"],
        doc="get the described property of given quantity or unit",
        example=[
            "property 3`m            ; => 'length\nproperty 4`m2           ; => 'area\nproperty 5`m3           ; => 'volume\n\nproperty 6`J/s          ; => 'power\nproperty 3`V            ; => 'potential",
        ],
        attrs={"hash": {"types": [":logical"], "description": "get property as a hash"}})
@builtin("property", arity=1)
def _property(ev, args):
    value = args[0]
    as_hash = attr_true(ev, "hash")
    if value.kind == "quantity":
        atoms = _q_atoms(value)
    elif value.kind == "unit":
        atoms = _unit_atoms(value)
    else:
        raise ArturoError("Value Error", "property expects a quantity or a unit")
    sig = U.table().signature_of(atoms)
    if as_hash:
        return V.Integer(sig)
    return V.Literal(U.table().property_of(sig).lower())


@pymeta(args={"value": [":quantity"]}, returns=[":integer", ":floating", ":rational"],
        doc="get quantity value in the appropriate numeric type",
        example=[
            "scalar 3`m              ; => 3\nscalar 4.0`m2           ; => 4\nscalar 10:2`m3          ; => 5",
            "scalar 3.1`m            ; => 3.1\nscalar 5:2`m            ; => 2.5",
            "scalar 13:3`m           ; => 13/3",
        ],
        attrs={})
@impl("scalar")
def _scalar(ev, args):
    value = args[0]
    if value.kind != "quantity":
        raise ArturoError("Value Error", f"scalar expects a quantity, got {value.kind}")
    return Q.num_like_value(Q.frac_of_value(value.value))


@pymeta(args={"name": [":string", ":literal"], "value": [":unit", ":quantity"]}, returns=":literal",
        doc="define new user unit",
        example=[
            "specify 'nauMile 1.1508`mi\n\nprint 2`nauMile                ; 2 nauMile\nprint 3`nauMile --> `km        ; 5.5560992256 km",
            "specify.symbol:\"NM\" 'nauMile 1.1508`mi\n\nprint 2`nauMile                ; 2 NM",
            "specify.describes:\"coding speed\" 'lph `lines/h\n\nprint 100`lph                   ; 100 lph\nprint property 100`lph          ; coding speed",
            "specify.property \"sweetness\" `tspSugar\n\nprint property 3`tspSugar       ; sweetness",
        ],
        attrs={"symbol": {"types": [":string"], "description": "define main unit symbol"}, "describes": {"types": [":string"], "description": "set corresponding property for new unit"}, "property": {"types": [":logical"], "description": "define a new property"}})
@builtin("specify", arity=2)
def _specify(ev, args):
    name_value, definition = args
    if name_value.kind in ("literal", "string", "word", "label"):
        name = name_value.data
    else:
        raise ArturoError("Value Error",
                          f"specify expects a literal or string name, got {name_value.kind}")
    name = str(name)

    table = U.table()
    if attr_true(ev, "property"):
        # define a property name for the given quantity/unit's signature
        if definition.kind == "quantity":
            atoms = _q_atoms(definition)
        elif definition.kind == "unit":
            atoms = _unit_atoms(definition)
        else:
            raise ArturoError("Value Error", "specify.property expects a quantity or a unit")
        sig = table.signature_of(atoms)
        table.define_property(name, sig)
        return V.Literal(name)

    symbol = attr(ev, "symbol", None)
    describes = attr(ev, "describes", None)
    sym = str(symbol.data) if symbol is not None else name
    desc = str(describes.data) if describes is not None else name

    if definition.kind == "quantity":
        atoms = _q_atoms(definition)
        value = Q.frac_of_value(definition.value)
    elif definition.kind == "unit":
        atoms = _unit_atoms(definition)
        value = Fraction(1)
    else:
        raise ArturoError("Value Error", "specify expects a quantity or a unit definition")
    table.define_user_unit(name, sym, desc, value, atoms)
    return V.Literal(name)


@pymeta(args={"value": [":unit", ":quantity"]}, returns=":unit",
        doc="get the units of given quantity",
        example=[
            "units 3`m               ; => `m\nunits `m2               ; => `m2\nunits 8`J/s             ; => `J/s\nunits 7`W               ; => `W",
            "units.base 3`m          ; => `m\nunits.base `m2          ; => `m2\nunits.base 8`J/s        ; => `J/s\nunits.base 7`W          ; => `J/s",
            "specify 'ff 3`items\nunits 3`ff              ; => `items\nunits.base 3`ff         ; => `items\nunits.base 3`ff.ha      ; => `items.m2",
            "specify 'kk 3`m2        \nunits 3`kk              ; => `kk\nunits.base 3`kk         ; => `m2",
        ],
        attrs={"base": {"types": [":logical"], "description": "get base units"}})
@builtin("units", arity=1)
def _units(ev, args):
    value = args[0]
    base = attr_true(ev, "base")
    if value.kind == "quantity":
        atoms = _q_atoms(value)
    elif value.kind == "unit":
        atoms = _unit_atoms(value)
    else:
        raise ArturoError("Value Error", "units expects a quantity or a unit")
    if base:
        atoms = U.table().base_atoms_resolved(atoms)
    return _mk_unit(atoms)


@pymeta(args={"a": [":unit", ":quantity"], "b": [":unit", ":quantity"]}, returns=":logical",
        doc="check if given quantities/units are compatible",
        example=[
            "conforms? 3`m `m                ; => true\nconforms? 4`m `cm               ; => true\n\n4`yd := 5`m                     ; => true\n5`m := `s                       ; => false",
            "givenValue: 6`yd/s      \n\nconforms? givenValue `m         ; => false\nconforms? givenValue `km/h      ; => true",
            "3`m := 4`m                      ; => true\n5`W := 5`N                      ; => false\n5`W := 3`J/s                    ; => true",
        ],
        attrs={})
@builtin("conforms?", arity=2)
def _conforms(ev, args):
    a, b = args
    table = U.table()

    def sig_of(v):
        if v.kind == "quantity":
            return table.signature_of(_q_atoms(v))
        if v.kind == "unit":
            return table.signature_of(_unit_atoms(v))
        raise ArturoError("Value Error", f"cannot check conformity of {v.kind}")

    return V.Logical(sig_of(a) == sig_of(b))


# ---------------------------------------------------------------------------
# Property predicates (generated from the property table, like upstream's
# addPropertyPredicates)
# ---------------------------------------------------------------------------
def _lower_first(s: str) -> str:
    return s[:1].lower() + s[1:]


def _predicate_name(property_name: str) -> str:
    name = _lower_first(property_name).replace("-", "").replace(" ", "")
    return name + "?"


def _make_predicate(property_name: str, signature: int, example: str):
    def predicate(ev, args):
        value = args[0]
        if value.kind != "quantity":
            raise ArturoError("Argument Error",
                              f"{_predicate_name(property_name)} expects a quantity, "
                              f"got {value.kind}")
        return V.Logical(U.table().signature_of(_q_atoms(value)) == signature)

    predicate.__name__ = _predicate_name(property_name)
    return pymeta(
                  args={"value": ":quantity"},
                  returns=":logical",
                  doc=f"checks if given quantity describes {property_name}",
                  example=[f"{predicate.__name__} {example}\n; => true"],
                  attrs={})(predicate)


_table = U.table()
for _formula, _name, _example in _data.PROPERTIES:
    _pred = _predicate_name(_name)
    _sig = U._signature_from_formula(_formula)
    impl(_pred)(_make_predicate(_name, _sig, _example))
del _formula, _name, _example, _pred, _sig, _table

# ---------------------------------------------------------------------------
# Physical constants (generated like upstream's addPhysicalConstants)
# ---------------------------------------------------------------------------
def _build_constants():
    table = U.table()
    out = {}
    for name, _precalculated, definition, _description in _data.CONSTANTS:
        try:
            value_str, atoms_str = definition.split(" ", 1)
        except ValueError:
            continue
        factor = U._parse_definition_value(value_str)
        atoms = table.try_parse(atoms_str)
        if atoms is None:
            continue
        value = Q.num_like_value(factor)
        out[name] = V.Quantity(value, table.atoms_str(atoms), atoms=atoms)
    return out


CONSTANTS = _build_constants()


def register_constants(library) -> None:
    library.constants.update(CONSTANTS)

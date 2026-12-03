"""Shared error-message builders (upstream ``src/vm/errors.nim``).

Every helper here formats the *message* of an error exactly like the
reference implementation, so the boxed report built by :mod:`arturo.errors`
prints the same words.  Values are shown the way upstream shows them: a
pretty-codified snippet (````[ :block zero :string ...]````), which is what
``$#`` on a value expands to.
"""
from __future__ import annotations

from typing import Iterable, List, Optional, Sequence

from . import values as V
from .evaluator import ArturoError


def preview(value: V.Value, pretty: bool = True) -> str:
    """Dump ``value`` the way upstream's error messages show it.

    Upstream interpolates ``Dumper(value)``, i.e. the ``inspect``-style dump
    (``[ :block`` / ``zero :string`` / ...), *not* codified source.  The dump
    already carries an indent of its own, so nested blocks line up with the
    message body.
    """
    from .builtins.reflection import _inspect_str

    try:
        return _inspect_str(value)
    except Exception:  # pragma: no cover - defensive
        return V.to_string(value)


def _block(text: str, indent: str = "    ") -> str:
    """Indent a value snippet (a dump) by ``indent``, keeping its shape."""
    lines = text.splitlines() or [""]
    return "\n".join((indent + line if line.strip() else line) for line in lines)


def _with_type(value: V.Value, pretty: bool = False) -> str:
    return f"{preview(value, pretty=pretty)} :{value.kind}"


def as_error(kind: str, message: str, hint: str = "") -> ArturoError:
    err = ArturoError(kind, message)
    err.hint = hint
    return err


# ---------------------------------------------------------------------------
# individual messages
# ---------------------------------------------------------------------------
def division_by_zero(value: V.Value) -> ArturoError:
    return as_error("Arithmetic Error",
                    "Division by zero\n\nWith value:\n"
                    + _block(_with_type(value)))


def key_not_found_with_suggestions(key: str, collection: V.Value) -> ArturoError:
    """`Key not found` with the "Perhaps you meant..." hint upstream adds."""
    alternatives = []
    data = getattr(collection, "data", None)
    if isinstance(data, dict):
        alternatives = similar(key, data.keys())
    err = key_not_found(key, preview(collection))
    if alternatives:
        hint = "Perhaps you meant... " + _suggest(alternatives[0])
        for alt in alternatives[1:]:
            hint += "\n\b\b\b\b\b\bor... " + _suggest(alt)
        err.hint = hint
    return err


def file_not_found(path: str) -> ArturoError:
    return as_error("System Error", "File not found: \n    " + path)


def not_enough_parameters(name: str, required: int) -> ArturoError:
    return as_error("Value Error",
                    "Not enough parameters\n\nCannot perform:\n    " + name
                    + "\n\nRequired: \n    " + str(required))


def key_not_found(key: str, collection: str) -> ArturoError:
    return as_error("Index Error",
                    "Key not found: \n    " + key + "\n\nFor value:\n"
                    + _block(collection))


def index_out_of_bounds(index: int, collection: str, max_index: int,
                        what: str = "Block") -> ArturoError:
    items = "characters" if what == "String" else "items"
    hint = (f"Given {what} contains {max_index + 1} {items}; "
            f"so, a valid index should fall within 0..{max_index}")
    body = ("Index out of bounds: \n    " + str(index)
            + "\n\nFor value:\n" + _block(collection))
    # a block that is cut short ends with an ellipsis, like upstream's dump
    if collection.rstrip().endswith("]"):
        body = body[:-1] + " ..."
    return as_error("Index Error", body, hint=hint)


def _jaro(a: str, b: str) -> float:
    """Upstream's jaro similarity (``jaro`` builtin implementation)."""
    if a == b:
        return 1.0
    if not a or not b:
        return 0.0
    window = max(len(a), len(b)) // 2 - 1
    a_matched = [False] * len(a)
    b_matched = [False] * len(b)
    matches = 0
    for i, ca in enumerate(a):
        for j in range(max(0, i - window), min(len(b), i + window + 1)):
            if not b_matched[j] and b[j] == ca:
                a_matched[i] = b_matched[j] = True
                matches += 1
                break
    if matches == 0:
        return 0.0
    t = 0
    k = 0
    for i, ca in enumerate(a):
        if a_matched[i]:
            while not b_matched[k]:
                k += 1
            if ca != b[k]:
                t += 1
            k += 1
    t //= 2
    return (matches / len(a) + matches / len(b) + (matches - t) / matches) / 3


def similar(s: str, options: Iterable[str]) -> List[str]:
    """Upstream's ``getSimilar``: the three closest options by jaro distance."""
    scored = [(1 - _jaro(s, option), option) for option in options]
    scored.sort(key=lambda pair: (pair[0], pair[1]))
    return [option for _score, option in scored[:3]]


def symbol_not_found(symbol: str, alternatives: Sequence[str] = ()) -> ArturoError:
    hint = ""
    if alternatives:
        hint = ("Perhaps you meant... "
                + (_suggest(alternatives[0])))
        for alt in alternatives[1:]:
            hint += "\n\b\b\b\b\b\bor... " + _suggest(alt)
    return as_error("Name Error",
                    "Identifier not found: \n    " + symbol,
                    hint=hint)


def _suggest(name: str) -> str:
    return "_" + name + "_ ?"


def incorrect_argument_type(function: str, params: Iterable[str],
                            position: int, value: V.Value,
                            expected: Iterable[str]) -> ArturoError:
    param_list = " ".join(params)
    expected_list = ", ".join(":" + t for t in expected)
    return as_error(
        "Type Error",
        "Cannot call function:\n    " + function + " " + param_list + " \u25c4"
        + "\n\nWrong argument (at position " + str(position) + "): \n"
        + _block(_with_type(value))
        + "\n\nExpected: \n    " + expected_list)


def operation_overflow(op: str, first: V.Value, second: V.Value) -> ArturoError:
    return as_error(
        "Arithmetic Error",
        "Number operation overflow\n \nAttempted operation: \n    " + op
        + "\n\nBetween: \n" + _block(_with_type(first))
        + "\n\nAnd:\n" + _block(_with_type(second)),
        hint="Up to 64-bit integers supported")


def integer_parsing_overflow(text: str) -> ArturoError:
    return as_error(
        "Arithmetic Error",
        "Couldn't parse Integer value\n \nFrom value: \n    " + text,
        hint="Up to 64-bit integers supported")


def incompatible_block_value(value: V.Value, name: str,
                                 expected: Iterable[str]) -> ArturoError:
    expected_list = ", ".join(":" + t for t in expected)
    return as_error(
        "Type Error",
        "Cannot perform: \n    " + name
        + "\n\nIncompatible value inside block:\n    [" + value.kind + "...]"
        + "\n\nExpected: \n    " + expected_list)

"""
strings.py - string functions, including ``~"..."`` template rendering.
"""
from __future__ import annotations

import re as _re
import unicodedata
from typing import List

from .. import values as V
from ..py import pymeta, pyword
from ..evaluator import ArturoError, MISSING
from . import *
from . import (VOID, attr, attr_true, fail, impl, inplace, is_num, num_result,
               seq_of, to_int, to_number)


def _str(value: V.Value) -> str:
    return V.to_string(value)


@pymeta(args={"string": [":char", ":string", ":literal", ":pathliteral"]}, returns=[":char", ":string", ":nothing"],
        doc="convert given string to uppercase",
        example=[
            "print upper \"hello World, 你好!\"       ; \"HELLO WORLD, 你好!\"",
            "str: \"hello World, 你好!\"\nupper 'str                           ; str: \"HELLO WORLD, 你好!\"",
            "ch: 'a'\nupper ch    \n; => 'A'",
        ],
        attrs={})
@impl("upper")
def _upper(ev, args):
    raw = args[0]
    setter = None
    if isinstance(raw, (V.Literal, V.PathLiteral)):
        value, setter = inplace(ev, raw)
    else:
        value = raw
    if value.kind == "char":
        result = V.Char(value.data.upper())
    else:
        result = V.String(_str(value).upper())
    # in-place form: the string is edited in place and nothing is returned
    # (upstream ``ensureInPlaceAny`` + ``commitInPlaceAny``)
    if setter is not None:
        setter(result)
        return V.NOTHING
    return result


@pymeta(args={"string": [":char", ":string", ":literal", ":pathliteral"]}, returns=[":char", ":string", ":nothing"],
        doc="convert given string to lowercase",
        example=[
            "print lower \"hello World, 你好!\"      ; \"hello world, 你好!\"",
            "str: \"hello World, 你好!\"\nlower 'str                           ; str: \"hello world, 你好!\"",
            "ch: 'A'\nlower ch    \n; => 'a'",
        ],
        attrs={})
@impl("lower")
def _lower(ev, args):
    raw = args[0]
    setter = None
    if isinstance(raw, (V.Literal, V.PathLiteral)):
        value, setter = inplace(ev, raw)
    else:
        value = raw
    if value.kind == "char":
        result = V.Char(value.data.lower())
    else:
        result = V.String(_str(value).lower())
    if setter is not None:
        setter(result)
        return V.NOTHING
    return result


@pymeta(args={"string": [":char", ":string", ":literal", ":pathliteral"]}, returns=[":char", ":string", ":nothing"],
        doc="convert given string to capitalized",
        example=[
            "print capitalize \"hello World\"      ; \"Hello World\"",
            "str: \"hello World\"\ncapitalize 'str                     ; str: \"Hello World\"",
        ],
        attrs={})
@impl("capitalize")
def _capitalize(ev, args):
    value = args[0]
    text = _str(value)
    # ``capitalize`` upper-cases the first letter of every word and leaves the
    # rest of the text untouched (unless ``.preserve`` is not given... it is
    # always untouched in Arturo)
    return V.String(text[:1].upper() + text[1:])


@pymeta(args={"string": [":string", ":literal", ":pathliteral"]}, returns=[":string", ":nothing"],
        doc="strip whitespace from given string",
        example=[
            "str: \"     Hello World     \"\n\nprint [\"strip all:\"      \">\" strip str       \"<\"]\nprint [\"strip leading:\"  \">\" strip.start str \"<\"]\nprint [\"strip trailing:\" \">\" strip.end str   \"<\"]\n\n; strip all: > Hello World < \n; strip leading: > Hello World      < \n; strip trailing: >      Hello World <",
        ],
        attrs={"start": {"types": [":logical"], "description": "strip leading whitespace"}, "end": {"types": [":logical"], "description": "strip trailing whitespace"}, "leading": {"types": [":logical"], "description": "strip leading whitespace"}, "trailing": {"types": [":logical"], "description": "strip trailing whitespace"}})
@impl("strip")
def _strip(ev, args):
    text = _str(args[0])
    which = []
    if attr_true(ev, "start"):
        which.append("leading")
    if attr_true(ev, "end"):
        which.append("trailing")
    if attr_true(ev, "leading"):
        which.append("leading")
    if attr_true(ev, "trailing"):
        which.append("trailing")
    if not which:
        return V.String(text.strip())
    if "leading" in which and "trailing" in which:
        return V.String(text.strip())
    if "leading" in which:
        return V.String(text.lstrip())
    return V.String(text.rstrip())


@pymeta(args={"string": [":string", ":literal", ":pathliteral"], "padding": [":integer"]}, returns=":string",
        doc="align string by adding given padding",
        example=[
            "pad \"good\" 10                 ; => \"      good\"\npad.right \"good\" 10           ; => \"good      \"\npad.center \"good\" 10          ; => \"   good   \"",
            "a: \"hello\"\npad 'a 10                     ; a: \"     hello\"",
            "pad.with:`0` to :string 123 5   \n; => 00123",
        ],
        attrs={"center": {"types": [":logical"], "description": "add padding to both sides"}, "right": {"types": [":logical"], "description": "add right padding"}, "with": {"types": [":char"], "description": "pad with given character"}})
@builtin("pad", arity=2)
def _pad(ev, args):
    text, width = args[0], args[1]
    s = _str(text)
    n = to_int(width)
    # every attribute has to be popped, even when we return early: attributes
    # left on the stack would leak into the next call
    fill = attr(ev, "with", None)
    center = attr_true(ev, "center")
    right = attr_true(ev, "right")
    ch = _str(fill) if fill is not None else " "
    if len(s) >= n:
        return V.String(s)
    if center:
        total = n - len(s)
        left = total // 2
        return V.String(ch * left + s + ch * (total - left))
    if right:
        return V.String(s + ch * (n - len(s)))
    return V.String(ch * (n - len(s)) + s)


_TRUNC_WS = " \t\v\n\r\f\x1c\x1d\x1e"


def _truncate_preserve(runes, at, filler):
    i = at
    while i > 0 and runes[i] not in _TRUNC_WS:
        i -= 1
    i -= 1
    while i > 0 and runes[i] in _TRUNC_WS:
        i -= 1
    return "".join(runes[: i + 1]) + filler if i >= 0 else filler


@pymeta(args={"string": [":string", ":literal", ":pathliteral"], "cutoff": [":integer"]}, returns=[":string", ":nothing"],
        doc="truncate string at given length",
        example=[
            "str: \"Lorem ipsum dolor sit amet, consectetur adipiscing elit. Suspendisse erat quam\"\n\ntruncate str 30\n; => \"Lorem ipsum dolor sit amet, con...\"\n\ntruncate.preserve str 30\n; => \"Lorem ipsum dolor sit amet,...\"\n\ntruncate.with:\"---\" str 30\n; => \"Lorem ipsum dolor sit amet, con---\"\n\ntruncate.preserve.with:\"---\" str 30\n; => \"Lorem ipsum dolor sit amet,---\"",
        ],
        attrs={"with": {"types": [":string"], "description": "use given filler"}, "preserve": {"types": [":logical"], "description": "preserve word boundaries"}})
@impl("truncate")
def _truncate(ev, args):
    setter = None
    raw = args[0]
    if isinstance(raw, (V.Literal, V.PathLiteral)):
        value, setter = inplace(ev, raw)
    elif raw.kind == "string":
        value = raw
    else:
        v, _ = inplace(ev, raw)
        value = v
    text = V.String(_str(value)).data if value.kind != "string" else value.data
    at = to_int(args[1])
    filler = attr(ev, "with", None)
    filler = filler.data if (filler is not None and filler.kind == "string") else "..."
    runes = list(text)
    if attr_true(ev, "preserve"):
        if len(runes) > at:
            text = _truncate_preserve(runes, at, filler)
    else:
        if len(runes) > at + len(filler):
            text = "".join(runes[: max(at, -1) + 1]) + filler
    result = V.String(text)
    if setter is not None:
        setter(result)
        return V.NOTHING
    return result


@pymeta(args={"string": [":string", ":literal", ":pathliteral"], "translations": [":dictionary"]}, returns=[":string", ":nothing"],
        doc="takes a dictionary of translations and replaces each instance sequentially",
        example=[
            "print translate \"the brown fox jumped over the lazy dog\" #[\n    brown: \"green\" \n    fox: \"wolf\" \n    jumped:\"flew\" \n    dog:\"cat\"\n]\n; the green wolf flew over the lazy cat",
        ],
        attrs={})
@impl("translate")
def _translate(ev, args):
    """Sequentially replace each (key, value) of a dictionary in order,
    mirroring upstream's ``multiReplace`` (later replacements apply to text
    produced by earlier ones)."""
    text, replacements = args
    setter = None
    if isinstance(text, (V.Literal, V.PathLiteral)):
        getter, setter = ev.inplace_target(text)
        text = getter()
        if text.kind == "string" and getattr(text, "frozen", False):
            text = V.String(text.data)
    elif text.kind == "string":
        text = V.String(text.data)
    else:
        text = V.String(_str(text))
    result = text.data
    for key, val in replacements.data.items():
        result = result.replace(str(key), _str(val))
    result = V.String(result)
    if setter is not None:
        setter(result)
    return result


@pymeta(args={"string": [":string", ":literal", ":pathliteral"], "match": [":string", ":regex", ":block"], "replacement": [":string", ":block"]}, returns=[":string", ":nothing"],
        doc="replace every matched substring/s with given replacement string and return result",
        example=[
            "replace \"hello\" \"l\" \"x\"         ; => \"hexxo\"",
            "str: \"hello\"\nreplace 'str \"l\" \"x\"            ; str: \"hexxo\"",
            "replace \"hello\" [\"h\" \"l\"] \"x\"           ; => \"xexxo\"\nreplace \"hello\" [\"h\" \"o\"] [\"x\" \"z\"]     ; => \"xellz\"",
        ],
        attrs={"once": {"types": [":logical"], "description": "replace only first occurrence (regex only)"}, "first": {"types": [":logical"], "description": "replace only first occurrence (regex only)"}, "firstOnly": {"types": [":logical"], "description": "replace only first occurrence (regex only)"}})
@impl("replace")
def _replace(ev, args):
    text, what, replacement = args
    setter = None
    if isinstance(text, (V.Literal, V.PathLiteral)):
        getter, setter = ev.inplace_target(text)
        text = getter()
        if text.kind == "string" and getattr(text, "frozen", False):
            text = V.String(text.data)
    elif text.kind == "string":
        # a plain expression argument is never mutated in place
        text = V.String(text.data)

    if isinstance(what, V.Regex):
        count = 0
        if attr_true(ev, "once") or attr_true(ev, "first") or attr_true(ev, "firstOnly"):
            count = 1
        repl = _re.sub(r"\$(\d+)", lambda m: "\\" + m.group(1), _str(replacement))
        result = V.String(what.compiled.sub(repl, text.data, count=count))
    elif isinstance(text, V.Block):
        result = V.Block([replacement if V.same_value(item, what) else item
                          for item in text.data])
    else:
        result = V.String(text.data.replace(_str(what), _str(replacement)))
    if setter is not None:
        setter(result)
    return result


@pymeta(args={"collection": [":literal", ":pathliteral", ":block"]}, returns=[":string", ":nothing"],
        doc="join collection of values into string",
        example=[
            "arr: [\"one\" \"two\" \"three\"]\nprint join arr\n; onetwothree\n\nprint join.with:\",\" arr\n; one,two,three\n\njoin 'arr\n; arr: \"onetwothree\"",
            "print join ['H' 'e' 'l' 'l' 'o' '!']\n; Hello!\n\nprint join @[\"1 + 2 = \" 1+2]\n; 1 + 2 = 3",
            "join.with:'-' [\"Hello\" \"world\"]\n; => \"Hello-world\"",
            "join.words [\"This\" \"is\" \"a\" \"sentence.\"]\n; => \"This is a sentence.\"",
            "; This example uses the universal new line character\n; If you need to use carriage return for some reason, use join.with: \"\\\\r\\\\n\" instead.\n$> join.lines [\"# Recipe\", \"\", \"1. Apple\", \"2. Banana\"]\n=> # Recipe\n\n1. Apple\n2. Banana",
        ],
        attrs={"with": {"types": [":char", ":string"], "description": "use given separator"}, "path": {"types": [":logical"], "description": "join as path components"}, "lines": {"types": [":logical"], "description": "join with newlines as separator."}, "words": {"types": [":logical"], "description": "join with spaces as separator"}})
@impl("join")
def _join(ev, args):
    raw = args[0]
    with_ = attr(ev, "with", None)
    words = attr_true(ev, "words")
    lines = attr_true(ev, "lines")
    path_ = attr_true(ev, "path")

    setter = None
    if isinstance(raw, (V.Literal, V.PathLiteral)):
        value, setter = inplace(ev, raw)
    else:
        value, _ = inplace(ev, raw)

    if path_:
        import os

        sep = with_.data if with_ is not None else "/"
        result = V.String(sep.join(_str(x) for x in value.data))
    else:
        if with_ is not None:
            sep = with_.data if with_.kind == "string" else _str(with_)
        elif words:
            sep = " "
        elif lines:
            sep = "\n"
        else:
            sep = ""
        items = value.data if value.kind in ("block", "inline") else list(seq_of(value))
        if items and all(isinstance(x, V.Binary) for x in items):
            # upstream Strings.nim: all-binary collections join into a :binary
            joined = b""
            sep_bytes = sep.encode("utf-8")
            for index, item in enumerate(items):
                if index > 0 and sep_bytes:
                    joined += sep_bytes
                joined += bytes(item.data)
            result = V.Binary(joined)
        else:
            result = V.String(sep.join(_str(x) for x in items))
    if setter is not None:
        setter(result)
        return V.NOTHING
    return result


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .lower .upper .all
@pymeta(args={"locale": [":string", ":literal"]}, returns=[":null", ":block"],
        doc="get dictionary-index charset for given locale",
        example=[
            "alphabet'es\n; => [a b c d e f g h i j k l m n ñ o p q r s t u v w x y z]\n\nalphabet.upper 'es\n; => [A B C D E F G H I J K L M N Ñ O P Q R S T U V W X Y Z]\n\nalphabet.all 'es\n; => [a b c d e f g h i j k l m n ñ o p q r s t u v w x y z á é í ó ú ü]\n\nalphabet.lower.upper.all 'es\n; => [a b c d e f g h i j k l m n ñ o p q r s t u v w x y z á é í ó ú ü A B C D E F G H I J K L M N Ñ O P Q R S T U V W X Y Z Á É Í Ó Ú Ü]",
        ],
        attrs=[])
@builtin("alphabet", arity=1)
def _alphabet(ev, args):
    text = _str(args[0])
    return V.Logical(text.isalpha())


@pymeta(args={"string": [":char", ":string"]}, returns=":logical",
        doc="check if given character/string is in ASCII",
        example=[
            "ascii? 'd'              ; true",
            "ascii? '😀'             ; false\n\nascii? \"hello world\"    ; true\nascii? \"Hællø wœrld\"    ; false\nascii? \"Γειά!\"          ; false",
        ],
        attrs={})
@builtin("ascii?", arity=1)
def _ascii_q(ev, args):
    text = _str(args[0])
    return V.Logical(all(ord(c) < 128 for c in text))


@pymeta(args={"string": [":char", ":string"]}, returns=":logical",
        doc="check if given string consists only of whitespace",
        example=[
            "whitespace? \"hello\"           ; => false\nwhitespace? \" \"               ; => true\nwhitespace? \"\\n \\n\"           ; => true\nwhitespace? \"\"                ; => false",
            "whitespace? ' '               ; => true\nwhitespace? '\\n'              ; => true\nwhitespace? 'a'               ; => false",
        ],
        attrs={})
@builtin("whitespace?", arity=1)
def _whitespace_q(ev, args):
    return V.Logical(_str(args[0]).isspace())


@pymeta(args={"string": [":string"], "prefix": [":char", ":string", ":regex"]}, returns=":logical",
        doc="check if string starts with given prefix",
        example=[
            "prefix? \"hello\" \"he\"          ; => true\nprefix? \"boom\" \"he\"           ; => false",
            "prefix? \"hello\" {/\\w+/}       ; => true\nprefix? \"world\" {/\\d+/}       ; => false",
            "prefix? \"hello\" 'h'           ; => true",
        ],
        attrs={})
@builtin("prefix?", arity=2)
def _prefix_q(ev, args):
    text, prefix = _str(args[0]), _str(args[1])
    return V.Logical(text.startswith(prefix))


@pymeta(args={"string": [":string"], "suffix": [":char", ":string", ":regex"]}, returns=":logical",
        doc="check if string ends with given suffix",
        example=[
            "suffix? \"hello\" \"lo\"          ; => true\nsuffix? \"boom\" \"lo\"           ; => false",
            "suffix? \"hello\" {/\\w/}        ; => true\nsuffix? \"world\" {/\\d/}        ; => false",
            "suffix? \"hello\" 'o'           ; => true\nsuffix? \"world\" 'o'           ; => false",
        ],
        attrs={})
@builtin("suffix?", arity=2)
def _suffix_q(ev, args):
    text, suffix = _str(args[0]), _str(args[1])
    return V.Logical(text.endswith(suffix))


@pyword(name="startsWith")
def starts_with(text: V.Value, prefix: V.Value) -> bool:
    """check whether TEXT starts with PREFIX (pyart alias of `prefix?`)"""
    return V.to_string(text).startswith(V.to_string(prefix))


@pyword(name="endsWith")
def ends_with(text: V.Value, suffix: V.Value) -> bool:
    """check whether TEXT ends with SUFFIX (pyart alias of `suffix?`)"""
    return V.to_string(text).endswith(V.to_string(suffix))


def _align(a: str, b: str, filler: str = "-"):
    """Port of Arturo's levenshteinAlign (helpers/strings.nim)."""
    n, m = len(a), len(b)
    costs = [[0] * (m + 1) for _ in range(n + 1)]
    for j in range(m + 1):
        costs[0][j] = j
    for i in range(1, n + 1):
        costs[i][0] = i
        for j in range(1, m + 1):
            tmp = costs[i - 1][j - 1] + (0 if a[i - 1] == b[j - 1] else 1)
            costs[i][j] = min(1 + min(costs[i - 1][j], costs[i][j - 1]), tmp)
    i, j = n, m
    ap, bp = [], []
    while i != 0 and j != 0:
        tmp = costs[i - 1][j - 1] + (0 if a[i - 1] == b[j - 1] else 1)
        if costs[i][j] == tmp:
            i -= 1
            j -= 1
            ap.append(a[i])
            bp.append(b[j])
        elif costs[i][j] == 1 + costs[i - 1][j]:
            i -= 1
            ap.append(a[i])
            bp.append(filler)
        elif costs[i][j] == 1 + costs[i][j - 1]:
            j -= 1
            ap.append(filler)
            bp.append(b[j])
        else:
            break
    return "".join(reversed(ap)), "".join(reversed(bp))


def _levenshtein_myers(a: str, b: str) -> int:
    """Unit-cost edit distance, Myers' bit-parallel algorithm.

    The classic two-row DP costs ``len(a) * len(b)`` Python-level cell updates;
    this kernel runs ``len(a)`` iterations over big-int bit operations, which
    is the same answer roughly two orders of magnitude faster.
    """
    if len(a) < len(b):
        a, b = b, a
    m = len(b)
    if m == 0:
        return len(a)
    # Peq: for every character of the (shorter) pattern, the bitmask of its
    # positions
    peq = {}
    for i, ch in enumerate(b):
        peq[ch] = peq.get(ch, 0) | (1 << i)
    full = (1 << m) - 1
    pv = full           # positive vertical deltas
    mv = 0              # negative vertical deltas
    score = m
    last = 1 << (m - 1)
    for ch in a:
        eq = peq.get(ch, 0)
        xv = eq | mv
        xh = (((eq & pv) + pv) ^ pv) | eq
        ph = mv | ~(xh | pv)
        mh = pv & xh
        if ph & last:
            score += 1
        elif mh & last:
            score -= 1
        ph = (ph << 1) | 1
        mh <<= 1
        pv = (mh | ~(xv | ph)) & full
        mv = (ph & xv) & full
    return score


@pymeta(args={"stringA": [":string"], "stringB": [":string"]}, returns=[":integer", ":block"],
        doc="calculate Levenshtein distance/similarity between given strings",
        example=[
            "print levenshtein \"for\" \"fur\"         ; 1\nprint levenshtein \"one\" \"one\"         ; 0",
            "print join.with:\"\\n\" levenshtein .align \"ACTGCACTGAC\" \"GCATGACTAT\"\n; AC-TGCACTGAC\n; GCATG-ACT-AT",
        ],
        attrs={"align": {"types": [":logical"], "description": "return aligned strings"}, "with": {"types": [":char"], "description": "use given filler for alignment (default: -)"}})
@builtin("levenshtein", arity=2)
def _levenshtein(ev, args):
    a, b = _str(args[0]), _str(args[1])
    if attr_true(ev, "align"):
        filler = attr(ev, "with", None)
        filler = V.to_string(filler) if filler is not None else "-"
        first, second = _align(a, b, filler)
        return V.Block([V.String(first), V.String(second)])
    return V.Integer(_levenshtein_myers(a, b))


@pymeta(args={"stringA": [":string"], "stringB": [":string"]}, returns=":floating",
        doc="calculate Jaro distance/similarity between given strings",
        example=[
            "jaro \"one\" \"one\"        ; => 1.0\n\njaro \"crate\" \"trace\"    ; => 0.7333333333333334\njaro \"dwayne\" \"duane\"   ; => 0.8222222222222223\n\njaro \"abcdef\" \"fedcba\"  ; => 0.3888888888888888\njaro \"abcde\" \"vwxyz\"    ; => 0.0",
        ],
        attrs={})
@builtin("jaro", arity=2)
def _jaro(ev, args):
    a, b = _str(args[0]), _str(args[1])
    if a == b:
        return V.Floating(1.0)
    if not a or not b:
        return V.Floating(0.0)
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
        return V.Floating(0.0)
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
    return V.Floating((matches / len(a) + matches / len(b) + (matches - t) / matches) / 3)


def _padding(ev, default=" "):
    with_ = attr(ev, "with", None)
    if with_ is None:
        return default
    if isinstance(with_, V.Char):
        return with_.data
    return V.to_string(with_)


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .with
@pymeta(args={"text": [":string", ":literal", ":pathliteral"]}, returns=[":string", ":nothing"],
        doc="indent each line of given text",
        example=[
            "str: \"one\\ntwo\\nthree\"\n\nprint indent str\n;     one\n;     two\n;     three\n\nprint indent .n:10 .with:\"#\" str\n; ##########one\n; ##########two\n; ##########three",
        ],
        attrs={"n": {"types": [":integer"], "description": "pad by given number of spaces (default: 4)"}, "with": {"types": [":string", ":char"], "description": "use given padding"}})
@impl("indent")
def _indent(ev, args):
    text = _str(args[0])
    padding = _padding(ev, " ")
    n = attr(ev, "n", None)
    reps = to_int(n) if n is not None else 4
    prefix = padding * max(reps, 0)
    return V.String("\n".join(prefix + line for line in text.split("\n")))


def _outdent_auto(text: str) -> str:
    """Remove the minimum shared *leading-space* indent; empty/blank
    lines keep their content and do not count towards the minimum."""
    lines = text.split("\n")
    counts = [len(l) - len(l.lstrip(" ")) for l in lines if l.strip()]
    common = min(counts) if counts else 0
    out = []
    for l in lines:
        available = len(l) - len(l.lstrip(" "))
        out.append(l[min(common, available):])
    return "\n".join(out)


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .with
@pymeta(args={"text": [":string", ":literal", ":pathliteral"]}, returns=[":string", ":nothing"],
        doc="outdent each line of given text, by using minimum shared indentation",
        example=[
            "print outdent {:\n    one\n        two\n        three\n:}\n; one\n;     two\n;     three",
            "print outdent.n:1 {:\n    one\n        two\n        three\n:}\n;  one\n;      two\n;      three",
        ],
        attrs={"n": {"types": [":integer"], "description": "unpad by given number of spaces"}, "with": {"types": [":string", ":char"], "description": "use given padding"}})
@impl("outdent")
def _outdent(ev, args):
    text = _str(args[0])
    n = attr(ev, "n", None)
    if n is None:
        return V.String(_outdent_auto(text))
    padding = _padding(ev, " ")
    reps = max(to_int(n), 0)
    out = []
    for line in text.split("\n"):
        rest, count = line, 0
        while count < reps and padding and rest.startswith(padding):
            rest = rest[len(padding):]
            count += 1
        out.append(rest)
    return V.String("\n".join(out))


@pymeta(args={"string": [":string", ":literal", ":pathliteral"]}, returns=":string",
        doc="word wrap a given string",
        example=[
            "print wordwrap {Lorem ipsum dolor sit amet, consectetur adipiscing elit. In eget mauris non justo mattis dignissim. Cras in lobortis felis, id ultricies ligula. Curabitur egestas tortor sed purus vestibulum auctor. Cras dui metus, euismod sit amet suscipit et, cursus ullamcorper felis. Integer elementum condimentum neque, et sagittis arcu rhoncus sed. In luctus congue eros, viverra dapibus mi rhoncus non. Pellentesque nisl diam, auctor quis sapien nec, suscipit aliquam velit. Nam ac nisi justo.}\n; Lorem ipsum dolor sit amet, consectetur adipiscing elit. In eget mauris non\n; justo mattis dignissim. Cras in lobortis felis, id ultricies ligula. Curabitur\n; egestas tortor sed purus vestibulum auctor. Cras dui metus, euismod sit amet\n; suscipit et, cursus ullamcorper felis. Integer elementum condimentum neque, et\n; sagittis arcu rhoncus sed. In luctus congue eros, viverra dapibus mi rhoncus\n; non. Pellentesque nisl diam, auctor quis sapien nec, suscipit aliquam velit. Nam\n; ac nisi justo.",
            "print wordwrap.at: 10 \"one two three four five six seven eight nine ten\"\n; one two\n; three four\n; five six\n; seven \n; eight nine\n; ten",
        ],
        attrs={"at": {"types": [":integer"], "description": "use given max line width (default: 80)"}})
@builtin("wordwrap", arity=1)
def _wordwrap(ev, args):
    import textwrap

    text = _str(args[0])
    width = attr(ev, "at", None)
    w = to_int(width) if width is not None else 80
    return V.String(textwrap.fill(text, w))


def _regex_of(value):
    if isinstance(value, V.Regex):
        return value.compiled
    if isinstance(value, V.Char):
        return _re.compile(_re.escape(value.data))
    return _re.compile(V.to_string(value))


def _range_of(match, group=0):
    start, stop = match.span(group)
    return V.Range(start, stop - 1, 1)


@pymeta(args={"string": [":string"], "regex": [":char", ":string", ":regex"]}, returns=[":integer", ":dictionary", ":block"],
        doc="get matches within string, using given pattern or regular expression",
        example=[
            "match \"hello\" \"hello\"                   ; => [\"hello\"]\nmatch \"x: 123, y: 456\" {/[0-9]+/}       ; => [\"123\" \"456\"]\nmatch \"this is a string\" {/[0-9]+/}     ; => []",
            "match.once \"x: 123, y: 456\" {/[0-9]+/}      ; => [\"123\"]",
            "match.count \"some words\" {/\\w+/}        ; => 2",
            "match.capture \"abc\" {/(.)/}             ; => [\"a\" \"b\" \"c\"]\n\nmatch.capture \"x: 123, y: 456 - z: 789, w: 012\" \n              {/\\w: (\\d+), \\w: (\\d+)/}\n; => [[\"123\" \"456\"] [\"789\" \"012\"]]",
            "inspect match.capture.named \"x: 123, y: 456 - z: 789, w: 012\" \n                            {/\\w: (?<numA>\\d+), \\w: (?<numB>\\d+)/}\n;[ :block\n;    [ :dictionary\n;        numA  :\t\t123 :string\n;        numB  :\t\t456 :string\n;    ]\n;    [ :dictionary\n;        numA  :\t\t789 :string\n;        numB  :\t\t012 :string\n;    ]\n;]",
            "match.bounds \"hELlo wORLd\" {/[A-Z]+/} \n; => [1..2 7..9]",
            "match.in:0..2 \"hello\" {/l/}             ; => [\"l\"]",
        ],
        attrs={"once": {"types": [":logical"], "description": "get just the first match"}, "count": {"types": [":logical"], "description": "just get number of matches"}, "capture": {"types": [":logical"], "description": "get capture groups only"}, "named": {"types": [":logical"], "description": "get named capture groups as a dictionary"}, "bounds": {"types": [":logical"], "description": "get match bounds only"}, "in": {"types": [":range"], "description": "get matches within given range"}, "full": {"types": [":logical"], "description": "get results as an array of match results"}})
@builtin("match", arity=2)
def _match(ev, args):
    text = _str(args[0])
    pattern = _regex_of(args[1])
    window = attr(ev, "in", None)
    start, stop = 0, len(text)
    if window is not None and window.kind == "range":
        start = max(0, int(window.start))
        stop = min(len(text), int(window.stop) + 1)
        text = text[:stop]
    matches = list(pattern.finditer(text, start))
    if attr_true(ev, "once"):
        matches = matches[:1]
    if attr_true(ev, "count"):
        return V.Integer(len(matches))
    if attr_true(ev, "full"):
        f_matches, f_captures = [], []
        for m in matches:
            f_matches.append(V.Block([V.String(m.group(0)), _range_of(m)]))
            groups = m.groups()
            capts = [V.String(g) if g is not None else V.NULL for g in groups]
            cbounds = []
            for gi in range(1, len(groups) + 1):
                if m.span(gi) == (-1, -1):
                    cbounds.append(V.NULL)
                else:
                    cbounds.append(_range_of(m, gi))
            f_captures.append(V.Block([V.Block(capts), V.Block(cbounds)]))
        return V.Dictionary({"matches": V.Block(f_matches),
                             "captures": V.Block(f_captures)})
    if attr_true(ev, "bounds"):
        return V.Block([_range_of(m) for m in matches])
    if attr_true(ev, "capture"):
        named = attr_true(ev, "named")
        out = []
        for m in matches:
            groups = m.groups()
            if named:
                out.append(V.Dictionary({k: V.String(v or "") for k, v in m.groupdict().items()}))
            elif len(groups) > 1:
                out.append(V.Block([V.String(g or "") for g in groups]))
            elif groups:
                out.append(V.String(groups[0] or ""))
            else:
                out.append(V.String(m.group(0)))
        return V.Block(out)
    return V.Block([V.String(m.group(0)) for m in matches])


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .in
@pymeta(args={"string": [":string"], "regex": [":string", ":regex"]}, returns=":logical",
        doc="check if string matches given regular expression",
        example=[
            "match? \"hello\" {/l/}            ; => true\nmatch? \"hello\" {/x/}            ; => false\n\nmatch? \"hello\" \"l\"              ; => true",
            "match?.in:0..1 \"hello\" {/l/}        ; => false\nmatch?.in:2..4 \"hello\" {/l/}        ; => true",
        ],
        attrs={"capture": {"types": [":logical"], "description": "return the captured groups instead of a logical"}})
@builtin("match?", arity=2)
def _match_q(ev, args):
    text, pattern = _str(args[0]), args[1]
    compiled = pattern.compiled if isinstance(pattern, V.Regex) else _re.compile(_str(pattern))
    match = compiled.search(text)
    if match is None:
        return V.Logical(False)
    if attr_true(ev, "capture"):
        groups = list(match.groups())
        if groups:
            return V.Block([V.String(g or "") for g in groups])
        return V.String(match.group(0))
    return V.Logical(True)


_XML_ESCAPES = {"&": "&amp;", "<": "&lt;", ">": "&gt;",
                '"': "&quot;", "'": "&apos;"}
_HTML_ESCAPES = {"&": "&amp;", "<": "&lt;", ">": "&gt;",
                 '"': "&quot;", "'": "&#39;"}


@pymeta(args={"string": [":string", ":literal", ":pathliteral"]}, returns=[":string", ":nothing"],
        doc="escape given string",
        example=[
            "str: {a long \"string\" + with \\diffe\\rent symbols.}\n\nprint escape str\n; \"a long \\\"string\\\" + with \\\\diffe\\\\rent symbols.\"\n\nprint escape.json str\n; a long \\\"string\\\" + with \\\\diffe\\\\rent symbols.\n\nprint escape.regex str\n; a\\x20long\\x20\\x22string\\x22\\x20\\x2B\\x20with\\x20\\x5Cdiffe\\x5Crent\\x20symbols\\x2E\n\nprint escape.shell str\n; 'a long \"string\" + with \\diffe\\rent symbols.'\n\nprint escape.xml str\n; a long &quot;string&quot; + with \\diffe\\rent symbols.",
        ],
        attrs={"xml": {"types": [":logical"], "description": "for use in an XML document"}, "html": {"types": [":logical"], "description": "for use in an HTML document"}, "regex": {"types": [":logical"], "description": "for literal use in regular expression"}, "json": {"types": [":logical"], "description": "for literal use in JSON strings"}, "shell": {"types": [":logical"], "description": "for use in a shell command"}})
@builtin("escape", arity=1)
def _escape(ev, args):
    text = _str(args[0])
    if attr_true(ev, "json"):
        out = []
        for ch in text:
            if ch == '"':
                out.append('\\"')
            elif ch == "\\":
                out.append("\\\\")
            elif ch == "\n":
                out.append("\\n")
            elif ch == "\t":
                out.append("\\t")
            elif ch == "\r":
                out.append("\\r")
            elif ch == "\b":
                out.append("\\b")
            elif ch == "\f":
                out.append("\\f")
            elif ord(ch) < 0x20:
                out.append("\\u%04x" % ord(ch))
            else:
                out.append(ch)
        return V.String("".join(out))
    if attr_true(ev, "regex"):
        # the VM works on the *bytes*: alphanumerics and ``_`` pass through,
        # every other byte becomes an uppercase ``\xNN``
        out = []
        for byte in text.encode("utf-8"):
            if (48 <= byte <= 57 or 65 <= byte <= 90 or 97 <= byte <= 122
                    or byte == 95):
                out.append(chr(byte))
            else:
                out.append("\\x%02X" % byte)
        return V.String("".join(out))
    if attr_true(ev, "shell"):
        return V.String("'" + text.replace("'", "'\"'\"'") + "'")
    if attr_true(ev, "xml"):
        return V.String("".join(_XML_ESCAPES.get(ch, ch) for ch in text))
    if attr_true(ev, "html"):
        return V.String("".join(_HTML_ESCAPES.get(ch, ch) for ch in text))
    # default: wrap in double quotes; non printable/multibyte = \xNN bytes
    out = ['"']
    for byte in text.encode("utf-8"):
        if byte == 0x22:          # "
            out.append('\\"')
        elif byte == 0x5C:        # backslash
            out.append("\\\\")
        elif 0x20 <= byte < 0x7F:
            out.append(chr(byte))
        else:
            out.append("\\x%02X" % byte)
    out.append('"')
    return V.String("".join(out))


@pymeta(args={"string": [":char", ":string"]}, returns=":logical",
        doc="check if given string is lowercase",
        example=[
            "lower? \"ñ\"               ; => true\nlower? \"X\"               ; => false\nlower? \"Hello World\"     ; => false\nlower? \"hello\"           ; => true",
            "lower? 'a'               ; => true\nlower? 'A'               ; => false",
        ],
        attrs={})
@builtin("lower?", arity=1)
def _lower_q(ev, args):
    value = args[0]
    if value.kind == "char":
        return V.Logical(value.data.islower())
    text = _str(value)
    return V.Logical(bool(text) and all(not c.isupper() for c in text))


@pymeta(args={"string": [":char", ":string"]}, returns=":logical",
        doc="check if given string is uppercase",
        example=[
            "upper? \"Ñ\"               ; => true\nupper? \"x\"               ; => false\nupper? \"Hello World\"     ; => false\nupper? \"HELLO\"           ; => true",
            "upper? 'A'               ; => true\nupper? 'a'               ; => false",
        ],
        attrs={})
@builtin("upper?", arity=1)
def _upper_q(ev, args):
    value = args[0]
    if value.kind == "char":
        return V.Logical(value.data.isupper())
    text = _str(value)
    return V.Logical(bool(text) and all(not c.islower() for c in text))


_JSON_SHORT_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f"}


def _unescape_default(text: str) -> str:
    r"""Only ``\``, ``\"`` and ``\xNN`` (1 or 2 hex digits) are decoded;
    every other backslash sequence is left alone."""
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "\\":
                out.append("\\")
                i += 2
                continue
            if nxt == '"':
                out.append('"')
                i += 2
                continue
            if nxt in ("x", "X"):
                digits = []
                j = i + 2
                while j < n and len(digits) < 2 and text[j] in "0123456789abcdefABCDEF":
                    digits.append(text[j])
                    j += 1
                if digits:
                    out.append(chr(int("".join(digits), 16)))
                    i = j
                    continue
            out.append(ch)
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _unescape_json(text: str) -> str:
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            nxt = text[i + 1]
            if nxt in _JSON_SHORT_ESCAPES:
                out.append(_JSON_SHORT_ESCAPES[nxt])
                i += 2
                continue
            if nxt == '"' or nxt == "\\" or nxt == "/":
                out.append(nxt)
                i += 2
                continue
            if nxt == "u":
                digits = text[i + 2:i + 6]
                if len(digits) == 4:
                    try:
                        out.append(chr(int(digits, 16)))
                        i += 6
                        continue
                    except ValueError:
                        pass
            out.append(ch)
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


_XML_ENTITIES = {"amp": "&", "lt": "<", "gt": ">", "quot": '"', "apos": "'"}


def _unescape_entities(text: str, html: bool) -> str:
    if html:
        import html as _html_module
        return _html_module.unescape(text)

    def repl(match):
        body = match.group(1)
        if body.startswith("#x") or body.startswith("#X"):
            try:
                return chr(int(body[2:], 16))
            except ValueError:
                return match.group(0)
        if body.startswith("#"):
            try:
                return chr(int(body[1:], 10))
            except ValueError:
                return match.group(0)
        return _XML_ENTITIES.get(body, match.group(0))

    import re as _re_module
    return _re_module.sub(r"&([A-Za-z][A-Za-z0-9]*|#[0-9]+|#[xX][0-9A-Fa-f]+);", repl, text)


@pymeta(args={"string": [":string", ":literal", ":pathliteral"]}, returns=[":string", ":nothing"],
        doc="unescape given string",
        example=[
            "print unescape \"a\\\\nb\\\\tc\"\n; a\n; b   c",
            "print unescape.json {a \\\"b\\\" c}\n; a \"b\" c",
            "print unescape.html \"a &amp; b &lt; c &#65;\"\n; a & b < c A",
        ],
        attrs={"json": {"types": [":logical"], "description": "from a JSON-escaped string"}, "xml": {"types": [":logical"], "description": "from an XML document"}, "html": {"types": [":logical"], "description": "from an HTML document"}})
@builtin("unescape", arity=1)
def _unescape(ev, args):
    text = _str(args[0])
    if attr_true(ev, "json"):
        return V.String(_unescape_json(text))
    if attr_true(ev, "xml"):
        return V.String(_unescape_entities(text, html=False))
    if attr_true(ev, "html"):
        return V.String(_unescape_entities(text, html=True))
    return V.String(_unescape_default(text))


# ---------------------------------------------------------------------------
# rendering:  ~"Hello |name|"
# ---------------------------------------------------------------------------
# iterative-render guard: upstream re-expands rendered output until nothing
# matches; a pathological template (e.g. x = "|x|") would loop forever, so cap it
_RENDER_MAX_PASSES = 100

# plain `|...|` interpolation (matches upstream's Interpolated regex: `|` then
# one or more non-pipe chars then `|`; empty `||` is *not* an interpolation)
_INTERPOLATED = _re.compile(r"\|([^|]+)\|")

# `.template` mode tags (matches upstream's Embeddable regex, including newlines)
_EMBEDDABLE = _re.compile(r"(?s)(<\|\|.*?\|\|>)")


@pymeta(args={"template": [":string", ":literal", ":pathliteral"]}, returns=[":string", ":nothing"],
        doc="render template with |string| interpolation",
        example=[
            "x: 2\ngreeting: \"hello\"\nprint ~\"|greeting|, your number is |x|\"       ; hello, your number is 2",
        ],
        attrs={"once": {"types": [":logical"], "description": "don't render recursively"}, "template": {"types": [":logical"], "description": "render as a template"}})
@impl("render")
def _render(ev, args):
    setter = None
    if isinstance(args[0], (V.Literal, V.PathLiteral)):
        value, setter = inplace(ev, args[0])
    else:
        value = args[0]
    if value.kind != "string":
        fail("cannot render non-string", "Type Error")
    # upstream is recursive by default; `.once` keeps a single pass
    recursive = not attr_true(ev, "once")
    templated = attr_true(ev, "template")
    text = value.data
    if templated:
        result = _render_template(ev, text, recursive)
    else:
        result = _render_plain(ev, text, recursive)
    rendered = V.String(result)
    if setter is not None:
        setter(rendered)
        return V.NOTHING
    return rendered


def _render_plain(ev, text: str, recursive: bool) -> str:
    res = text
    passes = 0
    while True:
        res = _INTERPOLATED.sub(lambda m: _render_expr(ev, m.group(1)), res)
        if not recursive:
            return res
        passes += 1
        if not _INTERPOLATED.search(res):
            return res
        if passes >= _RENDER_MAX_PASSES:
            fail("template recursion limit exceeded")


def _render_template(ev, text: str, recursive: bool) -> str:
    res = text
    if not recursive:
        return _template_pass(ev, res)
    passes = 0
    while _EMBEDDABLE.search(res):
        res = _template_pass(ev, res)
        passes += 1
        if passes >= _RENDER_MAX_PASSES:
            fail("template recursion limit exceeded")
    return res


def _template_pass(ev, res: str) -> str:
    """One upstream ``render.template`` pass: transform the template into
    Arturo source (««...»» raw strings for the literal segments), parse & exec
    it unscoped and join every string it pushes."""
    from .. import parser as P

    transformed = ("««"
                   + res.replace("<||=", "<|| to :string ")
                        .replace("||>", "««")
                        .replace("<||", "»»")
                   + "»»")
    block = P.parse(transformed)
    items = ev.collect_block(block)
    return "".join(v.data for v in items if v.kind == "string")


def _render_expr(ev, code: str) -> str:
    from .. import parser as P
    from .. import ast as A

    src = code.strip()
    if not src:
        return ""
    block = P.parse(src)
    tree = A.build(block, ev.ctx.library, ev.ctx.syms, ev.ctx)
    stack_depth = len(ev.ctx.value_stack)
    try:
        ev.eval_node(tree)
        pushed = ev.ctx.value_stack[stack_depth:]
        del ev.ctx.value_stack[stack_depth:]
    except ArturoError:
        raise
    if not pushed:
        return ""
    value = pushed[-1]
    # upstream interpolates with `$`(Value): a block keeps its brackets
    # (`|[1 2 3]|`), which is `block_item_str`, not `print`'s flattening
    if value.kind in ("block", "inline"):
        return V.block_item_str(value)
    return V.print_str(value)


@pyword(name="string")
def string(x: V.Value) -> str:
    """convert a value to its string representation (pyart extension)"""
    return V.to_string(x)

@pymeta(args={"string": [":char", ":string"]}, returns=":logical",
        doc="check if given string is numeric",
        example=[
            "numeric? \"hello\"            ; => false\nnumeric? \"3.14\"             ; => true\nnumeric? \"18966\"            ; => true\nnumeric? \"3:5\"              ; => true\nnumeric? \"0xdeadbeef\"       ; => true\nnumeric? \"123xxy\"           ; => false",
        ],
        attrs={})
@impl("numeric?")
def _numeric(ev, args):
    value = args[0]
    if is_num(value):
        return V.Logical(True)
    if value.kind == "string":
        text = value.data.strip()
        try:
            float(text)
            return V.Logical(True)
        except ValueError:
            return V.Logical(False)
    return V.Logical(False)

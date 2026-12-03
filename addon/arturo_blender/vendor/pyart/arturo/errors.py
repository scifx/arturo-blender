"""
errors.py - render uncaught errors like the reference implementation.

Upstream prints a boxed report for whatever error reaches the top level:

    ══╡ Arithmetic Error ╞════════════════════════════════ <script> ══

      Division by zero

      With value:
          0 :integer

      ┃ File: tests/errors/runtime.DivisionByZero.art
      ┃ Line: 4
      ┃
      ┃    2 ║  print 2/2
      ┃    3 ║  print 2/1
      ┃    4 ║► print 2/0
      ┃    5 ║  print 3/1

This module reproduces that layout (without colours, i.e. the
``--no-color`` form): the header, the error kind's description, the wrapped
message, the file/line preview and an optional hint.

The messages themselves are produced by whoever raises the error, so they
can stay small and this file only worries about layout.
"""
from __future__ import annotations

import os
import textwrap
from typing import List, Optional

#: Error kinds whose report carries a description line, mirroring upstream's
#: ``VErrorKind`` table (``src/vm/values/custom/verror.nim``).
KIND_DESCRIPTIONS = {
    "Syntax Error": "Unable to parse input code",
    "Command-line Error":
        "Something went wrong while processing given command-line arguments",
    "Assertion Error": "Runtime check failed",
    "Conversion Error": "Problem when converting value to given type",
    "Index Error": "Cannot resolve requested index",
    "Name Error": "Cannot resolve requested value",
    "Type Error": "Erroneous type found",
}

HORIZ = "\u2550"      # ═
VERT = "\u2503"       # ┃
VERT_D = "\u2551"     # ║
ARROW = "\u25ba"      # ►
LEFT_BRACKET = "\u2561"   # ╡
RIGHT_BRACKET = "\u255e"  # ╞

#: How many lines of source context are shown around the offending line.
CONTEXT_BEFORE = 2
CONTEXT_AFTER = 2

#: Error kinds that never carry a code preview (upstream: `printCodePreview`).
NO_CONTEXT_KINDS = frozenset({"Program Error", "Command-line Error"})

DEFAULT_WIDTH = 80


def render_error(kind: str, message: str, *, path: Optional[str] = None,
                 line: int = 0, hint: str = "",
                 width: int = DEFAULT_WIDTH,
                 show_context: bool = True) -> str:
    """Build the complete report for an uncaught ``kind``/``message`` error."""
    kind = _canonical_kind(kind)
    out: List[str] = [""]
    out.append(_header(kind, width))
    description = KIND_DESCRIPTIONS.get(kind, "")
    if description:
        out.append("")
        out.append("  " + description)
    body = _format_message(message)
    if body:
        out.append("")
        out.extend(body)
    if show_context and path and kind not in NO_CONTEXT_KINDS:
        out.extend(_code_preview(path, line))
    if hint:
        out.append("")
        out.extend(_format_hint(hint))
    return "\n".join(out) + "\n"


def _canonical_kind(kind: str) -> str:
    """Map pyart's internal labels onto upstream's error-kind labels."""
    if kind in ("Generic Error", "User Error", "Script Error", "Runtime Error"):
        return "Runtime Error"
    return kind


def _header(kind: str, width: int) -> str:
    # `══╡ <kind> ╞` + stretch + ` <script> ══`
    tail = " <script> " + HORIZ * 2
    pre = HORIZ * 2 + LEFT_BRACKET + " " + kind + " " + RIGHT_BRACKET
    stretch = width - len(pre) - len(tail)
    if stretch < 2:
        stretch = 2
    return pre + HORIZ * stretch + tail


def _format_message(message: str) -> List[str]:
    """Indent the message like upstream's ``formatMessage`` (dedent, +2)."""
    lines = _dedent(_strip_emphasis(message)).strip("\n").splitlines()
    return ["  " + line if line.strip() else "" for line in lines]


def _is_word_char(char: str) -> bool:
    return char.isalnum() or char == "_" or ord(char) >= 128


def _strip_emphasis(text: str) -> str:
    """Drop upstream's pseudo-markdown ``_word_`` emphasis markers.

    Mirrors ``applyEmphasis``: only whole words are affected, so underscores
    inside identifiers, keys and user messages are left alone.  Colours are
    disabled here, so the markers simply disappear.
    """
    out: List[str] = []
    i = 0
    while i < len(text):
        char = text[i]
        if (char == "_" and (i == 0 or not _is_word_char(text[i - 1]))
                and i + 1 < len(text) and text[i + 1] not in " \t\n\r_"):
            closing = -1
            j = i + 2
            while j < len(text) and text[j] != "\n":
                if (text[j] == "_" and text[j - 1] not in " \t_"
                        and (j + 1 == len(text) or not _is_word_char(text[j + 1]))):
                    closing = j
                    break
                j += 1
            if closing != -1:
                out.append(text[i + 1:closing])
                i = closing + 1
                continue
        out.append(char)
        i += 1
    return "".join(out)


def _dedent(text: str) -> str:
    """Arturo's dedented string normalisation (common indentation removed)."""
    lines = text.split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    indents = [len(line) - len(line.lstrip()) for line in lines if line.strip()]
    common = min(indents) if indents else 0
    return "\n".join(line[common:] if line.strip() else "" for line in lines)


def _code_preview(path: str, line: int) -> List[str]:
    out = ["", "  " + VERT + " File: " + path, "  " + VERT + " Line: " + str(line)]
    lines = _read_lines(path)
    if lines is None:
        return out
    first = max(1, line - CONTEXT_BEFORE)
    last = min(len(lines), line + CONTEXT_AFTER)
    out.append("  " + VERT + " ")
    for number in range(first, last + 1):
        source = lines[number - 1]
        marker = ARROW if number == line else " "
        out.append("  " + VERT + " " + str(number).rjust(4) + " "
                   + VERT_D + marker + " " + source)
    return out


def _read_lines(path: str) -> Optional[List[str]]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            content = handle.read()
    except OSError:
        return None
    # upstream splits on newlines (not `splitLines`): a file that ends with a
    # newline therefore has one more, empty, line - and the preview can show it
    return content.split("\n")


def _format_hint(hint: str, width: int = DEFAULT_WIDTH) -> List[str]:
    wrap = max(20, min(100, width - 12))
    lines = _dedent(_strip_emphasis(hint)).splitlines()
    first = "  Hint: "
    pad = "        "
    out: List[str] = []
    for chunk_line in textwrap.wrap(" ".join(line.strip() for line in lines), wrap) or [""]:
        out.append((first if not out else pad) + chunk_line)
    return out


def format_for_stderr(error: "Exception", path: Optional[str] = None) -> str:
    """Render any exception reaching the CLI top level."""
    from .evaluator import ArturoError
    from .parser import ParseError

    if isinstance(error, ArturoError):
        return render_error(error.kind, error.message, path=path,
                            line=getattr(error, "line", 0) or 0,
                            hint=getattr(error, "hint", "") or "")
    if isinstance(error, ParseError):
        return render_error("Syntax Error", getattr(error, "detail", str(error)),
                            path=path, line=getattr(error, "line", 0) or 0,
                            hint=getattr(error, "hint", "") or "")
    return render_error("Runtime Error", str(error), path=path, show_context=False)

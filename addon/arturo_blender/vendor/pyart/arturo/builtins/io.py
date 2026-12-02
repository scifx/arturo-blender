"""
io.py - Io.nim port (upstream Arturo standard library).

Upstream source : `src/library/Io.nim` (arturo-lang/arturo, revision
``c39990de95b7bdc0b99ad58bc072bafa33b9f43f``).
Documentation   : https://arturo-lang.io/documentation/library/io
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
               to_int, to_number, write_out)
from .core import _eval_collect

@pymeta(args={"value": [":any"]}, returns=":nothing",
        doc="print given value to screen with newline",
        example=[
            "print \"Hello world!\"          ; Hello world!",
            "print.lines [1 2 3]\n; 1\n; 2\n; 3",
            "print.lines map.iterator 1..3 'x -> x+1\n; 2\n; 3\n; 4",
        ],
        attrs={"lines": {"types": [":logical"], "description": "print each value in block in a new line"}})
@impl("print")
def _print(ev, args):
    return _print_common(ev, args[0])

@pymeta(args={"value": [":any"]}, returns=":nothing",
        doc="print given value to screen",
        example=[
            "prints \"Hello \"\nprints \"world\"\nprint \"!\"             \n\n; Hello world!",
        ],
        attrs={"lines": {"types": [":logical"], "description": "print each value in block in a new line"}})
@impl("prints")
def _prints(ev, args):
    return _print_common(ev, args[0], newline=False)

@pymeta(args={"prompt": [":null", ":string"]}, returns=[":char", ":string"],
        doc="print prompt and get user input. If the prompt is ø, get a single character",
        example=[
            "name: input \"What is your name? \"\n; (user enters his name: Bob)\n\nprint [\"Hello\" name \"!\"]\n; Hello Bob!",
            "; creating a simple REPL\nwhile [true][ \n    inp: input.repl \n              .history: \"myhistory.txt\"\n              .complete:[\"Hello there\", \"Hello world!\"] \n              .hint:#[he: \"perhaps you want to say hello?\"] \n              \"## \"\n\n    print [\"got:\" inp] \n]\n; will show a REPL-like interface, with arrow navigation enabled\n; show previous entries with arrow-up, store entries in\n; a recoverable file and also use autocompletions and hints\n; based on give reference",
            "character: input ø\n; (User types a key, for example \"A\")\nprint character\n; A",
        ],
        attrs={"repl": {"types": [":logical"], "description": "get input as if in a REPL"}, "history": {"types": [":string"], "description": "set path for saving history"}, "complete": {"types": [":block"], "description": "use given array for auto-completions"}, "hint": {"types": [":dictionary"], "description": "use given dictionary for typing hints"}})
@builtin("input", arity=1)
def _input(ev, args):
    repl = attr_true(ev, "repl")
    history = attr(ev, "history", None)
    complete = attr(ev, "complete", None)
    # inline "ghost" hints have no readline equivalent; drained and ignored
    attr(ev, "hint", None)

    if complete is not None:
        if complete.kind not in ("block", "inline"):
            fail("'complete' attribute requires a block (String/Word/Literal items)", "Type Error")
        for item in complete.data:
            if item.kind not in ("string", "word", "literal", "pathliteral"):
                fail("'complete' attribute requires a block (String/Word/Literal items)", "Type Error")

    if args[0].kind == "null":
        char = _read_single_char()
        if char is None:
            # upstream: input at EOF aborts with "EOF reached"
            fail("EOF reached", "Runtime Error")
        return V.Char(char)

    if repl:
        return _repl_input(ev, args[0], history, complete)

    prompt = V.to_string(args[0])
    write_out(ev, prompt)
    try:
        line = input()
    except EOFError:
        # upstream: plain `input` at EOF aborts with "EOF reached"
        fail("EOF reached", "Runtime Error")
    return V.String(line)


def _read_single_char():
    import sys as _sys

    try:
        if not _sys.stdin.isatty():
            char = _sys.stdin.read(1)
            return char if char else None
        import termios
        import tty

        fd = _sys.stdin.fileno()
        saved = termios.tcgetattr(fd)
        try:
            tty.setcbreak(fd)
            char = _sys.stdin.read(1)
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        return char if char else None
    except Exception:
        try:
            char = _sys.stdin.read(1)
        except Exception:
            char = ""
        return char if char else None


def _repl_input(ev, prompt_value, history, complete):
    """`.repl` input: readline-based line editor with history file and
    tab-completion (upstream uses linenoise; Python stdlib parity is the
    goal). Non-tty stdin degrades to a cooked line read, like linenoise's
    fgets fallback. Inline ghost hints are not available via readline."""
    import sys as _sys

    prompt = V.to_string(prompt_value)
    hist_path = V.to_string(history) if history is not None else None
    tokens = []
    if complete is not None:
        tokens = [V.to_string(item) for item in complete.data]

    use_readline = False
    rl = None
    try:
        if _sys.stdin.isatty():
            import readline as rl

            use_readline = True
    except Exception:
        use_readline = False

    if use_readline:
        try:
            rl.parse_and_bind("tab: complete")
            rl.set_completer_delims(" \t\n\r\"'()[]{}:,")
            if hist_path:
                try:
                    with open(hist_path, encoding="utf-8", errors="ignore") as fh:
                        saved = fh.readlines()
                    if len(saved) > 1000:
                        with open(hist_path, "w", encoding="utf-8") as fh:
                            fh.writelines(saved[-1000:])
                except OSError:
                    pass
                try:
                    rl.read_history_file(hist_path)
                except OSError:
                    pass

            def _completer(text, state):
                matches = [t for t in tokens if t.startswith(text)]
                if state < len(matches):
                    return matches[state]
                return None

            rl.set_completer(_completer)
            try:
                line = input(prompt)
            except KeyboardInterrupt:
                return V.String("")
            except EOFError:
                if hist_path:
                    try:
                        rl.write_history_file(hist_path)
                    except OSError:
                        pass
                _sys.exit(0)
        finally:
            rl.set_completer(None)
    else:
        # the reference client (linenoise in single-io mode) writes the
        # prompt, polls, erases the manual prompt with \r\x1b[2K and then
        # linenoise re-prints the prompt before reading the line; at EOF
        # it exits right after that second prompt (no newline); after a
        # successful read it echoes the line back followed by \n
        write_out(ev, prompt)
        write_out(ev, "\r\x1b[2K")
        write_out(ev, prompt)
        try:
            line = input()
        except KeyboardInterrupt:
            return V.String("")
        except EOFError:
            _sys.exit(0)
        write_out(ev, line + "\n")

    if hist_path and line.strip():
        try:
            if use_readline:
                rl.add_history(line)
                rl.write_history_file(hist_path)
            else:
                with open(hist_path, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
        except OSError:
            pass
    return V.String(line)


def _print_common(ev, value, newline=True):
    """`print` evaluates block arguments, printing one value per item."""
    lines = attr_true(ev, "lines")
    if isinstance(value, V.Block):
        values = _eval_collect(ev, value)
        for item in values:
            write_out(ev, V.to_string(item) + ("\n" if lines else " "))
        if not lines and newline:
            write_out(ev, "\n")
        return VOID
    write_out(ev, V.to_string(value) + ("\n" if newline else ""))
    return VOID

_NO_COLOR = False


def set_no_color(value: bool) -> None:
    """Set the global "no colors" flag (the reference CLI's ``--no-color``)."""
    global _NO_COLOR
    _NO_COLOR = bool(value)


@pymeta(args={}, returns=":nothing",
        doc="clear terminal",
        example=[
            "clear             ; (clears the screen)",
        ],
        attrs={})
@impl("clear")
def _clear(ev, args):
    """`clear` - clear the terminal (upstream Io\\clear).

    Emits the escape sequence unconditionally (the reference binary emits
    it even when output is piped or ``--no-color`` is given)."""
    import sys
    out = ev.ctx.out
    stream = out if out is not None else sys.stdout
    stream.write("\x1b[H\x1b[2J")
    stream.flush()
    return VOID


# ---------------------------------------------------------------------------
# color (upstream Io.nim ``color``) - wrap a string in ANSI escape codes
# ---------------------------------------------------------------------------
# Bytes produced match upstream 0.10.1-dev+43 (probed against the reference
# binary):
#
#   base codes by RGB value (exact match; anything else is 8-bit truecolor):
#     (0,0,0) 30   (255,0,0) 31       (0,128,0) 32   (255,255,0) 33
#     (0,0,255) 34 (255,0,255) 35     (0,255,255) 36 (255,255,255) 37
#     (128,128,128) 90   (255,165,0) "38;5;208"   else "38;2;R;G;B"
#   style prefix: bold -> 1, underline -> 4, otherwise 0
#   output: ESC[<style>;<base>m<text> ESC[0m   (reset suppressed with .keep)
#   quirks reproduced from this build: bold and underline are mutually
#   exclusive (bold wins) and .dim / .italic / .strikethrough / .bg are
#   accepted but emit nothing.
_TERMINAL_COLOR_CODES = {
    (0, 0, 0): "30",
    (255, 0, 0): "31",
    (0, 128, 0): "32",
    (255, 255, 0): "33",
    (0, 0, 255): "34",
    (255, 0, 255): "35",
    (0, 255, 255): "36",
    (255, 255, 255): "37",
    (128, 128, 128): "90",
    (255, 165, 0): "38;5;208",
}


def _color_base_code(color: V.Color):
    hexpart = color.data.lstrip("#")
    if len(hexpart) == 8:
        hexpart = hexpart[:6]
    try:
        r, g, b = int(hexpart[0:2], 16), int(hexpart[2:4], 16), int(hexpart[4:6], 16)
    except ValueError:
        fail(f"invalid color: {color.data}", "Type Error")
    return _TERMINAL_COLOR_CODES.get((r, g, b), f"38;2;{r};{g};{b}")


@pymeta(args={"color": [":color"], "string": [":string"]}, returns=":string",
        doc="get colored version of given string",
        example=[
            "print color #green \"Hello!\"                ; Hello! (in green)\nprint color #red.bold \"Some text\"          ; Some text (in red/bold)",
        ],
        attrs={"bold": {"types": [":logical"], "description": "bold font"}, "underline": {"types": [":logical"], "description": "show underlined"}, "keep": {"types": [":logical"], "description": "don't reset color at string end"}})
@builtin("color", arity=2)
def _color(ev, args):
    color_value, text = args
    if color_value.kind != "color":
        fail("color expects a color value as its first argument", "Type Error")
    if not isinstance(text, V.String):
        fail("color expects a string as its second argument", "Type Error")
    if _NO_COLOR:
        # upstream: NoColors makes every styling helper return ""
        return V.String(text.data)
    base = _color_base_code(color_value)
    # match the binary's attrs handling exactly (verified by probing the
    # reference build): `bold` is popped unconditionally; `underline` is
    # popped only when bold was absent; `keep` is popped unconditionally;
    # `.dim`/`.italic`/`.strikethrough`/`.bg` are accepted but never popped
    # (they leak into the attributes table) and emit nothing
    bold = attr_true(ev, "bold")
    if bold:
        style = "1"
    elif attr_true(ev, "underline"):
        style = "4"
    else:
        style = "0"
    out = f"\x1b[{style};{base}m{text.data}"
    if not attr_true(ev, "keep"):
        out += "\x1b[0m"
    return V.String(out)

"""
repl.py - the interactive Arturo console.

Python port of ``src/scripts/console.art`` (the REPL entry script, upstream
master @ ``c39990de95b7bdc0b99ad58bc072bafa33b9f43f``). It mirrors the
official console's behavior:

* top-level entries automatically print the value they leave on the stack
  — ``→ value :type`` in gray — with the elapsed time right-aligned on the
  same line when it fits (``Repl\\timings?``);
* a ``Repl`` settings dictionary (``Repl\\intro?``, ``Repl\\timings?``,
  ``Repl\\types?``, ...) is bound in the session; changing a setting applies
  it immediately **and persists it** across sessions;
* intro banner, colored prompt (``Repl\\promptColor``), TAB completion of
  builtin/user symbols and ``.attribute`` completions, persistent history,
  ``help`` / ``lookup`` commands, ``inspect?`` mode, ``cleanStack?`` mode.

Differences from upstream (documented in docs/CHANGELOG.md):

* Line editing uses Python's ``readline`` instead of linenoise. Multi-line
  entries are detected by unbalanced brackets/strings (upstream uses
  Shift+Enter or leaving a bracket open). Live per-keystroke argument hints
  are approximated: the completion lister annotates candidates with their
  signature; see ``Repl\\hints?``.
* Settings persist to ``~/.arturo/config.json`` because the native
  ``store.global`` machinery is not ported yet. History uses
  ``~/.arturo/history.lst`` (same filename upstream uses).
* Terminal colors follow ``NO_COLOR`` and the ``TERM`` variable; the REPL
  works on pipes (e.g. ``echo '1 + 2' | python3 -m arturo``).
* The settings object is a plain Arturo dictionary, not an
  ``__replSettings`` instance; ``type Repl`` is ``:dictionary``.
* ``help`` lists every registered builtin with a one-line description,
  like upstream's ``help``.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import sys
import time
from typing import Dict, List, Optional, TextIO

from . import Interpreter
from . import values as V
from .builtins.system import sys_info
from .evaluator import ArturoError

_CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".arturo")
_CONFIG_PATH = os.environ.get("ARTURO_REPL_CONFIG",
                              os.path.join(_CONFIG_DIR, "config.json"))
_HISTORY_PATH = os.path.join(_CONFIG_DIR, "history.lst")
_STARTUP_PATH = os.path.join(_CONFIG_DIR, "repl.art")
_HISTORY_LIMIT = 2000

# order matches console.art's __replSettings block
_DEFAULT_SETTINGS: Dict[str, object] = {
    "intro?": True,
    "clearScreen?": True,
    "completions?": True,
    "hints?": True,
    "results?": True,
    "timings?": True,
    "types?": True,
    "inspect?": False,
    "cleanStack?": False,
    "promptColor": "#orange",
}

_SETTING_KEYS = list(_DEFAULT_SETTINGS)

# ---------------------------------------------------------------------------
# terminal helpers
# ---------------------------------------------------------------------------
_RESET = "\x1b[0m"
_GREEN_BOLD = "\x1b[1;32m"


def _ansi_rgb(hexcolor: str) -> str:
    text = str(hexcolor).lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6:
        return "\x1b[38;5;208m"  # orange fallback
    try:
        r, g, b = (int(text[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return "\x1b[38;5;208m"
    return f"\x1b[38;2;{r};{g};{b}m"


_GRAY = "\x1b[0;90m"
_GRAY_BOLD = "\x1b[1;90m"
_RED_BOLD = "\x1b[1;31m"
_NAME_FG = "\x1b[38;2;177;185;249m\x1b[1m"  # #B1B9F9 bold

_KEYWORDS_HIDDEN = ("__",)


def _terminal_width() -> int:
    try:
        return max(20, shutil.get_terminal_size((80, 24)).columns)
    except Exception:  # pragma: no cover - defensive
        return 80


# ---------------------------------------------------------------------------
# small wrapping helpers
# ---------------------------------------------------------------------------
def _wrap(text: str, width: int) -> List[str]:
    words = text.split()
    lines: List[str] = []
    current = ""
    for word in words:
        if not current:
            current = word
            continue
        if len(current) + 1 + len(word) <= width:
            current += " " + word
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or [""]


_BRACKET_PAIRS = {"(": ")", "[": "]", "{": "}"}
_OPEN = set(_BRACKET_PAIRS)
_CLOSE = set(_BRACKET_PAIRS.values())


def _unbalanced(text: str) -> bool:
    """True when brackets/strings are left open (needs a continuation line)."""
    # string contexts: '"' for regular strings, '{' for curly strings
    # (in this grammar `{` always opens a curly string and curlies nest).
    # The stack tracks nested curly-string depth via the in_string state.
    stack: List[str] = []
    in_string: Optional[str] = None
    curly_depth = 0
    in_comment = False
    i = 0
    while i < len(text):
        ch = text[i]
        if in_comment:
            if ch == "\n":
                in_comment = False
            i += 1
            continue
        if in_string:
            if ch == "\\":
                i += 2
                continue
            if ch == "{" and in_string == "{":
                curly_depth += 1
                i += 1
                continue
            if ch == "}" and in_string == "{":
                curly_depth -= 1
                if curly_depth == 0:
                    in_string = None
                i += 1
                continue
            if ch == in_string and in_string == '"':
                in_string = None
            i += 1
            continue
        if ch == ";":
            in_comment = True
            i += 1
            continue
        if ch in ('"', "{"):
            in_string = ch
            curly_depth = 1 if ch == "{" else 0
            i += 1
            continue
        if ch == "'":
            i += 1
            continue
        if ch in _OPEN:
            stack.append(_BRACKET_PAIRS[ch])
            i += 1
            continue
        if ch in _CLOSE:
            if stack and stack[-1] == ch:
                stack.pop()
            i += 1
            continue
        i += 1
    return bool(stack) or in_string is not None


def _options_dict(doc) -> dict:
    out = {}
    for attr in (doc or {}).get("options", []):
        if isinstance(attr, dict) and attr.get("name"):
            out[attr["name"]] = attr
    return out


def _clean_description(desc: str) -> str:
    return re.sub(r"\[[^\]]+\] ", "", desc or "").strip()


# ---------------------------------------------------------------------------
# settings persistence
# ---------------------------------------------------------------------------
def _load_saved_settings() -> dict:
    try:
        with open(_CONFIG_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return {}
    repl = data.get("repl", {})
    if not isinstance(repl, dict):
        return {}
    saved = {}
    for key, value in repl.items():
        if key not in _DEFAULT_SETTINGS:
            continue
        default = _DEFAULT_SETTINGS[key]
        if isinstance(default, bool):
            saved[key] = bool(value)
        elif isinstance(default, str):
            saved[key] = str(value)
    return saved


def _save_settings(merged: dict) -> None:
    try:
        os.makedirs(_CONFIG_DIR, exist_ok=True)
        payload = {}
        try:
            with open(_CONFIG_PATH, "r", encoding="utf-8") as fh:
                payload = json.load(fh)
            if not isinstance(payload, dict):
                payload = {}
        except (OSError, json.JSONDecodeError):
            payload = {}
        plain = {}
        for key in _SETTING_KEYS:
            if key not in merged:
                continue
            value = merged[key]
            plain[key] = str(value) if key == "promptColor" else bool(value)
        payload["repl"] = plain
        with open(_CONFIG_PATH, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.write("\n")
    except OSError:
        # persistence is best-effort (read-only home, CI, ...)
        pass


def _canonical_color(value) -> str:
    """Normalize a color setting the way the Arturo parser does."""
    return V.Color(str(value).lstrip("#")).data


def _to_repl_value(key: str, value) -> V.Value:
    if key == "promptColor":
        return V.Color(str(value).lstrip("#"))
    return V.Logical(bool(value))


def _from_repl_value(key: str, value: V.Value):
    if key == "promptColor":
        return str(value.data if isinstance(value, V.Color) else value)
    return V.is_true(value)


class Repl:
    """One interactive console session (bound as ``Repl`` in the interpreter)."""

    def __init__(self, out: Optional[TextIO] = None, inp: Optional[TextIO] = None):
        self.out = out if out is not None else sys.stdout
        self.inp = inp if inp is not None else sys.stdin
        self.tty = (inp is None and out is None
                    and hasattr(self.out, "isatty") and self.out.isatty()
                    and self.inp.isatty())
        self.use_color = self.tty and os.environ.get("NO_COLOR") is None \
            and os.environ.get("TERM", "xterm") != "dumb"
        self.unicode = sys.stdout.encoding and "utf" in sys.stdout.encoding.lower()

        self.saved = _load_saved_settings()
        self.settings = dict(_DEFAULT_SETTINGS)
        self.settings.update(self.saved)
        self.settings["promptColor"] = _canonical_color(self.settings["promptColor"])

        self.interp = Interpreter(out=self.out)
        self.ctx = self.interp.context
        self._bind_repl_symbol()
        self._register_console_functions()
        self._load_plugins()

        # baseline for change-detection persistence
        self._snapshot = dict(self.settings)
        self._history_loaded = False

    # -- interpreter wiring -----------------------------------------------
    def _bind_repl_symbol(self) -> None:
        fields = {key: _to_repl_value(key, value) for key, value in self.settings.items()}
        self.ctx.syms["Repl"] = V.Dictionary(fields)

    def _sync_from_repl_symbol(self) -> None:
        repl = self.ctx.syms.get("Repl")
        if not isinstance(repl, V.Dictionary):
            return
        changed = {}
        for key in _SETTING_KEYS:
            if key in repl.data:
                value = _from_repl_value(key, repl.data[key])
                if value != self.settings.get(key):
                    self.settings[key] = value
                    changed[key] = value
        if changed:
            merged = dict(self.saved)
            merged.update({k: self.settings[k] for k in changed})
            _save_settings(merged)
            self.saved.update(changed)
            self._snapshot = dict(self.settings)

    def _register_console_functions(self) -> None:
        """`help` / `lookup` - terminal-only helpers (console.art)."""
        self.ctx.syms["help"] = V.Function(
            name="help", params=[], arity=0, impl=self._help, attrs=set())
        self.ctx.syms["lookup"] = V.Function(
            name="lookup", params=[V.Word("what")], arity=1, impl=self._lookup,
            attrs=set())

    def _load_plugins(self) -> None:
        """User startup file ``~/.arturo/repl.art`` (console.art semantics)."""
        if not os.path.exists(_STARTUP_PATH):
            return
        try:
            with open(_STARTUP_PATH, encoding="utf-8") as fh:
                source = fh.read()
            self.interp.exec(source, path=_STARTUP_PATH)
        except ArturoError as exc:
            self._write(f"{_RED_BOLD if self.use_color else ''}"
                        f"Error loading {_STARTUP_PATH}: {exc.kind}: {exc.message}"
                        f"{_RESET if self.use_color else ''}\n")
        # startup sets session values only; they are not persisted
        self._snapshot = self._current_repl_fields()
        for key, value in self._snapshot.items():
            self.settings[key] = value

    def _current_repl_fields(self) -> dict:
        repl = self.ctx.syms.get("Repl")
        out = {}
        for key in _SETTING_KEYS:
            if isinstance(repl, V.Dictionary) and key in repl.data:
                out[key] = _from_repl_value(key, repl.data[key])
            else:
                out[key] = self.settings.get(key)
        return out

    # -- output primitives ------------------------------------------------
    def _write(self, text: str) -> None:
        try:
            self.out.write(text)
            self.out.flush()
        except BrokenPipeError:
            # downstream consumer went away (e.g. `| head`); stop writing
            # quietly instead of dying with a traceback
            try:
                self.out.close()
            except Exception:
                pass
            raise SystemExit(0)

    def _paint(self, text: str, style: str) -> str:
        if not self.use_color:
            return text
        return style + text + _RESET

    def _gray(self, text: str) -> str:
        return self._paint(text, _GRAY)

    def _gray_bold(self, text: str) -> str:
        return self._paint(text, _GRAY_BOLD)

    def _prompt_color(self) -> str:
        repl = self.ctx.syms.get("Repl")
        if isinstance(repl, V.Dictionary) and "promptColor" in repl.data:
            color = repl.data["promptColor"]
            if isinstance(color, V.Color):
                return color.data
        return str(self.settings.get("promptColor", "#orange"))

    def _prompt_symbol(self) -> str:
        return "❯ " if self.unicode else "$> "

    def _result_symbol(self) -> str:
        return "→ " if self.unicode else "=> "

    def _prompt(self) -> str:
        if not self.use_color:
            return self._prompt_symbol()
        return _ansi_rgb(self._prompt_color()) + "\x1b[1m" + self._prompt_symbol() + _RESET

    def _continuation_prompt(self) -> str:
        return self._gray(".. ") if self.use_color else ".. "

    # -- header -----------------------------------------------------------
    def _print_header(self) -> None:
        info = sys_info()
        if self.settings["clearScreen?"] and self.tty and self.use_color:
            self._write("\x1b[H\x1b[2J")
        version = info["version"]
        version_parts = version.split("+", 1)
        version_part = version_parts[0]
        revision_part = ""
        main_part, _, prerelease = version_part.partition("-")
        if prerelease == "dev" and len(version_parts) > 1:
            revision_part = version_parts[1]
        arch = platform.machine() or "unknown"
        os_name = {"Darwin": "macos", "Windows": "windows"}.get(
            platform.system(), platform.system().lower())

        self._write(self._paint("Arturo", _GREEN_BOLD) + "  \n")
        self._write(info["copyright"] + " " + info["author"] + "\n\n")

        details = f"# version  : {version_part}"
        if info.get("codename"):
            details += f" {info['codename']}"
        details += "\n"
        if revision_part:
            built = info["built"].strftime("%Y-%m-%dT%H:%M:%S") + \
                info["built"].strftime("%z")[:3] + ":" + info["built"].strftime("%z")[3:]
            details += f"# snapshot : {revision_part} @ {built}\n"
        details += f"# arch     : {arch}/{os_name}"
        self._write(self._gray(details) + "\n\n")

        if not self.settings["intro?"]:
            return
        width = _terminal_width()
        line = ("─" if self.unicode else "-") * (width - 1)
        tip = lambda s: self._gray(s)
        key = lambda s: self._gray_bold(s)
        parts = [self._gray(line), "\n"]
        parts.append(tip("# Type ") + key("help")
                     + tip(" to list all built-in functions") + "\n")
        parts.append(tip("# Type ") + key('lookup "something"')
                     + tip(" to search functions by name, description or type") + "\n")
        parts.append(tip("# Type ") + key("info 'symbol")
                     + tip(" for details on any symbol or function") + "\n\n")
        parts.append(tip("# Multi-line input: leave a bracket open, "
                         "or end the line with an unterminated string") + "\n")
        parts.append(tip("# ") + key("TAB") + tip(" to auto-complete, ")
                     + key("UP") + tip(" for history, ")
                     + key("Ctrl+R") + tip(" to search it") + "\n\n")
        parts.append(tip("# Type ") + key("Repl")
                     + tip(" to see all settings & change any of them - "
                           "permanently (e.g. ")
                     + key("Repl\\timings?: false") + tip(")") + "\n")
        parts.append(tip("# Type ") + key("Repl\\intro?: false")
                     + tip(" to skip this intro from now on") + "\n\n")
        parts.append(tip("# Launching interactive console - rock on! 🤘") + "\n")
        parts.append(self._gray(line) + "\n")
        self._write("".join(parts))

    # -- help & lookup (ports of console.art's __printFList et al.) -------
    # Builtin metadata lives inline at the definition site (@pymeta); there
    # is no external metadata store. Words with nothing declared fall back
    # to raw arity placeholders.
    def _inline_doc(self, name: str) -> dict:
        fn = self.interp.library.lookup(name)
        return getattr(fn, "doc", None) or {} if fn is not None else {}

    def _inline_params(self, name: str) -> dict:
        fn = self.interp.library.lookup(name)
        return getattr(fn, "param_types", None) or {} if fn is not None else {}

    def _iter_builtins(self):
        # REGISTRY only holds names with a real Python implementation;
        # stubs registered for arity's sake are excluded (they raise
        # Not Implemented), matching upstream's `function?.builtin` filter.
        from . import builtins as _B

        for name in _B.REGISTRY:
            fn = self.interp.library.lookup(name)
            if isinstance(fn, V.Function):
                yield name, fn

    def _signature_params(self, name: str) -> str:
        names = list(self._inline_params(name))
        if not names:
            from . import builtins as _B
            arity = _B.DECLARED_ARITY.get(name, _B.ARITY.get(name, -1))
            if arity == 0:
                return "()"
            if arity > 0:
                names = [f"a{i + 1}" for i in range(arity)]
        return "(" + ",".join(names) + ")"

    def _attr_metadata(self, name: str) -> dict:
        return _options_dict(self._inline_doc(name))

    def _print_f_list(self, names: List[str], ftype: str) -> None:
        width = _terminal_width() - 1
        self._write("-" * width + "\n")
        head = (f"{len(names)} built-in function{'s' if len(names) != 1 else ''} {ftype}")
        self._write(head.center(width) + "\n")
        self._write("-" * width + "\n")

        rows = []
        impls = dict(self._iter_builtins())
        for name in names:
            fn = impls.get(name)
            meta = getattr(fn, "doc", None) or {}
            desc = _clean_description(meta.get("description", ""))
            if not desc:
                doc = getattr(getattr(fn, "impl", None), "__doc__", "") if fn else ""
                desc = _clean_description((doc or "").strip())
            rows.append((name, self._signature_params(name), desc))
        if not rows:
            return

        name_width = min(19, max(len(row[0]) for row in rows) + 1)
        params_width = min(25, max(len(row[1]) for row in rows) + 1)
        desc_start = name_width + params_width + 3
        desc_width = width - desc_start

        for name, params, desc in rows:
            painted = self._paint(name, _NAME_FG)
            if desc_width >= 30:
                lines = _wrap(desc, desc_width)
                if len(name) >= name_width or len(params) >= params_width:
                    self._write(f"{painted} {params}\n")
                    self._write(" " * (desc_start - 3) + "-> " + lines[0] + "\n")
                else:
                    self._write(f"{painted}{' ' * (name_width - len(name))}"
                                f"{params}{' ' * (params_width - len(params))}"
                                f"-> {lines[0]}\n")
                for line in lines[1:]:
                    self._write(" " * desc_start + line + "\n")
            else:
                self._write(f"{painted} {params}\n")
                for line in _wrap(desc, width - 4):
                    self._write("    " + line + "\n")

    def _help(self, ev, args):
        names = sorted(name for name, _ in self._iter_builtins())
        self._print_f_list(names, "available")
        return V.VOID

    def _lookup(self, ev, args):
        what = args[0] if args else V.NULL
        builtins = {name: fn for name, fn in self._iter_builtins()}

        if what.kind == "type":
            wanted = ":" + what.data
            from .builtins import attr_true as _attr_true
            wants_returns = _attr_true(ev, "returns")
            results = []
            for name in sorted(builtins):
                fn = builtins[name]
                meta = getattr(fn, "doc", None) or {}
                if wants_returns:
                    haystack = meta.get("returns", [])
                else:
                    haystack = []
                    for types in (getattr(fn, "param_types", None) or {}).values():
                        haystack.extend(types)
                if any(str(t) == wanted for t in haystack):
                    results.append(name)
            self._print_f_list(results, "found")
            return V.VOID

        query = V.to_string(what)
        results = []
        symbols = dict(builtins)
        for name, value in self.ctx.syms.items():
            if isinstance(value, V.Function) and not name.startswith("__"):
                symbols.setdefault(name, value)
        for name in sorted(symbols):
            if name in ("help", "lookup"):
                continue
            fn = symbols.get(name)
            meta = getattr(fn, "doc", None) or {}
            desc = meta.get("description", "")
            params = list((getattr(fn, "param_types", None) or {}))
            attrs = _options_dict(meta)
            attr_names = list(getattr(fn, "attrs", ()) or ()) + list(attrs)
            hit = (query in name or query in desc
                   or any(query in p for p in params)
                   or any(query in a for a in attr_names)
                   or any(query in str(attrs[a].get("description", "")) for a in attrs))
            if hit:
                results.append(name)
        self._print_f_list(results, "found")
        return V.VOID

    # -- result & error rendering -----------------------------------------
    def _result_text(self, got: V.Value) -> str:
        text = V.print_str(got)
        if self.settings["types?"]:
            type_name = got.kind
            text += f" :{type_name}"
        return text

    def _print_result(self, result_text: str, elapsed_ms: float) -> None:
        width = _terminal_width() - 1
        took = ""
        if self.settings["timings?"]:
            took = (f"{elapsed_ms:.2f} ms" if elapsed_ms < 1000
                    else f"{elapsed_ms / 1000:.2f} s")
        if result_text:
            line = result_text
            if (took and "\n" not in result_text
                    and width >= 2 + len(result_text) + len(took)):
                line = (result_text + " " * (width - len(result_text) - len(took))
                        + took)
                took = ""
            self._write(self._gray(line) + "\n")
        if took:
            self._write(self._gray(" " * max(0, width - len(took)) + took) + "\n")
        else:
            self._write("\n")

    def _print_error(self, exc: ArturoError) -> None:
        if self.use_color:
            self._write(f"{_RED_BOLD}{exc.kind}{_RESET}: {exc.message}\n")
        else:
            self._write(f"{exc.kind}: {exc.message}\n")

    # -- one entry ---------------------------------------------------------
    def eval_entry(self, entry: str) -> None:
        from .parser import ParseError

        ctx = self.ctx
        base = len(ctx.value_stack)
        started = time.perf_counter()
        error: Optional[Exception] = None
        try:
            self.interp.exec(entry, path="<repl>", keep_stack=True)
        except ArturoError as exc:
            error = exc
        except ParseError as exc:
            error = exc
        except SystemExit:
            # `exit` was called inside the entry: honor it, but first show
            # whatever the entry managed to push/print, like upstream does
            raise
        except Exception as exc:  # evaluator bugs surface as plain errors
            error = ArturoError("Script Error", f"{type(exc).__name__}: {exc}")
        elapsed_ms = (time.perf_counter() - started) * 1000.0

        # `unstack 1` - show only what this entry left on the stack
        got = None
        if self.settings["results?"] and len(ctx.value_stack) > base:
            got = ctx.value_stack.pop()

        if error is not None:
            if isinstance(error, ParseError):
                kind, message = "Syntax Error", str(error)
                self._print_error(ArturoError(kind, message))
            elif isinstance(error, ArturoError):
                self._print_error(error)
        elif self.settings["results?"] and got is not None:
            if self.settings["inspect?"]:
                self._write(self._gray(self._result_symbol()))
                self._inspect_value(got)
                result_text = ""
                self._print_result(result_text, elapsed_ms)
                self._sync_and_maybe_clean(base)
                return
            result_text = self._result_symbol() + self._result_text(got)
            self._print_result(result_text, elapsed_ms)
            self._sync_and_maybe_clean(base)
            return

        self._print_result("", elapsed_ms)
        self._sync_and_maybe_clean(base)

    def _inspect_value(self, got: V.Value) -> None:
        from .builtins.reflection import _inspect_str

        self._write(_inspect_str(got) + "\n")

    def _sync_and_maybe_clean(self, base: int) -> None:
        self._sync_from_repl_symbol()
        if self.settings["cleanStack?"]:
            self.ctx.value_stack.clear()

    # -- readline integration ----------------------------------------------
    def _completion_words(self) -> List[str]:
        words = []
        for name, fn in self._iter_builtins():
            words.append(name + " ")
            # `.attr` completions (flag attrs and value attrs)
            for attr in sorted(getattr(fn, "attrs", ()) or ()):
                meta = self._attr_metadata(name).get(attr, {})
                types = [str(t).lstrip(":") for t in meta.get("types", [])]
                if not types or types == ["logical"]:
                    words.append(f"{name}.{attr} ")
                else:
                    words.append(f"{name}.{attr}: ")
        for name, value in self.ctx.syms.items():
            if isinstance(value, V.Function) and not name.startswith("_"):
                words.append(name + " ")
            elif not name.startswith("_") and not name.startswith("REPL") \
                    and name not in ("Repl",):
                # user-defined variables & functions are completable too
                words.append(name + " ")
        words.append("Repl\\ ")
        words.extend("Repl\\" + key + " " for key in _SETTING_KEYS)
        return sorted(set(words))

    def _install_readline(self) -> None:
        import readline

        readline.set_history_length(_HISTORY_LIMIT)
        try:
            os.makedirs(_CONFIG_DIR, exist_ok=True)
            if os.path.exists(_HISTORY_PATH):
                readline.read_history_file(_HISTORY_PATH)
        except OSError:
            pass
        self._history_loaded = True

        words: List[str] = []

        def refresh():
            words.clear()
            words.extend(self._completion_words())

        refresh()
        self._refresh_completions = refresh

        def completer(text, state):
            if state == 0:
                refresh()
                # readline isolates the current word; complete against it
                if text:
                    matches = [w for w in words if w.startswith(text)]
                else:
                    matches = words
                completer.matches = matches
            matches = getattr(completer, "matches", [])
            return matches[state] if state < len(matches) else None

        completer.matches = []  # type: ignore[attr-defined]

        readline.set_completer(completer)
        # keep `?`, `.` and `\` inside words (they are all legal in Arturo symbols)
        readline.set_completer_delims(" \t\n")
        readline.parse_and_bind("tab: complete")

        if self.settings["hints?"]:
            def display_matches(substitution, matches, longest_match_length):
                width = _terminal_width()
                self._write("\n")
                for match in matches[:24]:
                    label = match.strip().rstrip(":").rstrip()
                    base = label.split(".", 1)[0]
                    desc = _clean_description(self._inline_doc(base).get("description", ""))
                    params = self._signature_params(base) if "." not in label else ""
                    name_field = self._paint(label, _NAME_FG)
                    pad = max(1, 28 - len(label))
                    self._write(f"  {name_field}{' ' * pad}{params}")
                    if desc:
                        room = width - 30 - len(params)
                        if room > 10:
                            self._write("  " + (desc[:room - 1] + "…" if len(desc) > room else desc))
                    self._write("\n")
                if len(matches) > 24:
                    self._write(f"  … and {len(matches) - 24} more\n")
                self.out.flush()

            hook_setter = getattr(readline, "set_completion_display_matches_hook", None) \
                or getattr(readline, "set_display_matches_hook", None)
            if hook_setter is not None:
                try:
                    hook_setter(display_matches)
                except (AttributeError, NotImplementedError):
                    pass

    # -- reading entries ----------------------------------------------------
    def _read_line(self, prompt: str) -> str:
        if self.tty:
            return input(prompt)
        line = self.inp.readline()
        if line == "":
            raise EOFError
        return line.rstrip("\n")

    def read_entry(self) -> Optional[str]:
        """Read one logical entry (joining continuation lines)."""
        try:
            line = self._read_line(self._prompt())
        except EOFError:
            return None
        entry = line
        while True:
            stripped = entry.strip()
            if stripped in ("exit", "quit"):
                return stripped
            if not _unbalanced(entry):
                return entry
            try:
                line = self._read_line(self._continuation_prompt())
            except EOFError:
                return entry
            entry += "\n" + line

    # -- main loop ---------------------------------------------------------
    def run(self) -> int:
        if self.tty:
            self._install_readline()
        self._print_header()

        while True:
            try:
                entry = self.read_entry()
            except KeyboardInterrupt:
                self._write("\n")
                continue
            if entry is None:
                self._write("\n")
                break
            stripped = entry.strip()
            if not stripped:
                continue
            if stripped in ("exit", "quit"):
                break
            try:
                self.eval_entry(entry)
            except SystemExit:
                break
            except KeyboardInterrupt:
                self._write("\n")
                continue

        self._save_history()
        return 0

    def _save_history(self) -> None:
        if not self.tty or not self._history_loaded:
            return
        try:
            import readline
            os.makedirs(_CONFIG_DIR, exist_ok=True)
            readline.write_history_file(_HISTORY_PATH)
        except (OSError, Exception):
            pass


def start_repl(out: Optional[TextIO] = None, inp: Optional[TextIO] = None) -> int:
    """Entry point used by ``python3 -m arturo`` (no arguments)."""
    return Repl(out=out, inp=inp).run()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(start_repl())

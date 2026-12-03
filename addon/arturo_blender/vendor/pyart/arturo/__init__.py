"""
arturo - a Python implementation of the Arturo programming language.

Public API::

    from arturo import Interpreter
    Interpreter().exec('print "Hello world!"')

The implementation follows Arturo's own architecture:

    parser.py     source  ->  Block of values      (port of vm/parse.nim)
    ast.py        Block   ->  Node tree            (port of vm/ast.nim)
    evaluator.py  Node    ->  evaluated values     (port of vm/eval.nim + exec.nim)
    builtins/     the standard library
"""
from __future__ import annotations

import io
import math
import sys

try:  # allow arbitrarily long integers when printing/parsing
    sys.set_int_max_str_digits(0)
except AttributeError:  # pragma: no cover - Python < 3.11
    pass
sys.setrecursionlimit(20000)
from typing import List, Optional, TextIO

from . import ast as _ast
from . import evaluator as _E
from . import library as _L
from . import parser as _P
from . import values as V

__all__ = ["Interpreter", "run", "eval", "values", "parser", "ast", "evaluator",
           "library", "Error", "ArturoError", "pyword", "pymeta", "register_python",
           "marshal"]

from .py import pyword, pymeta, register_python as _register_python, register_pending as _register_pending
from . import marshal as marshal  # noqa: F401 - public conversion helpers

ArturoError = _E.ArturoError
Error = _E.ArturoError


class Interpreter:
    """A reusable Arturo interpreter."""

    def __init__(self, out: Optional[TextIO] = None, argv: Optional[List[str]] = None):
        self.library = _L.Library()
        from .builtins import install

        install(self.library)
        _register_pending(self.library)
        from .builtins.numbers import register_constants

        register_constants(self.library)
        self.context = _E.Context(self.library, out=out)
        for _name, _value in self.library.constants.items():
            self.context.set(_name, _value)
        self.context.argv = argv or []
        self.context.path = ["<script>"]
        self.evaluator = _E.Evaluator(self.context)
        self.context.evaluator = self.evaluator

    # -- running code ----------------------------------------------------
    def exec(self, source: str, path: str = "<script>",
             keep_stack: bool = False) -> Optional[V.Value]:
        """Parse and evaluate ``source``, returning its last value.

        ``keep_stack`` preserves the contents of the VM value stack instead of
        clearing it on entry/exit (the REPL relies on this to see what a
        top-level statement pushed, mirroring upstream ``size stack``).
        """
        self.context.path = [path]
        block = _P.parse(source)
        if getattr(self.context, "script_info", None) is None:
            from . import reflection as _R

            doc = _R.script_info_from_comments(
                list(getattr(block, "doc_comments", ()) or ()))
            self.context.script_info = doc if doc is not None else V.Dictionary({})
        tree = _ast.build(block, self.library, self.context.syms)
        if not keep_stack:
            self.context.value_stack.clear()
        try:
            try:
                return self.evaluator.eval_node(tree)
            except _E.ReturnSignal as ret:
                return ret.value
            except _E.BreakSignal:
                return V.NULL
            except _E.ContinueSignal:
                return V.NULL
            except _E.ArturoError as err:
                # attribute the error to the statement that raised it, so the
                # CLI report can point at the offending source line
                if not getattr(err, "line", 0):
                    err.line = getattr(self.evaluator, "line", 0)
                raise
        finally:
            if not keep_stack:
                self.context.value_stack.clear()
            # a program is a program: when the top-level run ends, whatever
            # event handlers are still queued fire, and deferred stores are
            # written out (upstream's `addExitProc` / `savePendingStores`)
            if not keep_stack:
                self.finish()

    def exec_file(self, path: str) -> Optional[V.Value]:
        with open(path, "r", encoding="utf-8") as fh:
            source = fh.read()
        self.context.cwd = None
        return self.exec(source, path=path)

    def save_stores(self) -> None:
        """Flush deferred stores (upstream saves them when the program ends)."""
        from .builtins.databases import save_pending_stores

        save_pending_stores()

    def finish(self) -> None:
        """Program teardown: run pending event handlers, then save stores."""
        from .builtins.events import run_pending_handlers

        run_pending_handlers(self.evaluator)
        self.save_stores()

    def register_python(self, fn, name: Optional[str] = None) -> V.Value:
        """Register ``fn`` (usually a ``@pyword``-decorated function) as a word.

        Registering bumps the library version, so cached compile trees are
        invalidated and the new word is visible to code parsed afterwards.
        """
        return _register_python(self.library, fn, name=name)

    def install_pyword(self, **words) -> None:
        """Convenience: ``interp.install_pyword(my_word=fn, ...)``."""
        for word_name, fn in words.items():
            self.register_python(fn, name=word_name)

    # -- helpers ---------------------------------------------------------
    def get(self, name: str) -> Optional[V.Value]:
        return self.context.syms.get(name)

    def set(self, name: str, value: V.Value) -> None:
        self.context.set(name, value)


def run(source: str, out: Optional[TextIO] = None) -> Optional[V.Value]:
    """Run Arturo source with a fresh interpreter."""
    return Interpreter(out=out).exec(source)


def eval_(source: str, out: Optional[TextIO] = None):
    return run(source, out=out)


eval = eval_

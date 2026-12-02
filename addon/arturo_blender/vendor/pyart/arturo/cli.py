"""
cli.py - command line entry point (``python3 -m arturo.cli script.art``).
"""
from __future__ import annotations

import sys

from . import ArturoError, Interpreter, values as V


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("-h", "--help"):
        print("usage: arturo <script.art> [args...]\n"
              "       arturo -e '<code>' [args...]\n"
              "       arturo            (start the REPL)")
        return 0
    if argv and argv[0] == "--no-color":
        from .builtins import io as _io
        _io.set_no_color(True)
        argv = argv[1:]
    if not argv:
        from .repl import start_repl
        return start_repl()
    if argv[0] in ("-v", "--version"):
        print("arturo (python port) 0.1.0")
        return 0

    if argv[0] in ("-e", "--eval"):
        if len(argv) < 2:
            print("usage: arturo -e '<code>'", file=sys.stderr)
            return 1
        # upstream passes the remaining raw args (everything after the code)
        interp = Interpreter(argv=list(argv[2:]))
        try:
            interp.exec(argv[1])
        except ArturoError as exc:
            print(f"{exc.kind}: {exc.message}", file=sys.stderr)
            return 1
        return 0

    path = argv[0]
    # upstream: everything after the script path is passed to the script raw
    # (no `--` separator required; a `--` in the tail is kept, like upstream)
    interp = Interpreter(argv=list(argv[1:]))
    try:
        interp.exec_file(path)
    except FileNotFoundError as exc:
        missing = exc.filename or path
        print(f"error: file not found: {missing}", file=sys.stderr)
        return 1
    except ArturoError as exc:
        print(f"{exc.kind}: {exc.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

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
            _report_error(exc)
            return 1
        except Exception as exc:  # noqa: BLE001 - syntax errors included
            _report_error_any(exc)
            return 1
        finally:
            _flush_stores(interp)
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
        _report_error(exc, path)
        return 1
    except Exception as exc:  # noqa: BLE001 - syntax errors included
        _report_error_any(exc, path)
        return 1
    finally:
        _flush_stores(interp)
    return 0


def _report_error_any(exc, path=None) -> None:
    """Render a non-``ArturoError`` (a syntax error, an internal failure)
    through the same error box instead of dumping a Python traceback."""
    from .errors import format_for_stderr

    print(format_for_stderr(exc, path=path), file=sys.stderr)


def _report_error(exc, path=None) -> None:
    """Print an uncaught error the way the reference CLI does."""
    from .errors import render_error

    print(render_error(exc.kind, exc.message, path=path,
                       line=getattr(exc, "line", 0) or 0,
                       hint=getattr(exc, "hint", "") or ""), file=sys.stderr)


def _flush_stores(interp=None) -> None:
    """Run pending event handlers and save deferred stores before exiting."""
    try:
        if interp is not None:
            interp.finish()
        else:
            from .builtins.databases import save_pending_stores

            save_pending_stores()
    except Exception:  # never mask the program's own result/error
        pass


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

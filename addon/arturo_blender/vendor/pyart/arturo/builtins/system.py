from ..py import pymeta
"""
system.py - system & process builtins.

Port of ``src/library/System.nim`` (upstream Arturo, pinned revision
``c39990de95b7bdc0b99ad58bc072bafa33b9f43f``): ``arg``, ``args``,
``execute``, ``exit``, ``pause``, ``process``, ``script``,
``superuser?``, ``sys`` and ``terminate``.

Pyart extensions living here (no official counterpart):

(none at the moment: the former ``system`` extension was removed - it
shadowed user words named ``system`` and broke upstream parity; use
``sys``.)
"""
import datetime
import os
import re
import platform
import socket
import sys
import time

from .. import values as V
from ..evaluator import ArturoError
from . import VOID, attr, attr_true, builtin, fail, impl, to_int, to_number


@pymeta(args={"time": [":integer", ":quantity"]}, returns=":nothing",
        doc="pause program's execution for the given amount of time",
        example=[
            "print \"wait a moment\"\n\npause 1000      ; sleeping for 1000ms = one second\n\nprint \"done. let's continue...\"",
            "print \"waiting for 2 seconds\"\n\npause 2:s       ; let's sleep for a while\n\nprint \"done!\"",
        ],
        attrs={})
@impl("pause")
def _pause(ev, args):
    """Pause for Arturo's integer-millisecond or time-quantity duration."""
    value = args[0]
    if isinstance(value, V.Integer):
        milliseconds = value.data
    elif isinstance(value, V.Quantity):
        unit = value.unit.strip().lower()
        # Arturo quantities are dimensioned; accept time units only and convert
        # the stored magnitude to the millisecond base used by `pause`.
        factors = {
            "ns": 1e-6, "nanosecond": 1e-6, "nanoseconds": 1e-6,
            "us": 1e-3, "µs": 1e-3, "μs": 1e-3,
            "ms": 1.0, "millisecond": 1.0, "milliseconds": 1.0,
            "s": 1000.0, "sec": 1000.0, "second": 1000.0, "seconds": 1000.0,
            "min": 60_000.0, "minute": 60_000.0, "minutes": 60_000.0,
            "h": 3_600_000.0, "hr": 3_600_000.0, "hrs": 3_600_000.0,
            "hour": 3_600_000.0, "hours": 3_600_000.0,
            "day": 86_400_000.0, "days": 86_400_000.0,
            "wk": 604_800_000.0, "week": 604_800_000.0, "weeks": 604_800_000.0,
            "mo": 2_629_746_000.0, "month": 2_629_746_000.0,
            "months": 2_629_746_000.0,
            "yr": 31_556_952_000.0, "year": 31_556_952_000.0,
            "years": 31_556_952_000.0,
        }
        if unit not in factors:
            fail(f"cannot use {unit!r} as a time duration", "Type Error")
        milliseconds = to_number(value.value) * factors[unit]
    else:
        fail("pause expects an integer or time quantity", "Type Error")
    time.sleep(max(0.0, float(milliseconds)) / 1000.0)
    return V.VOID


@pymeta(args={}, returns=":dictionary",
        doc="get embedded information about the current script",
        example=[
            ";; author: {Me :P}\n;; year: 2023\n;; license: Some License\n;; \n;; description: {\n;;      This is an example of documentation.\n;;\n;;      You can get this by using ``script``.\n;; }\n;;\n;; hint: {\n;;      Notice that we use `;;` for documentation,\n;;      while the single `;` is just a comment, \n;;      that will be ignored.   \n;; }\n;;\n;; export: [\n;;    'myFun\n;;    'otherFun\n;;    'someConst\n;; ]\n;;\n\ninspect script\n; [ :dictionary\n;         author       :        Me :P :string\n;         year         :        2023 :integer\n;         license      :        [ :block\n;                 Some :string\n;                 License :string\n;         ]\n;         description  :        This is an example of documentation.\n;  \n; You can get this by using ``script``. :string\n;         hint         :        Notice that we use `;;` for documentation,\n; while the single `;` is just a comment, \n; that will be ignored. :string\n;         export       :        [ :block\n;                 myFun :string\n;                 otherFun :string\n;                 someConst :string\n;         ]\n; ]",
        ],
        attrs={})
@builtin("script", arity=0)
def _script(ev, args):
    info = getattr(ev.ctx, "script_info", None)
    return info if info is not None else V.Dictionary({})


@pymeta(args={}, returns=":block",
        doc="get command-line arguments as a list",
        example=[
            "; called with no parameters\narg         ; => []\n\n; called with: 1 two 3\narg         ; => [\"1\" \"two\" \"3\"]",
        ],
        attrs={})
@builtin("arg", arity=0)
def _arg(ev, args):
    """Return the raw command-line arguments as a block of strings."""
    return V.Block([V.String(str(a)) for a in getattr(ev.ctx, "argv", [])])


@pymeta(args={}, returns=":dictionary",
        doc="get all command-line arguments parsed as a dictionary",
        example=[
            "; called with: 1 two 3\nargs         \n; => #[\n;     1 \n;     \"two\"\n;     3\n; ]",
            "; called with switches: -c -b\nargs \n; => #[\n;     c : true\n;     b : true\n;     values: []\n; ]\n\n; called with switches: -c -b and values: 1 two 3\nargs\n; => #[\n;     c : true\n;     b : true\n;     values: [1 \"two\" 3]\n; ]",
            "; called with named parameters: -c:2 --name:newname myfile.txt\nargs\n; => #[\n;     c : 2\n;     name : \"newname\"\n;     values: [\"myfile.txt\"]\n; ]",
        ],
        attrs={})
@builtin("args", arity=0)
def _args(ev, args):
    """Return parsed switches plus the always-present positional `values` block.

    Mirrors upstream ``parseCmdlineArguments`` (Nim ``initOptParser``):
    switches take ``:`` or ``=`` as value separator, a bare switch maps to
    ``true``; everything else is positional. A lone ``--`` becomes the
    (empty-string) key ``true`` - upstream does the same, and parsing does
    NOT stop after it. A leading-digit switch like ``-5`` is a switch, not
    a negative number (upstream behaviour).
    """
    argv = [str(item) for item in getattr(ev.ctx, "argv", [])]
    result = {}
    positional = []
    for item in argv:
        if item == "--" or item == "-":
            # a lone `--`/`-` yields the empty-string key mapped to true
            # (upstream crashes getopt on `-`, but produces the same table)
            result[""] = V.TRUE
            continue
        if item.startswith("--") and len(item) > 2:
            option = item[2:]
            separator = next((i for i, c in enumerate(option) if c in ":="), -1)
            if separator >= 0:
                key, raw = option[:separator], option[separator + 1:]
                result[key] = _parse_arg_value(raw)
            else:
                result[option] = V.TRUE
        elif item.startswith("-") and item != "-":
            # nim parseopt: short options are single characters bundled in
            # one token; a `:`/`=` acts as the separator *unless* it is the
            # first character, and everything after it is the value bound to
            # the character right before it
            body = item[1:]
            separator = next((i for i, c in enumerate(body)
                              if c in ":=" and i >= 1), -1)
            if separator == -1:
                for c in body:
                    result[c] = V.TRUE
            else:
                for c in body[:separator]:
                    result[c] = V.TRUE
                result[body[separator - 1]] = _parse_arg_value(body[separator + 1:])
        else:
            positional.append(_parse_arg_value(item))
    result["values"] = V.Block(positional)
    return V.Dictionary(result)


def _nim_float_ok(text: str) -> bool:
    """Approximation of Nim's ``parseFloat`` acceptance (verified against the
    reference binary). Nim tolerates underscores anywhere in the number as
    long as they are part of a run rooted at an ASCII digit - i.e. each
    underscore must be collapsed away by scanning left to right and dropping
    every ``_`` whose previous *kept* character is an ASCII digit. On top of
    Python's float() grammar there are two nim-only shapes: an optional sign
    followed by ``.`` with only an optional exponent (``.``, ``+.``,
    ``.e5``, ``+.e+5``), which nim accepts, and that's it."""
    # collapse underscores that are rooted in an ASCII digit
    kept = []
    for ch in text:
        if ch == "_" and kept and kept[-1].isascii() and kept[-1].isdigit():
            continue
        kept.append(ch)
    collapsed = "".join(kept)
    try:
        float(collapsed)
        return True
    except ValueError:
        pass
    # nim also accepts an optional sign + "." with only an optional
    # exponent after it (``.``, ``+.``, ``.e5``, ``+.e+5``)
    import re
    return re.fullmatch(r"[+-]?\.([0-9]*([eE][+-]?[0-9]+)?)?", collapsed) is not None


def _parse_arg_value(text: str) -> V.Value:
    # mirrors upstream ``parseCmdlineValue``: exact-case true/on/false/off,
    # then a parseFloat acceptance gate, then the token is parsed with the
    # real parser and the FIRST parsed value is returned (``doParse(v).a[0]``)
    # - everything else becomes a string
    if text == "" or text in ("true", "on"):
        return V.TRUE
    if text in ("false", "off"):
        return V.FALSE
    if text == text.strip() and text.isascii() and _nim_float_ok(text):
        try:
            from .. import parser as _parser
            block = _parser.parse(text)
        except Exception:
            return V.String(text)
        return block.data[0] if block.data else V.String(text)
    return V.String(text)


def sys_info() -> dict:
    """Plain-Python snapshot of what ``sys`` returns (shared with the REPL)."""
    system = platform.system().lower()
    os_name = {"darwin": "macos", "windows": "windows"}.get(system, system)
    built = datetime.datetime.now().astimezone()
    return {
        "author": "Pyart contributors",
        "copyright": "(c) 2019-2026 Yanis Zafirópulos",
        "version": "0.10.1-dev+pyart",
        "codename": "Pyart",
        "built": built,
        "deps": {},
        # a self-contained interpreter instead of a bare `sys.executable`
        # (upstream reports the arturo binary; this is its Python analogue, so
        # `execute ~{|sys\binary| --no-color script.art}` runs a script)
        "binary": f"{sys.executable} -m arturo",
        "cpu": {
            "arch": platform.machine() or "unknown",
            "endian": sys.byteorder,
            "cores": os.cpu_count() or 1,
        },
        "os": os_name,
        "hostname": socket.gethostname(),
        "release": "python",
    }


@pymeta(args={}, returns=":dictionary",
        doc="get current system information",
        example=[
            "inspect sys\n; [ :dictionary\n;         author     :        Yanis Zafirópulos :string\n;         copyright  :        (c) 2019-2026 :string\n;         version    :        0.10.0-dev+3454 :version\n;         codename   :         :string\n;         built      :        [ :date\n;                 hour        :                12 :integer\n;                 minute      :                56 :integer\n;                 second      :                12 :integer\n;                 nanosecond  :                0 :integer\n;                 day         :                13 :integer\n;                 Day         :                Tuesday :string\n;                 days        :                12 :integer\n;                 month       :                1 :integer\n;                 Month       :                January :string\n;                 year        :                2026 :integer\n;                 utc         :                -3600 :integer\n;         ]\n;         deps       :        [ :dictionary\n;                 gmp     :                6.3.0 :version\n;                 mpfr    :                4.2.1 :version\n;                 sqlite  :                3.43.2 :version\n;         ]\n;         binary     :        /Users/drkameleon/.arturo/bin/arturo :string\n;         cpu        :        [ :dictionary\n;                 arch    :                amd64 :literal\n;                 endian  :                little :literal\n;                 cores   :                8 :integer\n;         ]\n;         os         :        macos :literal\n;         hostname   :        drkameleons-MacBook-Pro.local :string\n;         release    :        full :literal\n; ]",
        ],
        attrs={})
@builtin("sys", arity=0)
def _sys(ev, args):
    info = sys_info()
    built = V.Date(info["built"])
    return V.Dictionary({
        "author": V.String(info["author"]),
        "copyright": V.String(info["copyright"]),
        "version": V.Version(info["version"]),
        "codename": V.String(info["codename"]),
        "built": built,
        "deps": V.Dictionary({}),
        "binary": V.String(info["binary"]),
        "cpu": V.Dictionary({
            "arch": V.Literal(info["cpu"]["arch"]),
            "endian": V.Literal(info["cpu"]["endian"]),
            "cores": V.Integer(info["cpu"]["cores"]),
        }),
        "os": V.Literal(info["os"]),
        "hostname": V.String(info["hostname"]),
        "release": V.Literal(info["release"]),
    })


@pymeta(args={}, returns=":nothing",
        doc="exit program",
        example=[
            "exit              ; (terminates the program)",
        ],
        attrs={})
@builtin("exit", arity=0)
def _exit(ev, args):
    raise SystemExit(0)


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .buffer
@pymeta(args={"command": [":string"]}, returns=[":string", ":dictionary", ":object", ":task"],
        doc="execute given shell command",
        example=[
            "print execute \"pwd\"\n; /Users/admin/Desktop\n\nsplit.lines execute \"ls\"\n; => [\"tests\" \"var\" \"data.txt\"]",
            "execute.args: [\"-s\"] \"ls\"\n; => total 15\n; 0 aoc\n; 0 architectures\n; 4 bundle\n; 0 cave\n; 4 cmd.c\n; 1 expr.art\n; 0 galilee\n; 4 generic_klist.c\n; 1 jquery.js\n; 0 shell\n; 1 test.art",
            "execute.code \"ls\"\n; => [output:aoc\n; architectures\n; bundle\n; cave\n; cmd.c\n; expr.art\n; galilee\n; generic_klist.c\n; jquery.js\n; shell\n; test.art\n; code:0]",
            "; This prints the output directly\n; And only returns the exit code.\nexecute.code.directly \"ls\"\naoc            bundle  cmd.c     galilee          jquery.js  test.art\narchitectures  cave    expr.art  generic_klist.c  shell\n=> 0",
            "; process the output line-by-line, as it arrives -\n; without waiting for the command to finish\nloop execute.stream \"ping -c 3 example.com\" 'line ->\n    print [\"<<\" line]",
            "; early-stop: the child process is terminated\n; as soon as we stop pulling from it\nprint take execute.stream \"yes hello\" 3\n; => [\"hello\" \"hello\" \"hello\"]",
            "; streams are plain iterators, so they pipe\nexecute.stream \"cat huge.log\"\n    | select 'l -> contains? l \"ERROR\"\n    | take 20\n    | loop => print",
            "; the exit code shows up once the stream is drained\ns: execute.stream \"ls /nonexistent\"\ndrain s\nprint s\\exit    ; => 2",
            "; raw fixed-size chunks instead of lines\nloop execute.stream.buffer:1024 \"cat big.bin\" 'chunk ->\n    print size chunk",
        ],
        attrs={"args": {"types": [":block"], "description": "use given command arguments"}, "async": {"types": [":logical"], "description": "execute asynchronously and return a :task"}, "code": {"types": [":logical"], "description": "return process exit code"}, "directly": {"types": [":logical"], "description": "execute command directly, as a shell command"}, "stream": {"types": [":logical"], "description": "lazily stream the command's output as an iterator"}})
@builtin("execute", arity=1)
def _execute(ev, args):
    """Run an OS command; preserve Arturo's output/code/direct modes."""
    import shlex
    import subprocess

    command = V.to_string(args[0])
    raw_args = attr(ev, "args", None)
    async_attr = attr(ev, "async", None)
    code_mode = attr(ev, "code", None) is not None
    directly = attr(ev, "directly", None) is not None
    if raw_args is not None:
        if not isinstance(raw_args, V.Block):
            fail("execute.args expects a block of strings", "Type Error")
        command += " " + " ".join(shlex.quote(V.to_string(v)) for v in raw_args.data)
    if async_attr is not None:
        fail("execute.async requires the task runtime, which is not implemented", "Not Implemented")
    if attr(ev, "stream", None) is not None:
        # streaming execution requires the task runtime; failing loudly beats
        # returning the whole output and looping over it character-by-character
        fail("execute.stream is not implemented yet in the Python port", "Not Implemented")
    try:
        if directly:
            completed = subprocess.run(command, shell=True, check=False)
            return V.Integer(completed.returncode) if code_mode else VOID
        completed = subprocess.run(
            command, shell=True, check=False, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, errors="replace",
        )
    except OSError as exc:
        fail(str(exc), "System Error")
    output = completed.stdout or ""
    if code_mode:
        return V.Dictionary({"output": V.String(output), "code": V.Integer(completed.returncode)})
    return V.String(output)


@pymeta(args={}, returns=":dictionary",
        doc="get information on current process/program",
        example=[
            "print process\\id\n; 78046\n\ninspect process\n; [ :dictionary\n;       id      :\t78046 :integer\n;       memory  :\t[ :dictionary\n;           occupied  :\t\t1783104 :integer\n;           free      :\t\t360448 :integer\n;           total     :\t\t2379776 :integer\n;           max       :\t\t2379776 :integer\n;       ]\n; ]",
        ],
        attrs={})
@builtin("process", arity=0)
def _process_info(ev, args):
    """Return this interpreter process id and host memory figures."""
    occupied = 0
    page_size = getattr(os, "sysconf", lambda _k: 4096)("SC_PAGE_SIZE")
    try:
        with open("/proc/self/statm", encoding="ascii") as statm:
            occupied = int(statm.read().split()[1]) * int(page_size)
    except (OSError, ValueError, IndexError, TypeError):
        try:
            import resource
            usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            occupied = int(usage * (1024 if sys.platform != "darwin" else 1))
        except (ImportError, OSError, ValueError):
            pass
    try:
        total = int(os.sysconf("SC_PHYS_PAGES") * page_size)
    except (AttributeError, OSError, ValueError):
        total = occupied
    memory = V.Dictionary({
        "occupied": V.Quantity(V.Integer(occupied), "B"),
        "free": V.Quantity(V.Integer(max(0, total - occupied)), "B"),
        "total": V.Quantity(V.Integer(total), "B"),
    })
    return V.Dictionary({"id": V.Integer(os.getpid()), "memory": memory})


@pymeta(args={"id": [":integer"]}, returns=":nothing",
        doc="kill process with given id",
        example=[
            "; terminate an external process by PID\nterminate 12345\n\n; for tasks spawned via `execute.async`, prefer `cancel`:\nt: execute.async \"someLongRunningCommand\"\npause 5000\ncancel t",
        ],
        attrs={})
@builtin("terminate", arity=1)
def _terminate(ev, args):
    import signal

    pid = to_int(args[0])
    if pid <= 0:
        fail("process id must be positive", "Value Error")
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return VOID
    except PermissionError as exc:
        fail(str(exc), "System Error")
    return VOID


@pymeta(args={}, returns=":logical",
        doc="check if current user has administrator/root privileges",
        example=[
            "; when running as root\nsuperuser?          ; => true\n\n; when running as regular user\nsuperuser?          ; => false",
        ],
        attrs={})
@builtin("superuser?", arity=0)
def _superuser_q(ev, args):
    if hasattr(os, "geteuid"):
        return V.Logical(os.geteuid() == 0)
    try:
        import ctypes
        return V.Logical(bool(ctypes.windll.shell32.IsUserAnAdmin()))
    except (AttributeError, OSError):
        return V.FALSE


@pymeta(args={}, returns=":dictionary",
        doc="get path information",
        example=[
            "path\n; => [current:C:\\Users\\me\\my-proj home:C:\\Users\\me\\ temp:C:\\Users\\me\\AppData\\Local\\Temp\\",
        ],
        attrs={})
@builtin("path", arity=0)
def _path(ev, args):
    """``path`` (bare) => the current/home/temp dictionary.

    Matches upstream (System.nim): ``current`` has no trailing separator,
    ``home`` and ``temp`` do.
    """
    import os
    import tempfile

    home = os.path.expanduser("~")
    return V.Dictionary({
        "current": V.String(os.getcwd()),
        "home": V.String(home + os.sep),
        "temp": V.String(tempfile.gettempdir() + os.sep),
    })

@pymeta(args={"message": [":string"]}, returns=":logical",
        doc="exit program with error message",
        example=[
            "panic.unstyled \"oops! that was wrong\"\n; quits with the default exit code (= 1) and\n; just outputs a simple - unformatted - message",
            "panic.code:0 \"something went terribly wrong. quitting...\"\n; quits without an error code but still\n; prints a properly formatted error with the given message",
        ],
        attrs={"code": {"types": [":integer"],
                        "description": "return given exit code (default: 1)"},
               "unstyled": {"types": [":logical"],
                            "description": "don't use default error template"}})
@impl("panic")
def _panic(ev, args):
    message = V.to_string(args[0])
    code_attr = attr(ev, "code", None)
    unstyled = attr_true(ev, "unstyled")
    code = 1
    if code_attr is not None:
        try:
            code = int(V.to_string(code_attr))
        except (TypeError, ValueError):
            code = 1
    if unstyled:
        # upstream echoes the raw message and quits: no error template at all
        import sys

        stream = ev.ctx.out if ev.ctx.out is not None else sys.stdout
        stream.write(message + "\n")
        stream.flush()
        raise SystemExit(code)
    raise ArturoError("Program Error", message.replace("\n", ";"))

@pymeta(args={}, returns=":object",
        doc="get environment variables",
        example=[
            "print env\\SHELL\n; /bin/zsh\n\nprint env\\HOME\n; /Users/drkameleon\n\nprint env\\PATH\n; /Users/drkameleon/.arturo/bin:/opt/local/bin:/opt/local/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            "; environment variables are not just readable - they're writable too!\nenv\\MY_VARIABLE: \"some value\"\n\nprint env\\MY_VARIABLE\n; some value\n\n; and any child process will see it as well\nprint execute \"printenv MY_VARIABLE\"\n; some value",
            "; appending to an existing variable works just as you'd expect\nenv\\PATH: env\\PATH ++ \":/opt/my/bin\"\n\n; while setting a variable to `null` removes it altogether\nenv\\MY_VARIABLE: null\n\nprint null? env\\MY_VARIABLE\n; true",
        ],
        attrs={})
@builtin("env", arity=0)
def _env(ev, args):
    # returns a live view of the process environment (upstream :environment);
    # see values.Environment for the semantics
    return V.Environment()

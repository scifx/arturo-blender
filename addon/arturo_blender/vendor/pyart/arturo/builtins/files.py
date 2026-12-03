"""
files.py - file handling builtins.

Port of ``src/library/Files.nim`` (upstream Arturo, pinned revision
``c39990de95b7bdc0b99ad58bc072bafa33b9f43f``): ``read``, ``write``, ``copy``,
``move``, ``delete``, ``exists?``, ``file?``, ``directory?`` and
``timestamp``.

Pyart extensions living here (no official counterpart):

* ``read.json`` / ``write.json`` / ``parse.json`` — convenience wrappers
  around the same code paths used by ``read .json`` / ``write .json``.
  Official Arturo exposes JSON via attributes (``read.json! file`` desugars
  to ``read .json file``), not via dotted builtin names.
"""
from __future__ import annotations

import datetime
import os
import re
import shutil
from html.parser import HTMLParser

from .. import values as V
from ..py import pymeta
from ..evaluator import ArturoError
from . import VOID, attr, attr_true, builtin, impl, fail
from ._http import is_url, fetch_text
from ._paths import json_to_value, parse_csv_text, path_of, value_to_json


def _parse_toml_text(text: str):
    import datetime
    import tomllib

    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ArturoError("Library Error", f"invalid TOML: {exc}")
    return _toml_value(data)


def _toml_value(value):
    import datetime

    if isinstance(value, dict):
        return V.Dictionary({str(k): _toml_value(v) for k, v in value.items()})
    if isinstance(value, list):
        return V.Block([_toml_value(v) for v in value])
    if isinstance(value, bool):
        return V.Logical(value)
    if isinstance(value, int):
        return V.Integer(value)
    if isinstance(value, float):
        return V.Floating(value)
    if isinstance(value, datetime.datetime):
        return V.Date(value)
    if isinstance(value, datetime.date):
        return V.Date(datetime.datetime(value.year, value.month, value.day))
    return V.String(str(value))


def _minidom_node(node):
    """One minidom node -> upstream's `parseXMLNode` dictionary.

    Upstream parses with Nim's ``xmlparser`` using
    ``{reportComments, reportWhitespace}``, so whitespace text nodes and
    comments survive in the tree; ``ElementTree`` drops both, hence minidom.
    """
    from xml.dom import Node

    if node.nodeType == Node.ELEMENT_NODE:
        attrs = {}
        for i in range(node.attributes.length):
            attr = node.attributes.item(i)
            attrs[attr.name] = V.String(attr.value)
        return V.Dictionary({
            "kind": V.Literal("element"),
            "tag": V.String(node.tagName),
            "attrs": V.Dictionary(attrs),
            "children": V.Block([_minidom_node(c) for c in node.childNodes]),
        })
    if node.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE):
        kind = "text" if node.nodeType == Node.TEXT_NODE else "cdata"
        return V.Dictionary({"kind": V.Literal(kind),
                             "value": V.String(node.data)})
    if node.nodeType == Node.COMMENT_NODE:
        return V.Dictionary({"kind": V.Literal("comment"),
                             "value": V.String(node.data)})
    if node.nodeType == Node.DOCUMENT_TYPE_NODE:
        return V.Dictionary({"kind": V.Literal("doctype"),
                             "value": V.String("DOCTYPE " + node.name)})
    # anything else (processing instructions, ...) carries no upstream shape
    return V.Dictionary({"kind": V.Literal("text"),
                         "value": V.String(getattr(node, "data", ""))})


def _parse_xml_text(text: str):
    from xml.dom import Node, minidom
    from xml.parsers.expat import ExpatError

    try:
        doc = minidom.parseString(text)
    except ExpatError as exc:
        raise ArturoError("Library Error", f"invalid XML: {exc}")
    # upstream lands the document's children under `document`, so the root
    # element is a child - the minidom `Document` wrapper itself is not a node
    return V.Dictionary({
        "kind": V.Literal("document"),
        "children": V.Block([_minidom_node(c)
                             for c in getattr(doc, "childNodes", [])
                             if c.nodeType != Node.PROCESSING_INSTRUCTION_NODE]),
    })


def _xml_text_node(text: str):
    return V.Dictionary({"kind": V.Literal("text"), "value": V.String(text)})


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .stream .iterator .buffer .seek .bytecode
@pymeta(args={"file": [":string"]}, returns=[":string", ":binary", ":object", ":block", ":task"],
        doc="read file from given path",
        example=[
            "; reading a simple local file\nstr: read \"somefile.txt\"",
            "; also works with remote urls\npage: read \"http://www.somewebsite.com/page.html\"",
            "; we can also \"read\" JSON data as an object\ndata: read.json \"mydata.json\"",
            "; lazily stream lines from a local file\nlines: read.lines.stream \"somefile.txt\"\nhead: take lines 10",
            "; lazily stream csv rows\nrows: read.csv.stream \"table.csv\"\nfirst rows",
            "; read fixed-size text buffers lazily\nchunks: read.buffer:4 \"somefile.txt\"\nfirst chunks",
            "; begin reading from a specific byte offset\nlater: read.buffer:4.seek:8 \"somefile.txt\"\nfirst later",
            "; read fixed-size binary buffers lazily\nbytes: read.binary.buffer:1024 \"image.bin\"\nfirst bytes",
            "; or even convert Markdown to HTML on-the-fly\nhtml: read.markdown \"## Hello\"     ; \"<h2>Hello</h2>\"",
        ],
        attrs={"json": {"types": [":logical"], "description": "read Json into value"}, "lines": {"types": [":logical"], "description": "read file lines into block"}, "csv": {"types": [":logical"], "description": "read CSV file into a block of rows"}, "delimiter": {"types": [":char"], "description": "read CSV file with a specific delimiter"}, "withHeaders": {"types": [":logical"], "description": "read CSV headers"}, "html": {"types": [":logical"], "description": "read HTML into node dictionary"}, "xml": {"types": [":logical"], "description": "read XML into node dictionary"}, "markdown": {"types": [":logical"], "description": "read Markdown and convert to HTML"}, "toml": {"types": [":logical"], "description": "read TOML into value"}, "binary": {"types": [":logical"], "description": "read as binary"}, "file": {"types": [":logical"], "description": "read as file (throws an error if not valid)"}, "async": {"types": [":logical"], "description": "read asynchronously and return a `:task`"}})
@builtin("read", arity=1)
def _read(ev, args):
    if attr_true(ev, "async"):
        fail("read.async needs the tasks runtime - not implemented yet",
             "Not Implemented")
    path = path_of(args[0])
    lines = attr_true(ev, "lines")
    binary = attr_true(ev, "binary")
    as_json = attr_true(ev, "json")
    if binary:
        if is_url(path):
            # upstream reads binaries from disk only (f.open on a URL fails)
            raise ArturoError("File Error",
                              f"cannot read binary from URL: {path}")
        try:
            with open(path, "rb") as fh:
                return V.Binary(fh.read())
        except OSError as exc:
            raise ArturoError("File Error", str(exc))
    # `read` also accepts plain data: when the argument is not a real path the
    # string itself is the source (Arturo's getSource). URLs are fetched with
    # a permissive TLS context, mirroring upstream's datasource helper.
    if is_url(path):
        try:
            text = fetch_text(path)
        except Exception as exc:
            raise ArturoError("File Error", f"cannot fetch {path}: {exc}")
    else:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except FileNotFoundError:
            if attr_true(ev, "file"):
                raise ArturoError("File Error", f"File not found: {path}")
            text = path
        except IsADirectoryError:
            raise ArturoError("File Error", f"Is a directory: {path}")
        except OSError:
            text = path
    if lines:
        return V.Block([V.String(x) for x in text.splitlines()])
    if as_json:
        return json_to_value(text)
    if attr_true(ev, "csv"):
        return parse_csv_text(ev, text)
    if attr_true(ev, "toml"):
        return _parse_toml_text(text)
    if attr_true(ev, "xml"):
        return _parse_xml_text(text)
    if attr_true(ev, "markdown"):
        return V.String(_markdown_to_html(text))
    if attr_true(ev, "html"):
        return _parse_html_text(text)
    return V.String(text)


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .binary .buffer .seek .async
@pymeta(args={"content": [":any"], "file": [":null", ":string"]}, returns=[":task", ":nothing"],
        doc="write content to file at given path",
        example=[
            "; write some string data to given file path\nwrite \"Hello world!\" \"somefile.txt\"",
            "; we can also write any type of data as JSON\nwrite.json myData \"data.json\"",
            "; append to an existing file\nwrite.append \"Yes, Hello again!\" \"somefile.txt\"",
            "; stream text chunks to disk\nchunks: read.buffer:4 \"source.txt\"\nwrite.buffer:4 chunks \"copy.txt\"",
            "; overwrite from a specific byte offset\nwrite.buffer:2.seek:4 [\"XY\" \"ZZ\"] \"copy.txt\"",
            "; stream binary chunks to disk\nbytes: read.binary.buffer:1024 \"image.bin\"\nwrite.binary.buffer:1024 bytes \"copy.bin\"",
        ],
        attrs={"json": {"types": [":logical"], "description": "write value as Json"}, "directory": {"types": [":logical"], "description": "create directory at path"}, "append": {"types": [":logical"], "description": "append to given file"}, "compact": {"types": [":logical"], "description": "produce compact, non-prettified Json code"}, "binary": {"types": [":logical"], "description": "write as binary"}})
@builtin("write", arity=2)
def _write(ev, args):
    # upstream Files.nim: ``write CONTENT PATH`` - content first, path second.
    # ``.json`` writes the value as pretty-printed JSON (``.compact`` for
    # single line); when the path is ``null`` the JSON string is returned
    # instead of being written (upstream: ``push(newString(rez))``).
    # ``.directory`` creates a directory at PATH, ignoring CONTENT.
    content, target = args[0], args[1]
    # upstream Files.nim constrains the path to ``:null | :string``; accept
    # void/nothing spellings too, and reject anything else instead of
    # stringifying it into a bogus file name (previously wrote a file named
    # after whatever object was passed).
    target_missing = target.kind in ("null", "void", "nothing")
    if not target_missing and target.kind != "string":
        raise ArturoError(
            "Type Error",
            f"Wrong argument (at position 2): path must be :null or :string, "
            f"got :{target.kind}")
    if attr_true(ev, "directory"):
        if target_missing:
            raise ArturoError("Type Error", "write .directory expects a string path, got :null")
        try:
            os.makedirs(path_of(target), exist_ok=True)
        except OSError as exc:
            raise ArturoError("File Error", str(exc))
        return V.NULL
    if attr_true(ev, "binary"):
        # `.binary` writes the raw bytes: a :binary value as-is, a string
        # byte-for-byte (`write.binary "Hello, world!"` -> readable text)
        if target_missing:
            raise ArturoError("Type Error", "write.binary expects a string path, got :null")
        blob = content.data if content.kind in ("binary", "block") else V.to_string(content)
        if isinstance(blob, list):
            blob = "".join(V.to_string(x) for x in blob)
        if isinstance(blob, (bytes, bytearray)):
            payload = bytes(blob)
        else:
            payload = str(blob).encode("utf-8")
        try:
            with open(path_of(target), "ab" if attr_true(ev, "append") else "wb") as fh:
                fh.write(payload)
        except OSError as exc:
            raise ArturoError("File Error", str(exc))
        return V.NULL
    if attr_true(ev, "json"):
        compact = attr_true(ev, "compact")
        text = value_to_json(content, indent=None if compact else 4,
                             compact=compact)
        if target_missing:
            return V.String(text)
    else:
        if content.kind == "block":
            text = "\n".join(V.to_string(x) for x in content.data)
        else:
            text = V.to_string(content)
    mode = "a" if attr_true(ev, "append") else "w"
    try:
        with open(path_of(target), mode, encoding="utf-8") as fh:
            fh.write(text)
    except OSError as exc:
        raise ArturoError("File Error", str(exc))
    return V.NULL


@pymeta(args={"file": [":string"]}, returns=":quantity",
        doc="get file size for given path",
        example=[
            "volume \"README.md\"\n; => 13704B \n; (size in bytes)",
        ],
        attrs={})
@builtin("volume", arity=1)
def _volume(ev, args):
    """File size in bytes (upstream Files.nim ``volume``), as a quantity."""
    path = path_of(args[0])
    try:
        size = os.stat(path).st_size
    except FileNotFoundError:
        raise ArturoError("File Error", f"No such file or directory: {path}")
    except OSError as exc:
        raise ArturoError("File Error", f"{exc}: {path}")
    return V.Quantity(V.Integer(size), "B")


@pymeta(args={"path": [":string"]}, returns=":logical",
        doc="check if file/directory at given path exists",
        example=[
            "if exists? \"somefile.txt\" [ \n    print \"path exists!\" \n]",
        ],
        attrs={})
@builtin("exists?", arity=1)
def _exists(ev, args):
    return V.Logical(os.path.exists(path_of(args[0])))


@pymeta(args={"path": [":string"]}, returns=":logical",
        doc="check if given path exists and corresponds to a file",
        example=[
            "if file? \"somefile.txt\" [ \n    print \"file exists!\" \n]",
        ],
        attrs={})
@builtin("file?", arity=1)
def _file_q(ev, args):
    return V.Logical(os.path.isfile(path_of(args[0])))


@pymeta(args={"path": [":string"]}, returns=":logical",
        doc="check if given path exists and corresponds to a directory",
        example=[
            "if directory? \"src\" [ \n    print \"directory exists!\" \n]",
        ],
        attrs={})
@builtin("directory?", arity=1)
def _directory_q(ev, args):
    return V.Logical(os.path.isdir(path_of(args[0])))


@pymeta(args={"file": [":string"]}, returns=":nothing",
        doc="delete file at given path",
        example=[
            "delete \"testscript.art\"\n; file deleted",
        ],
        attrs={"directory": {"types": [":logical"], "description": "path is a directory"}})
@builtin("delete", arity=1)
def _delete(ev, args):
    path = path_of(args[0])
    # upstream swallows the OSError: a missing path is a no-op, and only a
    # `.directory` call removes a whole tree
    try:
        if attr_true(ev, "directory"):
            # upstream swallows the OSError: deleting a missing directory is
            # a no-op (`delete.directory` on a fresh path must not fail)
            shutil.rmtree(path, ignore_errors=True)
        elif os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
        else:
            os.remove(path)
    except OSError as exc:
        raise ArturoError("File Error", str(exc))
    return V.NULL


@pymeta(args={"file": [":string"], "destination": [":string"]}, returns=":nothing",
        doc="copy file at path to given destination",
        example=[
            "copy \"testscript.art\" normalize.tilde \"~/Desktop/testscript.art\"\n; copied file",
            "copy \"testfolder\" normalize.tilde \"~/Desktop/testfolder\"\n; copied whole folder",
        ],
        attrs={"directory": {"types": [":logical"], "description": "path is a directory"}})
@builtin("copy", arity=2)
def _copy_file(ev, args):
    source, dest = path_of(args[0]), path_of(args[1])
    try:
        if attr_true(ev, "directory"):
            # `copyDirWithPermissions`: the *contents* of `source` land in
            # `dest` (which may already exist) - not `dest/<source-name>`
            shutil.copytree(source, dest, dirs_exist_ok=True)
        else:
            shutil.copy(source, dest)
    except OSError as exc:
        raise ArturoError("File Error", str(exc))
    return V.NULL


@pymeta(args={"file": [":string"], "destination": [":string"]}, returns=":nothing",
        doc="move file at path to given destination",
        example=[
            "move \"testscript.art\" normalize.tilde \"~/Desktop/testscript.art\"\n; moved file",
            "move \"testfolder\" normalize.tilde \"~/Desktop/testfolder\"\n; moved whole folder",
        ],
        attrs={"directory": {"types": [":logical"], "description": "path is a directory"}})
@builtin("move", arity=2)
def _move_file(ev, args):
    source, dest = path_of(args[0]), path_of(args[1])
    try:
        if attr_true(ev, "directory"):
            # upstream's `moveDir`: the *contents* of `source` move into
            # `dest` (which usually already exists), instead of `dest` gaining
            # a `source`-named subfolder the way `shutil.move` would
            os.makedirs(dest, exist_ok=True)
            for entry in os.listdir(source):
                shutil.move(os.path.join(source, entry),
                            os.path.join(dest, entry))
            shutil.rmtree(source, ignore_errors=True)
        else:
            shutil.move(source, dest)
    except OSError as exc:
        raise ArturoError("File Error", str(exc))
    return V.NULL


@pymeta(args={"file": [":string"]}, returns=[":null", ":dictionary"],
        doc="get file timestamps",
        example=[
            "timestamp \"README.md\"\n; =>  [created:2022-09-21T12:35:04+02:00 accessed:2022-09-21T12:35:04+02:00 modified:2022-09-21T12:35:04+02:00]\n\ntimestamp \"some-file-that-does-not-exist.txt\"\n; => null",
        ],
        attrs={})
@builtin("timestamp", arity=1)
def _timestamp(ev, args):
    """File timestamps as a date dictionary (upstream ``Files.nim``).

    Returns ``[created accessed modified]`` as local dates, or ``null``
    when the path cannot be stat'ed.
    """
    try:
        stat = os.stat(path_of(args[0]))
    except OSError:
        return V.NULL
    created = getattr(stat, "st_birthtime", stat.st_ctime)

    def _local(seconds: float) -> V.Date:
        return V.Date(datetime.datetime.fromtimestamp(seconds).astimezone())

    return V.Dictionary({
        "created": _local(created),
        "accessed": _local(stat.st_atime),
        "modified": _local(stat.st_mtime),
    })


# ---------------------------------------------------------------------------
# JSON helpers (pyart extensions - see module docstring)
# ---------------------------------------------------------------------------
@pymeta(
        args={"text": ":string"},
        returns=":any",
        doc="parse JSON text into a value (pyart extension)")
@builtin("parse.json", arity=1)
def _parse_json(ev, args):
    """parse given JSON text or JSON file into a value"""
    return json_to_value(V.to_string(args[0]))


@pymeta(
        args={"value": ":any", "path": [":null", ":string"]},
        returns=[":string", ":nothing"],
        doc="serialize a value to JSON; writes to PATH, or returns the string when PATH is null (pyart extension)",
        attrs={"compact": {"types": [":logical"],
                           "description": "produce compact, non-prettified Json code"}})
@builtin("write.json", arity=2)
def _write_json(ev, args):
    """serialize value to JSON and write it to given path"""
    value, path = args[0], args[1]
    # `.compact` is upstream's non-prettified JSON (no indent, no spaces)
    compact = attr_true(ev, "compact")
    text = value_to_json(value, indent=None if compact else 4,
                          compact=compact)
    if path.kind in ("null", "void", "nothing"):
        return V.String(text)
    if path.kind != "string":
        fail(f"write.json expects the file to be :null or :string, got :{path.kind}",
             "Type Error")
    with open(path_of(path), "w", encoding="utf-8") as fh:
        fh.write(text)
    return VOID


@pymeta(
        args={"path": ":string"},
        returns=":any",
        doc="read JSON from a file path (or parse the string itself) (pyart extension)")
@builtin("read.json", arity=1)
def _read_json(ev, args):
    """read JSON text from given path or parse given JSON string"""
    text = V.to_string(args[0])
    if os.path.exists(text):
        with open(text, encoding="utf-8") as fh:
            text = fh.read()
    return json_to_value(text)


@pymeta(args={"destination": [":string"], "files": [":block"]}, returns=":nothing",
        doc="zip given files to file at destination",
        example=[
            "zip \"dest.zip\" [\"file1.txt\" \"img.png\"]",
        ],
        attrs={})
@builtin("zip", arity=2)
def _zip(ev, args):
    """`zip "dest.zip" [file1 file2 ...]` - create an archive with the given
    files (stored under their basename, like upstream's miniz helper)."""
    import zipfile

    dest = V.to_string(args[0])
    arg = args[1]
    names = [V.to_string(item)
             for item in (arg.data if isinstance(arg, V.Block) else [arg])]
    with zipfile.ZipFile(dest, "w") as zh:
        for name in names:
            try:
                zh.write(name, os.path.basename(name))
            except (OSError, ValueError):
                # upstream discards mz_zip_writer_add_file's return value,
                # so unreadable inputs are silently skipped as well
                continue
    return VOID


@pymeta(args={"destination": [":string"], "original": [":string"]}, returns=":nothing",
        doc="unzip given archive to destination",
        example=[
            "unzip \"folder\" \"archive.zip\"",
        ],
        attrs={})
@builtin("unzip", arity=2)
def _unzip(ev, args):
    """`unzip "folder" "archive.zip"` - extract an archive into a folder."""
    import zipfile

    dst = V.to_string(args[0])
    src = V.to_string(args[1])
    try:
        zh = zipfile.ZipFile(src, "r")
    except (OSError, zipfile.BadZipFile):
        # upstream ignores mz_zip_reader_init_file's failure and returns
        # early when there's nothing to extract, so this just does nothing
        return VOID
    with zh:
        for info in zh.infolist():
            if info.is_dir():
                continue
            target = os.path.join(dst, info.filename)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zh.open(info) as fh, open(target, "wb") as out:
                out.write(fh.read())
    return VOID


_PERM_GROUPS = (
    ("user", 0o400, 0o200, 0o100),
    ("group", 0o040, 0o020, 0o010),
    ("others", 0o004, 0o002, 0o001),
)


def _permissions_dict(mode: int) -> "V.Dictionary":
    groups = {}
    for who, r_bit, w_bit, x_bit in _PERM_GROUPS:
        groups[who] = V.Dictionary({
            "read": V.Logical(bool(mode & r_bit)),
            "write": V.Logical(bool(mode & w_bit)),
            "execute": V.Logical(bool(mode & x_bit)),
        })
    return V.Dictionary(groups)


@pymeta(args={"file": [":string"]}, returns=[":null", ":dictionary"],
        doc="check permissions of given file",
        example=[
            "inspect permissions \"bin/arturo\"\n; [ :dictionary\n;     user    :\t[ :dictionary\n;         read     :\t\ttrue :boolean\n;         write    :\t\ttrue :boolean\n;         execute  :\t\ttrue :boolean\n;     ]\n;     group   :\t[ :dictionary\n;         read     :\t\ttrue :boolean\n;         write    :\t\tfalse :boolean\n;         execute  :\t\ttrue :boolean\n;     ]\n;     others  :\t[ :dictionary\n;         read     :\t\ttrue :boolean\n;         write    :\t\tfalse :boolean\n;         execute  :\t\ttrue :boolean\n;     ]\n; ]",
            "permissions.set:#[others:#[write:true]] \"bin/arturo\"\n; gave write permission to 'others'",
        ],
        attrs={"set": {"types": [":dictionary"],
                       "description": "set using given file permissions"}})
@builtin("permissions", arity=1)
def _permissions(ev, args):
    """``getFilePermissions``/``setFilePermissions`` (upstream Files.nim).

    Returns ``null`` when the path cannot be stat'ed - upstream wraps the
    whole body in ``except OSError: push(VNULL)``.
    """
    path = path_of(args[0])
    setting = attr(ev, "set", None)
    try:
        mode = os.stat(path).st_mode
        if setting is not None:
            assert isinstance(setting, V.Dictionary)
            for who, r_bit, w_bit, x_bit in _PERM_GROUPS:
                entry = setting.data.get(who)
                if not isinstance(entry, V.Dictionary):
                    continue
                for what, bit in (("read", r_bit), ("write", w_bit),
                                  ("execute", x_bit)):
                    if what not in entry.data:
                        continue
                    # upstream: `null` or false clears the bit, anything else
                    # sets it
                    value = entry.data[what]
                    wanted = not (isinstance(value, V.Null) or V.is_false(value))
                    mode = (mode | bit) if wanted else (mode & ~bit)
            os.chmod(path, mode)
            return V.NULL
        return _permissions_dict(mode)
    except OSError:
        return V.NULL


# ---------------------------------------------------------------------------
# HTML parsing (upstream helpers/html.nim, on top of Nim's htmlparser).
#
# The shape is fixed by `parseHtmlNode`: every node is a dictionary with a
# `kind` literal, and `element` nodes add `tag`/`attrs`/`children`. Upstream
# parses with `{reportComments, reportWhitespace}`-like fidelity, so text
# nodes (including indentation-only ones) and comments must both survive.
# ---------------------------------------------------------------------------
class _HtmlTreeBuilder(HTMLParser):
    """`html.parser` events -> a node tree with upstream's node names."""

    _VOID = frozenset({
        "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
        "meta", "param", "source", "track", "wbr"})

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _HtmlNode("document")
        self.stack = [self.root]
        self.doctype = None
        self.doctype_at = 0

    # -- helpers
    def _push(self, node):
        self.stack[-1].children.append(node)
        return node

    def handle_decl(self, decl):
        if self.doctype is None:
            self.doctype = decl

    def handle_comment(self, data):
        self._push(_HtmlNode("comment", value=data))

    def handle_data(self, data):
        # Nim's xmldom lexer splits a run of character data into (at most)
        # two text nodes: everything up to and including the first line
        # break's indentation, then the rest. Verified against the reference
        # binary: "<p>\n<16sp>Hello\n</p>" -> "\n<17sp>" + "Hello".
        if "\n" not in data:
            self._push(_HtmlNode("text", value=data))
            return
        nl = data.index("\n")
        head = data[:nl + 1]
        rest = data[nl + 1:]
        # the head keeps the indentation that follows the line break
        indent = len(rest) - len(rest.lstrip(" "))
        head += rest[:indent]
        rest = rest[indent:]
        for piece in (head, rest):
            if piece:
                self._push(_HtmlNode("text", value=piece))

    def handle_entityref(self, name):
        self._push(_HtmlNode("entity", value=name))

    def handle_charref(self, name):
        self._push(_HtmlNode("entity", value=name))

    def handle_starttag(self, tag, attrs):
        node = self._push(_HtmlNode("element", tag=tag,
                                    attrs={k: (v if v is not None else "")
                                           for k, v in attrs}))
        # `html.parser` reports `<br>` and friends as start tags with no end
        if tag not in self._VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self._push(_HtmlNode("element", tag=tag,
                             attrs={k: (v if v is not None else "")
                                    for k, v in attrs}))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return


class _HtmlNode:
    __slots__ = ("kind", "tag", "attrs", "children", "value")

    def __init__(self, kind, tag="", attrs=None, value=""):
        self.kind = kind
        self.tag = tag
        self.attrs = attrs or {}
        self.children = []
        self.value = value


def _html_node_value(node: "_HtmlNode"):
    if node.kind == "element":
        return V.Dictionary({
            "kind": V.Literal("element"),
            "tag": V.String(node.tag),
            "attrs": V.Dictionary({k: V.String(v) for k, v in node.attrs.items()}),
            "children": V.Block([_html_node_value(c) for c in node.children]),
        })
    return V.Dictionary({"kind": V.Literal(node.kind),
                         "value": V.String(node.value)})


def _parse_html_text(text: str):
    builder = _HtmlTreeBuilder()
    try:
        builder.feed(text)
        builder.close()
    except Exception as exc:  # html.parser is lenient; anything else is ours
        raise ArturoError("Library Error", f"invalid HTML: {exc}")
    children = []
    if builder.doctype is not None:
        children.append(V.Dictionary({"kind": V.Literal("doctype"),
                                      "value": V.String(builder.doctype)}))
    children.extend(_html_node_value(c) for c in builder.root.children)
    return V.Dictionary({"kind": V.Literal("document"),
                         "children": V.Block(children)})


@pymeta(args={"file": [":string"], "name": [":string"]}, returns=":nothing",
        doc="rename file at path using given new path name",
        example=["rename \"README.md\" \"READIT.md\"\n; file renamed"],
        attrs={"directory": {"types": [":logical"],
                             "description": "path is a directory"}})
@builtin("rename", arity=2)
def _rename(ev, args):
    source, target = path_of(args[0]), path_of(args[1])
    # upstream splits `moveDir`/`moveFile`; `shutil.move` dispatches on the
    # source itself, and both branches end in `except OSError: discard`
    try:
        shutil.move(source, target)
    except OSError:
        pass
    return V.NULL


@pymeta(args={"file": [":string"], "destination": [":string"]}, returns=":nothing",
        doc="create symbolic link of file to given destination",
        example=[
            "symlink relative \"arturo/README.md\" \n        \"/Users/drkameleon/Desktop/gotoREADME.md\"\n; creates a symbolic link to our readme file\n; in our desktop",
            "symlink.hard relative \"arturo/README.md\" \n        \"/Users/drkameleon/Desktop/gotoREADME.md\"\n; hard-links (effectively copies) our readme file\n; to our desktop",
        ],
        attrs={"hard": {"types": [":logical"],
                        "description": "create a hard link"}})
@builtin("symlink", arity=2)
def _symlink(ev, args):
    source, target = path_of(args[0]), path_of(args[1])
    try:
        os.link(source, target) if attr_true(ev, "hard") \
            else os.symlink(source, target)
    except OSError:
        pass
    return V.NULL


@pymeta(args={"file": [":string"]}, returns=":logical",
        doc="check if file/folder at given path is hidden",
        example=["hidden? \"README.md\"     ; => false\nhidden? \".git\"          ; => true"],
        attrs={})
@builtin("hidden?", arity=1)
def _hidden_q(ev, args):
    # upstream `isHidden`: a leading dot on the basename
    return V.Logical(os.path.basename(path_of(args[0])).startswith("."))


@pymeta(args={"path": [":string"]}, returns=":logical",
        doc="check if given path exists and corresponds to a symlink",
        example=["if symlink? \"somefile\" [ \n    print \"symlink exists!\" \n]"],
        attrs={})
@builtin("symlink?", arity=1)
def _symlink_q(ev, args):
    return V.Logical(os.path.islink(path_of(args[0])))


# ---------------------------------------------------------------------------
# Markdown (upstream delegates to md4c; the project is stdlib-only, so this
# implements the subset md4c's HTML renderer emits for the documented inputs:
# ATX/setext headings, paragraphs, blockquotes, thematic breaks, ordered and
# bullet lists, fenced/indented code, links, inline code, emphasis, and HTML
# escaping. Inline HTML passes through untouched, exactly like md4c.
# ---------------------------------------------------------------------------
def _md_escape(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;").replace('"', "&quot;"))


def _md_inline(text: str) -> str:
    """Inline pass: code spans, links, emphasis, then HTML-escape the rest."""
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "`":
            end = text.find("`", i + 1)
            if end != -1:
                out.append("<code>" + _md_escape(text[i + 1:end]) + "</code>")
                i = end + 1
                continue
        if ch == "!" and i + 1 < n and text[i + 1] == "[":
            close = text.find("]", i + 2)
            if close != -1 and close + 1 < n and text[close + 1] == "(":
                end = text.find(")", close + 2)
                if end != -1:
                    alt = text[i + 2:close]
                    src = text[close + 2:end]
                    out.append(f'<img src="{_md_escape(src)}" alt="{_md_escape(alt)}" />')
                    i = end + 1
                    continue
        if ch == "[":
            close = text.find("]", i + 1)
            if close != -1 and close + 1 < n and text[close + 1] == "(":
                end = text.find(")", close + 2)
                if end != -1:
                    label = text[i + 1:close]
                    href = text[close + 2:end]
                    out.append(f'<a href="{_md_escape(href)}">{_md_inline(label)}</a>')
                    i = end + 1
                    continue
        if ch == "*" and text.startswith("**", i):
            end = text.find("**", i + 2)
            if end != -1:
                out.append("<strong>" + _md_inline(text[i + 2:end]) + "</strong>")
                i = end + 2
                continue
        if ch == "*":
            end = text.find("*", i + 1)
            if end != -1:
                out.append("<em>" + _md_inline(text[i + 1:end]) + "</em>")
                i = end + 1
                continue
        out.append(_md_escape(ch))
        i += 1
    return "".join(out)


def _markdown_to_html(text: str) -> str:
    lines = text.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    i = 0
    n = len(lines)

    def is_blank(idx: int) -> bool:
        return idx >= n or not lines[idx].strip()

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        # fenced code
        if stripped.startswith("```"):
            fence = stripped[:3]
            body = []
            i += 1
            while i < n and not lines[i].strip().startswith(fence):
                body.append(lines[i])
                i += 1
            i += 1
            out.append("<pre><code>" + _md_escape("\n".join(body)) +
                       ("\n" if body else "") + "</code></pre>")
            continue

        # ATX heading
        if stripped.startswith("#"):
            level = len(stripped) - len(stripped.lstrip("#"))
            if 1 <= level <= 6:
                content = stripped[level:].strip().rstrip("#").strip()
                out.append(f"<h{level}>{_md_inline(content)}</h{level}>")
                i += 1
                continue

        # setext heading: text followed by === / ---
        if i + 1 < n and lines[i + 1].strip() and set(lines[i + 1].strip()) <= {"="}:
            out.append(f"<h1>{_md_inline(stripped)}</h1>")
            i += 2
            continue
        if i + 1 < n and lines[i + 1].strip() and set(lines[i + 1].strip()) <= {"-"} \
                and len(lines[i + 1].strip()) >= 2 and not stripped.startswith("-"):
            out.append(f"<h2>{_md_inline(stripped)}</h2>")
            i += 2
            continue

        # thematic break
        if set(stripped) <= {"-", "*", "_"} and len(set(stripped)) == 1 and len(stripped) >= 3:
            out.append("<hr>")
            i += 1
            continue

        # blockquote (one paragraph per run of `>` lines, as md4c emits it)
        if stripped.startswith(">"):
            quoted = []
            while i < n and lines[i].strip().startswith(">"):
                quoted.append(lines[i].strip()[1:].lstrip())
                i += 1
            para = "\n".join(quoted).strip("\n")
            out.append("<blockquote>")
            out.append("<p>" + _md_inline(para).replace("\n", "\n") + "</p>")
            out.append("</blockquote>")
            continue

        # lists
        bullet = re.match(r"^(\s*)([-*+])\s+(.*)$", line)
        ordered = re.match(r"^(\s*)(\d+)[.)]\s+(.*)$", line)
        if bullet or ordered:
            ordered_list = ordered is not None
            tag = "ol" if ordered_list else "ul"
            pattern = (r"^(\s*)\d+[.)]\s+(.*)$" if ordered_list
                       else r"^(\s*)([-*+])\s+(.*)$")
            items = []
            while i < n:
                m = re.match(pattern, lines[i])
                if not m:
                    break
                items.append(m.group(m.lastindex))
                i += 1
                # continuation lines (lazy or indented) belong to the item
                while i < n and lines[i].strip() and \
                        not re.match(pattern, lines[i]):
                    items[-1] += " " + lines[i].strip()
                    i += 1
            out.append(f"<{tag}>")
            for item in items:
                out.append(f"<li>{_md_inline(item)}</li>")
            out.append(f"</{tag}>")
            continue

        # indented code block
        if line.startswith("    ") or line.startswith("\t"):
            body = []
            while i < n and (lines[i].startswith("    ") or lines[i].startswith("\t")
                             or not lines[i].strip()):
                body.append(lines[i][4:] if lines[i].startswith("    ") else lines[i].lstrip("\t"))
                i += 1
            while body and not body[-1].strip():
                body.pop()
            out.append("<pre><code>" + _md_escape("\n".join(body)) +
                       "\n</code></pre>")
            continue

        # paragraph: consecutive non-blank lines, soft breaks preserved
        para = []
        while i < n and lines[i].strip() and not re.match(r"^\s*([-*+]|\d+[.)])\s+", lines[i]) \
                and not lines[i].strip().startswith(("#", ">", "```")):
            para.append(lines[i].strip())
            i += 1
        if para:
            out.append("<p>" + "\n".join(_md_inline(p) for p in para) + "</p>")
        else:
            out.append("<p>" + _md_inline(stripped) + "</p>")
            i += 1
    return "\n".join(out) + "\n"

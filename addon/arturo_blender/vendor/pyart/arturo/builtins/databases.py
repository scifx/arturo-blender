"""
databases.py - port of the Arturo ``Databases`` library module.

Upstream source : `src/library/Databases.nim` (arturo-lang/arturo, revision c39990de95b7bdc0b99ad58bc072bafa33b9f43f)
Documentation   : https://arturo-lang.io/documentation/library/databases
Tracking        : docs/ARTURO_PORT_PLAN.md

Only persistent *stores* are implemented (``store``); the SQLite flavour
(``.db`` / ``.sqlite``) needs a driver that this port does not ship, so it
fails with an honest error instead of pretending to work.
"""
from __future__ import annotations

import os

from .. import codify as C
from .. import values as V
from ..evaluator import ArturoError
from ..py import pymeta
from . import attr, builtin, fail
from ._paths import json_to_value, path_of, value_to_json

__all__ = ["open_store", "save_pending_stores"]


# ---------------------------------------------------------------------------
# helpers (upstream: src/helpers/stores.nim)
# ---------------------------------------------------------------------------
def _change_file_ext(path: str, ext: str) -> str:
    root, _ = os.path.splitext(path)
    return root + ext


def _check_store_path(path: str, force_extension: bool = False,
                      global_store: bool = False, kind: str = ""):
    """Resolve the on-disk path and the store kind (upstream ``checkStorePath``)."""
    actual = path
    if global_store:
        actual = os.path.join(os.path.expanduser("~"), ".arturo", "stores", actual)

    ext = os.path.splitext(actual)[1]
    actual_kind = kind
    if not actual_kind:
        if ext in (".art", ".store"):
            actual_kind = "native"
        elif ext == ".json":
            actual_kind = "json"
        elif ext in (".db", ".sqlite", ".sqlite3"):
            actual_kind = "sqlite"
        else:
            actual_kind = "native"
    elif force_extension:
        if actual_kind == "native":
            if ext not in (".art", ".store"):
                actual = _change_file_ext(actual, ".art")
        elif actual_kind == "json":
            if ext != ".json":
                actual = _change_file_ext(actual, ".json")
        elif actual_kind == "sqlite":
            if ext not in (".db", ".sqlite", ".sqlite3"):
                actual = _change_file_ext(actual, ".db")

    return os.path.exists(actual), actual, actual_kind


def store_loaded(store: V.Store, ev=None) -> None:
    """Load a store's contents from disk the first time it is touched."""
    if store.loaded:
        return
    if not os.path.exists(store.path):
        store.data = V.OrderedDefault()
        store.loaded = True
        return
    try:
        with open(store.path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError as exc:
        raise ArturoError("File Error", str(exc))
    if store.store_kind == "json":
        value = json_to_value(text or "{}")
        if value.kind != "dictionary":
            fail("store file does not contain a dictionary", "File Error")
        store.data = V.OrderedDefault(value.data)
    else:
        store.data = V.OrderedDefault(_parse_native_store(text, ev))
    store.loaded = True


def _parse_native_store(text: str, ev=None) -> dict:
    """Evaluate a native store file into a dictionary (upstream ``execDictionary``).

    The file is Arturo code, so it is *evaluated* in the current interpreter
    (a store can hold any value the language can build), then read back as the
    dictionary the assignments produced.
    """
    from .. import parser as P

    if not text.strip():
        return {}
    if ev is None:
        # no interpreter in reach (should not happen): read plain values
        values = _literal_items(P.parse(text))
        return {key: value for key, _, value in values}
    block = P.parse(text)
    tree = ev._tree_for(block)
    ctx = ev.ctx
    saved = dict(ctx.syms)
    ctx.syms.clear()
    try:
        ev.eval_node(tree)
        out = dict(ctx.syms)
    finally:
        ctx.syms.clear()
        ctx.syms.update(saved)
    return out


def _literal_items(block) -> list:
    """Fallback reader: ``(key, is_label, value)`` items of a parsed store."""
    items = list(block.data)
    out = []
    index = 0
    while index < len(items):
        key = items[index]
        if not isinstance(key, V.Label):
            index += 1
            continue
        group = []
        j = index + 1
        while j < len(items) and not isinstance(items[j], V.Label):
            group.append(items[j])
            j += 1
        if not group:
            out.append((key.data, True, V.NULL))
        elif len(group) == 1:
            out.append((key.data, True, group[0]))
        else:
            out.append((key.data, True, V.Block(group)))
        index = j
    return out


def save_store(store: V.Store) -> None:
    """Write a store back to disk (upstream ``saveStore``)."""
    directory = os.path.dirname(os.path.abspath(store.path))
    if directory and not os.path.isdir(directory):
        os.makedirs(directory, exist_ok=True)
    if store.store_kind == "json":
        text = value_to_json(V.Dictionary(dict(store.data)), indent=4)
    else:
        text = C.codify(V.Dictionary(dict(store.data)), pretty=True,
                        unwrapped=True).strip()
    try:
        if os.path.exists(store.path):
            with open(store.path, "r", encoding="utf-8", errors="replace") as fh:
                if fh.read() == text:
                    return
        with open(store.path, "w", encoding="utf-8") as fh:
            fh.write(text)
    except OSError as exc:
        raise ArturoError("File Error", str(exc))
    store.pending = False


def create_empty_store(store: V.Store) -> None:
    directory = os.path.dirname(os.path.abspath(store.path))
    if directory and not os.path.isdir(directory):
        os.makedirs(directory, exist_ok=True)
    with open(store.path, "w", encoding="utf-8") as fh:
        fh.write("{}" if store.store_kind == "json" else "")


def save_pending_stores() -> None:
    """Flush every deferred (still pending) store - called before exiting."""
    for store in list(V.STORES):
        if getattr(store, "pending", False):
            store.pending = False
            save_store(store)


def open_store(name: str, kind: str = "", autosave: bool = True,
               global_store: bool = False) -> V.Store:
    """Create (or reopen) a store, exactly like upstream ``initStore``."""
    exists, path, actual_kind = _check_store_path(
        name, force_extension=True, global_store=global_store, kind=kind)
    if actual_kind == "sqlite":
        fail("sqlite stores are not implemented yet in the Python port",
             "Not Implemented")
    store = V.Store(path, kind=actual_kind, autosave=autosave,
                    global_store=global_store, data=None)
    store.loaded = False
    if not exists:
        create_empty_store(store)
        store.data = V.OrderedDefault()
        store.loaded = True
    V.STORES.append(store)
    return store


# ---------------------------------------------------------------------------
# store
# ---------------------------------------------------------------------------
@pymeta(args={"path": [":string", ":literal"]}, returns=":store",
        doc="create or load a persistent store on disk",
        example=[
            '; create a new store with the name `mystore`\n; it will be automatically live-stored in a file in the same folder\n; using the native Arturo format\ndata: store "mystore"\n\n; store some data\ndata\\name: "John"\ndata\\surname: "Doe"\ndata\\age: 36\n\n; and let\'s retrieve our data\ndata\n; => [name:"John" surname:"Doe" age:36]',
            '; create a new "global" configuration store\n; that will be saved automatically in ~/.arturo/stores\nglobalStore: store.global "configuration"',
            '; create a new JSON store with the name `mystore`\n; it will be automatically live-stored in a file in the same folder\n; with the name `mystore.json`\ndata: store.json "mystore"\n\n; store some data\nda\\people: []\n\n; data can be as complicated as in any normal dictionary\nda\\people: da\\people ++ #[name: "John" surname: "Doe"]\n\n; check some specific store value\nda\\people\\0\\name\n; => "John"',
            '; create a new deferred store with the name `mystore`\n; it will be automatically saved in a file in the same folder\n; using the native Arturo format\ndefStore: store.deferred "mystore"\n\n; let\'s save some data\ndefStore\\name: "John"\ndefStore\\surname: "Doe"\n\n; and print it\nprint defStore\n; [name:John surname:Doe]',
        ],
        attrs={"global": {"types": [":logical"], "description": "save as global store"},
               "deferred": {"types": [":logical"], "description": "do not save store to disk but only at exit"},
               "native": {"types": [":logical"], "description": "create store in native Arturo format"},
               "json": {"types": [":logical"], "description": "create store in JSON format"},
               "db": {"types": [":logical"], "description": "create store in SQLite format"}})
@builtin("store", arity=1)
def _store(ev, args):
    name = path_of(args[0])
    global_store = attr(ev, "global", None) is not None
    autosave = attr(ev, "deferred", None) is None
    kind = ""
    if attr(ev, "json", None) is not None:
        kind = "json"
    elif attr(ev, "db", None) is not None:
        kind = "sqlite"
    elif attr(ev, "native", None) is not None:
        kind = "native"
    return open_store(name, kind=kind, autosave=autosave,
                      global_store=global_store)

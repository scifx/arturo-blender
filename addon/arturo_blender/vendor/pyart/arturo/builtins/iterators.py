"""
iterators.py - loop / map / select / filter / fold / arrange and friends.

Arturo iterators all share the same shape::

    <iterator> collection params action

where ``params`` is a :literal (``'x``), a block of names (``[k v]``), an
inline block, ``ø``/``null`` for "no parameters".  The ``.with:`` attribute
injects an index (or key) parameter.
"""
from __future__ import annotations
from ..py import pymeta

from contextlib import contextmanager
from typing import Dict, List, Optional

from .. import values as V
from ..evaluator import ArturoError, BreakSignal, ContinueSignal, MISSING, ReturnSignal
from . import *
from . import (VOID, attr, attr_present, attr_true, collection_size, fail, impl, is_num,
               num_result, range_values, seq_of, to_int, to_number)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _hidden_fn_params(ev, names):
    """Hide function-valued symbols that clash with iterator parameters,
    the way upstream's evalIteratorBody deletes them while the body's
    translation is created. Returns a token for ``_unhide_fn_params``."""
    ua = ev.ctx.library.user_arities
    syms = ev.ctx.syms
    hidden_arities = {}
    hidden_syms = {}
    for n in dict.fromkeys(names):
        if n in ua:
            hidden_arities[n] = ua.pop(n)
        if isinstance(syms.get(n), V.Function):
            hidden_syms[n] = syms.pop(n)
    return (hidden_arities, hidden_syms)


def _unhide_fn_params(ev, token):
    hidden_arities, hidden_syms = token
    ua = ev.ctx.library.user_arities
    syms = ev.ctx.syms
    for n, v in hidden_arities.items():
        ua[n] = v
    for n, v in hidden_syms.items():
        syms[n] = v


def _prepare_action(ev, action, names, bind=None):
    """Compile an iterator action block with function-named parameters
    hidden. Returns ``(tree, token)``; the caller must pass the token to
    ``_unhide_fn_params`` once it no longer needs the arity snapshot the
    tree was built with. (Restoring the hidden names *before* using the
    tree would invalidate the tree cache and force a rebuild with the
    functions visible again - which is exactly what upstream avoids by
    deleting them while the translation is created.)

    ``bind`` maps parameter names to a representative value (upstream builds
    the body lazily, "right before the first iteration", with the iterator
    variables already set).  That is what lets ``d\\hi`` compile into a method
    invocation instead of a plain ``get``; the values are removed again as soon
    as the tree exists (the real binding happens per iteration)."""
    if not isinstance(action, V.Block):
        return None, None
    # every iterator parameter is a *value* while the body is translated,
    # whether or not a representative value is bound for it (`size` as the
    # `.with` counter must not compile into a call to the builtin)
    build_names = set(names) | (set(bind) if bind else set())
    token = _hidden_fn_params(ev, sorted(build_names))
    syms = ev.ctx.syms
    saved: dict = {}
    if bind:
        for name, value in bind.items():
            saved[name] = syms.get(name, MISSING)
            syms[name] = value
    try:
        ev.ctx.build_params |= build_names
        try:
            return ev._tree_for(action), token
        finally:
            ev.ctx.build_params -= build_names
    except BaseException:
        _unhide_fn_params(ev, token)
        raise
    finally:
        for name, value in saved.items():
            if value is MISSING:
                syms.pop(name, None)
            else:
                syms[name] = value


@contextmanager
def protected(ev, names):
    """Protect (and later restore) the given symbol names.

    Names that collide with a Function symbol are *hidden* for the whole
    protected region: iterator parameters shadow functions of the same name -
    for the arity table at compile time (the block is compiled with the
    function hidden) and for every read until the parameter is bound. This
    mirrors upstream's ``evalIteratorBody``, which deletes any such function
    from the symbol table while the body translation is created."""
    saved = {}
    for name in names:
        if name not in saved:
            saved[name] = ev.ctx.syms.get(name, MISSING)
    for name in names:
        if isinstance(ev.ctx.syms.get(name), V.Function):
            ev.ctx.syms.pop(name, None)
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is MISSING:
                ev.ctx.syms.pop(name, None)
            else:
                ev.ctx.syms[name] = value


def param_names(params: V.Value) -> List[str]:
    """Extract iterator parameter names from the ``params`` argument."""
    if params is None:
        return []
    if isinstance(params, V.Null) or params.kind == "null":
        return []
    if isinstance(params, V.Symbol) and params.data in ("ø", "∅"):
        return []
    if isinstance(params, V.Literal):
        return [params.data]
    if isinstance(params, V.Word):
        return [params.data]
    if isinstance(params, V.Block):
        out = []
        for item in params.data:
            if isinstance(item, (V.Word, V.Literal)):
                out.append(item.data)
            elif isinstance(item, V.Label):
                out.append(item.data)
            elif isinstance(item, V.Symbol) and item.data in ("ø", "∅"):
                continue
            elif isinstance(item, V.Null):
                continue
        return out
    return []


class IntSeq:
    """Lazy ``list``-like sequence of Integers for ranges (avoids materialising)."""

    __slots__ = ("_range",)

    def __init__(self, rng):
        self._range = rng

    def __iter__(self):
        Integer = V.Integer
        for i in self._range:
            yield Integer(i)

    def __len__(self):
        return len(self._range)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [V.Integer(i) for i in self._range[index]]
        return V.Integer(self._range[index])

    def __reversed__(self):
        Integer = V.Integer
        for i in reversed(self._range):
            yield Integer(i)


class CharSeq:
    """Lazy sequence of :char values for character ranges (``'a'..'c'``)."""

    __slots__ = ("_range",)

    def __init__(self, rng):
        self._range = rng

    def __iter__(self):
        Char = V.Char
        for i in self._range:
            yield Char(chr(i))

    def __len__(self):
        return len(self._range)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [V.Char(chr(i)) for i in self._range[index]]
        return V.Char(chr(self._range[index]))

    def __reversed__(self):
        Char = V.Char
        for i in reversed(self._range):
            yield Char(chr(i))


class StringSeq:
    """Lazy sequence of :char values for strings (``loop "abc" 'c [...]``)."""

    __slots__ = ("_text",)

    def __init__(self, text):
        self._text = text

    def __iter__(self):
        Char = V.Char
        for i, c in enumerate(self._text):
            yield Char(c)

    def __len__(self):
        return len(self._text)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [V.Char(c) for c in self._text[index]]
        return V.Char(self._text[index])

    def __reversed__(self):
        Char = V.Char
        for c in reversed(self._text):
            yield Char(c)


class BinarySeq:
    """Lazy sequence of :integer values for binaries."""

    __slots__ = ("_data",)

    def __init__(self, data):
        self._data = data

    def __iter__(self):
        Integer = V.Integer
        for b in self._data:
            yield Integer(b)

    def __len__(self):
        return len(self._data)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [V.Integer(b) for b in self._data[index]]
        return V.Integer(self._data[index])

    def __reversed__(self):
        Integer = V.Integer
        for b in reversed(self._data):
            yield Integer(b)


class InfSeq:
    """Lazy sequence for infinite ranges (``1..∞``)."""

    __slots__ = ("start", "step")

    def __init__(self, start, step=1):
        self.start = start
        self.step = step

    def __iter__(self):
        Integer = V.Integer
        i = int(self.start)
        step = int(self.step)
        while True:
            yield Integer(i)
            i += step

    def __len__(self):
        return 10 ** 12

    def __getitem__(self, index):
        return V.Integer(int(self.start) + int(index) * int(self.step))


class ChunkSeq:
    """Lazy view of a sequence in groups of ``k`` items.

    Used for multi-parameter iterators over ranges: ``map 1..6 [x y]`` consumes
    the range two elements at a time.  A trailing partial group is dropped.
    """

    __slots__ = ("_seq", "_k", "_len")

    def __init__(self, seq, k: int):
        self._seq = seq
        self._k = k
        self._len = len(seq) // k if k > 0 else 0

    def __len__(self):
        return self._len

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[j] for j in range(*index.indices(self._len))]
        if index < 0:
            index += self._len
        off = index * self._k
        return V.Block([self._seq[off + j] for j in range(self._k)])

    def __iter__(self):
        for i in range(self._len):
            yield self[i]


def iter_values(ev, collection: V.Value, nparams: int = 1,
                live: List[V.Value] = None) -> List[V.Value]:
    """Expand the iterable into a list of item-values.

    With ``nparams >= 2`` dictionaries yield ``key`` + ``value`` inside a
    block so that ``loop dict [k v][...]`` works.

    When ``live`` is given and the source is a block/inline, that very list is
    filled with the block's items and returned, so the iteration observes
    in-place changes (upstream iterates blocks by reference).
    """
    k = collection.kind
    if k == "range":
        start, stop, step = collection.data
        if isinstance(stop, float) and stop == float("inf"):
            base = InfSeq(int(start), int(step) if step else 1)
        elif isinstance(start, float) and start == float("-inf"):
            base = InfSeq(int(stop), -(int(step) if step else 1))
        elif getattr(collection, "char", False):
            base = CharSeq(range_values(collection))
        else:
            base = IntSeq(range_values(collection))
        return ChunkSeq(base, nparams) if nparams >= 2 else base
    if k in ("block", "inline"):
        if live is not None and nparams < 2:
            # block/inline sources are iterated *in place*: the caller can
            # watch the live list so that shrinking it stops the loop
            # (upstream's `collectionLen = min(startLen, blk.len)`)
            live.clear()
            live.extend(collection.data)
            return live
        items = list(collection.data)
        if nparams >= 2 and items:
            # ``loop [1 2 3 4] [a b][...]`` consumes the items in groups of
            # ``nparams``; a trailing partial group is dropped
            return [V.Block(items[i:i + nparams])
                    for i in range(0, len(items) - nparams + 1, nparams)]
        return items
    if k == "integer":
        # lazy: no intermediate list of Integer values is materialised
        base = IntSeq(range(1, collection.data + 1))
        return ChunkSeq(base, nparams) if nparams >= 2 else base
    if k == "string":
        base = StringSeq(collection.data)
        return ChunkSeq(base, nparams) if nparams >= 2 else base
    if k == "dictionary" or k == "object":
        # the upstream iteration stream of a dictionary/object is the flat
        # key-value sequence (k, v, k, v, ...), chunked by the number of
        # parameters; a trailing partial group is dropped.  Verified against
        # the reference binary: with one parameter ``loop d 'k`` yields
        # k, v, k, v; with two, k=v pairs; with three, groups of three.
        flat: List[V.Value] = []
        for key, val in collection.data.items():
            flat.append(V.String(key))
            flat.append(val)
        if nparams >= 2:
            return [V.Block(flat[i:i + nparams])
                    for i in range(0, len(flat) - nparams + 1, nparams)]
        return flat
    if k == "binary":
        base = BinarySeq(collection.data)
        return ChunkSeq(base, nparams) if nparams >= 2 else base
    if k == "null":
        return []
    fail(f"cannot iterate over {k}", "Type Error")


def _apply_item(ev, names: List[str], item: V.Value, index: Optional[str], i: int) -> None:
    if len(names) == 1:
        ev.ctx.set(names[0], item)
    elif len(names) >= 2:
        parts = item.data if isinstance(item, V.Block) else [item]
        for idx, val in enumerate(parts):
            if idx < len(names):
                ev.ctx.set(names[idx], val)
    if index is not None:
        ev.ctx.set(index, V.Integer(i))


def _is_pair(item: V.Value) -> bool:
    return False


def _inplace_iter(ev, collection, mode: str):
    """Resolve ``map 'arr ...``/``select 'arr ...``/``filter 'arr ...`` literal
    collections: iterate over the current value and store the resulting block
    back (upstream iterators mutate the variable in place)."""
    if mode in ("map", "select", "filter"):
        from . import inplace
        return inplace(ev, collection)
    return collection, None


def _with_index(ev) -> Optional[str]:
    """Resolve the ``.with:'name`` attribute to the parameter name, if any."""
    if not ev.ctx.attrs:
        return None
    counter = attr(ev, "with", None)
    return _counter_index(ev, counter)


def _counter_index(ev, counter) -> Optional[str]:
    if counter is None:
        return None
    if isinstance(counter, V.Literal):
        return counter.data
    if isinstance(counter, V.Word):
        return counter.data
    if isinstance(counter, V.Block) and counter.data:
        first = counter.data[0]
        if isinstance(first, (V.Literal, V.Word)):
            return first.data
    if isinstance(counter, V.Block) and len(counter.data) >= 2:
        first = counter.data[0]
        if isinstance(first, (V.Literal, V.Word)):
            return first.data
    return None


_MODE_CODE = {"map": 0, "select": 1, "filter": 2}


def _run(ev, args, mode: str):
    raw_collection, params, action = args[0], args[1], args[2]
    collection, setter = _inplace_iter(ev, raw_collection, mode)
    names = param_names(params)
    # this builtin only understands ``with``/``forever``; declared-but-
    # unimplemented attributes (filter's .first/.last/.parallel, and every
    # .parallel) are accepted by the signature and must be consumed here,
    # otherwise they stay in the shared attribute table and leak into the
    # next call that reads them
    attr(ev, "first", None)
    attr(ev, "last", None)
    attr(ev, "parallel", None)
    ctx_attrs = ev.ctx.attrs
    if ctx_attrs:
        counter = attr(ev, "with", None)
        index_name = _counter_index(ev, counter)
        forever = attr_true(ev, "forever")
    else:
        index_name = None
        forever = False

    if not isinstance(action, V.Block) and mode != "loop":
        fail("action must be a block", "Type Error")

    # block sources are iterated in place: `items` is the live list, so that
    # emptying (or shortening) the block inside the body stops the loop
    items: List[V.Value] = []
    items = iter_values(ev, collection, len(names) if names else 1, live=items)
    protect = list(names) + ([index_name] if index_name else [])

    results: List[V.Value] = []
    last: V.Value = V.NULL

    # hoist the per-iteration work out of the loop: the action block is the
    # same tree for every item (built with function-named parameters hidden,
    # like upstream's evalIteratorBody)
    tree = None
    _token = None
    if isinstance(action, V.Block):
        # upstream compiles the body lazily, with the iterator variables
        # already set; a representative item is enough to make `d\\hi` compile
        # into a method invocation rather than a plain `get`
        bind = {}
        for pos, name in enumerate(dict.fromkeys(names)):
            try:
                bind[name] = items[pos] if len(names) == 1 else items[0]
            except IndexError:
                pass
        tree, _token = _prepare_action(ev, action, protect, bind=bind or None)
    if _token is not None:
        _unhide_fn_params(ev, _token)
    body = None
    if tree is not None and len(tree.children) == 1:
        body = tree.children[0].fast
    eval_node = ev.eval_node
    ctx = ev.ctx
    syms = ctx.syms
    single_name = names[0] if len(names) == 1 else None
    mcode = _MODE_CODE.get(mode, -1)
    is_true = V.is_true
    body_uses_stack = mode == "loop" and body is not None and _tree_mentions_stack(tree)
    # upstream iterates blocks by reference (`blo` is a view over the items),
    # capped at the length the block had when the loop started
    live_block = None
    if collection.kind in ("block", "inline") and len(names) <= 1 \
            and items.__class__ is list and not forever:
        live_block = collection
    live = live_block is not None

    # ``chdir``-style protection of the iterator parameters, without paying
    # for a generator-based context manager on every call
    saved = {}
    for name in protect:
        if name not in saved:
            saved[name] = syms.get(name, MISSING)
    try:
        # ---- compiled path: whole loop as one generated function --------
        if (not live and tree is not None and tree.children and single_name is not None
                and not forever and not ctx.unscoped
                and items.__class__ is not InfSeq
                and (mcode >= 0 or (mode == "loop" and not ctx.collectors
                                    and not body_uses_stack))
                and getattr(action, "captured", None) is None):
            wrap_int = items.__class__ is IntSeq
            plan = ev.ast_module.iterator_plan(tree, mode, single_name, wrap_int,
                                               index_name, ev._tree_for)
            if plan is not None:
                seq = items._range if wrap_int else items
                result = plan(ev, seq)
                if mcode >= 0:
                    result = V.Block(result)
                    if setter:
                        setter(result)
                    return result
                return result

        # ---- tight path: one statement, one parameter, no index ----------
        if (body is not None and single_name is not None and index_name is None
                and not forever and mcode >= 0 and not ctx.unscoped):
            append = results.append
            for item in _fast_iter(items):
                syms[single_name] = item
                try:
                    value = body(ev)
                except BreakSignal:
                    break
                except ContinueSignal:
                    continue
                if value is None:
                    value = eval_node(tree)
                if mcode == 0:
                    append(value)
                elif mcode == 2:
                    if V.is_false(value):
                        append(item)
                elif is_true(value):
                    append(item)
            if mcode == 0 or mcode == 1 or mcode == 2:
                result = V.Block(results)
                if setter:
                    setter(result)
                return result

        # ---- general path ------------------------------------------------
        items_len = len(items)
        loop_body = mode == "loop"
        outer_unscoped = ctx.unscoped
        if loop_body:
            ctx.unscoped = True
        try:
            i = 0
            while True:
                if i >= items_len:
                    if not forever or not items_len:
                        break
                    i = 0
                if live_block is not None:
                    # the block shrank underneath us: upstream stops at
                    # `min(startLen, blk.len)` and reads the items live
                    if i >= len(live_block.data):
                        break
                    item = live_block.data[i]
                else:
                    item = items[i]
                if single_name is not None and index_name is None:
                    syms[single_name] = item
                else:
                    _apply_item(ev, names, item, index_name, i)
                try:
                    if body is not None and not loop_body and not ctx.unscoped:
                        value = body(ev)
                        if value is None:
                            value = eval_node(tree)
                    elif tree is not None:
                        value = eval_node(tree)
                    elif loop_body:
                        value = ev.do_block_unscoped(action)
                    else:
                        value = ev.do_block(action)
                except BreakSignal:
                    break
                except ContinueSignal:
                    i += 1
                    continue
                last = value
                if mcode == 0:
                    results.append(value)
                elif mcode == 1:
                    if is_true(value):
                        # a multi-parameter capture spreads the whole group
                        # (upstream adds `captured`, a ValueArray, flattened)
                        if len(names) > 1 and isinstance(item, V.Block):
                            results.extend(item.data)
                        else:
                            results.append(item)
                elif mcode == 2:
                    # Arturo's `filter` *omits* the items that satisfy the
                    # condition (Iterators.nim: `if isFalse(popped): res.add(
                    # captured)`) - the negation is the strict ``IsFalse``
                    # flag test, so `filter [1 2] 'x -> x` keeps nothing
                    if V.is_false(value):
                        if len(names) > 1 and isinstance(item, V.Block):
                            results.extend(item.data)
                        else:
                            results.append(item)
                i += 1
        finally:
            ctx.unscoped = outer_unscoped
    finally:
        for name, value in saved.items():
            if value is MISSING:
                syms.pop(name, None)
            else:
                syms[name] = value

    if mode == "map" or mode == "select" or mode == "filter":
        result = V.Block(results)
        if setter:
            setter(result)
        return result
    return last


def _tree_mentions_stack(tree) -> bool:
    """Does the loop body read the VM value stack (``stack``/``last``)?"""
    if tree is None:
        return False
    meta = tree.meta
    cached = meta.get("mentions_stack") if meta is not None else None
    if cached is not None:
        return cached
    pending = [tree]
    found = False
    while pending:
        node = pending.pop()
        if node.kind == "call" and node.name in ("stack", "last"):
            found = True
            break
        pending.extend(node.children)
    if meta is not None:
        meta["mentions_stack"] = found
    return found


def _fast_iter(items):
    """Iterate item values without a Python-level ``__getitem__`` per element."""
    if items.__class__ is IntSeq:
        return map(V.Integer, items._range)
    if items.__class__ is list:
        return items
    return iter(items)


def iter_loop(ev, args):
    return _run(ev, args, "loop")


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .parallel
@pymeta(args={"collection": [":integer", ":string", ":dictionary", ":object", ":inline", ":block", ":range"], "params": [":null", ":literal", ":block"], "action": [":block", ":bytecode"]}, returns=":nothing",
        doc="iterate through collection, executing given block for each item",
        example=[
            "loop [1 2 3] 'x [\n    print x\n]\n; 1\n; 2\n; 3",
            "loop 1..3 [x][\n    print [\"x =>\" x]\n]\n; x => 1\n; x => 2\n; x => 3",
            "loop [A a B b C c] [x y][\n    print [x \"=>\" y]\n]\n; A => a\n; B => b\n; C => c",
            "user: #[\n    name: \"John\"\n    surname: \"Doe\"\n]\n\nloop user [k v][\n    print [k \"=>\" v]\n]\n; name => John\n; surname => Doe",
            "loop.with:'i [\"zero\" \"one\" \"two\"] 'x [\n    print [\"item at:\" i \"=>\" x]\n]\n; 0 => zero\n; 1 => one\n; 2 => two",
            "loop.forever [1 2 3] => print\n; 1 2 3 1 2 3 1 2 3 ...",
        ],
        attrs={"with": {"types": [":literal"], "description": "use given index"}, "forever": {"types": [":logical"], "description": "cycle through collection infinitely"}, "parallel": {"types": [":logical", ":integer"], "description": "run each item in its own cooperative fiber (accepted; pyart runs sequentially)"}})
@impl("loop")
def _loop(ev, args):
    return _run(ev, args, "loop")


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .iterator .parallel
@pymeta(args={"collection": [":integer", ":string", ":literal", ":dictionary", ":object", ":inline", ":block", ":range"], "params": [":null", ":literal", ":block"], "action": [":block", ":bytecode"]}, returns=[":object", ":block", ":nothing"],
        doc="map items in collection to values returned from given action",
        example=[
            "print map 1..5 [x][\n    2*x\n]\n; 2 4 6 8 10",
            "arr: 1..5\nmap 'arr 'x -> 2*x\nprint arr\n; 2 4 6 8 10",
            "map 1..6 [x y][\n    print [\"mapping\" x \"and\" y \"->\" x+y]\n    x+y\n]\n; mapping 1 and 2 -> 3\n; mapping 3 and 4 -> 7\n; mapping 5 and 6 -> 11\n; => [3 7 11]",
            "map.with:'i [\"one\" \"two\" \"three\" \"four\"] 'x [\n    (even? i)? -> upper x -> x\n]\n; => [\"ONE\" \"two\" \"THREE\" \"four\"]",
            "src: iterator 1..5\nlazy: src | map 'x -> x*x\nto :block lazy\n; => [1 4 9 16 25]",
            "; .parallel, fan out one cooperative fiber per item.\n; Bare flag = unbounded; integer = sliding-window cap.\nresults: map.parallel 1..5 'x [ pause 100 x*2 ]\n; 5 fibers run concurrently; ~100ms total instead of ~500ms\n; ⚠ each fiber gets a SHALLOW COPY of parent symbols;\n; writes don't leak back. Return values; don't mutate\n; outer state inside the body.",
        ],
        attrs={"with": {"types": [":literal"], "description": "use given index"}, "parallel": {"types": [":logical", ":integer"], "description": "run each item in its own cooperative fiber (accepted; pyart runs sequentially)"}})
@impl("map")
def _map(ev, args):
    return _run(ev, args, "map")


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .iterator .parallel
@pymeta(args={"collection": [":integer", ":string", ":literal", ":dictionary", ":object", ":inline", ":block", ":range"], "params": [":null", ":literal", ":block"], "condition": [":block", ":bytecode"]}, returns=[":object", ":block", ":nothing", ":any"],
        doc="get items in collection that satisfy given condition",
        example=[
            "print select 1..10 [x][\n    even? x\n]\n; 2 4 6 8 10",
            "arr: 1..10\nselect 'arr 'x -> even? x\nprint arr\n; 2 4 6 8 10",
            "select [1 1 2 3 5 8 13 21] [x y]-> odd? x+y\n; => [2 3 5 8]",
            "select.with:'i [\"zero\" \"one\" \"two\" \"three\" \"four\" \"five\"] []-> even? i\n; => [\"zero\" \"two\" \"four\"]",
            "select.first 1..10 => odd?\n=> [1]\n\nselect.first:3 1..10 => odd?\n=> [1 3 5]",
            "select.last 1..10 => odd?\n=> [9]\n\nselect.last:3 1..10 => odd?\n=> [5 7 9]",
            "src: iterator 1..8\nlazy: src | select 'x -> even? x\nto :block lazy\n; => [2 4 6 8]",
        ],
        attrs={"n": {"types": [":integer"], "description": "only return n-th element"}, "first": {"types": [":logical", ":integer"], "description": "only return first element/s"}, "last": {"types": [":logical", ":integer"], "description": "only return last element/s"}, "with": {"types": [":literal"], "description": "use given index"}, "parallel": {"types": [":logical", ":integer"], "description": "evaluate the predicate concurrently (accepted; pyart runs sequentially)"}})
@impl("select")
def _select(ev, args):
    nth = attr(ev, "n", None)
    if nth is not None:
        index_name = _with_index(ev)
        attr(ev, "forever", None)   # not supported on this path - must not leak
        attr(ev, "parallel", None)  # accepted, not implemented - must not leak
        collection, params, action = args[0], args[1], args[2]
        names = param_names(params)
        items = iter_values(ev, collection, len(names) if names else 1)
        want = to_int(nth)
        found = 0
        with protected(ev, list(names) + ([index_name] if index_name else [])):
            for i, item in enumerate(items):
                _apply_item(ev, names, item, index_name, i)
                if V.is_true(ev.do_block(action)):
                    found += 1
                    if found == want:
                        return item
        # upstream pushes VNULL when the n-th match never shows up
        return V.NULL
    first = attr(ev, "first", None)
    last = attr(ev, "last", None)
    if first is None and last is None:
        return _run(ev, args, "select")
    index_name = _with_index(ev)
    attr(ev, "forever", None)   # not supported on this path - must not leak
    attr(ev, "parallel", None)  # accepted, not implemented - must not leak
    collection, params, action = args[0], args[1], args[2]
    names = param_names(params)
    items = iter_values(ev, collection, len(names) if names else 1)
    protect = list(names) + ([index_name] if index_name else [])
    selected: List[V.Value] = []
    limit = 1 if (first if first is not None else last).kind == "logical" \
        else to_int(first if first is not None else last)

    # upstream (Iterators.nim/select): `.last` walks the source in reverse,
    # collecting matches until the limit is hit, then reverses the result
    source = list(items) if last is not None else items
    if last is not None:
        source.reverse()
    # upstream: with more than one parameter the captured "item" is the whole
    # parameter tuple, so `select [a b c d] [x y]-> true` keeps every element
    multi = len(names) > 1
    # upstream: the result holds the *source* items; a multi-parameter capture
    # spreads the whole group over the result.  A bare `.first`/`.last` flag
    # keeps every match, an integer limit counts the elements added.
    explicit = (first if first is not None else last).kind != "logical"
    groups: List[List[V.Value]] = []
    with protected(ev, protect):
        for i, item in enumerate(source):
            idx = (len(source) - 1 - i) if last is not None else i
            _apply_item(ev, names, item, index_name, idx)
            if V.is_true(ev.do_block(action)):
                if multi and isinstance(item, V.Block):
                    groups.append(list(item.data))
                else:
                    groups.append([item])
                # a bare flag on a multi-parameter capture keeps every match
                # (the whole group is spread out); everything else stops at
                # the requested number of elements
                if (explicit or not multi) and sum(len(g) for g in groups) >= limit:
                    break
    if last is not None:
        # the source was walked backwards; restore the original order
        groups.reverse()
    for group in groups:
        selected.extend(group)
    return V.Block(selected)


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .first .last .iterator .parallel
@pymeta(args={"collection": [":integer", ":string", ":literal", ":dictionary", ":object", ":inline", ":block", ":range"], "params": [":null", ":literal", ":block"], "condition": [":block", ":bytecode"]}, returns=[":object", ":block", ":nothing", ":any"],
        doc="get collection's items by omitting those that do not satisfy given condition",
        example=[
            "print filter 1..10 [x][\n    even? x\n]\n; 1 3 5 7 9",
            "arr: 1..10\nfilter 'arr 'x -> even? x\nprint arr\n; 1 3 5 7 9",
            "filter [1 1 2 3 5 8 13 21] [x y]-> odd? x+y\n; => [1 1 13 21]",
            "filter.with:'i [\"zero\" \"one\" \"two\" \"three\" \"four\" \"five\"] []-> even? i\n; => [\"one\" \"three\" \"five\"]",
            "filter.first 1..10 => odd?\n=> [2 3 4 5 6 7 8 9 10]\n\nfilter.first:3 1..10 => odd?\n=> [2 4 6 7 8 9 10]",
            "filter.last 1..10 => odd?\n=> [1 2 3 4 5 6 7 8 10]\n\nfilter.last:3 1..10 => odd?\n=> [1 2 3 4 6 8 10]",
            "src: iterator 1..8\nlazy: src | filter 'x -> even? x\nto :block lazy\n; => [1 3 5 7]",
        ],
        attrs={"with": {"types": [":literal"], "description": "use given index"}, "first": {"types": [":logical", ":integer"], "description": "only filter first element/s"}, "last": {"types": [":logical", ":integer"], "description": "only filter last element/s"}, "parallel": {"types": [":logical", ":integer"], "description": "evaluate the predicate concurrently (accepted; pyart runs sequentially)"}})
@impl("filter")
def _filter(ev, args):
    first = attr(ev, "first", None)
    last = attr(ev, "last", None)
    if first is None and last is None:
        return _run(ev, args, "filter")
    # upstream (Iterators.nim/filter): `.first`/`.last` only *drop* the
    # leading/trailing items whose condition holds, up to the given limit;
    # every other item is kept untouched.
    index_name = _with_index(ev)
    attr(ev, "forever", None)   # not supported on this path - must not leak
    attr(ev, "parallel", None)  # accepted, not implemented - must not leak
    collection, params, action = args[0], args[1], args[2]
    names = param_names(params)
    items = list(iter_values(ev, collection, len(names) if names else 1))
    protect = list(names) + ([index_name] if index_name else [])
    limit = 1 if (first if first is not None else last).kind == "logical" \
        else to_int(first if first is not None else last)
    total = len(items)
    order = list(enumerate(items))
    if last is not None:
        order.reverse()
    multi = len(names) > 1

    def group(item):
        """The value a single iteration yields, as upstream's ``captured``."""
        if multi and isinstance(item, V.Block):
            return list(item.data)
        return [item]

    kept: List[List[V.Value]] = []
    stopped_at = len(order)
    dropped = 0
    with protected(ev, protect):
        for pos, (i, item) in enumerate(order):
            _apply_item(ev, names, item, index_name, i)
            if V.is_true(ev.do_block(action)):
                # upstream counts every element of `captured` (for a multi
                # parameter capture that is the whole group) and stops once
                # the limit is reached
                dropped += len(group(item))
                if dropped >= limit:
                    stopped_at = pos + 1
                    break
            else:
                kept.append(group(item))
        if stopped_at < len(order):
            # everything past the stopping point is copied over untouched
            for _, item in order[stopped_at:]:
                kept.append(group(item))
    if last is not None:
        kept.reverse()
    return V.Block([v for g in kept for v in g])


@pymeta(args={"collection": [":integer", ":string", ":dictionary", ":object", ":inline", ":block", ":range"], "params": [":null", ":block"], "action": [":block", ":bytecode"]}, returns=[":null", ":block", ":nothing"],
        doc="reduce collection from the left using given action, returning the final accumulator",
        example=[
            "fold 1..10 [x,y]-> x + y\n; => 55 (1+2+3+4..)\n\nfold 1..10 .seed:1 [x,y][ x * y ]\n; => 3628800 (10!)",
            "fold 1..3 [x,y]-> x - y\n; => -6\n\nfold.right 1..3 [x,y]-> x - y\n; => 2",
            "fold.seed:\"0\" to [:string] 1..5 [x,y] ->\n    \"(\" ++ x ++ \"+\" ++ y ++ \")\"\n; => (((((0+1)+2)+3)+4)+5)\n\nfold.right.seed:\"0\" to [:string] 1..5 [x,y] ->\n    \"(\" ++ x ++ \"+\" ++ y ++ \")\"\n; => (1+(2+(3+(4+(5+0)))))",
            "fold 1..10 [x y z] [\n    print [x y z]\n    x + z - y\n]\n; 0 1 2\n; 1 3 4\n; 2 5 6\n; 3 7 8\n; 4 9 10\n; => 5",
            "fold.with:'i 1..5 [x y][\n    print [i x y]\n    i * x+y\n]\n; 0 0 1\n; 1 0 2\n; 2 2 3\n; 3 10 4\n; 4 42 5\n; => 188",
        ],
        attrs={"with": {"types": [":literal"], "description": "use given index"}, "seed": {"types": [":any"], "description": "use specific seed value"}, "right": {"types": [":logical"], "description": "perform right folding"}})
@impl("fold")
def _fold(ev, args):
    collection, params, action = args[0], args[1], args[2]
    names = param_names(params)
    index_name = _with_index(ev)
    seed = attr(ev, "seed", MISSING)
    right = attr_true(ev, "right")
    # the first parameter is the accumulator, the rest destructure each item
    items = iter_values(ev, collection, max(1, len(names) - 1))
    if right:
        if isinstance(items, InfSeq):
            fail("`fold.right` requires reversal/random-access; "
                 "materialize the iterator first", "Operation Error")
        items = list(items)
        items.reverse()

    if seed is MISSING:
        acc = _default_seed(collection)
    else:
        acc = seed

    with protected(ev, names + ([index_name] if index_name else [])):
        for i, item in enumerate(items):
            if right:
                # right fold: the *trailing* parameter is the accumulator,
                # the leading ones destructure each (reversed) item
                if len(names) >= 2:
                    _apply_item(ev, names[:-1], item, index_name, i)
                    ev.ctx.set(names[-1], acc)
                elif names:
                    ev.ctx.set(names[-1], acc)
                elif index_name is not None:
                    ev.ctx.set(index_name, V.Integer(i))
            else:
                if len(names) >= 2:
                    ev.ctx.set(names[0], acc)
                    _apply_item(ev, names[1:], item, index_name, i)
                elif names:
                    ev.ctx.set(names[0], acc)
                elif index_name is not None:
                    ev.ctx.set(index_name, V.Integer(i))
            try:
                acc = ev.do_block(action)
            except BreakSignal:
                break
            except ContinueSignal:
                continue
    return acc


def _default_seed(collection: V.Value) -> V.Value:
    """Seed-less fold default derived from the *first element's* kind
    (Iterators.nim fold: Char/String -> "", Floating -> 0.0, Block -> [], else 0)."""
    k = collection.kind
    if k == "string":
        return V.String("")
    if k in ("block", "inline"):
        first = collection.data[0] if collection.data else None
        return _seed_for_kind(first.kind if first is not None else "integer")
    if k == "range":
        start = collection.data[0]
        return V.Floating(0.0) if isinstance(start, float) else V.Integer(0)
    return V.Integer(0)


def _seed_for_kind(kind: str) -> V.Value:
    if kind in ("char", "string"):
        return V.String("")
    if kind == "floating":
        return V.Floating(0.0)
    if kind == "block":
        return V.Block([])
    return V.Integer(0)


# attribute audit (pyart, hand-verified 2026-12-02): hidden, not implemented: .parallel
@pymeta(args={"collection": [":integer", ":string", ":literal", ":dictionary", ":object", ":inline", ":block", ":range"], "params": [":null", ":literal", ":block"], "action": [":block", ":bytecode"]}, returns=[":block", ":nothing"],
        doc="sort items in collection using value returned from given action, in ascending order",
        example=[
            "arrange [\"the\" \"brown\" \"fox\" \"jumped\" \"over\" \"the\" \"lazy\" \"dog\"] => size\n; => [\"the\" \"fox\" \"the\" \"dog\" \"over\" \"lazy\" \"brown\" \"jumped\"]",
            "arrange.descending 1..10 'x -> size factors.prime x\n; => [8 4 6 9 10 2 3 5 7 1]",
        ],
        attrs={"with": {"types": [":literal"], "description": "use given index"}, "descending": {"types": [":logical"], "description": "sort in descending order"}, "parallel": {"types": [":logical", ":integer"], "description": "run the action concurrently (accepted; pyart runs sequentially)"}})
@impl("arrange")
def _arrange(ev, args):
    collection, params, action = args[0], args[1], args[2]
    names = param_names(params)
    descending = attr_true(ev, "descending")
    index_name = _with_index(ev)
    attr(ev, "parallel", None)  # accepted, not implemented - must not leak
    items = iter_values(ev, collection, len(names) if names else 1)
    keyed = []
    with protected(ev, list(names) + ([index_name] if index_name else [])):
        for i, item in enumerate(items):
            _apply_item(ev, names, item, index_name, i)
            try:
                key = ev.do_block(action)
            except BreakSignal:
                break
            except ContinueSignal:
                continue
            if key is VOID:
                continue
            keyed.append((key, item))
    if len(keyed) > 1:
        from functools import cmp_to_key
        keyed.sort(key=cmp_to_key(lambda a, b: (-compare(a[0], b[0], ev=ev) if descending
                                                else compare(a[0], b[0], ev=ev))))
    return V.Block([item for _, item in keyed])


# attribute audit (pyart, hand-verified 2026-12-02): all declared attributes implemented (.with, .after)
@pymeta(args={"collection": [":integer", ":string", ":literal", ":dictionary", ":object", ":inline", ":block", ":range"], "params": [":null", ":literal", ":block"], "condition": [":block", ":bytecode"]}, returns=[":block", ":nothing"],
        doc="collect items from given collection while the condition is true; .after skips until the condition first holds, then collects everything",
        example=[
            "collect [1 3 5 4 6 7] => odd?\n; => [1 3 5]\n\ncollect [1 2 3 4 3 2 1 2 3] 'x -> x < 4\n; => [1 2 3]",
            "collect.after [4 6 3 5 2 0 1] => odd?\n; => [3 5 2 0 1]\n\ncollect.after 1..10 'x -> x > 4\n; => [5 6 7 8 9 10]",
        ],
        attrs={"with": {"types": [":literal"], "description": "use given index"}, "after": {"types": [":logical"], "description": "skip until the condition first holds, then collect everything"}})
@impl("collect")
def _collect(ev, args):
    collection, params, action = args[0], args[1], args[2]
    names = param_names(params)
    after = attr_true(ev, "after")
    index_name = _with_index(ev)
    items = iter_values(ev, collection, len(names) if names else 1)
    out: List[V.Value] = []
    armed = not after
    with protected(ev, list(names) + ([index_name] if index_name else [])):
        for i, item in enumerate(items):
            _apply_item(ev, names, item, index_name, i)
            try:
                value = ev.do_block(action)
            except BreakSignal:
                break
            except ContinueSignal:
                continue
            if armed:
                if after:
                    out.append(item)
                    continue
                if V.is_true(value):
                    out.append(item)
                else:
                    break
            elif V.is_true(value):
                armed = True
                out.append(item)
    return V.Block(out)


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .parallel
@pymeta(args={"collection": [":integer", ":string", ":literal", ":dictionary", ":object", ":inline", ":block", ":range"], "params": [":null", ":literal", ":block"], "action": [":block", ":bytecode"]}, returns=[":dictionary", ":nothing"],
        doc="group items in collection by value returned from given action, returning a dictionary",
        example=[
            "print gather [1 2 3 4 5 6] 'x [\n    x % 2\n]\n; [1:[1 3 5] 0:[2 4 6]]\n\nprint gather [\"New York\" \"Washington\" \"Minnesota\" \"Montana\" \"New Hampshire\" \"New Mexico\"] 'x [\n    size x\n]\n; [8:[New York] 10:[Washington New Mexico] 9:[Minnesota] 7:[Montana] 13:[New Hampshire]]",
            "gather.with:'i [\"one\" \"two\" \"three\" \"four\"] 'x -> i%2\n; [0:[one three] 1:[two four]]",
        ],
        attrs={"with": {"types": [":literal"], "description": "use given index"}, "parallel": {"types": [":logical", ":integer"], "description": "run the action concurrently (accepted; pyart runs sequentially)"}})
@impl("gather")
def _gather(ev, args):
    """Group items by the value the action returns, into a dictionary.

    ``gather [1 2 3 4 5] 'x [x % 2]`` => ``#[1:[1 3 5] 0:[2 4]]``; the action
    decides each item's key, keys keep first-seen order, values are blocks
    of the items that produced them.
    """
    collection, params, action = args[0], args[1], args[2]
    names = param_names(params)
    index_name = _with_index(ev)
    items = iter_values(ev, collection, len(names) if names else 1)
    groups: Dict[str, V.Block] = {}
    multi = len(names) >= 2
    with protected(ev, names + ([index_name] if index_name else [])):
        for i, item in enumerate(items):
            _apply_item(ev, names, item, index_name, i)
            try:
                key = ev.do_block(action)
            except BreakSignal:
                break
            except ContinueSignal:
                continue
            k = V.to_string(key)
            bucket = groups.get(k)
            if bucket is None:
                bucket = V.Block([])
                groups[k] = bucket
            bucket.data.extend(_group_elems(item, multi))
    return V.Dictionary(groups)


def _predicate_iter(ev, collection, params, action, mode: str):
    """Shared ``every?``/``some?`` loop, compiled when the action allows it."""
    names = param_names(params)
    index_name = _with_index(ev)
    items = iter_values(ev, collection, len(names) if names else 1)
    if not isinstance(action, V.Block):
        return None
    ctx = ev.ctx
    tree, _token = _prepare_action(ev, action, names)
    if _token is not None:
        _unhide_fn_params(ev, _token)
    single_name = names[0] if len(names) == 1 else None
    if (tree.children and single_name is not None
            and not ctx.collectors and items.__class__ is not InfSeq
            and getattr(action, "captured", None) is None):
        wrap_int = items.__class__ is IntSeq
        plan = ev.ast_module.iterator_plan(tree, mode, single_name, wrap_int,
                                           index_name, ev._tree_for)
        if plan is not None:
            seq = items._range if wrap_int else items
            return V.Logical(plan(ev, seq))
    saved = {}
    for name in list(names) + ([index_name] if index_name else []):
        saved[name] = ctx.syms.get(name, MISSING)
    try:
        for i, item in enumerate(items):
            _apply_item(ev, names, item, index_name, i)
            value = ev.do_block(action)
            # upstream: `some?` short-circuits on isTrue, `every?` on isFalse
            if mode == "some":
                if V.is_true(value):
                    return V.Logical(True)
            elif V.is_false(value):
                return V.Logical(False)
    finally:
        for name, value in saved.items():
            if value is MISSING:
                ctx.syms.pop(name, None)
            else:
                ctx.syms[name] = value
    return V.Logical(mode == "every")


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .parallel
@pymeta(args={"collection": [":integer", ":string", ":dictionary", ":object", ":inline", ":block", ":range"], "params": [":null", ":literal", ":block"], "condition": [":block", ":bytecode"]}, returns=":logical",
        doc="check if every item in collection satisfies given condition",
        example=[
            "if every? [2 4 6 8] 'x [even? x]\n    -> print \"every number is an even integer\"\n; every number is an even integer",
            "print every? 1..10 'x -> x < 11\n; true",
            "print every? 1..10 [x y]-> 20 > x+y\n; true",
            "print every? [2 3 5 7 11 14] 'x [prime? x]\n; false",
            "print every?.with:'i [\"one\" \"two\" \"three\"] 'x -> 4 > (size x)-i\n; true",
        ],
        attrs={"with": {"types": [":literal"], "description": "use given index"}, "parallel": {"types": [":logical", ":integer"], "description": "run the action concurrently (accepted; pyart runs sequentially)"}})
@impl("every?")
def _every(ev, args):
    result = _predicate_iter(ev, args[0], args[1], args[2], "every")
    return V.Logical(True) if result is None else result


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .parallel
@pymeta(args={"collection": [":integer", ":string", ":dictionary", ":object", ":inline", ":block", ":range"], "params": [":null", ":literal", ":block"], "condition": [":block", ":bytecode"]}, returns=":logical",
        doc="check if any of collection's items satisfy given condition",
        example=[
            "if some? [1 3 5 6 7] 'x [even? x]\n    -> print \"at least one number is an even integer\"\n; at least one number is an even integer",
            "print some? 1..10 'x -> x > 9\n; true",
            "print some? [4 6 8 10] 'x [prime? x]\n; false",
            "print some? 1..10 [x y]-> 15 < x+y\n; true",
            "print some? [2 4 6 9] 'x [prime? x]\n; true",
            "print some?.with:'i [\"three\" \"two\" \"one\" \"four\" \"five\"] 'x -> i >= size x\n; true",
        ],
        attrs={"with": {"types": [":literal"], "description": "use given index"}, "parallel": {"types": [":logical", ":integer"], "description": "run the action concurrently (accepted; pyart runs sequentially)"}})
@impl("some?")
def _some(ev, args):
    result = _predicate_iter(ev, args[0], args[1], args[2], "some")
    return V.Logical(False) if result is None else result


# ---------------------------------------------------------------------------
# chunk / cluster / enumerate / combine
# ---------------------------------------------------------------------------
_UNSET = object()


def _group_elems(item: V.Value, multi: bool) -> List[V.Value]:
    """Flatten a grouped multi-parameter item; pass single items through."""
    if multi and isinstance(item, V.Block):
        return list(item.data)
    return [item]


def _hashable_key(key: V.Value):
    return (key.kind, V.to_string(key))


@pymeta(args={"collection": [":integer", ":string", ":literal", ":dictionary", ":object", ":inline", ":block", ":range"], "params": [":null", ":literal", ":block"], "condition": [":block", ":bytecode"]}, returns=[":block", ":nothing"],
        doc="chunk together consecutive items in collection that abide by given condition",
        example=[
            "chunk [1 1 2 2 3 22 3 5 5 7 9 2 5] => even?\n; => [[1 1] [2 2] [3] [22] [3 5 5 7 9] [2] [5]]",
            "chunk.value [1 1 2 2 3 22 3 5 5 7 9 2 5] 'x [ odd? x ]\n; => [[true [1 1]] [false [2 2]] [true [3]] [false [22]] [true [3 5 5 7 9]] [false [2]] [true [5]]]",
            "chunk.with:'i [\"one\" \"two\" \"three\" \"four\" \"five\" \"six\"] [] -> i < 4\n; => [[\"one\" \"two\" \"three\" \"four\"] [\"five\" \"six\"]]",
            "chunk [1 7 5 4 3 6 8 2] [x y]-> even? x+y\n; => [[1 7] [5 4 3 6] [8 2]]",
        ],
        attrs={"with": {"types": [":literal"], "description": "use given index"}, "value": {"types": [":logical"], "description": "also include condition values"}, "size": {"types": [":integer"], "description": "split into fixed-size chunks"}})
@impl("chunk")
def _chunk(ev, args):
    """Chunk *consecutive* items sharing the same condition value."""
    collection, params, action = args[0], args[1], args[2]
    names = param_names(params)
    index_name = _with_index(ev)
    multi = len(names) >= 2
    items = iter_values(ev, collection, len(names) if multi else 1)
    size = attr(ev, "size", None)
    if size is not None:
        flat = list(items)
        if multi:
            flat = [e for block in flat for e in block.data]
        n = to_int(size)
        return V.Block([V.Block(flat[i:i + n]) for i in range(0, len(flat), n)])
    value_attr = attr_true(ev, "value")
    out: List[V.Value] = []
    current_key = _UNSET
    current: List[V.Value] = []
    with protected(ev, names + ([index_name] if index_name else [])):
        for i, item in enumerate(items):
            _apply_item(ev, names, item, index_name, i)
            key = ev.do_block(action)
            elems = _group_elems(item, multi)
            if current_key is _UNSET or V.same_value(key, current_key):
                current.extend(elems)
            else:
                out.append(_wrap_chunk(current, current_key, value_attr))
                current = list(elems)
            current_key = key
    if current:
        out.append(_wrap_chunk(current, current_key, value_attr))
    return V.Block(out)


def _wrap_chunk(items: List[V.Value], key, value_attr: bool) -> V.Block:
    if value_attr and key is not _UNSET:
        return V.Block([key, V.Block(items)])
    return V.Block(items)


@pymeta(args={"collection": [":integer", ":string", ":literal", ":dictionary", ":object", ":inline", ":block", ":range"], "params": [":null", ":literal", ":block"], "condition": [":block", ":bytecode"]}, returns=[":block", ":nothing"],
        doc="group together items in collection that abide by given condition",
        example=[
            "cluster 1..10 => odd?\n; => [[1 3 5 7 9] [2 4 6 8 10]]\n\ncluster 1..10 'x -> prime? x\n; => [[1 4 6 8 9 10] [2 3 5 7]]",
            "cluster 1..10 [x y] -> 10 < x+y\n; => [[1 2 3 4] [5 6 7 8 9 10]]",
            "cluster.value 1..10 'x -> prime? x\n; => [[false [1 4 6 8 9 10]] [true [2 3 5 7]]]",
            "#.raw flatten.once cluster.value 1..10 'x [\n    (prime? x)? -> \"prime\"\n                -> \"composite\"\n]\n; => [composite:[1 4 6 8 9 10] prime:[2 3 5 7]]",
            "cluster.with: 'i [\"one\" \"two\" \"three\" \"four\" \"five\" \"six\"] [] -> even? i\n; => [[\"one\" \"three\" \"five\"] [\"two\" \"four\" \"six\"]]",
        ],
        attrs={"with": {"types": [":literal"], "description": "use given index"}, "value": {"types": [":logical"], "description": "also include condition values"}})
@impl("cluster")
def _cluster(ev, args):
    """Group items by condition value, ordered by first-seen key."""
    collection, params, action = args[0], args[1], args[2]
    names = param_names(params)
    index_name = _with_index(ev)
    multi = len(names) >= 2
    items = iter_values(ev, collection, len(names) if multi else 1)
    value_attr = attr_true(ev, "value")
    groups: Dict[object, List[V.Value]] = {}
    keys: List[V.Value] = []
    with protected(ev, names + ([index_name] if index_name else [])):
        for i, item in enumerate(items):
            _apply_item(ev, names, item, index_name, i)
            key = ev.do_block(action)
            elems = _group_elems(item, multi)
            hk = _hashable_key(key)
            bucket = groups.get(hk)
            if bucket is None:
                groups[hk] = list(elems)
                keys.append(key)
            else:
                bucket.extend(elems)
    out = []
    for key in keys:
        bucket = groups[_hashable_key(key)]
        if value_attr:
            out.append(V.Block([key, V.Block(bucket)]))
        else:
            out.append(V.Block(bucket))
    return V.Block(out)


# attribute audit (pyart, hand-verified 2026-11-30): hidden, not implemented: .parallel
@pymeta(args={"collection": [":integer", ":string", ":dictionary", ":object", ":inline", ":block", ":range"], "params": [":null", ":literal", ":block"], "condition": [":block", ":bytecode"]}, returns=":integer",
        doc="calculate the number of given collection's items that satisfy condition",
        example=[
            "enumerate 1..10000000 => odd?\n; => 5000000",
            "enumerate.with:'i [\"one\" \"two\" \"three\" \"four\"] 'x -> i < 3\n; => 3",
        ],
        attrs={"with": {"types": [":literal"], "description": "use given index"}, "parallel": {"types": [":logical", ":integer"], "description": "run the action concurrently (accepted; pyart runs sequentially)"}})
@impl("enumerate")
def _enumerate(ev, args):
    """Count the items satisfying the given condition (Iterators.nim:1511)."""
    collection, params, condition = args[0], args[1], args[2]
    names = param_names(params)
    index_name = _with_index(ev)
    items = iter_values(ev, collection, len(names) if names else 1)
    count = 0
    with protected(ev, names + ([index_name] if index_name else [])):
        for i, item in enumerate(items):
            _apply_item(ev, names, item, index_name, i)
            if V.is_true(ev.do_block(condition)):
                count += 1
    return V.Integer(count)


# ---------------------------------------------------------------------------
# Convenience aggregators
# ---------------------------------------------------------------------------


def _extrema(ev, args, is_max: bool) -> V.Value:
    collection, params, action = args[0], args[1], args[2]
    names = param_names(params)
    want_value = attr_present(ev, "value") is not MISSING
    index_name = _with_index(ev)
    attr(ev, "parallel", None)  # accepted, not implemented - must not leak
    items = iter_values(ev, collection, len(names) if names else 1)
    from . import compare

    best_item = None
    best_key = None
    found = False
    with protected(ev, list(names) + ([index_name] if index_name else [])):
        for i, item in enumerate(items):
            _apply_item(ev, names, item, index_name, i)
            try:
                key = ev.do_block(action)
            except BreakSignal:
                break
            except ContinueSignal:
                continue
            if not found:
                best_item, best_key, found = item, key, True
                continue
            order = compare(key, best_key, ev=ev)
            if (order > 0 if is_max else order < 0):
                best_item, best_key = item, key
    if not found:
        return V.NULL
    if want_value:
        return V.Block([best_item, best_key])
    return best_item


# attribute audit (pyart, hand-verified 2026-12-02): .with and .value implemented; .parallel hidden, not implemented
@pymeta(args={"collection": [":integer", ":string", ":literal", ":dictionary", ":object", ":inline", ":block", ":range"], "params": [":null", ":literal", ":block"], "action": [":block", ":bytecode"]}, returns=[":block", ":nothing"],
        doc="get item in collection with maximum value returned from given action",
        example=[
            "maximum 1..10 'x -> size factors.prime x\n; => 8\n; 8 has the maximum number of \n; prime factors: 2, 2, 2 (3)",
            "maximum.value 1..10 'x -> size factors.prime x\n; => [8 3]",
        ],
        attrs={"with": {"types": [":literal"], "description": "use given index"}, "value": {"types": [":logical"], "description": "return [item key] instead of just the item"}, "parallel": {"types": [":logical", ":integer"], "description": "run the action concurrently (accepted; pyart runs sequentially)"}})
@impl("maximum")
def _maximum(ev, args):
    return _extrema(ev, args, True)


# attribute audit (pyart, hand-verified 2026-12-02): .with and .value implemented; .parallel hidden, not implemented
@pymeta(args={"collection": [":integer", ":string", ":literal", ":dictionary", ":object", ":inline", ":block", ":range"], "params": [":null", ":literal", ":block"], "action": [":block", ":bytecode"]}, returns=[":block", ":nothing"],
        doc="get item in collection with minimum value returned from given action",
        example=[
            "minimum [4 17 20] 'x -> size factors.prime x\n; => 17\n; 17 has the minimum number of \n; prime factors: 17 (1)",
            "minimum.value [4 17 20] 'x -> size factors.prime x\n; => [17 1]",
        ],
        attrs={"with": {"types": [":literal"], "description": "use given index"}, "value": {"types": [":logical"], "description": "return [item key] instead of just the item"}, "parallel": {"types": [":logical", ":integer"], "description": "run the action concurrently (accepted; pyart runs sequentially)"}})
@impl("minimum")
def _minimum(ev, args):
    return _extrema(ev, args, False)



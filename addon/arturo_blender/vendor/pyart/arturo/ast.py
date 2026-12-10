"""
ast.py - Arturo's AST generation (port of ``src/vm/ast.nim``).

The parser gives us a *Block of values*.  This module walks that block and
builds a tree of :class:`Node` objects with the exact semantics Arturo uses:

* calls are **arity driven**: a word with arity *n* consumes the next *n*
  values as its arguments;
* infix operators are inserted as "call branches" and therefore group
  **right-to-left** (``2 * 3 + 4`` => ``2 * (3 + 4)``);
* attributes (``.descending``, ``.with: ","``) become children of the call
  they belong to (so they are pushed on the attribute stack right before
  the call executes);
* ``->`` turns the rest of the block into an argument block;
* ``=>`` injects implicit parameters (``&`` => ``_0``, ``__`` => ``_1``...).

Nodes are evaluated in :mod:`arturo.evaluator`.
"""
from __future__ import annotations

import operator
from typing import Dict, List, Optional

from . import values as V
from .evaluator import ArturoError
from .library import VersionedDict
from .parser import INFIX_ALIASES, PREFIX_ALIASES, STRUCTURAL

# aliases registered at runtime via ``alias`` (symbol -> target name).
# Upstream keeps a single ``Aliases`` table and lets the last registration
# win regardless of precedence; we mirror that by popping the other table
# on every registration.
DYNAMIC_INFIX: dict = VersionedDict()
DYNAMIC_PREFIX: dict = VersionedDict()


MISSING = object()


class Node:
    """A node of the generated tree."""

    __slots__ = ("kind", "children", "parent", "params", "arity", "value", "name",
                 "cache", "fast", "meta", "captured", "alias_target", "bound_fn", "ln")

    def __init__(self, kind: str, arity: int = -1, value=None, name: str = ""):
        self.kind = kind
        self.children: List["Node"] = []
        self.parent: Optional["Node"] = None
        self.params = 0
        self.cache = None
        self.fast = None
        self.meta = None
        #: set on a call node produced by a symbol alias (`@` -> `array`)
        self.alias_target = None
        #: function captured while the tree was generated (upstream's
        #: ``getCallNode(..., fun=symfunc)``): later rebindings of the name do
        #: not change what this call invokes
        self.bound_fn = None
        self.arity = arity
        self.value = value
        self.name = name
        self.captured = None
        #: source line of the item this node was built from (0 = unknown)
        self.ln = 0

    # -- tree helpers ----------------------------------------------------
    def add_child(self, child: "Node") -> None:
        child.parent = self
        self.children.append(child)
        if self.kind in ("call", "store", "attribute", "invokef", "invokem") and child.kind not in ("newline", "attribute"):
            self.params += 1

    def add_child_front(self, child: "Node") -> int:
        idx = 0
        while idx < len(self.children) and self.children[idx].kind == "attribute":
            idx += 1
        child.parent = self
        self.children.insert(idx, child)
        if self.kind in ("call", "store", "attribute", "invokef", "invokem") and child.kind not in ("newline", "attribute"):
            self.params += 1
        return idx

    def __repr__(self) -> str:  # pragma: no cover
        if self.kind in ("constant", "variable", "store"):
            return f"<{self.kind} {self.value!r}>"
        return f"<{self.kind} {self.name}#{self.arity} {self.children}>"


def dump(node: Node, level: int = 0) -> str:
    pad = "   " * level
    if node.kind in ("constant",):
        return f"{pad}Constant: {V.to_string(node.value)}\n"
    if node.kind == "variable":
        return f"{pad}Variable: {node.value.data}\n"
    if node.kind == "store":
        return f"{pad}Store: {node.value.data}\n" + "".join(dump(c, level + 1) for c in node.children)
    if node.kind == "attribute":
        return f"{pad}Attribute: {node.value.data}\n" + "".join(dump(c, level + 1) for c in node.children)
    return f"{pad}Call: {node.name}<{node.arity}>\n" + "".join(
        dump(c, level + 1) for c in node.children)


# ---------------------------------------------------------------------------
# Builder
# ---------------------------------------------------------------------------
class AstBuilder:
    def __init__(self, library, syms=None, ctx=None):
        self.library = library
        # live symbol table (used by the callable-path check, mirroring
        # upstream's ``CheckCallablePath`` at whatever compile time we are in:
        # the root block sees the library only, a ``do`` block re-compiled at
        # runtime sees everything defined so far)
        self.context_syms = syms or {}
        # ``this`` is bound to the receiver for the duration of a method call;
        # resolve it at compile time exactly like upstream resolves the
        # ``this`` symbol from its table (a method body may be compiled on
        # first call, while the receiver is live).
        self.context_this = getattr(ctx, 'this_obj', None) if ctx is not None else None
        #: names bound only while this block is being translated (iterator
        #: parameters, upstream's lazily built `evalIteratorBody`).  They are
        #: already in the symbol table, so a path through them *can* resolve -
        #: but the value is provisional, so the tree is never shared.
        self.build_params = set(getattr(ctx, "build_params", ()) or ())
        #: names that are definitely *not* values yet
        self.runtime_names = set(getattr(ctx, "runtime_names", ()) or ())
        #: builtins shadowed by a plain value while this tree was built; the
        #: evaluator drops the cached tree as soon as one of them changes
        self.shadowed = set(getattr(ctx, "shadowed", None) or ())
        # TmpArities: a *snapshot* of every callable's arity, exactly like
        # Arturo's ``generateAst`` does.  Entries are removed as soon as a name
        # is (re)defined as a plain value, which is what makes
        # ``maximum: max ...`` shadow the builtin ``maximum``.
        self.arities: Dict[str, int] = {
            name: fn.arity for name, fn in library.items() if isinstance(fn, V.Function)
        }
        self.arities.update(library.user_arities)
        # names that are plain values at build time shadow the builtins
        for name, value in (syms or {}).items():
            if isinstance(value, V.Function):
                self.arities[name] = value.arity
            else:
                self.arities.pop(name, None)
        self.arrow_blocks: List[list] = []
        self.pipe_parent: Optional[Node] = None
        self.block: Optional[V.Block] = None
        self.i = 0
        self.n = 0

    # -- public ----------------------------------------------------------
    def build(self, block: V.Block, as_function: bool = False) -> Node:
        root = Node("root", -1)
        self._process_block(root, block)
        _compile_node(root)
        return root

    @staticmethod
    def _constant(value: V.Value) -> Node:
        """Constants are frozen: mutating them copies first (copy-on-write)."""
        if value.kind in ("block", "inline", "dictionary", "object", "string"):
            V.freeze(value)
        return Node("constant", 0, value=value)

    # -- helpers ---------------------------------------------------------
    def _arity_of(self, name: str) -> int:
        arity = self.arities.get(name, -1)
        if name in self.build_params:
            # an iterator parameter is being bound to this name while the body
            # is translated: reads refer to the value, not to the function the
            # name may also denote (`loop [1 2] 'size [print size]`)
            return -1
        if arity == -1 or self.context_syms is None:
            return arity
        bound = self.context_syms.get(name, MISSING)
        if bound is MISSING or isinstance(bound, V.Function):
            return arity
        # a name that is a plain value at build time shadows the builtin
        # (upstream: `GetSym` returns the value, so the AST emits a variable
        # instead of a call - this is what makes `array: 1` turn `@[1]` into
        # a reference to that value)
        self.shadowed.add(name)
        return -1

    def _is_infix_symbol(self, value: V.Value) -> bool:
        return (isinstance(value, V.Symbol)
                and (value.data in INFIX_ALIASES or value.data in DYNAMIC_INFIX)
                and value.data not in ("->", "=>", "|"))

    def _rewind(self, target: Node, optimize: bool = False,
                clear_pipes: bool = True) -> Node:
        while target.kind in ("call", "store", "attribute", "invokef", "invokem") and target.params == target.arity:
            if optimize:
                if target.kind == "store":
                    self._update_arities(target)
                else:
                    _fold_constant_call(target)
            target = target.parent
        if clear_pipes and target is not None and target.parent is None:
            # statement boundary: a pipe must not leak attributes into the
            # next statement
            self.pipe_parent = None
        return target

    def _roll(self, target: Node) -> Node:
        return target.children[-1]

    # -- call construction ----------------------------------------------
    def _dynamic_alias(self, target: Node, name: str) -> Node:
        """Prefix use of a runtime ``alias`` (upstream: the symbol branch of
        the AST generator applies regardless of the alias's precedence)."""
        if name == "null":
            # upstream maps the alias target "null" to the :null constant
            return self._add_terminal(target, self._constant(V.NULL))
        arity = self._arity_of(name)
        if arity != -1:
            return self._add_call(target, name, arity)
        # bound to a non-function (or unbound at all) at compile time:
        # read it as a variable, exactly like upstream's newVariable
        return self._add_terminal(target, Node("variable", 0, value=V.Word(name)))

    def _note_line(self, node: Node) -> Node:
        """Remember the source line of the item currently being processed."""
        if node.ln == 0 and 0 <= self.i < self.n:
            node.ln = getattr(self.block.data[self.i], "ln", 0) or 0
        return node

    def _add_call(self, target: Node, name: str, arity: int = -1) -> Node:
        if arity == -1:
            arity = self._arity_of(name)
        node = self._note_line(Node("call", arity, name=name))
        if node.arity != 0:
            target.add_child(node)
            return node
        # 0-arity call: evaluate immediately (in the tree sense)
        target, idx = self._add_potential_infix(target)
        target.add_child(node)
        return self._rewind(target, optimize=True)

    def _add_potential_infix(self, target: Node):
        if self.i < self.n - 1:
            nxt = self.block.data[self.i + 1]
            if self._is_infix_symbol(nxt):
                alias = DYNAMIC_INFIX.get(nxt.data) or INFIX_ALIASES[nxt.data]
                self.i += 1
                if self.arrow_blocks:
                    self.arrow_blocks[-1].append(nxt)
                return self._add_call(target, alias), self.i
        return target, self.i

    def _add_terminal(self, target: Node, node: Node) -> Node:
        target = self._rewind(target)
        target, _ = self._add_potential_infix(target)
        target.add_child(node)
        return self._rewind(target, optimize=True)

    def _add_terminals(self, target: Node, nodes: List[Node]) -> Node:
        target = self._rewind(target)
        target, _ = self._add_potential_infix(target)
        for n in nodes:
            target.add_child(n)
        return self._rewind(target, optimize=True)

    def _add_attribute(self, target: Node, val: V.Value, is_label: bool = False) -> Node:
        node = Node("attribute", 1, value=val)
        if not is_label:
            node.add_child(self._constant(V.TRUE))
        if self.pipe_parent is not None:
            self.pipe_parent.add_child_front(node)
            # A labelled attribute (`.attr:value`) has not received its value
            # yet: the non-pipe path below returns the attribute node so that
            # _roll() can absorb the value that follows. The pipe path used to
            # return pipe_parent unconditionally, which skipped that step --
            # the value was then bound as a positional argument and the
            # attribute stayed unset.
            return node if is_label else self.pipe_parent
        target.add_child(node)
        if is_label:
            return self._roll(target)
        return target

    def _add_store(self, target: Node, val: V.Label) -> Node:
        node = self._note_line(Node("store", 1, value=val))
        target.add_child(node)
        return node

    def _update_arities(self, store: Node) -> None:
        child = store.children[0] if store.children else None
        name = store.value.data
        if child is not None and child.kind == "call" and child.name in (
                "function", "method", "function.inline", "method.inline") and child.children:
            first = child.children[0]
            if first.kind == "constant":
                params = first.value
                if isinstance(params, V.Literal):
                    self.arities[name] = 1
                    self.library.user_arities[name] = 1
                elif isinstance(params, V.Block):
                    items = list(params.data)
                    for idx, item in enumerate(items):
                        if isinstance(item, V.Symbol) and item.data == "->":
                            items = items[:idx]
                            break
                    arity = len([p for p in items if not isinstance(p, V.Type)])
                    self.arities[name] = arity
                    self.library.user_arities[name] = arity
                else:
                    self._forget(name)
            else:
                self._forget(name)
        else:
            self._forget(name)

    def _forget(self, name: str) -> None:
        self.arities.pop(name, None)
        self.library.user_arities.pop(name, None)

    # -- paths -----------------------------------------------------------
    def _object_member(self, obj: V.Object, key: str):
        if key in obj.data:
            value = obj.data[key]
            if isinstance(value, V.Function):
                return value
            return value
        proto = getattr(obj, "proto", None)
        name = getattr(proto, "data", None) if proto is not None else None
        if name:
            spec = self.library.lookup_type(name)
            if spec:
                methods = spec.get("methods") or {}
                if key in methods:
                    return methods[key]
        return None

    def _check_callable_path(self, parts):
        """Upstream ``CheckCallablePath``: resolve a path against the build-time
        symbol table. Returns the Function/Method value when the whole path is
        known statically, else ``None``."""
        base = parts[0]
        if not isinstance(base, V.Word):
            return None
        if base.data in self.runtime_names:
            # an iterator parameter / ``do``-bound name: its value only exists
            # once the block runs, so the path must stay dynamic
            return None
        if self.context_this is not None and base.data == "this":
            cur = self.context_this
        else:
            cur = self.context_syms.get(base.data, MISSING)
        if cur is MISSING and len(parts) > 1:
            # a path through an object is dynamic: the receiver is a distinct
            # *value* (upstream tracks every object under its own id), so the
            # member only exists once that value does. Resolving it statically
            # would bake a method lookup into the shared tree even when the
            # name is later reused for something else.
            return None
        if cur is MISSING:
            # a builtin of that name is only a *fallback* for a bare name;
            # a path (`c\add`) must resolve through the object's prototype.
            # Upstream resolves the path base from its symbol table, where a
            # bound value always wins over the builtin.
            fn = self.library.lookup(base.data) if len(parts) == 1 else None
            cur = fn if fn is not None else MISSING
        if cur is MISSING:
            return None
        for key in parts[1:]:
            if isinstance(key, V.Block):
                # dynamically indexed path part - cannot resolve statically
                return None
            if isinstance(cur, V.Block):
                if not isinstance(key, V.Integer):
                    return None
                idx = key.data
                if idx < 0 or idx >= len(cur.data):
                    return None
                cur = cur.data[idx]
            elif isinstance(cur, V.Dictionary):
                if not isinstance(key, (V.String, V.Literal, V.Word)):
                    return None
                cur = cur.data.get(key.data, MISSING)
            elif isinstance(cur, V.Object):
                if not isinstance(key, (V.String, V.Literal, V.Word)):
                    return None
                cur = self._object_member(cur, key.data)
                if cur is None:
                    cur = MISSING
            else:
                return None
            if cur is None or cur is MISSING:
                return None
        return cur if isinstance(cur, V.Function) else None

    def _build_get_chain(self, parts, is_label=False):
        base = parts[0]
        base_name = base.data if isinstance(base, V.Word) else str(base)
        if self._arity_of(base_name) == 0:
            base_node = Node("call", 0, name=base_name)
        else:
            base_node = Node("variable", 0, value=base)

        for i in range(1, len(parts)):
            key = parts[i]
            if is_label and i == len(parts) - 1:
                new_node = Node("call", 3, name="set")
            else:
                new_node = Node("call", 2, name="get")
            new_node.add_child(base_node)
            if isinstance(key, V.Block):
                sub = Node("root", -1)
                saved = (self.i, self.n, self.block)
                self._process_block(sub, key)
                self.i, self.n, self.block = saved
                for c in sub.children:
                    new_node.add_child(c)
            else:
                new_node.add_child(self._constant(key))
            base_node = new_node
        return base_node

    def _add_callable_path(self, target: Node, parts, fn) -> Node:
        is_method = bool(getattr(fn, "is_method", False))
        kind = "invokem" if is_method else "invokef"
        # upstream: `methodInvocation = newCallNode(BuiltinCall, ar + 1)`
        # then `addChild(fn)` and (methods) `addChild(receiver)`.
        #   function -> arity ar, 1 constant + ar arguments
        #   method   -> arity ar+1, 1 constant + 1 receiver + ar arguments
        # `--` only once `ar >= limitArity`, i.e. ar >= 1 for a function and
        # ar >= 2 for a method (memory of `this` counts): a zero-argument
        # method is a *terminal* that runs on its own.
        if is_method:
            node = Node(kind, fn.arity + 2, name=fn.name)
        else:
            node = Node(kind, fn.arity + 1, name=fn.name)
        node.add_child(self._constant(fn))
        if is_method:
            node.add_child(self._build_get_chain(parts[:-1]))
        if fn.arity >= 1:
            # still needs arguments: open the call, exactly like upstream's
            # ``addChild`` + ``rollThrough`` branch
            target.add_child(node)
            return node
        return self._add_terminal(target, node)

    def _add_path(self, target: Node, val: V.Value, is_label: bool = False) -> Node:
        parts = val.data
        if not is_label:
            fn = self._check_callable_path(parts)
            if fn is not None:
                return self._add_callable_path(target, parts, fn)
        base_node = self._build_get_chain(parts, is_label=is_label)

        if is_label:
            target.add_child(base_node)
            target = self._roll(target)
            return target
        return self._add_terminal(target, base_node)

    # -- inline / arrows -------------------------------------------------
    def _add_inline(self, target: Node, val: V.Block) -> Node:
        sub = Node("root", -1)
        saved = (self.i, self.n, self.block)
        self._process_block(sub, val)
        self.i, self.n, self.block = saved
        return self._add_terminals(target, sub.children)

    def _add_arrow_block(self, target: Node, block: V.Block) -> Node:
        """``f -> a + 1`` : the next *statement* becomes an argument block.

        Arturo captures exactly one statement: the arrow block ends as soon as
        one expression has been completed at the root of the sub-block.
        """
        start = self.i + 1
        items = list(block.data[start:])
        consumed = 0
        if items:
            sub = V.Block(items)
            sub_root = Node("root", -1)
            saved = (self.block, self.n, self.i)
            consumed = self._process_block(sub_root, sub, stop_at_statement=True)
            # A path that only resolves at runtime (`c\grow`, when `c` does not
            # exist yet at compile time) compiles to a *saturated* `get`, so
            # the scan stops before its argument.  If the next item is a
            # literal, the path was a call waiting for arguments: pull them in
            # (`do -> c\grow 5` must keep the `5`).
            while (consumed < len(items)
                   and items[consumed].kind not in ("word", "label", "symbol",
                                                    "path", "pathlabel",
                                                    "attribute", "attributelabel")
                   and sub_root.children
                   and sub_root.children[-1].kind == "call"
                   and sub_root.children[-1].name == "get"):
                consumed += 1
            self.block, self.n, self.i = saved
        arrow = V.Block(items[:consumed])
        # the captured statement was only *scanned* above (to learn how much
        # of it belongs to the arrow), not compiled: `_process_block` on a
        # throw-away root does not attach a tree.  Make sure the block carries
        # no cached tree from that scan - a block handed to `do` / a method
        # must be built when it actually runs, with the symbols that exist
        # *then* (`do -> c\grow 5` where `c` is created later).
        arrow._tree_key = None
        node = self._constant(arrow)
        target = self._rewind(target)
        target, _ = self._add_potential_infix(target)
        target.add_child(node)
        target = self._rewind(target, optimize=True)
        self.i = start + consumed - 1
        return target

    def _add_thick_arrow(self, target: Node, block: V.Block) -> Node:
        """``=>`` : build an implicit-parameter block."""
        nxt = block.data[self.i + 1]
        argblock: List[V.Value] = []
        subblock: List[V.Value] = []

        if isinstance(nxt, V.Block):
            found = 0

            def replace_ampersands(items, counter):
                """Replace `&` with `_0`, `_1`, ... (upstream ast.nim).

                Nested blocks/inlines take part too - except the block of
                another `=>`, which brings its own arguments.
                """
                out = []
                idx = 0
                while idx < len(items):
                    item = items[idx]
                    if isinstance(item, V.Symbol) and item.data == "&":
                        arg = V.Word("_" + str(counter[0]))
                        argblock.append(arg)
                        out.append(arg)
                        counter[0] += 1
                    elif (isinstance(item, (V.Block, V.Inline))
                          and not (idx > 0 and isinstance(items[idx - 1], V.Symbol)
                                   and items[idx - 1].data == "=>")):
                        before = counter[0]
                        replaced = replace_ampersands(item.data, counter)
                        if counter[0] == before:
                            out.append(item)
                        else:
                            new_item = (V.Block(replaced) if isinstance(item, V.Block)
                                        else V.Inline(replaced))
                            new_item.ln = getattr(item, "ln", 0)
                            out.append(new_item)
                    else:
                        out.append(item)
                    idx += 1
                return out

            subblock = replace_ampersands(nxt.data, [0])
        else:
            subblock = [nxt]
            if isinstance(nxt, V.Word):
                arity = self._arity_of(nxt.data)
                if arity > 0:
                    for j in range(arity):
                        arg = V.Word("_" + str(j))
                        argblock.append(arg)
                        subblock.append(arg)

        if len(argblock) == 1:
            nodes = [self._constant(V.Literal(argblock[0].data)),
                     self._constant(V.Block(subblock))]
        else:
            nodes = [self._constant(V.Block(argblock)),
                     self._constant(V.Block(subblock))]

        target = self._rewind(target)
        target, _ = self._add_potential_infix(target)
        for nd in nodes:
            target.add_child(nd)
        self.i += 1
        return self._rewind(target, optimize=True)

    def _add_trailing_pipe(self, target: Node, block: V.Block) -> Node:
        """``expr | f`` : feed ``expr`` into ``f`` as its first argument."""
        if self.i < self.n - 1:
            nxt = block.data[self.i + 1]
            if isinstance(nxt, V.Word):
                arity = self._arity_of(nxt.data)
                if arity != -1:
                    self.i += 1
                    target = self._rewind(target)
                    if not target.children:
                        return target
                    to_wrap = target.children[-1]
                    new_call = Node("call", arity, name=nxt.data)
                    if to_wrap.kind == "store":
                        # `x: v | f` pipes `v` into f, then stores.
                        # The store node stays attached to its parent - its
                        # value child is *replaced* by the new call, mirroring
                        # upstream's ``replaceNode`` - and parsing continues
                        # *inside* the new call so the following arguments
                        # complete it.
                        inner = to_wrap.children[0]
                        new_call.add_child(inner)
                        to_wrap.children[0] = new_call
                        new_call.parent = to_wrap
                        self.pipe_parent = new_call
                        return self._rewind(new_call, clear_pipes=False)
                    if to_wrap.kind == "call" and to_wrap.name == "set" and to_wrap.children:
                        # `d\a: v | f` pipes `v` into f, then performs the
                        # set - upstream's ``opSet`` BuiltinCall special
                        # case (the path-label store).  The value child is
                        # *replaced* by the new call, exactly like ``store``.
                        value_idx = len(to_wrap.children) - 1
                        inner = to_wrap.children[value_idx]
                        new_call.add_child(inner)
                        to_wrap.children[value_idx] = new_call
                        new_call.parent = to_wrap
                        self.pipe_parent = new_call
                        return self._rewind(to_wrap, clear_pipes=False)
                    target.children.pop()
                    if target.kind in ("call", "store", "attribute", "invokef", "invokem"):
                        target.params -= 1
                    target.add_child(new_call)
                    new_call.add_child(to_wrap)
                    self.pipe_parent = new_call
                    return self._rewind(new_call, clear_pipes=False)
        # plain pipe symbol: keep as value
        return self._add_terminal(target, self._constant(V.Symbol("|")))

    # -- main loop -------------------------------------------------------
    def _process_block(self, root: Node, block: V.Block, stop_at_statement: bool = False) -> int:
        """Build the tree for ``block`` into ``root``.

        Returns the number of consumed items (everything, or up to the end of
        the first complete statement when ``stop_at_statement`` is set).
        """
        saved_state = (self.block, self.n, self.i)
        self.block = block
        self.n = len(block.data)
        self.i = 0
        current = root
        consumed = 0

        while self.i < self.n:
            item = block.data[self.i]
            # A suffix attribute may follow a piped call after its last
            # positional argument (for example `items | toLevel.edges`).
            # Keep the pipe target live across a chain of attributes, but once
            # the call is saturated and the next token starts another
            # expression, rewind to its parent instead of nesting the rest of
            # the block as extra call arguments.
            if (self.pipe_parent is not None
                    and current is self.pipe_parent
                    and self.pipe_parent.arity >= 0
                    and self.pipe_parent.params >= self.pipe_parent.arity
                    and not isinstance(item, (V.Attribute, V.AttributeLabel))):
                current = self._rewind(self.pipe_parent)
                self.pipe_parent = None
            if item is None:
                self.i += 1
                continue

            if isinstance(item, V.Word):
                if self.arrow_blocks:
                    self.arrow_blocks[-1].append(item)
                if item.data == "true":
                    current = self._add_terminal(current, self._constant(V.TRUE))
                elif item.data == "false":
                    current = self._add_terminal(current, self._constant(V.FALSE))
                else:
                    arity = self._arity_of(item.data)
                    if arity != -1:
                        current = self._add_call(current, item.data, arity)
                    else:
                        current = self._add_terminal(current, Node("variable", 0, value=item))

            elif isinstance(item, V.Label):
                if self.arrow_blocks:
                    self.arrow_blocks[-1].append(item)
                current = self._add_store(current, item)

            elif isinstance(item, V.Attribute):
                current = self._add_attribute(current, item)

            elif isinstance(item, V.AttributeLabel):
                current = self._add_attribute(current, item, is_label=True)

            elif isinstance(item, V.Path):
                current = self._add_path(current, item)

            elif isinstance(item, V.PathLabel):
                current = self._add_path(current, item, is_label=True)

            elif isinstance(item, V.Inline):
                current = self._add_inline(current, item)

            elif isinstance(item, V.Symbol):
                sym = item.data
                if sym == "::":
                    rest = V.Block(list(block.data[self.i + 1:]))
                    current = self._add_terminal(current, self._constant(rest))
                    self.i = self.n
                    consumed = self.n
                    break
                elif sym == "->":
                    current = self._add_arrow_block(current, block)
                elif sym == "=>":
                    current = self._add_thick_arrow(current, block)
                elif sym == "|":
                    current = self._add_trailing_pipe(current, block)
                elif sym == "!":
                    rest = V.Block(list(block.data[self.i + 1:]))
                    do_node = Node("call", 1, name="do")
                    do_node.add_child(self._constant(rest))
                    current.add_child(do_node)
                    self.i = self.n
                    consumed = self.n
                    break
                elif sym == "∅":
                    current = self._add_terminal(current, self._constant(V.NULL))
                elif sym == "-":
                    # A leading '-' has no left operand (operands complete
                    # through _add_potential_infix): it is a negation, exactly
                    # what the lexer comment promises (`-1` -> `neg 1`).
                    if self.arrow_blocks:
                        self.arrow_blocks[-1].append(item)
                    current = self._add_call(current, "neg", self._arity_of("neg"))
                else:
                    if self.arrow_blocks:
                        self.arrow_blocks[-1].append(item)
                    dynamic = DYNAMIC_INFIX.get(sym) or DYNAMIC_PREFIX.get(sym)
                    if dynamic is not None:
                        current = self._dynamic_alias(current, dynamic)
                    else:
                        alias = INFIX_ALIASES.get(sym) or PREFIX_ALIASES.get(sym)
                        if alias is not None:
                            # upstream (ast.nim, Symbol branch) resolves the
                            # alias through ``GetSym`` *once*, while the tree is
                            # being generated: a target that is a function at
                            # that moment becomes a plain call node (bound to
                            # that function), anything else becomes a variable
                            # reference.  Later rebindings do not matter - the
                            # tree already committed to one or the other, which
                            # is why `do [ array: 1 ]` does not turn an
                            # already-compiled `@[1 2]` into the value `1`.
                            target = self.context_syms.get(alias, MISSING)
                            if target is MISSING:
                                target = self.library.lookup(alias)
                            if isinstance(target, V.Function):
                                # upstream's getCallNode takes the arity of
                                # the captured function (`fn.arity`), not the
                                # TmpArities snapshot: a preceding `array: 1`
                                # in the same block does not turn a later
                                # `@[3 4]` into a variable read
                                arity = target.arity
                                if arity != -1:
                                    current = self._add_call(current, alias, arity)
                                    # upstream binds the function into the
                                    # node while the tree is generated
                                    current.bound_fn = target
                                else:
                                    # the name is a value that shadows the
                                    # builtin right now: a variable read
                                    node = Node("variable", 0, value=V.Word(alias))
                                    current = self._add_terminal(current, node)
                            else:
                                node = Node("variable", 0, value=V.Word(alias))
                                node.name = "auto"     # call it if it is a function
                                current = self._add_terminal(current, node)
                        else:
                            current = self._add_terminal(current, self._constant(item))
            else:
                if self.arrow_blocks:
                    self.arrow_blocks[-1].append(item)
                current = self._add_terminal(current, self._constant(item))

            self.i += 1
            consumed = self.i
            if stop_at_statement and current is root and root.children:
                # A statement is only finished once the nodes at the root are
                # *saturated*.  `c\grow 5` compiles to an `invokem` that is
                # still waiting for its argument, and that argument lands on
                # the (open) invokem, not on the root - so `current is root`
                # alone would stop after `c\grow` and leave `5` outside the
                # arrow block (`do -> c\grow 5` lost its argument).
                if all(child.params >= child.arity or child.arity < 0
                       for child in root.children):
                    break

        self.block, self.n, self.i = saved_state
        return consumed

    def _collect_arities(self, node: Node) -> None:
        if node.kind == "store":
            self._update_arities(node)
            # stored functions may themselves define functions (rare) - skip
            return
        for child in node.children:
            self._collect_arities(child)


# ---------------------------------------------------------------------------
# Fast paths: simple subtrees are compiled into plain Python closures
# ---------------------------------------------------------------------------
_SLOW_CALLS = {"else", "case", "when?", "do", "loop", "map", "select", "filter",
               "while", "until", "times", "return", "break", "continue", "ensure"}


def _int_div(x, y):
    if y > 0 and x >= 0:
        return x // y
    if y == 0:
        return None
    q = abs(x) // abs(y)
    return q if (x >= 0) == (y >= 0) else -q


def _int_mod(x, y):
    if y > 0 and x >= 0:
        return x % y
    if y == 0:
        return None
    r = abs(x) % abs(y)
    return r if x >= 0 else -r


def _int_pow(x, y):
    if y < 0:
        return None
    try:
        return x ** y
    except (OverflowError, MemoryError):
        return None


# integer / boolean fast operations: (x, y) -> python result, or None to fall
# back to the generic (slow) implementation
_INT_SPEC = {
    "add": lambda x, y: x + y,
    "sub": lambda x, y: x - y,
    "mul": lambda x, y: x * y,
    "div": _int_div,
    "mod": _int_mod,
    "pow": _int_pow,
    "equal?": lambda x, y: x == y,
    "notEqual?": lambda x, y: x != y,
    "less?": lambda x, y: x < y,
    "greater?": lambda x, y: x > y,
    "lessOrEqual?": lambda x, y: x <= y,
    "greaterOrEqual?": lambda x, y: x >= y,
}


#: upstream's constant-folding optimisations (``ast.nim``): when both operands
#: of an arithmetic call are constants, the call node becomes the result.
#: note `div` is Arturo's *integer* division (`div 7 2` => 3), while `//`
#: (``fdiv``) is the floating one
_FOLDABLE = {"add": operator.add, "sub": operator.sub, "mul": operator.mul,
             "div": operator.floordiv, "fdiv": operator.truediv,
             "mod": operator.mod, "pow": operator.pow}


def _fold_constant_call(node: Node) -> None:
    """``optimizeArithmeticOp``: fold ``1 + 2`` into the constant ``3``.

    Only numbers are folded (upstream folds ``{Integer,Floating}`` operands
    with the same operator semantics), and anything that raises is left
    alone - the runtime has to report the error instead.
    """
    fn = _FOLDABLE.get(node.name if node.kind == "call" else "")
    if fn is None or len(node.children) != 2:
        return
    left, right = node.children
    if left.kind != "constant" or right.kind != "constant":
        return
    lv, rv = left.value, right.value
    if lv.kind not in ("integer", "floating") or rv.kind not in ("integer", "floating"):
        return
    try:
        if node.name == "div":
            # Arturo's `/` only divides integrally while *both* sides are
            # integers: any float makes it a floating division
            if "floating" in (lv.kind, rv.kind):
                result = lv.data / rv.data
            else:
                result = lv.data // rv.data
        else:
            result = fn(lv.data, rv.data)
    except Exception:      # division by zero, overflow, ...
        return
    if isinstance(result, bool):
        return
    if isinstance(result, int):
        folded = V.Integer(result)
    elif isinstance(result, float):
        folded = V.Floating(result)
    else:
        return
    node.kind = "constant"
    node.name = ""
    node.value = folded
    node.children = []
    node.params = node.arity = 0


def _is_flagtrue(value) -> bool:
    """``isTrue`` for the condition compiler: fused comparisons yield Python
    bools, which stand for the corresponding :logical value."""
    if value.__class__ is bool:
        return value
    return V.is_true(value)


def _is_false(value) -> bool:
    """``isFalse`` for the condition compiler (see :func:`_is_flagtrue`)."""
    if value.__class__ is bool:
        return not value
    return V.is_false(value)


def _dispatch(ev, node, name, args):
    """Resolve ``name`` and run it with already-evaluated ``args``.

    Like the generic call path, a call is a fresh (scoped) evaluation context:
    an enclosing ``execUnscoped`` block must not leak its value collection into
    the blocks this call runs.  Restoring the flag here is what lets the
    compiled fast paths stay enabled inside unscoped blocks.
    """
    ctx = ev.ctx
    bound = node.bound_fn
    if bound is not None:
        # a symbol alias (`@` -> `array`) whose function was captured while
        # the tree was generated: rebinding `array` afterwards must not
        # redirect this call (upstream keeps the function in the call node)
        fn = bound
    else:
        fn = ctx.syms.get(name)
    if fn is None or not isinstance(fn, V.Function):
        # the name is bound to a plain value (`array: 1`) or not bound at all:
        # upstream looks the symbol up by name every time, so a non-function
        # never falls back to the function compiled into the tree
        fn = ev._resolve_callable(name)
        node.cache = fn
    impl = fn.impl
    unscoped = ctx.unscoped
    if unscoped:
        ctx.unscoped = False
    try:
        if impl is not None:
            if fn.arity >= 0 and len(args) < fn.arity:
                from .errormsg import not_enough_parameters

                raise not_enough_parameters(name, fn.arity)
            result = impl(ev, args)
        else:
            result = ev._call_user(fn, args, name)
    finally:
        if unscoped:
            ctx.unscoped = unscoped
    if result is not V.VOID:
        ctx.last_pushed = result
    return result



# ---------------------------------------------------------------------------
# Fast paths, level 2: expression subtrees compiled into real Python source
# ---------------------------------------------------------------------------
# The closures below are a hand-rolled compiler: every node becomes a Python
# function call.  For numeric code that is dominated by call overhead, so hot
# expression trees are translated into a single generated Python function
# instead - one function entry per statement, with integer arithmetic inlined
# and no intermediate boxing.
class _Uncompilable(Exception):
    pass


_INT_OPS = {"add": "+", "sub": "-", "mul": "*", "shl": "<<", "shr": ">>"}
_CMP_OPS = {"equal?": "==", "notEqual?": "!=", "less?": "<", "greater?": ">",
            "lessOrEqual?": "<=", "greaterOrEqual?": ">="}
_HELPER_OPS = {"div": "_int_div", "mod": "_int_mod", "pow": "_int_pow"}
_UNARY_OPS = {"inc": 1, "dec": -1}
_FUSABLE = set(_INT_OPS) | set(_CMP_OPS) | set(_HELPER_OPS)
# control flow that only needs its arguments passed through unchanged
_COMPILABLE_SLOW = {"if", "unless", "switch", "switch?"}
_CONST_FROZEN = ("string", "block", "inline", "dictionary", "object")


def _is_leaf(node) -> bool:
    return node.kind == "constant" or node.kind == "variable"


def _can_fuse(node) -> bool:
    """Can ``node`` be evaluated as a single unboxed Python integer?

    Comparisons are *not* fusable: their result is a Logical, so using them
    inside an arithmetic expression would silently turn Arturo's
    type-ordered comparison into a Python bool.
    """
    kind = node.kind
    if kind == "constant":
        return type(node.value) is V.Integer
    if kind == "variable":
        return True
    if kind != "call":
        return False
    children = node.children
    if node.name == "size":
        return len(children) == 1 and children[0].kind == "variable"
    if node.name == "get":
        return (len(children) == 2 and children[0].kind == "variable"
                and _is_leaf(children[1]) and _can_fuse(children[1]))
    if node.name in _UNARY_OPS:
        return len(children) == 1 and _can_fuse(children[0])
    if node.name not in _INT_OPS and node.name not in _HELPER_OPS:
        return False
    if len(children) != 2:
        return False
    if children[0].kind == "attribute" or children[1].kind == "attribute":
        return False
    if node.name in _HELPER_OPS and not _is_leaf(children[1]):
        # the guard (``y != 0``) has to be cheap enough to duplicate
        return False
    return _can_fuse(children[0]) and _can_fuse(children[1])


def _call_count(node, limit=2) -> int:
    """Number of call nodes in the subtree, saturating at ``limit``."""
    total = 1 if node.kind == "call" else 0
    for child in node.children:
        if total >= limit:
            return total
        total += _call_count(child, limit)
    return total


class _Compiler:
    """Generates the body of a Python function evaluating one AST subtree."""

    def __init__(self, prebound=None, trees=None):
        self.prebound = prebound or {}
        self.trees = trees
        self.hoist = False
        self.hoisted: List[tuple] = []
        self.lines: List[str] = []
        self.counter = 0
        self.leaf_counter = 0
        self.leaf_order: List[tuple] = []
        self.leaf_locals: dict = {}
        self.consts: List[V.Value] = []
        self.nodes: List[Node] = []
        self.depth = 1
        # emit VM-stack pushes for statement values (used by the while/until
        # plan - the reference VM shares one stack between loop body and
        # enclosing code); iterator plans keep this off
        self.push_stack = False

    # -- emission helpers -------------------------------------------------
    def emit(self, text: str) -> None:
        self.lines.append("    " * self.depth + text)

    def open(self, text: str) -> None:
        self.emit(text)
        self.depth += 1

    def close(self) -> None:
        self.depth -= 1

    def tmp(self) -> str:
        self.counter += 1
        return "t%d" % self.counter

    def const(self, value) -> str:
        self.consts.append(value)
        return "_c[%d]" % (len(self.consts) - 1)

    def node_ref(self, node) -> str:
        self.nodes.append(node)
        return "_n[%d]" % (len(self.nodes) - 1)

    # -- fused integer expressions ---------------------------------------
    def fused(self, node, guards) -> str:
        kind = node.kind
        if kind == "constant":
            return repr(node.value.data)
        if kind == "variable":
            symbol = node.value.data
            pre = self.prebound.get(symbol)
            if pre is not None and pre[1] == "int":
                return pre[0]           # already an unboxed Python int
            local = self.leaf(symbol, "Int")
            return local + ".data"
        name = node.name
        if name == "size" and len(node.children) == 1 \
                and node.children[0].kind == "variable":
            local = self.leaf(node.children[0].value.data, "Seq")
            return "len(%s.data)" % local
        if name == "get":
            container = self.leaf(node.children[0].value.data, "Block")
            index = self.fused(node.children[1], guards)
            guards.append("0 <= %s < len(%s.data)" % (index, container))
            guards.append("type(%s.data[%s]) is Int" % (container, index))
            return "%s.data[%s].data" % (container, index)
        if name in _UNARY_OPS:
            operand = self.fused(node.children[0], guards)
            return "(%s %s 1)" % (operand, "+" if _UNARY_OPS[name] > 0 else "-")
        left = self.fused(node.children[0], guards)
        right = self.fused(node.children[1], guards)
        if name in _INT_OPS:
            return "(%s %s %s)" % (left, _INT_OPS[name], right)
        if name in _HELPER_OPS:
            helper = _HELPER_OPS[name]
            if name == "pow":
                guards.append("%s >= 0" % right)
            else:
                guards.append("%s != 0" % right)
            return "%s(%s, %s)" % (helper, left, right)
        return "(%s %s %s)" % (left, _CMP_OPS[name], right)

    def emit_leaf_decls(self) -> None:
        if self.hoist:
            self.hoisted.extend(self.leaf_order)
            return
        for local, symbol, _expected in self.leaf_order:
            if symbol is None:  # pre-bound local
                continue
            self.emit("%s = syms.get(%r)" % (local, symbol))
            self.open("if %s is None:" % local)
            self.emit("%s = ctx.get(%r)" % (local, symbol))
            self.close()

    def leaf(self, symbol: str, expected: str) -> str:
        """Local holding ``symbol``, checked to be of type ``expected``."""
        pre = self.prebound.get(symbol)
        if pre is not None:
            local, known = pre
            if known is expected:
                return local
            if local not in self.leaf_locals:
                self.leaf_locals[local] = local
                self.leaf_order.append((local, None, expected))
            return local
        local = self.leaf_locals.get(symbol)
        if local is None:
            local = "s%d" % self.leaf_counter
            self.leaf_counter += 1
            self.leaf_locals[symbol] = local
            self.leaf_order.append((local, symbol, expected))
        return local

    def guard(self, guards) -> str:
        hoisted = {local for local, symbol, _ in self.hoisted
                   if symbol is not None} if self.hoist else ()
        parts = []
        for local, _symbol, expected in self.leaf_order:
            if local in hoisted:
                parts.append("ok_%s" % local)
            else:
                test = _TYPE_TEST.get(expected)
                parts.append(test.format(local) if test
                             else "type(%s) is %s" % (local, expected))
        parts.extend(guards)
        return " and ".join(parts) if parts else "True"

    # -- values -----------------------------------------------------------
    def value(self, node) -> str:
        kind = node.kind
        if kind == "constant":
            return self.const(node.value)
        if kind == "variable":
            symbol = node.value.data
            pre = self.prebound.get(symbol)
            if pre is not None:
                if pre[1] == "int":
                    return "Int(%s)" % pre[0]      # box the unboxed index
                return pre[0]
            target = self.tmp()
            self.emit("%s = syms.get(%r)" % (target, symbol))
            self.open("if %s is None:" % target)
            self.emit("%s = ctx.get(%r)" % (target, symbol))
            self.close()
            return target
        if kind == "store":
            return self.store(node)
        if kind == "call":
            return self.call(node)
        raise _Uncompilable(kind)

    def store(self, node) -> str:
        if len(node.children) != 1 or node.children[0].kind == "attribute":
            raise _Uncompilable("store")
        value = self.value(node.children[0])
        target = self.tmp()
        self.emit("%s = %s" % (target, value))
        self.open("if %s is not VOID:" % target)
        self.open("if getattr(%s, 'frozen', False) and %s.kind in _CONST_FROZEN:"
                  % (target, target))
        self.emit("%s = _copy_value(%s)" % (target, target))
        self.close()
        self.emit("ctx.set(%r, %s)" % (node.value.data, target))
        self.close()
        return target

    _INPLACE_BINOP = {"add": "+", "sub": "-", "mul": "*"}

    def try_inplace_binop(self, node, target) -> bool:
        """``add|sub|mul 'a <int-expression>``: in-place update of a ticked symbol.

        These builtins write the result back through a ticked first operand
        (``add 'a 1`` is the same as ``a: a + 1``), exactly like ``inc 'a``.
        Covers the tee-identical integer fast cases of add/sub/mul/shl/shr
        (via ``_INT_OPS``) and div/mod/pow (via ``_HELPER_OPS``; the helper
        returning ``None`` falls back to the generic call, which then raises
        Arithmetic Error for a zero divisor exactly like before).
        The semantics are unchanged: a missing symbol still raises Name Error
        (from ``ctx.get``), a non-integer value keeps the old generic path
        (Floating, quantity, etc.), and ``ctx.set`` keeps the frame-undo
        record required by in-function scope rollback.
        """
        name = node.name
        children = node.children
        if len(children) != 2 or self.hoist:
            return False
        left = children[0]
        if left.kind != "constant":
            return False
        value = left.value
        if type(value) is not V.Literal:
            return False
        symbol = value.data
        if not _can_fuse(children[1]):
            return False
        self.leaf_order = []
        self.leaf_locals = {}
        guards: List[str] = []
        right = self.fused(children[1], guards)
        local = self.leaf(symbol, "Int")
        self.emit_leaf_decls()
        lhs = "%s.data" % local

        def _finish(value_expr):
            self.emit("%s = %s" % (target, value_expr))
            self.emit("ctx.set(%r, %s)" % (symbol, target))
            self.emit("ctx.last_pushed = %s" % target)

        self.open("if %s:" % self.guard(guards))
        if name in _INT_OPS:
            _finish("Int(%s %s %s)" % (lhs, _INT_OPS[name], right))
        else:
            raw = self.tmp()
            helper = _HELPER_OPS[name]
            self.emit("%s = %s(%s, %s)" % (raw, helper, lhs, right))
            self.open("if %s is None:" % raw)
            self.generic_call(node, target)
            self.close()
            self.open("else:")
            _finish("Int(%s)" % raw)
            self.close()
        self.close()
        self.open("else:")
        self.generic_call(node, target)
        self.close()
        return True

    def try_inplace_neg(self, node, target) -> bool:
        """``neg 'a``: in-place negate of a ticked integer symbol.

        ``neg <expr>`` is fused as a plain integer read; a ticked operand is
        written back through the usual ``ctx.set`` writeback path.  Anything
        non-integer keeps the generic call.
        """
        children = node.children
        if len(children) != 1 or self.hoist:
            return False
        first = children[0]
        self.leaf_order = []
        self.leaf_locals = {}
        if first.kind == "constant" and type(first.value) is V.Literal:
            symbol = first.value.data
            local = self.leaf(symbol, "Int")
            self.emit_leaf_decls()
            self.open("if type(%s) is Int:" % local)
            self.emit("%s = Int(-%s.data)" % (target, local))
            self.emit("ctx.set(%r, %s)" % (symbol, target))
            self.emit("ctx.last_pushed = %s" % target)
            self.close()
            self.open("else:")
            self.generic_call(node, target)
            self.close()
            return True
        if not _can_fuse(first):
            return False
        guards = []
        operand = self.fused(first, guards)
        self.emit_leaf_decls()
        self.open("if %s:" % self.guard(guards))
        self.emit("%s = Int(-%s)" % (target, operand))
        self.close()
        self.open("else:")
        self.generic_call(node, target)
        self.close()
        return True

    def try_incdec_store(self, node, target) -> bool:
        """``inc 'a`` / ``dec 'a`` on a ticked symbol, inlined.

        Emits the same thing the builtin produces through ``inplace`` and
        ``ctx.set``: read the symbol once, require :integer, store the
        incremented value back (keeping the frame-undo record ``ctx.set``
        writes).  Anything else - a non-literal target, a non-integer value,
        a hoisting context - falls back to the generic call, i.e. the exact
        behavior before this fast path existed.
        """
        name = node.name
        children = node.children
        if len(children) != 1 or self.hoist:
            return False
        child = children[0]
        if child.kind != "constant":
            return False
        value = child.value
        if type(value) is not V.Literal:
            return False
        symbol = value.data
        self.leaf_order = []
        self.leaf_locals = {}
        local = self.leaf(symbol, "Int")
        self.emit_leaf_decls()
        delta = "+" if name == "inc" else "-"
        self.open("if type(%s) is Int:" % local)
        self.emit("%s = Int(%s.data %s 1)" % (target, local, delta))
        self.emit("ctx.set(%r, %s)" % (symbol, target))
        self.emit("ctx.last_pushed = %s" % target)
        self.close()
        self.open("else:")
        self.generic_call(node, target)
        self.close()
        return True

    def _modpow(self, node, guards):
        """Rewrite ``mod(pow(b, n), m)`` (also ``inc``/``add`` of a power).

        ``(k + b ** n) % m`` only needs ``b ** n % m``: modular reduction is a
        ring homomorphism, so raising to a power *with* the modulus computes
        the same residue while keeping the intermediate numbers small.  The
        rewrite is guarded on non-negative integers, so it can never change a
        result - it just avoids building gigantic intermediates.
        """
        left = node.children[0]
        addend = 0
        power = left
        if left.kind == "call":
            if left.name == "inc" and len(left.children) == 1:
                addend, power = 1, left.children[0]
            elif left.name == "add" and len(left.children) == 2:
                first, second = left.children
                if first.kind == "constant" and type(first.value) is V.Integer:
                    addend, power = first.value.data, second
                elif second.kind == "constant" and type(second.value) is V.Integer:
                    addend, power = second.value.data, first
        if power.kind != "call" or power.name != "pow" or len(power.children) != 2:
            return None
        if addend < 0:
            return None
        base, exponent = power.children
        if not (_can_fuse(base) and _can_fuse(exponent)):
            return None
        return base, exponent, addend

    def try_modpow(self, node, target) -> bool:
        parts = self._modpow(node, None)
        if parts is None:
            return False
        base, exponent, addend = parts
        modulus = node.children[1]
        if not _can_fuse(modulus):
            return False
        self.leaf_order = []
        self.leaf_locals = {}
        guards: List[str] = []
        # right-to-left evaluation order, like every other argument
        mod_expr = self.fused(modulus, guards)
        base_expr = self.fused(base, guards)
        exp_expr = self.fused(exponent, guards)
        self.emit_leaf_decls()
        reduced = "pow(%s, %s, %s)" % (base_expr, exp_expr, mod_expr)
        if addend:
            reduced = "((%d + %s) %% %s)" % (addend, reduced, mod_expr)
        guards.extend(["%s >= 0" % base_expr, "%s >= 0" % exp_expr,
                       "%s > 0" % mod_expr])
        self.open("if %s:" % self.guard(guards))
        self.emit("%s = Int(%s)" % (target, reduced))
        self.close()
        self.open("else:")
        self.generic_call(node, target)
        self.close()
        return True

    def condition(self, node, test: str = "_is_true") -> str:
        """Emit ``node`` so that its truth value is a plain Python bool.

        ``test`` names the helper used on the value the expression yields.
        ``_is_true`` is upstream's general "not false and not null" test that
        ``if``/``while`` use; the iterator predicates pass the strict
        logical-flag helpers instead (``select``/``some?``: ``_is_flagtrue``,
        ``filter``/``every?``: ``_is_false``), because upstream's
        ``isTrue``/``isFalse`` only ever look at a :logical value's flags -
        ``select [1 2] 'x -> x`` therefore keeps nothing.
        """
        if (node.kind == "constant" and type(node.value) is V.Block
                and self.trees is not None):
            # a block condition is *evaluated*, not tested as a value
            inner = self.trees(node.value)
            if len(inner.children) == 1:
                return self.condition(inner.children[0], test)
            raise _Uncompilable("block condition")
        if (node.kind == "call" and node.name in _CMP_OPS and len(node.children) == 2
                and _can_fuse(node.children[0]) and _can_fuse(node.children[1])):
            self.leaf_order = []
            self.leaf_locals = {}
            guards: List[str] = []
            right = self.fused(node.children[1], guards)
            left = self.fused(node.children[0], guards)
            self.emit_leaf_decls()
            result = self.tmp()
            self.open("if %s:" % self.guard(guards))
            self.emit("%s = %s %s %s" % (result, left, _CMP_OPS[node.name], right))
            if test != "_is_true":
                # a comparison is a :logical value; the strict flag tests
                # must still be applied to it (`every? ... 'x -> x = 5`
                # looks at isFalse of the comparison, not at Python truth)
                self.emit("%s = %s(%s)" % (result, test, result))
            self.close()
            self.open("else:")
            value = self.value(node)
            self.emit("%s = %s(%s)" % (result, test, value))
            self.close()
            return result
        value = self.value(node)
        result = self.tmp()
        self.emit("%s = %s(%s)" % (result, test, value))
        return result

    def statement(self, node) -> str:
        """Compile one statement of an inlined block; returns its value."""
        if node.kind == "call":
            name = node.name
            if name in _SLOW_CALLS and name not in _COMPILABLE_SLOW:
                self.control(name, node)
                return ""
            if name == "if":
                target = self.try_inline_if(node)
                if target is not None:
                    return target  # inner statements already pushed
        expr = self.value(node)
        if self.push_stack and expr:
            self.emit("_stmt_push(ev, %s, %s)" % (expr, self.node_ref(node)))
        return expr

    def control(self, name: str, node) -> None:
        """Compile ``return``/``break``/``continue`` into the matching signal."""
        if name == "return":
            if node.children:
                tmp = self.tmp()
                self.emit("%s = %s" % (tmp, self.value(node.children[0])))
                self.emit("_stack_push(ev, %s)" % tmp)
                self.emit("raise _ReturnSignal(%s)" % tmp)
            else:
                self.emit("raise _ReturnSignal(NULL)")
        elif name == "break":
            self.emit("raise _BreakSignal()")
        elif name == "continue":
            self.emit("raise _ContinueSignal()")
        else:
            raise _Uncompilable(name)

    def try_inline_if(self, node):
        """Inline ``if condition -> body`` (a straight jump, no dispatch)."""
        children = node.children
        if len(children) != 2 or self.trees is None:
            return None
        body = children[1]
        if body.kind != "constant" or type(body.value) is not V.Block:
            return None
        try:
            tree = self.trees(body.value)
            save_lines, save_depth = self.lines, self.depth
            self.lines = []
            self.depth = 0
            try:
                values = [self.statement(stmt) for stmt in tree.children]
            except _Uncompilable:
                self.lines = save_lines
                self.depth = save_depth
                return None
            inner, self.lines = self.lines, save_lines
            self.depth = save_depth
        except _Uncompilable:
            return None
        try:
            test = self.condition(children[0])
        except _Uncompilable:
            return None
        target = self.tmp()
        self.emit("%s = VOID" % target)
        self.open("if %s:" % test)
        pad = "    " * self.depth
        self.lines.extend(pad + line for line in inner)
        if values and values[-1]:
            self.emit("%s = %s" % (target, values[-1]))
        self.close()
        return target

    def try_convert(self, node, target) -> bool:
        """``to :integer`` / ``to :string`` without a builtin lookup."""
        children = node.children
        if len(children) != 2 or children[0].kind != "constant":
            return False
        kind = children[0].value
        if type(kind) is not V.Type:
            return False
        helper = _CONVERT_FAST.get(kind.data)
        if helper is None:
            return False
        for child in children:
            if child.kind == "attribute":
                return False
        value = self.value(children[1])
        raw = self.tmp()
        self.emit("%s = %s(ev, %s)" % (raw, helper[0], value))
        self.open("if %s is None:" % raw)
        self.generic_call(node, target)
        self.close()
        self.open("else:")
        self.emit("%s = %s(%s)" % (target, helper[1], raw))
        self.close()
        return True

    def call(self, node) -> str:
        children = node.children
        name = node.name
        if name == "if":
            target = self.try_inline_if(node)
            if target is not None:
                return target
        if name in _SLOW_CALLS and name not in _COMPILABLE_SLOW:
            raise _Uncompilable(name)
        target = self.tmp()
        if name in _UNARY_OPS:
            if self.try_incdec_store(node, target):
                return target
        if name in _INT_OPS or name in _HELPER_OPS:
            if self.try_inplace_binop(node, target):
                return target
        if name == "neg":
            if self.try_inplace_neg(node, target):
                return target
        for child in children:
            if child.kind == "attribute":
                # attributes reach the builtin through the attribute stack, so
                # a call that has any is never fused - only dispatched
                self.generic_call(node, target)
                return target
        if name == "to" and self.try_convert(node, target):
            return target
        if name == "mod" and len(children) == 2:
            if self.try_modpow(node, target):
                return target
        if name in _CMP_OPS and len(children) == 2 and \
                _can_fuse(children[0]) and _can_fuse(children[1]):
            self.leaf_order = []
            self.leaf_locals = {}
            guards: List[str] = []
            # arguments are evaluated right-to-left, so are the leaves
            right = self.fused(children[1], guards)
            left = self.fused(children[0], guards)
            expr = "(%s %s %s)" % (left, _CMP_OPS[name], right)
            self.emit_leaf_decls()
            self.open("if %s:" % self.guard(guards))
            self.emit("%s = TRUE if %s else FALSE" % (target, expr))
            self.close()
            self.open("else:")
            self.generic_call(node, target)
            self.close()
            return target
        if name in _INT_OPS and len(children) == 2 and _can_fuse(node):
            self.leaf_order = []
            self.leaf_locals = {}
            guards = []
            expr = self.fused(node, guards)
            self.emit_leaf_decls()
            self.open("if %s:" % self.guard(guards))
            self.emit("%s = Int(%s)" % (target, expr))
            self.close()
            self.open("else:")
            self.generic_call(node, target)
            self.close()
            return target
        self.generic_call(node, target)
        return target

    def attribute(self, node) -> None:
        """Push ``.attr:value`` onto the attribute stack."""
        self.emit("ctx.push_attr(%r, %s)"
                  % (node.value.data, self.value(node.children[0])))

    def generic_call(self, node, target) -> None:
        name = node.name
        ref = "%s, %r" % (self.node_ref(node), name)
        args = []
        has_attr = False
        for child in reversed(node.children):
            if child.kind == "attribute":
                has_attr = True
                self.attribute(child)
                continue
            args.append(self.value(child))
        if not args:
            self.emit("%s = _dispatch(ev, %s, [])" % (target, ref))
            return
        if len(args) == 1:
            self.emit("%s = _dispatch(ev, %s, [] if %s is VOID else [%s])"
                      % (target, ref, args[0], args[0]))
            return
        # ``args`` is in evaluation (right-to-left) order; ``ordered`` is in
        # declaration order, which is what every call ultimately receives.
        first, second = args[0], args[1]
        ordered = args[::-1]
        self.open("if %s is VOID or %s is VOID:" % (first, second))
        self.emit("%s = _dispatch(ev, %s, _order_args(%s))"
                  % (target, ref, ", ".join(args)))
        self.close()
        if len(args) == 2 and name in _INT_SPEC and not has_attr:
            left, right = ordered[0], ordered[1]
            self.open("elif type(%s) is Int and type(%s) is Int:" % (left, right))
            lhs = "%s.data" % left
            rhs = "%s.data" % right
            if name in _INT_OPS:
                self.emit("%s = Int(%s %s %s)" % (target, lhs, _INT_OPS[name], rhs))
            elif name in _CMP_OPS:
                self.emit("%s = TRUE if %s %s %s else FALSE"
                          % (target, lhs, _CMP_OPS[name], rhs))
            else:
                # the helper signals "not applicable" by returning None, so
                # keep its result instead of calling it twice (that doubles
                # the cost of e.g. big-integer exponentiation)
                helper = _HELPER_OPS[name]
                raw = self.tmp()
                self.emit("%s = %s(%s, %s)" % (raw, helper, lhs, rhs))
                self.open("if %s is None:" % raw)
                self.emit("%s = _dispatch(ev, %s, [%s, %s])"
                          % (target, ref, left, right))
                self.close()
                self.open("else:")
                self.emit("%s = Int(%s)" % (target, raw))
                self.close()
            self.close()
        self.open("else:")
        self.emit("%s = _dispatch(ev, %s, [%s])"
                  % (target, ref, ", ".join(ordered)))
        self.close()


def _to_int_fast(ev, value):
    """``to :integer`` for the common cases (``None`` => use the builtin)."""
    if ev.ctx.attrs:
        return None
    kind = value.kind
    if kind == "integer":
        return value.data
    if kind == "string":
        text = value.data
        if text.isdigit():
            return int(text) if len(text) < 19 else None
        text = text.strip()
        if len(text) > 15:
            return None
        try:
            if text[:2].lower() == "0x":
                return int(text, 16)
            if "." in text or "e" in text.lower():
                return int(float(text))
            return int(text)
        except ValueError:
            return None
    return None


def _to_str_fast(ev, value):
    """``to :string`` for the common cases (``None`` => use the builtin)."""
    if ev.ctx.attrs:
        return None
    kind = value.kind
    if kind == "string":
        return value.data
    if kind == "integer":
        return str(value.data)
    if kind == "char":
        return value.data
    return None


_CONVERT_FAST = {"integer": ("_to_int_fast", "Int"),
                 "string": ("_to_str_fast", "String")}


def _break_signal():
    from .evaluator import BreakSignal
    return BreakSignal


def _continue_signal():
    from .evaluator import ContinueSignal
    return ContinueSignal


def _return_signal():
    from .evaluator import ReturnSignal
    return ReturnSignal


_BreakSignal = _break_signal()
_ContinueSignal = _continue_signal()
_ReturnSignal = _return_signal()

_UNCACHED = object()


def _fully_fused(node) -> bool:
    if node.kind == "call" and node.name in _CMP_OPS and len(node.children) == 2:
        return _can_fuse(node.children[0]) and _can_fuse(node.children[1])
    return _can_fuse(node)


# guard snippets for leaves whose type is a union
_TYPE_TEST = {
    "Seq": "(type({0}) is Block or type({0}) is String or type({0}) is Inline)",
}

_PURE_CALLS = frozenset(_INT_OPS) | frozenset(_CMP_OPS) | frozenset(_UNARY_OPS) \
    | frozenset(_HELPER_OPS)


def _pure(node, trees=None) -> bool:
    """Can this statement run without observing or mutating the symbol table?

    Such statements only combine values that are read once, so their free
    variables may be hoisted out of the loop.  Blocks, stores and any other
    call (a user function could touch globals, or evaluate a closure that
    rebinds the loop parameter) disqualify a statement.
    """
    kind = node.kind
    if kind == "constant":
        return type(node.value) is not V.Block and type(node.value) is not V.Inline
    if kind == "variable":
        return True
    if kind != "call":
        return False
    name = node.name
    children = node.children
    if name == "if":
        if not children or not _pure(children[0], trees):
            return False
        body = children[1] if len(children) > 1 else None
        if body is None:
            return True
        if body.kind == "constant" and type(body.value) is V.Block:
            if trees is None:
                return False
            try:
                inner = trees(body.value)
            except Exception:  # pragma: no cover - defensive
                return False
            return all(_pure(stmt, trees) for stmt in inner.children)
        return False
    if name in ("return", "break", "continue"):
        return all(_pure(child, trees) for child in children)
    if children:
        first = children[0]
        # a ticked first operand can be an in-place writeback target for the
        # mutating builtins (``add 'a 1`` == ``a: a + 1``) - never hoistable
        if first.kind == "constant" \
                and type(first.value) in (V.Literal, V.PathLiteral):
            return False
    if name not in _PURE_CALLS and name != "get":
        return False
    return all(_pure(child, trees) for child in children)


def _has_control_flow(node) -> bool:
    """Does the subtree contain ``break``/``continue``/``return``?"""
    if node.kind == "call" and node.name in _SLOW_CALLS \
            and node.name not in _COMPILABLE_SLOW:
        return True
    for child in node.children:
        if _has_control_flow(child):
            return True
    return False


def _loop_limit() -> None:
    from .evaluator import ArturoError

    raise ArturoError("Value Error", "loop limit exceeded")


def _stack_push(ev, value):
    """Box raw scalars and push them on the shared VM value stack."""
    if isinstance(value, bool):
        value = V.Logical(value)
    elif isinstance(value, int):
        value = V.Integer(value)
    elif isinstance(value, float):
        value = V.Floating(value)
    elif isinstance(value, str):
        value = V.String(value)
    if value is None or value is V.VOID:
        return
    ev.ctx.value_stack.append(value)
    ev.ctx.last_pushed = value


def _stmt_push(ev, value, node):
    """Push a statement value on the VM value stack.

    The compiled loops/plans reproduce what ``_exec_root`` does for
    statements: only statements that are not stores, not control special
    forms and not calls to user functions push their value.  Raw Python
    scalars produced by fused integer expressions are boxed back into
    interpreter values first.
    """
    if isinstance(value, bool) or isinstance(value, int) or isinstance(value, float) or isinstance(value, str):
        pass  # boxing happens inside _stack_push
    elif value is None or value is V.VOID:
        return
    kind = node.kind
    if kind == "store" or (kind == "call" and node.name == "let"):
        return
    if kind == "call":
        from .evaluator import _CONTROL_NO_PUSH

        name = node.name
        if name in _CONTROL_NO_PUSH:
            return
        fn = ev.ctx.syms.get(name)
        if isinstance(fn, V.Function) and fn.impl is None:
            return
    elif kind in ("invokef", "invokem"):
        return
    _stack_push(ev, value)


def _codegen_while(cond_nodes, body_nodes, until: bool, trees=None):
    """Compile a whole ``while``/``until`` statement into one function."""
    if not cond_nodes or not body_nodes:
        return None
    compiler = _Compiler(trees=trees)
    try:
        compiler.depth = 2
        # condition statements contribute no stack values (reference-verified:
        # `while [false] []` leaves the stack untouched)
        if len(cond_nodes) == 1:
            test = compiler.condition(cond_nodes[0])
        else:
            for node in cond_nodes[:-1]:
                compiler.statement(node)
            test = compiler.condition(cond_nodes[-1])
        cond_lines = compiler.lines

        compiler.push_stack = True
        compiler.lines = []
        compiler.depth = 3
        values = [compiler.statement(node) for node in body_nodes]
        body_lines = compiler.lines
    except _Uncompilable:
        return None
    tail = []
    if values and values[-1]:
        tail.append("            last = %s" % values[-1])
    guard = ("        if %s: break" if until else "        if not %s: break") % test
    body_run = (
        "        n += 1\n"
        "        if n > 5000000:\n"
        "            _loop_limit()\n"
        "        try:\n"
        + "\n".join(body_lines) + "\n"
        + ("\n".join(tail) + "\n" if tail else "")
        + "        except _BreakSignal:\n"
        "            break\n"
        "        except _ContinueSignal:\n"
        + ("            pass\n" if until else "            continue\n")
    )
    head = (
        "def _loop(ev, _c=_c, _n=_n):\n"
        "    ctx = ev.ctx\n"
        "    syms = ctx.syms\n"
        "    last = NULL\n"
        "    n = 0\n"
        "    while True:\n"
    )
    if until:
        source = head + body_run + "\n".join(cond_lines) + "\n" + guard + "\n    return last\n"
    else:
        source = head + "\n".join(cond_lines) + "\n" + guard + "\n" + body_run \
            + "    return last\n"
    namespace = _namespace(compiler)
    try:
        exec(compile(source, "<arturo-fastloop>", "exec"), namespace)
    except SyntaxError:  # pragma: no cover - defensive
        return None
    return namespace["_loop"]


def while_plan(cond_tree, body_tree, until: bool, trees=None):
    """Cached compiled ``while``/``until`` for these two block trees."""
    if cond_tree is None or body_tree is None:
        return None
    meta = cond_tree.meta
    if meta is None:
        meta = cond_tree.meta = {}
    key = ("while", id(body_tree), until)
    plan = meta.get(key, _UNCACHED)
    if plan is _UNCACHED:
        plan = _codegen_while(cond_tree.children, body_tree.children, until, trees)
        meta[key] = plan
    return plan


def _namespace(compiler) -> dict:
    """Globals shared by every generated function."""
    return {
        "Int": V.Integer, "String": V.String, "Block": V.Block,
        "Inline": V.Inline,
        "TRUE": V.TRUE, "FALSE": V.FALSE, "VOID": V.VOID, "NULL": V.NULL,
        "_dispatch": _dispatch, "_order_args": _order_args,
        "_int_div": _int_div, "_int_mod": _int_mod, "_int_pow": _int_pow,
        "_copy_value": V.copy_value, "_CONST_FROZEN": _CONST_FROZEN,
        "_is_true": V.is_true, "_is_flagtrue": _is_flagtrue,
        "_is_false": _is_false,
        "_BreakSignal": _BreakSignal,
        "_ContinueSignal": _ContinueSignal, "_ReturnSignal": _ReturnSignal,
        "_to_int_fast": _to_int_fast, "_to_str_fast": _to_str_fast,
        "_loop_limit": _loop_limit, "_stmt_push": _stmt_push,
        "_stack_push": _stack_push,
        "_c": tuple(compiler.consts), "_n": compiler.nodes,
    }


def _codegen_iterator(nodes, mode: str, param: str, wrap_int: bool,
                      index_name: str = None, trees=None):
    """Compile a whole ``select``/``map``/``filter``/``loop`` into one function.

    The generic loop pays a Python call, a boxing operation and a truth test
    per item.  This emits the loop, the parameter binding and the statements as
    one straight-line function, so numeric predicates never build an
    intermediate value at all.
    """
    if not nodes:
        return None
    for node in nodes:
        if node.kind == "call" and node.name in _SLOW_CALLS \
                and node.name not in _COMPILABLE_SLOW:
            return None
    prebound = {param: ("it", "int" if wrap_int else None)}
    if index_name is not None:
        prebound[index_name] = ("ipos", "int")
    compiler = _Compiler(prebound=prebound, trees=trees)
    compiler.depth = 3
    # hoisting reads the free variables *before* the loop, which is only safe
    # while nothing in the body can write to them
    compiler.hoist = all(_pure(node, trees) for node in nodes)
    try:
        if mode in ("loop", "map"):
            value = ""
            for node in nodes:
                result = compiler.statement(node)
                if result:
                    value = result
            if not value:
                value = "VOID"
            compiler.emit(("last = %s" if mode == "loop" else "append(%s)") % value)
        elif mode in ("every", "some"):
            for node in nodes[:-1]:
                compiler.statement(node)
            # upstream: `some?` succeeds on IsTrue, `every?` fails on IsFalse
            test = compiler.condition(nodes[-1],
                                      "_is_flagtrue" if mode == "some" else "_is_false")
            compiler.emit("if %s:" % test)
            compiler.depth += 1
            # plain Python bools: the caller wraps them in a Logical value
            compiler.emit("return %s" % ("True" if mode == "some" else "False"))
            compiler.depth -= 1
        else:
            for node in nodes[:-1]:
                compiler.statement(node)
            # upstream: `select` keeps IsTrue, `filter` keeps IsFalse
            test = compiler.condition(nodes[-1],
                                      "_is_flagtrue" if mode == "select" else "_is_false")
            compiler.emit("if %s:" % test)
            compiler.depth += 1
            compiler.emit("append(it)")
            compiler.depth -= 1
    except _Uncompilable:
        return None

    prelude = []
    for local, symbol, expected in compiler.hoisted:
        if symbol is None:
            continue
        prelude.append("    %s = syms.get(%r)" % (local, symbol))
        prelude.append("    if %s is None:" % local)
        prelude.append("        %s = ctx.get(%r)" % (local, symbol))
        prelude.append("    ok_%s = type(%s) is %s" % (local, local, expected))
    bind = ["        it = raw"]
    if index_name is not None:
        bind.append("        ipos = pos")
        bind.append("        pos += 1")
        if not compiler.hoist:
            bind.append("        syms[%r] = Int(ipos)" % index_name)
    if not compiler.hoist:
        bind.append("        syms[%r] = %s" % (param, "Int(it)" if wrap_int else "it"))
    body = "\n".join(compiler.lines)
    source = (
        "def _iter(ev, seq, _c=_c, _n=_n):\n"
        "    ctx = ev.ctx\n"
        "    syms = ctx.syms\n"
        + ("    last = NULL\n" if mode == "loop" else
           "" if mode in ("every", "some") else
           "    out = []\n    append = out.append\n")
        + ("    pos = 0\n" if index_name is not None else "")
        + "\n".join(prelude) + ("\n" if prelude else "")
        + "    for raw in seq:\n"
        + "\n".join(bind) + "\n"
        "        try:\n"
        + body + "\n"
        "        except _BreakSignal:\n"
        "            break\n"
        "        except _ContinueSignal:\n"
        "            continue\n"
        + ("    return last\n" if mode == "loop" else
           "    return %s\n" % ("True" if mode == "every" else "False")
           if mode in ("every", "some") else
           ("    return [Int(v) for v in out]\n"
            if wrap_int and mode in ("select", "filter") else "    return out\n"))
    )
    namespace = _namespace(compiler)
    try:
        exec(compile(source, "<arturo-fastloop>", "exec"), namespace)
    except SyntaxError:  # pragma: no cover - defensive
        return None
    return namespace["_iter"]


def iterator_plan(tree: Node, mode: str, param: str, wrap_int: bool,
                  index_name: str = None, trees=None):
    """Cached compiled loop for ``tree``, or ``None`` when unavailable."""
    meta = tree.meta
    if meta is None:
        meta = tree.meta = {}
    key = (mode, param, wrap_int, index_name)
    plan = meta.get(key, _UNCACHED)
    if plan is _UNCACHED:
        plan = _codegen_iterator(tree.children, mode, param, wrap_int,
                                 index_name, trees) if tree.children else None
        meta[key] = plan
    return plan


def _codegen(node):
    """Compile ``node`` into a Python function, or return ``None``."""
    if node.kind not in ("call", "store", "variable"):
        return None
    if _call_count(node) < 2:
        return None
    compiler = _Compiler()
    try:
        result = compiler.value(node)
    except _Uncompilable:
        return None
    except (AttributeError, IndexError):  # pragma: no cover - defensive
        return None
    compiler.emit("return %s" % result)
    source = "def _fast(ev, _c=_c, _n=_n):\n    ctx = ev.ctx\n    syms = ctx.syms\n" \
             + "\n".join(compiler.lines) + "\n"
    namespace = _namespace(compiler)
    try:
        exec(compile(source, "<arturo-fastpath>", "exec"), namespace)
    except SyntaxError:  # pragma: no cover - defensive
        return None
    return namespace["_fast"]


def _order_args(*args):
    """Reproduce the evaluator's argument order for VOID-filtered calls."""
    args = [a for a in args if a is not V.VOID]
    if len(args) > 1:
        args = args[::-1]
    return list(args)


def _compile_node(node) -> None:
    """Attach a compiled closure to simple nodes (no attributes/pipes)."""
    fast = _codegen(node)
    if fast is not None:
        node.fast = fast
        return
    for child in node.children:
        _compile_node(child)
    kind = node.kind
    if kind == "constant":
        value = node.value
        node.fast = lambda ev, _v=value: _v
        return
    if kind == "variable":
        name = node.value.data

        def _var(ev, _name=name):
            value = ev.ctx.syms.get(_name)
            if value is None:
                return ev.ctx.get(_name)
            return value

        node.fast = _var
        return
    if kind == "call":
        if node.name in _SLOW_CALLS:
            return
        parts = []
        for child in node.children:
            if child.fast is None:
                return
            parts.append(child.fast)
        name = node.name

        if len(parts) == 2 and name in _INT_SPEC:
            spec = _INT_SPEC[name]

            def _spec(ev, _p0=parts[0], _p1=parts[1], _spec=spec, _name=name,
                      _node=node):
                if ev.ctx.syms.get(_name) is None and _node.alias_target is None:
                    a = _p0(ev)
                    b = _p1(ev)
                    if a is V.VOID or b is V.VOID:
                        return _dispatch(ev, _node, _name,
                                         [x for x in (a, b) if x is not V.VOID])
                    if type(a) is V.Integer and type(b) is V.Integer:
                        x = a.data
                        y = b.data
                        out = _spec(x, y)
                        if out is not None:
                            if out.__class__ is bool:
                                return V.Logical(out)
                            return V.Integer(out)
                    return _dispatch(ev, _node, _name, [a, b])
                return _dispatch(ev, _node, _name, [_p0(ev), _p1(ev)])

            node.fast = _spec
            return

        def _call(ev, _parts=parts, _name=name, _node=node):
            args = [part(ev) for part in reversed(_parts)]
            if any(a is V.VOID for a in args):
                args = [a for a in args if a is not V.VOID]
            if len(args) > 1:
                args.reverse()
            return _dispatch(ev, _node, _name, args)

        node.fast = _call
        return
    if kind == "store":
        if len(node.children) != 1:
            return
        child = node.children[-1]
        if child.fast is None:
            return
        name = node.value.data
        thaw_kinds = ("string", "block", "inline", "dictionary", "object")

        def _store(ev, _child=child.fast, _name=name, _kinds=thaw_kinds):
            value = _child(ev)
            if value is V.VOID:
                return value
            if getattr(value, "frozen", False) and value.kind in _kinds:
                value = V.copy_value(value, deep=False)
            ev.ctx.set(_name, value)
            return value

        node.fast = _store
        return


def build(block: V.Block, library, syms=None, ctx=None) -> Node:
    return AstBuilder(library, syms, ctx).build(block)

"""
evaluator.py - Arturo's tree-walking evaluator.

Semantics implemented here mirror Arturo's VM:

* nodes are evaluated **post-order** and children are visited in *reverse*
  order (this is why argument side effects happen right-to-left);
* ``call`` nodes resolve a symbol and invoke it with the evaluated children;
* ``attribute`` nodes push on the *attribute stack*, which builtins pop with
  ``ctx.popAttr("name")``;
* blocks are plain values - they only run when something calls
  :meth:`Evaluator.do_block` (``do``, ``if``, iterators, ...);
* user functions get their own scope frame; plain blocks do **not**;
* ``break``/``continue``/``return`` are implemented with signals.

Errors are raised as :class:`ArturoError`, which ``try``/``try?`` turn into
``:error`` values.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from . import values as V


# ---------------------------------------------------------------------------
# Signals
# ---------------------------------------------------------------------------
class ArturoError(Exception):
    """A runtime error that `try` can turn into an :error value."""

    def __init__(self, kind: str, message: str, data: Optional[dict] = None):
        super().__init__(f"{kind}: {message}")
        self.kind = kind
        self.message = message
        self.data = data or {}
        #: source line the error is attributed to (filled in by the evaluator)
        self.line = 0
        #: optional "Hint: ..." paragraph shown by the CLI report
        self.hint = ""

    def to_value(self) -> V.Error:
        from . import values as _V
        from .builtins.numbers import errorkind_for

        d = {
            "kind": errorkind_for(self.kind),
            "message": V.String(self.message),
        }
        for k, val in self.data.items():
            d[k] = val if isinstance(val, V.Value) else V.String(str(val))
        return V.Error(d)


class ReturnSignal(Exception):
    def __init__(self, value: V.Value):
        self.value = value


class BreakSignal(Exception):
    pass


class ContinueSignal(Exception):
    pass


MISSING = object()

# Control special forms: their bodies leave values on the value stack, the
# control opcode itself leaves nothing (verified against the reference
# binary).  Used by the statement-level push rule in ``eval_node``.
_CONTROL_NO_PUSH = {
    "if", "else", "when", "when?", "case", "switch", "switch?", "do",
    "while", "until", "loop", "times", "each", "unless", "unless?",
    "break", "continue", "return",
    # ``set`` is the lowering of a path-label store (``this\name: value``
    # builds a ``set`` call); like ``store`` it must not leave a value on
    # the stack, otherwise values leak into ``@[ ... ]`` collectors
    "set",
}


# ---------------------------------------------------------------------------
# Context
# ---------------------------------------------------------------------------
class Context:
    """Symbol table + attribute stack + scope frames."""

    def __init__(self, library, out=None):
        self.library = library
        self.syms: Dict[str, V.Value] = {}
        self.frames: List[Dict[str, Any]] = []
        self.attrs: Dict[str, V.Value] = {}
        self.out = out
        self.evaluator: Optional["Evaluator"] = None
        self.this_obj: Optional[V.Value] = None
        #: names bound only at run time (iterator parameters, loop counters);
        #: the AST translator must keep paths rooted at them dynamic instead of
        #: resolving them statically (upstream: the symbol is absent)
        self.runtime_names: set = set()
        #: iterator parameters that are provisionally bound while their body
        #: is being translated (cleared right after, see `_prepare_action`)
        self.build_params: set = set()
        #: builtins that some cached tree resolved as a *variable* because a
        #: plain value shadowed them at build time.  Rebinding any of them has
        #: to invalidate those trees, otherwise `do [ array: 1 ]` would leave
        #: `@[...]` compiled as a call on `array`.
        self.shadowed: set = set()
        self.shadow_version = 0
        self.path = ["<script>"]
        self.last_pushed: Optional[V.Value] = None
        self.prev_pushed: Optional[V.Value] = None
        self.error_kind = "Script Error"
        self.trace: List[str] = []
        # set by the call-resolution paths ("builtin" | "user" | None) so the
        # statement-level push rule can leave user/control calls off the stack
        # stack of value collectors: ``@[ loop ... ]`` gathers every value the
        # enclosed loops push (see ``Evaluator.emit``)
        self.collectors: List[List[V.Value]] = []
        # Values left by top-level statements model Arturo's VM value stack.
        # Nested block execution truncates back to its entry depth on return.
        self.value_stack: List[V.Value] = []
        # per-frame flag: ``.inline`` functions run in the caller's scope, so
        # assignments must not be rolled back when the frame is popped
        self.inline_frames: List[bool] = []
        # ``True`` while a block is being executed "unscoped" (Arturo's
        # ``execUnscoped``): every statement leaves its value on the stack, so
        # an enclosing ``@[...]`` block can harvest them
        self.unscoped = False
        # when set, statements evaluated under it leave nothing on the value
        # stack (used for loop/if conditions - the reference VM evaluates a
        # condition without emitting its value)
        self.no_push = False
        # mirrors upstream's VerbosePackager VM flag (see __VerbosePackager);
        # pyart has no package manager, so nothing consumes it yet
        self.verbose_packager = False
        self.emitted = False
        self.standalone = True
        self.depth = 0
        self.cwd = None

    # -- symbols ---------------------------------------------------------
    def get(self, name: str) -> V.Value:
        v = self.syms.get(name, MISSING)
        if v is not MISSING:
            return v
        if name == "this":
            if self.this_obj is not None:
                return self.this_obj
            raise ArturoError("Name Error", "Identifier not found: this")
        fn = self.library.lookup(name)
        if fn is not None:
            return fn
        const = self.library.constant(name)
        if const is not None:
            return const
        from .errormsg import similar, symbol_not_found

        # upstream suggests the three closest symbols (and does not suggest
        # anything for `this`, which is not a real symbol)
        alternatives = similar(name, list(self.syms.keys()) + list(self.library.names()))
        raise symbol_not_found(name, alternatives)

    def has(self, name: str) -> bool:
        return (name in self.syms or self.library.lookup(name) is not None
                or self.library.constant(name) is not None)

    def set(self, name: str, value: V.Value) -> None:
        if self.shadowed and name in self.shadowed:
            self.shadow_version += 1
        if self.frames and not self.inline_frames[-1]:  # fast path below
            frame = self.frames[-1]
            if name not in frame:
                frame[name] = self.syms.get(name, MISSING)
        self.syms[name] = value

    def declare(self, name: str, value: V.Value) -> None:
        self.set(name, value)

    def unset(self, name: str) -> None:
        if name in self.syms:
            del self.syms[name]

    # -- scopes ----------------------------------------------------------
    def push_frame(self, initial: Optional[Dict[str, V.Value]] = None,
                   inline: bool = False) -> Dict[str, Any]:
        frame: Dict[str, Any] = {}
        self.frames.append(frame)
        self.inline_frames.append(inline)
        if initial:
            for k, v in initial.items():
                self.set(k, v)
        return frame

    def pop_frame(self) -> None:
        self.inline_frames.pop()
        frame = self.frames.pop()
        for name, previous in frame.items():
            if previous is MISSING:
                self.syms.pop(name, None)
            else:
                self.syms[name] = previous

    # -- attributes ------------------------------------------------------
    def push_attr(self, name: str, value: V.Value) -> None:
        # upstream keeps attributes in a *table* keyed by name (pushing the
        # same attribute twice overwrites it), not a stack - mimic that
        self.attrs[name] = value

    def pop_attr(self, name: str, default=MISSING):
        return self.attrs.pop(name, default)

    def has_attr(self, name: str) -> bool:
        return name in self.attrs

    def peek_attr(self, name: str, default=None):
        return self.attrs.get(name, default)

    def clear_attrs(self) -> Dict[str, V.Value]:
        a = self.attrs
        self.attrs = {}
        return a


# ---------------------------------------------------------------------------
# Evaluator
# ---------------------------------------------------------------------------
class Evaluator:
    def __init__(self, ctx: Context):
        self.ctx = ctx
        ctx.evaluator = self
        #: source line of the statement being evaluated; a fast path runs the
        #: tree *after* walking `_exec_root`, so the deepest node that set this
        #: is the one that raised
        self.line = 0
        self._ast_cache: Dict[int, Any] = {}
        self._ast_lib_version = 0
        # objects whose prototype defines a ``string`` method print through it
        # (upstream's ToStringM magic); values.py can't reach the interpreter
        # on its own, so install the hook here
        V.set_object_print_hook(self._object_print_hook)

    # -- public API ------------------------------------------------------
    def _object_print_hook(self, v):
        """values.py hook: string form of an object with a prototype
        ``string`` method (upstream calls it via ToStringM). Returns None
        to fall back to the default ``[k:v ...]`` rendering."""
        from .builtins import spec_for_object

        spec = spec_for_object(self.ctx, v)
        meth = (spec or {}).get("methods", {}).get("string") if spec else None
        inst = v.data.get("string") if isinstance(getattr(v, "data", None), dict) else None
        if isinstance(inst, V.Function):
            meth = inst
        if not isinstance(meth, V.Function):
            return None
        prev_this = self.ctx.this_obj
        self.ctx.this_obj = v
        try:
            res = self.call(meth, [], name="string")
        finally:
            self.ctx.this_obj = prev_this
        if res.kind == "string":
            return res.data
        if res.kind != "object":
            # if ``string`` returned an Object, upstream prints the default
            return V.to_string(res)
        return None

    def eval_node(self, node) -> V.Value:
        if node.ln:
            self.line = node.ln
        kind = node.kind
        if kind == "constant":
            return node.value
        if kind == "variable":
            name = node.value.data
            value = self.ctx.get(name)
            if node.name == "auto":
                # an alias (`@` -> `array`) whose target may be rebound: the
                # value is a call to the function while `array` still names
                # one, and the plain value once it has been shadowed
                if isinstance(value, V.Function):
                    return self.call(value, [], name)
                return value
            return value
        if kind == "store":
            fast = node.fast
            if fast is not None:
                return fast(self)
            value = self._eval_children_first(node)
            if value is V.VOID:
                return value
            # values are mutable references in Arturo: a value coming from a
            # (frozen) source literal is detached when bound to a variable, so
            # in-place updates are visible through every alias of it
            if getattr(value, "frozen", False) and value.kind in (
                    "string", "block", "inline", "dictionary", "object"):
                value = V.copy_value(value, deep=False)
            self.ctx.set(node.value.data, value)
            return value
        if kind == "attribute":
            value = self._eval_children_first(node)
            self.ctx.push_attr(node.value.data, value)
            return V.NULL
        if kind == "call":
            fast = node.fast
            if fast is not None:
                result = fast(self)
                if result is not None:
                    return result
            return self._eval_call(node)
        if kind == "invokef" or kind == "invokem":
            return self._eval_invoke(node)
        if kind == "root":
            captured = node.captured
            if captured is not None:
                # upstream lowers `with [words][body]` to plain store
                # instructions prepended to the block, so evaluating the
                # block re-stores the captured words in the *ambient* scope
                # (rolling back with the ambient function frame, if any) -
                # not in a private frame
                for name, value in captured.items():
                    self.ctx.set(name, value)
            return self._exec_root(node)
        raise ArturoError("VM Error", f"Unknown node kind: {kind}")

    def _statement_is_user_or_control(self, child) -> bool:
        """Whether a statement must not push its value on the VM stack.

        Mirrors the opcode model: only the values produced inside the called
        blocks are left on the stack, never the call node itself.  True for
        calls to user functions (resolved through the symbol table, exactly
        like the call dispatcher does) and for calls to the built-in control
        special forms (whose bodies leave their own values behind).
        """
        kind = child.kind
        if kind in ("invokef", "invokem"):
            return True
        if kind != "call":
            return False
        name = getattr(child, "name", None) or ""
        if name in _CONTROL_NO_PUSH:
            return True
        fn = self.ctx.syms.get(name)
        return isinstance(fn, V.Function) and fn.impl is None

    def _exec_root(self, node) -> V.Value:
        result: V.Value = V.VOID
        for child in node.children:
            if child.ln:
                self.line = child.ln
            fast = child.fast
            value = fast(self) if fast is not None else self.eval_node(child)
            if value is None:
                value = self.eval_node(child)
            if value is not V.VOID:
                # assignment statements push nothing (upstream's store
                # opcode leaves the stack untouched); this keeps
                # interpolation like `~"|a: 1|"` empty.  Calls to user
                # functions and to control special forms push nothing
                # either - opcode model: only the values produced inside
                # the called blocks are left behind (reference-verified).
                is_store = child.kind == "store" or (
                    child.kind == "call" and getattr(child, "name", None) == "let")
                is_call = self._statement_is_user_or_control(child)
                result = value
                if not is_store and not is_call and not self.ctx.no_push:
                    self.ctx.last_pushed = value
                    self.ctx.value_stack.append(value)
        return result

    def _eval_invoke(self, node):
        """Invoke a function (``invokef``) or method (``invokem``) that the
        compiler resolved statically (upstream's ``opInvokeF``/``opInvokeM``).
        Methods receive their receiver as ``this``; the compiled tree embeds
        the callable as first child and (for methods) the receiver path as
        second child - everything after that is an argument."""
        ctx = self.ctx
        ctx.prev_pushed = ctx.last_pushed
        fn = node.children[0].value
        args: List[V.Value] = []
        for child in reversed(node.children[1:]):
            value = self.eval_node(child)
            if child.kind == "attribute":
                continue
            if value is V.VOID:
                continue
            args.append(value)
        args.reverse()
        saved_unscoped = ctx.unscoped
        if saved_unscoped:
            ctx.unscoped = False
        if node.kind == "invokem":
            this_obj, args = args[0], args[1:]
            prev_this = ctx.this_obj
            ctx.this_obj = this_obj
            try:
                result = self.call(fn, args, fn.name)
            finally:
                ctx.this_obj = prev_this
        else:
            result = self.call(fn, args, fn.name)
        if saved_unscoped:
            ctx.unscoped = saved_unscoped
        if result is not V.VOID:
            ctx.last_pushed = result
        return result

    def _eval_children_first(self, node) -> V.Value:
        result: V.Value = V.NULL
        for child in reversed(node.children):
            result = self.eval_node(child)
        return result

    def _eval_call(self, node):
        ctx = self.ctx
        # `else` needs the value the previous statement pushed
        ctx.prev_pushed = ctx.last_pushed
        args: List[V.Value] = []
        # children are evaluated right-to-left
        for child in reversed(node.children):
            value = self.eval_node(child)
            if child.kind == "attribute":
                continue
            if value is V.VOID:
                continue
            args.append(value)
        args.reverse()

        name = node.name
        fn = ctx.syms.get(name)
        if fn is None or not isinstance(fn, V.Function):
            fn = node.cache
            if fn is None:
                fn = self._resolve_callable(name)
                node.cache = fn
        # a call starts a fresh (scoped) evaluation context: value collection
        # only applies to the statement level of an unscoped block
        saved_unscoped = ctx.unscoped
        if saved_unscoped:
            ctx.unscoped = False
        impl = fn.impl
        if impl is not None:
            if fn.arity >= 0 and len(args) < fn.arity:
                from .errormsg import not_enough_parameters

                raise not_enough_parameters(name, fn.arity)
            result = impl(self, args)
        else:
            result = self._call_user(fn, args, name)
        if saved_unscoped:
            ctx.unscoped = saved_unscoped
        if result is not V.VOID:
            self.ctx.last_pushed = result
        return result

    def _resolve_callable(self, name: str) -> V.Function:
        fn = self.ctx.syms.get(name, MISSING)
        if fn is MISSING:
            fn = self.ctx.library.lookup(name)
        if fn is MISSING or not isinstance(fn, V.Function):
            from .errormsg import similar, symbol_not_found

            alternatives = similar(name, list(self.ctx.syms.keys())
                                   + list(self.ctx.library.names()))
            raise symbol_not_found(name, alternatives)
        return fn

    def _trace_suffix(self) -> str:
        if not self.ctx.trace:
            return ""
        return "\n  in: " + " <- ".join(reversed(self.ctx.trace[-8:]))

    # -- calling ---------------------------------------------------------
    def call(self, fn: V.Function, args: List[V.Value], name: str = "") -> V.Value:
        self.ctx.trace.append(name or fn.name)
        try:
            if fn.is_builtin:
                return self._call_builtin(fn, args)
            return self._call_user(fn, args, name or fn.name)
        finally:
            self.ctx.trace.pop()

    def _call_builtin(self, fn: V.Function, args: List[V.Value]) -> V.Value:
        if len(args) != fn.arity:
            from .errormsg import not_enough_parameters

            err = not_enough_parameters(fn.name, fn.arity)
            err.message += self._trace_suffix()
            raise err
        self.ctx.current_fn = fn.name
        self.ctx.depth += 1
        if self.ctx.depth > 2000:
            self.ctx.depth -= 1
            raise ArturoError("Stack Error", "Stack limit exceeded")
        try:
            return fn.impl(self, args)
        except ArturoError:
            raise
        except (BreakSignal, ContinueSignal, ReturnSignal):
            raise
        except RecursionError:
            raise ArturoError("Stack Error", "Stack limit exceeded")
        except ZeroDivisionError:
            raise ArturoError("Arithmetic Error", "Division by zero")
        except ValueError as exc:
            raise ArturoError("Value Error", str(exc))
        finally:
            self.ctx.depth -= 1

    def _call_user(self, fn: V.Function, args: List[V.Value], name: str) -> V.Value:
        plan = fn._fast_plan
        if plan is None and not fn._fast_plan_done:
            plan = fn._fast_plan = _fast_call_plan(fn)
            fn._fast_plan_done = True
        if plan is not None and len(args) == fn.arity:
            return self._call_user_fast(fn, args, plan)
        if len(args) != fn.arity:
            from .errormsg import not_enough_parameters

            raise not_enough_parameters(name, fn.arity)
        param_types = {} if getattr(fn, "_all_any", False) \
            else getattr(fn, "param_types", {})
        for param, arg in zip(fn.params, args):
            pname = param_name(param)
            expected = param_types.get(pname, ())
            if not expected or "any" in expected:
                continue
            actual = arg.kind
            if isinstance(arg, V.Object) and isinstance(arg.proto, V.Type):
                actual = arg.proto.data
            if not any(actual == t for t in expected):
                raise ArturoError("Assertion Failed", "Assertion failed")
        if fn.memoize:
            key = tuple(V.value_key(a) for a in args)
            if not hasattr(fn, "_memo"):
                fn._memo = {}
            if len(fn._memo) > 200_000:
                fn._memo.clear()
            if key in fn._memo:
                return fn._memo[key]

        self.ctx.depth += 1
        if self.ctx.depth > 12000:
            self.ctx.depth -= 1
            raise ArturoError("Stack Error", "Stack limit exceeded")

        params = [p for p in fn.params if not isinstance(p, V.Type)]
        self.ctx.push_frame(inline=fn.inline)
        if fn.inline:
            # only the parameters themselves are scoped
            frame = self.ctx.frames[-1]
            for param in params:
                name = param_name(param)
                frame.setdefault(name, self.ctx.syms.get(name, MISSING))

        prev_this = self.ctx.this_obj
        try:
            for key, value in getattr(fn, "imports", {}).items():
                self.ctx.set(key, value)
            for param, arg in zip(params, args):
                self.ctx.set(param_name(param), arg)
            try:
                result = self.do_block(fn.body, scoped=False)
            except ReturnSignal as ret:
                result = ret.value
        finally:
            # ``.export:[x]`` - hand variables back to the caller's scope
            exported = {}
            names = getattr(fn, "exports", None)
            if names is not None:
                items = names.data if isinstance(names, V.Block) else [names]
                for item in items:
                    key = item.data if isinstance(item, (V.Literal, V.Word)) else V.to_string(item)
                    if key in self.ctx.syms:
                        exported[key] = self.ctx.syms[key]
            self.ctx.this_obj = prev_this
            self.ctx.pop_frame()
            for key, value in exported.items():
                self.ctx.set(key, value)
            self.ctx.depth -= 1

        if fn.memoize:
            fn._memo[key] = result
        return result

    def _call_user_fast(self, fn: V.Function, args: List[V.Value],
                        names: List[str]) -> V.Value:
        """Ordinary user function: bind parameters into a compact frame.

        The generic path re-derives the parameter names, filters type
        constraints, walks imports/exports and updates the symbol table one
        parameter at a time.  For a plain function none of that can apply, so
        the frame can be built directly.
        """
        ctx = self.ctx
        depth = ctx.depth + 1
        if depth > 12000:
            raise ArturoError("Stack Error", "Stack limit exceeded")
        ctx.depth = depth
        syms = ctx.syms
        frame = {}
        bound = []
        get = syms.get
        for index, param in enumerate(names):
            previous = get(param, MISSING)
            if previous is not MISSING and param not in frame:
                frame[param] = previous
            elif previous is MISSING:
                # remember names that did not exist: they have to be dropped
                # again when the call returns, not left behind in the caller
                bound.append(param)
            syms[param] = args[index]
        ctx.frames.append(frame)
        ctx.inline_frames.append(False)
        try:
            result = self.do_block(fn.body)
        except ReturnSignal as ret:
            result = ret.value
        finally:
            ctx.frames.pop()
            ctx.inline_frames.pop()
            for param, previous in frame.items():
                if previous is MISSING:
                    syms.pop(param, None)
                else:
                    syms[param] = previous
            for param in bound:
                if param not in frame:
                    syms.pop(param, None)
            ctx.depth = depth - 1
        return result

    # -- blocks ----------------------------------------------------------
    # -- value collection (for ``@[ ... ]``) -----------------------------
    def emit(self, value: V.Value) -> None:
        """Push a value into the active collector (inline block or none)."""
        if self.ctx.collectors:
            self.ctx.collectors[-1].append(value)

    def collect_block(self, block: V.Block) -> List[V.Value]:
        # The reference VM evaluates an unscoped block with pushes going on
        # the shared stack and then *sweeps* everything the block pushed
        # into the collection.  Mirror that literally: run the block, then
        # move the stack delta into the result (this also captures values
        # pushed inside callees, compiled loop plans included).
        items: List[V.Value] = []
        self.ctx.collectors.append(items)
        depth = len(self.ctx.value_stack)
        try:
            self.do_block_unscoped(block)
        finally:
            stack = self.ctx.value_stack
            items.extend(stack[depth:])
            del stack[depth:]
            self.ctx.collectors.pop()
        return items

    @property
    def ast_module(self):
        """The ``ast`` module, imported lazily (it imports us back)."""
        module = self.__dict__.get("_ast_module")
        if module is None:
            from . import ast as module
            self.__dict__["_ast_module"] = module
        return module

    def do_block_unscoped(self, block: V.Value) -> V.Value:
        """Evaluate a block the way Arturo's ``execUnscoped`` does: statements
        leave their values behind instead of discarding them."""
        saved = self.ctx.unscoped
        self.ctx.unscoped = True
        try:
            return self.do_block(block)
        finally:
            self.ctx.unscoped = saved

    def do_block(self, block: V.Value, scoped: bool = False) -> V.Value:
        """Evaluate a block (or inline) in the current scope."""
        if not isinstance(block, V.Block):
            if block is None:
                return V.NULL
            return block
        tree = self._tree_for(block)
        if scoped:
            self.ctx.push_frame()
            try:
                return self.eval_node(tree)
            finally:
                self.ctx.pop_frame()
        return self.eval_node(tree)

    def do_block_scoped(self, block: V.Value) -> V.Value:
        """Evaluate a block with a fresh scope (used by `function.inline` etc.)"""
        return self.do_block(block, scoped=True)

    def _tree_for(self, block: V.Block):
        data = block.data
        library = self.ctx.library
        # Everything that can change how the block is parsed has to be part of
        # the key: the items themselves (identity *and* in-place mutation
        # counter), the library, the user arity table and the runtime infix
        # aliases.  Otherwise a redefinition of a function (or of an operator)
        # silently reuses the tree built with the old arities.
        ast_module = self.__dict__.get("_ast_module")
        if ast_module is None:
            ast_module = self.ast_module
        key = (data, len(data), getattr(data, "version", None),
               library._version, library.user_arities.version,
               ast_module.DYNAMIC_INFIX.version,
               ast_module.DYNAMIC_PREFIX.version,
               frozenset(self.ctx.runtime_names) if self.ctx.runtime_names else frozenset(),
               frozenset(self.ctx.build_params) if self.ctx.build_params else frozenset(),
               self.ctx.shadow_version)
        if getattr(block, "_tree_key", None) == key:
            return block._tree
        builder = ast_module.AstBuilder(library, self.ctx.syms, self.ctx)
        tree = builder.build(block)
        if builder.shadowed:
            # remember which builtins this tree treats as plain values, so a
            # later rebinding can invalidate it
            self.ctx.shadowed |= builder.shadowed
        # a `with` closure evaluates with its captured words pre-stored in the
        # ambient scope (upstream lowers them to store instructions prepended
        # to the block) - recording them on the tree makes every evaluation
        # path (do_block, print of a block, _eval_collect, collectors) apply
        # the same environment
        tree.captured = getattr(block, "captured", None)
        block._tree = tree
        block._tree_key = key
        return tree

    # -- helpers for builtins -------------------------------------------
    def eval_value(self, v: V.Value) -> V.Value:
        """Evaluate a single value (block => run it, other => itself)."""
        if isinstance(v, V.Block):
            return self.do_block(v)
        return v

    def inplace_target(self, arg: V.Value):
        """Resolve a Literal/PathLiteral to (getter, setter) for in-place ops."""
        ctx = self.ctx
        if isinstance(arg, V.Literal):
            name = arg.data
            return (lambda: ctx.get(name), lambda v: ctx.set(name, v))
        if isinstance(arg, V.PathLiteral):
            parts = arg.data
            root = parts[0].data
            base = lambda: ctx.get(root)

            def getter():
                cur = ctx.get(root)
                for key in parts[1:]:
                    cur = _get_path(self, cur, key)
                return cur

            def setter(value):
                if len(parts) == 1:
                    ctx.set(root, value)
                    return
                container = ctx.get(root)
                for key in parts[1:-1]:
                    container = _get_path(self, container, key)
                _set_path(self, container, parts[-1], value)

            return getter, setter
        raise ArturoError("Value Error", "Given value is not a literal")


def _fast_call_plan(fn: V.Function):
    """Parameter names for the compact call path, or ``None`` if unsupported."""
    if fn.inline or fn.memoize or fn.impl is not None:
        return None
    if getattr(fn, "exports", None) is not None:
        return None
    param_types = getattr(fn, "param_types", None)
    # functions whose parameters are all untyped ("any") take the compact
    # path too - typed parameters must be checked one at a time
    if param_types and not getattr(fn, "_all_any", False):
        return None
    if getattr(fn, "imports", None):
        return None
    if not isinstance(fn.body, V.Block):
        return None
    names = []
    for param in fn.params:
        if isinstance(param, V.Type):
            return None
        if not isinstance(param, (V.Word, V.Literal)):
            return None
        names.append(param.data)
    return names


def param_name(param: V.Value) -> str:
    if isinstance(param, V.Word):
        return param.data
    if isinstance(param, V.Literal):
        return param.data
    return str(param)


def _get_path(ev: "Evaluator", container: V.Value, key: V.Value) -> V.Value:
    from .builtins import collections as BC

    return BC.get_value(ev, container, key)


def _set_path(ev: "Evaluator", container: V.Value, key: V.Value, value: V.Value) -> None:
    from .builtins import collections as BC

    BC.set_value(ev, container, key, value)

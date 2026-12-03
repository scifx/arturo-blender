"""
collections.py - blocks, dictionaries, ranges and the operations on them.
"""
from __future__ import annotations

import random as _random
import re as _re
from typing import List

from .. import values as V
from ..py import pymeta, pyword
from ..evaluator import ArturoError, MISSING
from . import *
from . import (VOID, attr, attr_present, attr_true, collection_size, compare,
               fail, impl, inplace, is_num, num_result, range_items, range_values, seq_of,
               to_int, to_number)
from .numbers import _pred


# Upstream's `MagicMethod` enum (vm/values/types.nim): a method whose name is
# one of these is registered as a *magic* method on the prototype, and only
# those get invoked implicitly. A plain zero-arg method is not.
MAGIC_GET = "get"

# ---------------------------------------------------------------------------
# Access helpers (used by the evaluator for `a\b` paths)
# ---------------------------------------------------------------------------
def get_value(ev, container: V.Value, key: V.Value, sort_key: bool = False) -> V.Value:
    """``get``/``x\k`` semantics.

    ``sort_key`` is used by ``sort.by``: sorting has to survive items that
    lack the key (upstream's ``sortedByKey`` fetches the value once and
    compares whatever came back), so a missing field yields null instead of
    raising.
    """
    if isinstance(key, V.Char):
        key = V.String(key.data)
    if isinstance(key, (V.Literal, V.Word)):
        name = key.data
    elif isinstance(key, V.String):
        name = key.data
    else:
        name = None

    k = container.kind
    if k == "environment":
        # live view of the process environment: missing keys yield :null
        # (upstream behaviour), never a Key Error
        if name is None:
            name = V.to_string(key)
        try:
            return container.data[name]
        except KeyError:
            return V.Null()
    if k == "store":
        from .databases import save_store, store_loaded

        if name is None:
            name = V.to_string(key)
        store_loaded(container, ev)
        if name in container.data:
            value = container.data[name]
            # a value that can be changed in place (``d\inner\k: 2``) has to
            # be saved again - just in case (upstream ``getStoreKey``)
            if value.kind in ("block", "dictionary", "string", "binary", "object"):
                container.pending = True
            return value
        raise ArturoError("Key Error", f"Key not found: {name}")
    if k in ("dictionary", "object"):
        if name is None:
            name = V.to_string(key)
        if name in container.data:
            return container.data[name]
        if sort_key:
            return V.NULL
        if k == "object":
            proto = getattr(container, "proto", None)
            proto_name = getattr(proto, "data", None)
            if proto_name:
                spec = ev.ctx.library.lookup_type(proto_name) or {}
                methods = spec.get("methods") or {}
                # Upstream `get` on an Object never auto-invokes a method: it
                # returns the member itself. The only invocation is the type's
                # own `get` magic method (`x.magic.fetch(GetM)`), which handles
                # keys that do not exist as plain fields:
                #     define :person [get: method [what][ ... ]]
                # A plain zero-arg method is therefore NOT called by `a\speak`
                # - that needs `a: to :animal []!` or `do -> a\speak`.
                if ev is not None and name not in container.data:
                    magic = methods.get(MAGIC_GET)
                    if magic is not None and getattr(magic, "is_method", False):
                        prev = ev.ctx.this_obj
                        ev.ctx.this_obj = container
                        try:
                            return ev.call(magic, [key], MAGIC_GET)
                        finally:
                            ev.ctx.this_obj = prev
                method = methods.get(name)
                if method is not None:
                    return method
        from ..errormsg import key_not_found_with_suggestions

        raise key_not_found_with_suggestions(name, container)
    if k in ("block", "inline"):
        if key.kind == "range":
            data = container.data
            total = len(data)
            out = []
            for i in range_values(key):
                if i < 0 or i >= total:
                    raise ArturoError("Index Error", f"Index out of bounds: {i}")
                out.append(data[i])
            return V.Block(out)
        index = to_int(key)
        n = len(container.data)
        if index < 0:
            index += n
        if index < 0 or index >= n:
            from ..errormsg import index_out_of_bounds

            raise index_out_of_bounds(to_int(key), _preview(container), n - 1)
        return container.data[index]
    if k == "string":
        if key.kind == "range":
            chars = list(container.data)
            total = len(chars)
            out = []
            for i in range_values(key):
                if i < 0 or i >= total:
                    raise ArturoError("Index Error", f"Index out of bounds: {i}")
                out.append(chars[i])
            return V.String("".join(out))
        index = to_int(key)
        n = len(container.data)
        if index < 0:
            index += n
        if index < 0 or index >= n:
            from ..errormsg import index_out_of_bounds

            raise index_out_of_bounds(to_int(key), _preview(container), n - 1,
                                      "String")
        return V.Char(container.data[index])
    if k == "date":
        from .. import nimtime

        field = nimtime.attribute(container, name if name is not None else V.to_string(key))
        if field is None:
            raise ArturoError("Key Error", f"Key not found: {V.to_string(key)}")
        if isinstance(field, bool):
            return V.Logical(field)
        if isinstance(field, int):
            return V.Integer(field)
        if isinstance(field, str):
            return V.String(field)
        return V.Date(field)
    if k == "range":
        values = range_items(container)
        if key.kind == "range":
            total = len(values)
            out = []
            for i in range_values(key):
                if i < 0 or i >= total:
                    raise ArturoError("Index Error", f"Index out of bounds: {i}")
                out.append(values[i])
            return V.Block(out)
        index = to_int(key)
        if index < 0:
            index += len(values)
        if 0 <= index < len(values):
            return values[index]
        raise ArturoError("Index Error", f"Index out of bounds: {to_int(key)}")
    if k == "binary":
        index = to_int(key)
        return V.Integer(container.data[index])
    if k == "complex":
        # upstream: `a\re` / `a\real` / `a\0` => real part, `a\im` / `a\1` => imaginary
        z = complex(container.data)
        real, imag = z.real, z.imag
        if isinstance(key, V.Integer):
            index = to_int(key)
            if index == 0:
                return V.Floating(float(real))
            if index == 1:
                return V.Floating(float(imag))
            raise ArturoError("Index Error", f"Index out of bounds: {index}")
        field = name if name is not None else V.to_string(key)
        if field in ("re", "real"):
            return V.Floating(float(real))
        if field in ("im", "imaginary"):
            return V.Floating(float(imag))
        raise ArturoError("Key Error", f"Key not found: {field}")
    if k == "bytecode":
        field = name if name is not None else V.to_string(key)
        if field == "data":
            return V.Block(list(container.data))
        if field == "code":
            return V.Block([V.Integer(b) for b in container.code])
        raise ArturoError("Key Error", f"Key not found: {field}")
    if k == "errorkind":
        field = name if name is not None else V.to_string(key)
        if field == "label":
            return V.String(container.data)
        if field == "description":
            return V.String(container.description)
        raise ArturoError("Key Error", f"Key not found: {field}")
    if k == "error":
        field = name if name is not None else V.to_string(key)
        if field in ("kind", "message"):
            return container.data[field]
        raise ArturoError("Key Error", f"Key not found: {field}")
    fail(f"cannot get from {k}", "Type Error")


def _preview(container: V.Value) -> str:
    """Pretty-codified container, as upstream's error messages show it."""
    from ..errormsg import preview

    return preview(container)


def set_value(ev, container: V.Value, key: V.Value, value: V.Value) -> None:
    k = container.kind
    if k == "environment":
        name = key.data if isinstance(key, (V.Literal, V.Word, V.String)) else V.to_string(key)
        # the live view serialises non-strings and deletes the variable
        # altogether when given ``null``/``nothing``
        container.data[name] = value
        return
    if k == "store":
        from .databases import save_store, store_loaded

        name = key.data if isinstance(key, (V.Literal, V.Word, V.String)) else V.to_string(key)
        store_loaded(container, ev)
        container.data[name] = value
        if container.autosave:
            save_store(container)
        else:
            container.pending = True
        return
    if k in ("dictionary", "object"):
        name = key.data if isinstance(key, (V.Literal, V.Word, V.String)) else V.to_string(key)
        container.data[name] = value
        return
    if k in ("block", "inline"):
        index = to_int(key)
        n = len(container.data)
        if index < 0:
            index += n
        if index < 0 or index >= n:
            raise ArturoError("Index Error", f"Index out of bounds: {to_int(key)}")
        container.data[index] = value
        return
    if k == "binary":
        index = to_int(key)
        n = len(container.data)
        if index < 0 or index >= n:
            raise ArturoError(
                "Index Error", f"Index out of bounds: {to_int(key)} (binary holds {n} bytes)")
        if value.kind != "integer":
            raise ArturoError("Type Error", "binary values must be set to an integer byte (0..255)")
        if value.data < 0 or value.data > 255:
            raise ArturoError("Value Error", f"byte value out of range: {value.data}")
        b = bytearray(container.data)
        b[index] = value.data
        container.data = bytes(b)
        return
    if k == "string":
        index = to_int(key)
        text = container.data
        n = len(text)
        if index < 0:
            index += n
        if index < 0 or index >= n:
            raise ArturoError("Index Error", f"Index out of bounds: {to_int(key)}")
        container.data = text[:index] + V.to_string(value) + text[index + 1:]
        return
    fail(f"cannot set into {k}", "Type Error")


# ---------------------------------------------------------------------------
# append / remove / insert / prepend / concat
# ---------------------------------------------------------------------------
@pymeta(args={"collection": [":char", ":string", ":literal", ":pathliteral", ":binary", ":object", ":block"], "value": [":any"]}, returns=[":string", ":binary", ":object", ":block", ":nothing"],
        doc="append value to given collection",
        example=[
            "append \"hell\" \"o\"         ; => \"hello\"\nappend [1 2 3] 4          ; => [1 2 3 4]\nappend [1 2 3] [4 5]      ; => [1 2 3 4 5]",
            "print \"hell\" ++ \"o!\"      ; hello!\nprint [1 2 3] ++ [4 5]    ; [1 2 3 4 5]",
            "a: \"hell\"\nappend 'a \"o\"\nprint a                   ; hello",
            "b: [1 2 3]\n'b ++ 4\nprint b                   ; [1 2 3 4]",
        ],
        attrs={})
@impl("append")
def _append(ev, args):
    target, value = args[0], args[1]
    setter = None
    target, setter = inplace(ev, target)

    result = None
    if target.kind in ("block", "inline"):
        if isinstance(value, V.Block) and not isinstance(target, V.Inline):
            target.data.extend(value.data)
        else:
            target.data.append(value)
        result = target
    elif target.kind == "string":
        target.data = target.data + V.to_string(value)
        result = target
    elif target.kind == "char":
        result = V.String(target.data + V.to_string(value))
    elif target.kind == "dictionary":
        target.data.update(value.data if value.kind == "dictionary" else {})
        result = target
    elif target.kind == "binary":
        if value.kind == "binary":
            target.data = target.data + value.data
        else:
            target.data = target.data + bytes([to_int(value)])
        result = target
    else:
        fail(f"cannot append to {target.kind}", "Type Error")

    if setter:
        setter(result)
    return result


@pymeta(args={"collection": [":string", ":literal", ":pathliteral", ":dictionary", ":object", ":block"], "value": [":any"]}, returns=[":string", ":dictionary", ":block", ":nothing"],
        doc="remove value from given collection",
        example=[
            "remove \"hello\" \"l\"        ; => \"heo\"\nprint \"hello\" -- \"l\"      ; heo\nremove [1 2 3 4] 4        ; => [1 2 3]",
            "str: \"mystring\"\nremove 'str \"str\"\nprint str                 ; mying",
            "remove.key #[name: \"John\" surname: \"Doe\"] \"surname\" ; => #[name: \"John\"]",
            "print remove.once \"hello\" \"l\"\n; helo\n\n; Remove each element of given block from collection once\nremove.once  [1 2 [1 2] 3 4 1 2 [1 2] 3 4]  [1 2]\n; [[1 2] 3 4 1 2 [1 2] 3 4]",
            "remove.index: 2 \"Ruby\" \"u\"  ; => Rby\nremove.index: 2 \"Ruby\" \"a\"  ; => Ruby",
            "remove.prefix \"--empty --flag\" \"--\"         ; => \"empty --flag\"\nremove.suffix \"test.txt file.txt\" \".txt\"   ; => \"test.txt file\"",
            "remove.instance [1 [6 2] 5 3 [6 2] 4 5 6] [6 2]  ; => [1 5 3 4 5 6]\nremove.instance.once [1 [6 2] 5 3 [6 2] 4 5 6] [6 2]  ; => [1 5 3 [6 2] 4 5 6]",
        ],
        attrs={"index": {"types": [":logical"], "description": "remove specific index"}, "key": {"types": [":logical"], "description": "remove dictionary key"}, "prefix": {"types": [":logical"], "description": "remove first matching prefix from string"}, "suffix": {"types": [":logical"], "description": "remove first matching suffix from string"}, "once": {"types": [":logical"], "description": "remove only first occurrence"}, "instance": {"types": [":logical"], "description": "remove an instance of a block, instead of its elements."}})
@builtin("remove", arity=2)
def _remove(ev, args):
    target, value = args[0], args[1]
    setter = None
    target, setter = inplace(ev, target)

    def done(result):
        if setter:
            setter(result)
        return result

    if target.kind == "environment":
        key = value.data if isinstance(value, (V.Literal, V.Word, V.String)) else V.to_string(value)
        target.data.pop(key, None)
        return done(target)

    if attr_present(ev, "index") is not MISSING and target.kind in ("block", "inline"):
        # ``remove.index`` is a *flag*: the 0-based index to remove comes
        # from the value argument itself (``remove.index [10 20 30] 1``
        # removes the element at index 1).  Strings ignore the flag.
        i = to_int(value)
        if 0 <= i < len(target.data):
            del target.data[i]
        return done(target)

    once = attr_true(ev, "once")
    instance = attr_true(ev, "instance")
    prefix = attr_true(ev, "prefix")
    suffix = attr_true(ev, "suffix")

    if target.kind in ("block", "inline"):
        if instance or not isinstance(value, V.Block):
            items = [value]
        else:
            items = list(value.data)
        if once:
            for item in items:
                for i, existing in enumerate(target.data):
                    if V.same_value(existing, item):
                        del target.data[i]
                        break
        else:
            target.data[:] = [existing for existing in target.data
                              if not any(V.same_value(existing, item) for item in items)]
        result = target
    elif target.kind in ("dictionary", "object"):
        # upstream: unless `.key` is given, dictionary entries are matched by VALUE
        key_only = attr_true(ev, "key")
        name = value.data if isinstance(value, (V.Literal, V.Word, V.String)) else V.to_string(value)
        drop = []
        for k, v in target.data.items():
            if key_only:
                matched = k == name
            else:
                matched = V.same_value(v, value)
            if matched:
                drop.append(k)
                if once:
                    break
        for k in drop:
            del target.data[k]
        result = target
    elif target.kind == "string":
        text = target.data
        needles = [V.to_string(item) for item in value.data] if isinstance(value, V.Block) else [V.to_string(value)]
        if prefix:
            for needle in needles:
                if text.startswith(needle):
                    text = text[len(needle):]
                    break
        elif suffix:
            for needle in needles:
                if text.endswith(needle):
                    text = text[:len(text) - len(needle)]
                    break
        else:
            for needle in needles:
                text = text.replace(needle, "", 1) if once else text.replace(needle, "")
        target.data = text
        result = target
    else:
        fail(f"cannot remove from {target.kind}", "Type Error")

    return done(result)


@pymeta(args={"collection": [":string", ":literal", ":pathliteral", ":dictionary", ":block"], "index": [":integer", ":string"], "value": [":any"]}, returns=[":string", ":dictionary", ":block", ":nothing"],
        doc="insert value in collection at given index",
        example=[
            "insert [1 2 3 4] 0 \"zero\"\n; => [\"zero\" 1 2 3 4]\n\nprint insert \"heo\" 2 \"ll\"\n; hello",
            "dict: #[\n    name: John\n]\n\ninsert 'dict 'name \"Jane\"\n; dict: [name: \"Jane\"]",
        ],
        attrs={})
@impl("insert")
def _insert(ev, args):
    collection, index, value = args
    collection, setter = inplace(ev, collection)
    if collection.kind in ("block", "inline"):
        idx = to_int(index)
        if idx < 0 or idx > len(collection.data):
            raise ArturoError(
                "Index Error",
                f"Index out of bounds: {idx} (collection holds {len(collection.data)} items)")
        collection.data.insert(idx, value)
    elif collection.kind == "string":
        if value.kind not in ("string", "char"):
            fail(f"insert value must be :string or :char, not :{value.kind}",
                 "Type Error")
        idx = to_int(index)
        runes = list(collection.data)  # Python str indexes by codepoint, like upstream's rune indexing
        if idx < 0 or idx > len(runes):
            raise ArturoError(
                "Index Error", f"Index out of bounds: {idx} (string holds {len(runes)} characters)")
        runes.insert(idx, value.data)
        collection = V.String("".join(runes))
    elif collection.kind == "dictionary":
        key = index.data if isinstance(index, (V.String, V.Word, V.Literal,
                                               V.Label)) else V.to_string(index)
        collection.data[str(key)] = value
    else:
        fail("cannot insert into non-collection", "Type Error")
    if setter:
        setter(collection)
    return collection


@pymeta(args={"collection": [":char", ":string", ":literal", ":pathliteral", ":binary", ":block"], "value": [":any"]}, returns=[":string", ":binary", ":block", ":nothing"],
        doc="prepend value to given collection",
        example=[
            "prepend \"uro\" \"Art\"     ; => \"Arturo\"\nprepend [2 3 4] 1       ; => [1 2 3 4]\nprepend [3 4 5] [1 2]   ; => [1 2 3 4 5]",
            "a: \"pend\"\nprepend 'a \"pre\"\nprint a                 ; prepend",
        ],
        attrs={})
@impl("prepend")
def _prepend(ev, args):
    collection, value = args
    setter = None
    collection, setter = inplace(ev, collection)
    if collection.kind in ("block", "inline"):
        if isinstance(value, V.Block):
            collection.data[0:0] = value.data
        else:
            collection.data.insert(0, value)
        result = collection
    elif collection.kind == "binary":
        if value.kind == "binary":
            collection.data = value.data + collection.data
        elif value.kind == "integer":
            collection.data = int_to_binary(value.data) + collection.data
        else:
            fail("cannot prepend to binary", "Type Error")
        result = collection
    elif collection.kind == "char":
        if value.kind in ("string", "char"):
            result = V.String(V.to_string(value) + collection.data)
        else:
            fail("cannot prepend to char", "Type Error")
    elif collection.kind == "string":
        result = V.String(V.to_string(value) + collection.data)
    else:
        fail("cannot prepend to non-collection", "Type Error")
    if setter:
        setter(result)
    return result


# ---------------------------------------------------------------------------
# size / first / last / keys / values
# ---------------------------------------------------------------------------
@pymeta(args={"collection": [":null", ":string", ":binary", ":dictionary", ":object", ":block", ":range"]}, returns=[":integer", ":floating"],
        doc="get size/length of given collection",
        example=[
            "arr: [\"one\" \"two\" \"three\"]\nprint size arr                ; 3",
            "dict: #[name: \"John\", surname: \"Doe\"]\nprint size dict               ; 2",
            "str: \"some text\"\nprint size str                ; 9\n\nprint size \"你好!\"              ; 3",
        ],
        attrs={})
@impl("size")
def _size(ev, args):
    value = args[0]
    if value.kind == "range":
        return V.Integer(len(range_values(value)))
    return V.Integer(collection_size(value))


def _range_element(value: V.Range, index: int) -> V.Value:
    """Materialise the ``index``-th value of a (possibly infinite) range."""
    start, stop, step = value.data
    backward = start > stop
    step = abs(step) if step else 1
    sign = -1 if backward else 1
    at = start + sign * step * index
    if getattr(value, "char", False):
        return V.Char(chr(int(at)))
    if isinstance(at, float):
        return V.Floating(at)
    return V.Integer(int(at))


def _range_slice(value: V.Range, count: int, from_end: bool = False) -> V.Range:
    """Return a range of the first/last ``count`` items (mirrors VRange HSlice)."""
    start, stop, step = value.data
    step = abs(step) if step else 1
    backward = start > stop
    sign = -1 if backward else 1
    numeric = getattr(value, "numeric", True)
    char = getattr(value, "char", False)
    is_inf = (isinstance(stop, float) and stop in (float("inf"), float("-inf"))) \
        or (isinstance(start, float) and start in (float("inf"), float("-inf")))
    if is_inf:
        total = count
    else:
        total = len(range_values(value))
    m = min(count, total)
    if from_end:
        ns = start + sign * step * (total - m)
        ne = start + sign * step * (total - 1)
    else:
        ns = start
        ne = start + sign * step * (m - 1)
    return V.Range(ns, ne, step, numeric, char)


def _first_impl(value, count):
    k = value.kind
    if k == "string":
        if count == 0:
            return V.String("")
        return V.String(value.data[:count])
    if k == "binary":
        if count == 0 or len(value.data) == 0:
            return V.Binary(b"")
        return V.Binary(value.data[:count])
    if k == "range":
        is_inf = (isinstance(value.data[1], float) and value.data[1] in (float("inf"), float("-inf"))) \
            or (isinstance(value.data[0], float) and value.data[0] in (float("inf"), float("-inf")))
        if count <= 1:
            # upstream returns the first *value* for n in {0, 1}
            return _range_element(value, 0)
        if is_inf:
            return _range_slice(value, count, from_end=False)
        if len(range_values(value)) == 0:
            return V.Range(value.data[0], value.data[0], value.data[2],
                           getattr(value, "numeric", True), getattr(value, "char", False))
        return _range_slice(value, count, from_end=False)
    items = _items_of(None, value)
    if count == 0:
        return V.Block([])
    return V.Block(items[:count])


def _last_impl(value, count):
    k = value.kind
    if k == "string":
        if count == 0:
            return V.String("")
        return V.String(value.data[-count:])
    if k == "binary":
        if count == 0 or len(value.data) == 0:
            return V.Binary(b"")
        return V.Binary(value.data[-count:])
    if k == "range":
        is_inf = (isinstance(value.data[1], float) and value.data[1] in (float("inf"), float("-inf"))) \
            or (isinstance(value.data[0], float) and value.data[0] in (float("inf"), float("-inf")))
        if count <= 1:
            if is_inf:
                return V.Floating(float("inf"))
            total = len(range_values(value))
            return _range_element(value, total - 1)
        if is_inf:
            return V.Floating(float("inf"))
        return _range_slice(value, count, from_end=True)
    items = _items_of(None, value)
    if count == 0:
        return V.Block([])
    return V.Block(items[-count:])


@pymeta(args={"collection": [":string", ":object", ":block", ":range"]}, returns=[":null", ":any"],
        doc="return the first item of the given collection",
        example=[
            "print first \"this is some text\"       ; t\nprint first [\"one\" \"two\" \"three\"]     ; one",
            "print first.n:2 [\"one\" \"two\" \"three\"] ; one two",
            "it: iterator 5..7\nfirst it                               ; => 5\nfirst.n:2 it                           ; => [6 7]",
        ],
        attrs={"n": {"types": [":integer"], "description": "get first *n* items"}})
@impl("first")
def _first(ev, args):
    value = args[0]
    n = attr(ev, "n", None)
    if n is not None:
        count = to_int(n)
        if count < 0:
            # upstream raises ValueError("negative number of elements")
            raise ArturoError("Value Error", "negative number of elements")
        return _first_impl(value, count)
    if value.kind == "range":
        return _range_element(value, 0)
    if value.kind == "string":
        return V.Char(value.data[0]) if value.data else V.NULL
    if value.kind == "binary":
        return V.Integer(value.data[0]) if value.data else V.NULL
    items = _items_of(ev, value)
    if not items:
        return V.NULL
    return items[0]


@pymeta(args={"collection": [":string", ":block", ":range"]}, returns=[":null", ":any"],
        doc="return the last item of the given collection",
        example=[
            "print last \"this is some text\"       ; t\nprint last [\"one\" \"two\" \"three\"]     ; three",
            "print last.n:2 [\"one\" \"two\" \"three\"] ; two three",
        ],
        attrs={"n": {"types": [":integer"], "description": "get last *n* items"}})
@impl("last")
def _last(ev, args):
    value = args[0]
    n = attr(ev, "n", None)
    if n is not None:
        count = to_int(n)
        if count < 0:
            # upstream raises ValueError("negative number of elements")
            raise ArturoError("Value Error", "negative number of elements")
        return _last_impl(value, count)
    if value.kind == "range":
        is_inf = (isinstance(value.data[1], float) and value.data[1] in (float("inf"), float("-inf"))) \
            or (isinstance(value.data[0], float) and value.data[0] in (float("inf"), float("-inf")))
        if is_inf:
            return V.Floating(float("inf"))
        total = len(range_values(value))
        return _range_element(value, total - 1)
    if value.kind == "string":
        return V.Char(value.data[-1]) if value.data else V.NULL
    if value.kind == "binary":
        return V.Integer(value.data[-1]) if value.data else V.NULL
    items = _items_of(ev, value)
    if not items:
        return V.NULL
    return items[-1]


def _items_of(ev, value: V.Value) -> List[V.Value]:
    k = value.kind
    if k in ("block", "inline"):
        return value.data
    if k == "string":
        return [V.Char(c) for c in value.data]
    if k == "dictionary":
        return [V.Block([V.String(key), val]) for key, val in value.data.items()]
    if k == "object":
        return [V.Block([V.String(key), val]) for key, val in value.data.items()]
    if k == "range":
        return range_items(value)
    if k == "binary":
        return [V.Integer(b) for b in value.data]
    return [value]


@pymeta(args={"dictionary": [":dictionary", ":object"]}, returns=":block",
        doc="get list of keys for given collection",
        example=[
            "user: #[\n    name: \"John\"\n    surname: \"Doe\"\n]\n\nkeys user\n=> [\"name\" \"surname\"]",
        ],
        attrs={})
@impl("keys")
def _keys(ev, args):
    value = args[0]
    if value.kind in ("dictionary", "object", "environment"):
        return V.Block([V.String(k) for k in value.data.keys()])
    fail("cannot get keys of non-dictionary", "Type Error")


@pymeta(args={"dictionary": [":dictionary", ":object", ":block", ":range"]}, returns=":block",
        doc="get list of values for given collection",
        example=[
            "user: #[\n    name: \"John\"\n    surname: \"Doe\"\n]\n\nvalues user     ; => [\"John\" \"Doe\"]",
        ],
        attrs={})
@impl("values")
def _values(ev, args):
    value = args[0]
    if value.kind in ("dictionary", "object", "environment"):
        return V.Block(list(value.data.values()))
    if value.kind in ("block", "inline"):
        # upstream: `values` of a block is the block itself
        return value
    if value.kind == "range":
        return V.Block(range_items(value))
    fail("cannot get values of non-dictionary", "Type Error")


def _has_key_values(d: V.Value, key: V.Value) -> bool:
    name = key.data if isinstance(key, (V.Literal, V.Word, V.String)) else V.to_string(key)
    if d.kind in ("dictionary", "object", "environment"):
        return name in d.data
    return False


@pyword(name="hasKey?")
def has_key(d: V.Value, key: V.Value) -> bool:
    """check whether a dictionary defines a key (pyart extension)"""
    return _has_key_values(d, key)


@pymeta(args={"collection": [":dictionary", ":object"], "key": [":any"]}, returns=":logical",
        doc="check if collection contains given key",
        example=[
            "user: #[\n    name: \"John\"\n    surname: \"Doe\"\n]\n\nkey? user 'age            ; => false\nif key? user 'name [\n    print [\"Hello\" user\\name]\n]\n; Hello John",
        ],
        attrs={})
@impl("key?")
def _key_q(ev, args):
    d, key = args
    return V.Logical(_has_key_values(d, key))


# ---------------------------------------------------------------------------
# get / set
# ---------------------------------------------------------------------------
@pymeta(args={"collection": [":complex", ":string", ":error", ":errorkind", ":date", ":binary", ":dictionary", ":object", ":store", ":block", ":range", ":bytecode"], "index": [":any"]}, returns=":any",
        doc="get collection's item by given index",
        example=[
            "user: #[\n    name: \"John\"\n    surname: \"Doe\"\n]\n\nprint user\\name               ; John\n\nprint get user 'surname       ; Doe\nprint user\\surname            ; Doe",
            "arr: [\"zero\" \"one\" \"two\"]\n\nprint arr\\1                   ; one\n\nprint get arr 2               ; two\ny: 2\nprint arr\\[y]                 ; two",
            "str: \"Hello world!\"\n\nprint str\\0                   ; H\n\nprint get str 1               ; e\nz: 0\nprint str\\[z+1]               ; e\nprint str\\[0..4]              ; Hello",
            "a: to :complex [1 2]\nprint a\\real                  ; 1.0\nprint a\\imaginary             ; 2.0\nprint a\\1                     ; 2.0",
            "define :person [\n    get: method [what][\n        (key? this what)? -> get.field this what    ; if the key exists, return the value\n                          -> \"DEFAULT\"              ; otherwise, do something else\n    ]\n]",
        ],
        attrs={"field": {"types": [":logical"], "description": "set field value, overriding type magic methods"}})
@impl("get")
def _get(ev, args):
    return get_value(ev, args[0], args[1])


@pymeta(args={"collection": [":string", ":binary", ":dictionary", ":object", ":store", ":block", ":bytecode"], "index": [":any"], "value": [":any"]}, returns=":nothing",
        doc="set collection's item at index to given value",
        example=[
            "myDict: #[\n    name: \"John\"\n    age: 34\n]\n\nset myDict 'name \"Michael\"        ; => [name: \"Michael\", age: 34]",
            "arr: [1 2 3 4]\nset arr 0 \"one\"                   ; => [\"one\" 2 3 4]\n\narr\\1: \"dos\"                      ; => [\"one\" \"dos\" 3 4]\n\nx: 2\narr\\[x]: \"tres\"                   ; => [\"one\" \"dos\" \"tres\" 4]",
            "str: \"hello\"\nstr\\0: `x`\nprint str\n; xello",
            "define :person [\n    set: method [what, value][\n        ; do some processing...\n\n        set.field this what value\n        ; and actually set the value internally\n    ]\n]",
        ],
        attrs={"field": {"types": [":logical"], "description": "set field value, overriding type magic methods"}})
@impl("set")
def _set(ev, args):
    container, key, value = args
    if isinstance(container, (V.Literal, V.PathLiteral)):
        getter, setter = ev.inplace_target(container)
        container = getter()
        set_value(ev, container, key, value)
        setter(container)
        return value
    set_value(ev, container, key, value)
    return value


# ---------------------------------------------------------------------------
# searching
# ---------------------------------------------------------------------------
def _member_set(collection: V.Block):
    """Cached set of members for big blocks (membership tests are hot).

    The cache is keyed on the *identity* of the item list plus its length and
    in-place mutation counter, so replacing elements without changing the
    length (``b\\0: x``) invalidates it.  Members are keyed with
    :func:`arturo.values.eq_key`, which follows Arturo's equality rules
    (``1 = 1.0``), unlike ``value_key``.
    """
    data = collection.data
    if len(data) < 64:
        return None
    cache = getattr(collection, "_member_cache", None)
    if (cache is not None and cache[0] is data and cache[1] == len(data)
            and cache[2] == getattr(data, "version", None)):
        return cache[3]
    try:
        members = {V.eq_key(x) for x in data}
    except TypeError:
        members = None
    collection._member_cache = (data, len(data), getattr(data, "version", None), members)
    return members


def _block_contains(collection: V.Block, value: V.Value) -> bool:
    members = _member_set(collection)
    if members is not None:
        try:
            return V.eq_key(value) in members
        except TypeError:
            pass
    return any(V.same_value(x, value) for x in collection.data)


def _contains_at(collection, value, index) -> bool:
    """``.at: n`` - the nth element of the collection must equal ``value``.

    For strings this is a substring anchored at position ``n`` (``at:0`` of
    ``"hello"`` for ``"he"`` is true).  Out-of-range positions are false
    (the reference runtime itself gets stuck in an endless loop there)."""
    i = to_int(index)
    k = collection.kind
    if i < 0:
        return False
    if k in ("block", "inline"):
        return i < len(collection.data) and V.same_value(collection.data[i], value)
    if k == "string":
        if isinstance(value, V.Regex):
            # upstream: `.at` positions are rune offsets, and a regex anchors
            # its search at that byte offset
            return value.compiled.search(collection.data, i) is not None
        return collection.data.startswith(V.to_string(value), i)
    if k == "binary":
        # upstream: `asBytes` resolves a byte or a binary needle
        if value.kind == "binary":
            needle = bytes(value.data)
        elif value.kind == "integer" and 0 <= value.data <= 255:
            needle = bytes([value.data])
        else:
            return False
        data = bytes(collection.data)
        return len(needle) > 0 and data[i:i + len(needle)] == needle
    if k in ("dictionary", "object", "environment"):
        items = list(collection.data.values())
        return i < len(items) and V.same_value(items[i], value)
    if k == "range":
        vals = list(range_values(collection))
        return i < len(vals) and V.same_value(V.Integer(vals[i]), value)
    if k == "binary":
        return i < len(collection.data) and collection.data[i] == to_int(value)
    return False


def _contains_value(node, value) -> bool:
    """Recursive member test (``.deep``); matches the node itself or any
    nested block/dictionary/object inside it."""
    if V.same_value(node, value):
        return True
    if isinstance(node, V.Block):
        return any(_contains_value(x, value) for x in node.data)
    if isinstance(node, (V.Dictionary, V.Object)):
        return any(_contains_value(x, value) for x in node.data.values())
    return False


@pymeta(args={"collection": [":string", ":dictionary", ":object", ":block", ":range"], "value": [":any"]}, returns=":logical",
        doc="check if collection contains given value",
        example=[
            "arr: [1 2 3 4]\n\ncontains? arr 5             ; => false\ncontains? arr 2             ; => true",
            "user: #[\n    name: \"John\"\n    surname: \"Doe\"\n]\n\ncontains? dict \"John\"       ; => true\ncontains? dict \"Paul\"       ; => false\n\ncontains? keys dict \"name\"  ; => true",
            "contains? \"hello\" \"x\"       ; => false\ncontains? \"hello\" `h`       ; => true",
            "contains?.at:1 \"hello\" \"el\" ; => true\ncontains?.at:4 \"hello\" `o`  ; => true",
            "print contains?.at:2 [\"one\" \"two\" \"three\"] \"two\"\n; false\n\nprint contains?.at:1 [\"one\" \"two\" \"three\"] \"two\"\n; true",
            "print contains?.deep [1 2 4 [3 4 [5 6] 7] 8 [9 10]] 6\n; true",
            "user: #[ \n    name: \"John\" surname: \"Doe\"\n    mom: #[ name: \"Jane\" surname: \"Doe\" ]\n]\n\nprint contains?.deep user \"Jane\"\n; true",
        ],
        attrs={"at": {"types": [":integer"], "description": "check at given location within collection"}, "deep": {"types": [":logical"], "description": "search for a value recursively"}})
@impl("contains?")
def _contains(ev, args):
    collection, value = args
    k = collection.kind
    at = attr(ev, "at", None)
    deep = attr_present(ev, "deep") is not MISSING
    if at is not None:
        return V.Logical(_contains_at(collection, value, at))
    if deep:
        if isinstance(collection, V.Block):
            return V.Logical(any(_contains_value(x, value) for x in collection.data))
        if isinstance(collection, (V.Dictionary, V.Object)):
            return V.Logical(any(_contains_value(x, value) for x in collection.data.values()))
        # strings/ranges/binaries have no nested structure
        return V.Logical(_shallow_contains(collection, value))
    return V.Logical(_shallow_contains(collection, value))


def _shallow_contains(collection, value) -> bool:
    k = collection.kind
    if k in ("block", "inline"):
        return _block_contains(collection, value)
    if k == "string":
        if isinstance(value, V.Regex):
            return value.compiled.search(collection.data) is not None
        return V.to_string(value) in collection.data
    if k in ("dictionary", "object", "environment"):
        # upstream: `contains? dict "John"` searches the VALUES, not the keys
        return any(V.same_value(x, value) for x in collection.data.values())
    if k == "range":
        # upstream compares against the range's own items (char-aware)
        return (V.same_value(collection, value) or
                any(V.same_value(item, value) for item in range_items(collection)))
    if k == "null":
        return False
    if k == "binary":
        # upstream (asBytes): a :binary or a 0..255 :integer is a byte
        # subsequence; anything else simply is not in there (never an error)
        if value.kind == "binary":
            return bytes(value.data) in bytes(collection.data)
        if value.kind == "integer" and 0 <= value.data <= 255:
            return bytes(collection.data).find(bytes([value.data])) >= 0
        return False
    return False


@pymeta(args={"value": [":any"], "collection": [":string", ":dictionary", ":object", ":block", ":range"]}, returns=":logical",
        doc="check if value exists in given collection",
        example=[
            "arr: [1 2 3 4]\n\nin? 5 arr             ; => false\nin? 2 arr             ; => true",
            "user: #[\n    name: \"John\"\n    surname: \"Doe\"\n]\n\nin? \"John\" dict       ; => true\nin? \"Paul\" dict       ; => false\n\nin? \"name\" keys dict  ; => true",
            "in? \"x\" \"hello\"       ; => false\nin? `h` \"hello\"       ; => true",
            "in?.at:1 \"el\" \"hello\" ; => true\nin?.at:4 `o` \"hello\"  ; => true",
            "print in?.at:2 \"two\" [\"one\" \"two\" \"three\"]\n; false\n\nprint in?.at:1 \"two\" [\"one\" \"two\" \"three\"]\n; true",
            "print in?.deep 6 [1 2 4 [3 4 [5 6] 7] 8 [9 10]]\n; true",
            "user: #[ \n    name: \"John\" surname: \"Doe\"\n    mom: #[ name: \"Jane\" surname: \"Doe\" ]\n]\n\nprint in?.deep \"Jane\" user\n; true",
        ],
        attrs={"at": {"types": [":integer"], "description": "check at given location within collection"}, "deep": {"types": [":logical"], "description": "search for a value recursively"}})
@impl("in?")
def _in(ev, args):
    return _contains(ev, [args[1], args[0]])


@pymeta(args={"collection": [":string", ":dictionary", ":block", ":range"], "value": [":any"]}, returns=[":null", ":integer", ":string"],
        doc="return first index of value in given collection",
        example=[
            "ind: index \"hello\" \"e\"\nprint ind                 ; 1",
            "print index [1 2 3] 3     ; 2",
            "type index \"hello\" \"x\"\n; :null",
        ],
        attrs={})
@impl("index")
def _index(ev, args):
    collection, value = args
    if collection.kind in ("dictionary", "object", "environment"):
        # upstream: index of a dictionary searches values and returns the key
        for name, item in collection.data.items():
            if V.same_value(item, value):
                return V.String(name)
        return V.NULL
    if collection.kind == "string":
        needle = V.to_string(value)
        found = collection.data.find(needle)
        return V.Integer(found) if found >= 0 else V.NULL
    if collection.kind == "binary":
        # upstream (Collections.nim): the needle is searched as a byte sequence
        if value.kind == "binary":
            needle = bytes(value.data)
        elif value.kind == "integer":
            needle = bytes([value.data & 0xFF])
        else:
            return V.NULL
        found = bytes(collection.data).find(needle)
        return V.Integer(found) if found >= 0 else V.NULL
    if collection.kind in ("block", "inline") and len(collection.data) >= 64:
        data = collection.data
        try:
            needle = V.eq_key(value)
        except TypeError:
            needle = None
        if needle is not None:
            cache = getattr(collection, "_index_cache", None)
            if (cache is None or cache[0] is not data or cache[1] != len(data)
                    or cache[2] != getattr(data, "version", None)):
                table = {}
                try:
                    for i, item in enumerate(data):
                        table.setdefault(V.eq_key(item), i)
                except TypeError:
                    table = None
                cache = (data, len(data), getattr(data, "version", None), table)
                collection._index_cache = cache
            table = cache[3]
            if table is not None:
                found = table.get(needle)
                return V.Integer(found) if found is not None else V.NULL
    items = _items_of(ev, collection)
    for i, item in enumerate(items):
        if V.same_value(item, value):
            return V.Integer(i)
    return V.NULL


@pymeta(args={"collection": [":null", ":string", ":dictionary", ":object", ":block"]}, returns=":logical",
        doc="check if given collection is empty",
        example=[
            "empty? \"\"             ; => true\nempty? []             ; => true\nempty? #[]            ; => true\n\nempty? [1 \"two\" 3]    ; => false",
            "it: iterator 1..2\nempty? it             ; => false\n@it\nempty? it             ; => true",
        ],
        attrs={})
@impl("empty?")
def _empty_q(ev, args):
    value = args[0]
    if value.kind in ("null", "nothing", "void"):
        return V.Logical(True)
    return V.Logical(collection_size(value) == 0)


@pymeta(args={"collection": [":literal", ":pathliteral"]}, returns=":nothing",
        doc="remove all elements from given collection",
        example=[
            "a: [1 2 3]\nempty 'a              ; a: []",
            "str: \"some text\"\nempty 'str            ; str: \"\"",
        ],
        attrs={})
@impl("empty")
def _empty(ev, args):
    value = args[0]
    setter = None
    value, setter = inplace(ev, value)
    if value.kind in ("block", "inline"):
        value.data.clear()
        result = value
    elif value.kind == "dictionary":
        value.data.clear()
        result = value
    elif value.kind == "string":
        result = V.String("")
    else:
        fail("cannot empty value", "Type Error")
    if setter:
        setter(result)
    return result


# ---------------------------------------------------------------------------
# slicing / reversing / sorting
# ---------------------------------------------------------------------------
@pymeta(args={"collection": [":string", ":literal", ":pathliteral", ":block"], "from": [":integer"], "to": [":integer"]}, returns=[":string", ":block"],
        doc="extract a sub-collection between given indices",
        example=[
            "slice \"Hello\" 0 3             ; => \"Hell\"",
            "print slice 1..10 3 4         ; 4 5",
        ],
        attrs={})
@impl("slice")
def _slice(ev, args):
    collection, offset, length = args
    setter = None
    collection, setter = inplace(ev, collection)
    kind = collection.kind
    if kind == "string":
        # characters are code points, so a string slice is a plain str slice
        data = collection.data
        start = offset.data if offset.__class__ is V.Integer else to_int(offset)
        end = len(data) if length is None else (
            length.data if length.__class__ is V.Integer else to_int(length)) + 1
        if start < 0:
            start += len(data)
        result = V.String(data[start:end])
    else:
        items = _items_of(ev, collection)
        start = to_int(offset)
        if length is None:
            end = len(items)
        else:
            end = to_int(length) + 1
        if start < 0:
            start += len(items)
        chunk = items[start:end]
        # upstream Collections.nim keeps the collection kind
        result = V.Binary(bytes(to_int(x) for x in chunk)) if kind == "binary" \
            else V.Block(chunk)
    if setter:
        setter(result)
        return V.NOTHING
    return result


@pymeta(args={"collection": [":string", ":literal", ":pathliteral", ":block", ":range"]}, returns=[":string", ":block", ":nothing"],
        doc="reverse given collection",
        example=[
            "print reverse [1 2 3 4]           ; 4 3 2 1\nprint reverse \"Hello World\"       ; dlroW olleH",
            "str: \"my string\"\nreverse 'str\nprint str                         ; gnirts ym",
        ],
        attrs=[])
@impl("reverse")
def _reverse(ev, args):
    value = args[0]
    setter = None
    value, setter = inplace(ev, value)
    if value.kind in ("block", "inline"):
        value.data.reverse()
        result = value
    elif value.kind == "string":
        result = V.String(value.data[::-1])
    elif value.kind == "binary":
        result = V.Binary(bytes(reversed(bytes(value.data))))
    elif value.kind == "dictionary":
        result = V.Dictionary(dict(reversed(list(value.data.items()))))
    elif value.kind == "range":
        # upstream: `.exact` keeps the step and the direction of the elements,
        # otherwise the bounds are simply swapped and the step is re-derived
        start, stop, step = value.data
        is_inf = (isinstance(stop, float) and abs(stop) == float("inf")) \
            or (isinstance(start, float) and abs(start) == float("inf"))
        if attr_true(ev, "exact") or is_inf:
            result = V.Range(stop, start, step,
                             getattr(value, "numeric", True), getattr(value, "char", False))
        else:
            total = len(range_values(value))
            last = start + (total - 1) * (abs(step) if start <= stop else -abs(step))
            result = V.Range(last, start, step,
                             getattr(value, "numeric", True), getattr(value, "char", False))
    else:
        result = value
    if setter:
        setter(result)
    return result


#: Latin-1 diacritics folded onto their ASCII base by ``sort.as:`` (upstream
#: ``helpers/unisort.nim`` transformations)
_UNISORT_FOLD = {
    "Á": "A", "À": "A", "Â": "A", "Ã": "A", "Ä": "A",
    "É": "E", "È": "E", "Ê": "E", "Ë": "E",
    "Í": "I", "Ì": "I", "Î": "I", "Ï": "I",
    "Ó": "O", "Ò": "O", "Ô": "O", "Õ": "O", "Ö": "O",
    "Ú": "U", "Ù": "U", "Û": "U", "Ü": "U",
    "á": "a", "à": "a", "â": "a", "ã": "a", "ä": "a",
    "é": "e", "è": "e", "ê": "e", "ë": "e",
    "í": "i", "ì": "i", "î": "i", "ï": "i",
    "ó": "o", "ò": "o", "ô": "o", "õ": "o", "ö": "o",
    "ú": "u", "ù": "u", "û": "u", "ü": "u",
}


def _unisort_charset(locale: str):
    """Upstream ``getCharsetForSorting``: digits + upper + lower index order."""
    from ..charsets import CHARSETS

    index = CHARSETS.get(locale)
    if index is None:
        return None
    letters = index.replace("%", "")
    return "0123456789" + letters.upper() + letters


def _unisort_ngraphset(locale: str):
    """Upstream ``getCharsetWithNgraphs``: the charset with graphs expanded.

    ``%`` placeholders in the language index become its di-/trigraphs, first
    capitalized then lowercased (so the positions line up with the charset).
    """
    from ..charsets import CHARSETS, NGRAPHS

    index = CHARSETS.get(locale)
    graphs = NGRAPHS.get(locale, "")
    if index is None or not graphs:
        return []
    names = graphs.split(",")
    units = []
    i = 0
    do_capitalize = True
    for ch in "0123456789" + index.upper() + index:
        if ch == "%":
            units.append(names[i].capitalize() if do_capitalize else names[i])
            if i + 1 < len(names):
                i += 1
            else:
                i = 0
                do_capitalize = False
        else:
            units.append(ch)
    return units


def _unisort_extras(locale: str) -> dict:
    """Upstream ``transformations`` filtered by the language's extras.

    Each extra character is folded onto the base letter it belongs to.
    """
    from ..charsets import EXTRAS

    table = {}
    for base, group in _UNISORT_FOLD_GROUPS.items():
        for ch in group:
            if ch not in EXTRAS.get(locale, ""):
                continue
            table[ch] = base
            table[ch.upper()] = base.upper()
    return table


#: base letter -> the diacritic variants upstream folds onto it
_UNISORT_FOLD_GROUPS = {
    "a": "áàâãä", "e": "éèêë", "i": "íìîï", "o": "óòôõö", "u": "úùûü",
}


def _unisort_ngraph_symbols(text: str, ngraphset):
    """Upstream ``getNextSymbol``: split into di-/tri-graphs greedily."""
    symbols = []
    i = 0
    while i < len(text):
        comb = text[i]
        if i + 2 < len(text) and text[i:i + 3] in ngraphset:
            symbols.append(text[i:i + 3])
            i += 3
            continue
        if i + 1 < len(text) and text[i:i + 2] in ngraphset:
            symbols.append(text[i:i + 2])
            i += 2
            continue
        symbols.append(comb)
        i += 1
    return symbols


def _unisort_compare(a: str, b: str, sensitive: bool = False,
                     locale: str = "") -> int:
    """Mirror upstream ``unicmp``: compare positions in the language index.

    Characters outside the index fall back to their code point; ties are
    broken by the (byte) length difference of the two strings.
    """
    charset = _unisort_charset(locale)
    if charset is None:
        # unknown locale: fold diacritics and compare plainly
        xa = "".join(_UNISORT_FOLD.get(ch, ch) for ch in (a if sensitive else a.lower()))
        xb = "".join(_UNISORT_FOLD.get(ch, ch) for ch in (b if sensitive else b.lower()))
        if xa != xb:
            return (xa > xb) - (xa < xb)
        return (len(a.encode()) > len(b.encode())) - (len(a.encode()) < len(b.encode()))

    extras = _unisort_extras(locale)
    ngraphset = _unisort_ngraphset(locale)
    positions = {ch: i for i, ch in enumerate(charset)}
    ngraph_positions = {g: i for i, g in enumerate(ngraphset)}

    def transform(ch):
        return extras.get(ch, ch)

    if not ngraphset:
        xr = [transform(ch) for ch in a]
        yr = [transform(ch) for ch in b]
    else:
        xr = [transform(ch) for ch in _unisort_ngraph_symbols(a, ngraphset)]
        yr = [transform(ch) for ch in _unisort_ngraph_symbols(b, ngraphset)]

    for i in range(min(len(xr), len(yr))):
        xc, yc = xr[i], yr[i]
        if not sensitive:
            xc, yc = xc.lower(), yc.lower()
        if ngraphset:
            xri = ngraph_positions.get(xc, -1)
            yri = ngraph_positions.get(yc, -1)
        else:
            xri = positions.get(xc, -1)
            yri = positions.get(yc, -1)
        if xri == -1 or yri == -1:
            # not in the index: compare the symbols themselves (a graph is
            # a string, hence the plain string comparison)
            if sensitive:
                xl, yl = xr[i], yr[i]
            else:
                xl, yl = xr[i].lower(), yr[i].lower()
            result = (xl > yl) - (xl < yl)
        else:
            result = xri - yri
        if result != 0:
            return result
    return len(a.encode()) - len(b.encode())


def sort_key(parts):
    def key(value):
        return _sort_key_value(value, parts)

    return key


def _sort_key_value(value: V.Value, parts=None, sensitive: bool = False):
    if parts:
        for part in parts:
            value = get_value(None, value, part)
    if is_num(value):
        return (0, to_number(value))
    if value.kind == "string":
        return (1, value.data if sensitive else value.data.lower())
    if value.kind == "char":
        return (1, value.data if sensitive else value.data.lower())
    if value.kind == "logical":
        return (2, 1 if value.data else 0)
    return (3, V.to_string(value))


@pymeta(args={"collection": [":literal", ":pathliteral", ":dictionary", ":block"]}, returns=[":block", ":nothing"],
        doc="sort given collection in ascending order",
        example=[
            "a: [3 1 6]\nprint sort a                  ; 1 3 6",
            "print sort.descending a       ; 6 3 1",
            "b: [\"one\" \"two\" \"three\"]\nsort 'b\nprint b                       ; one three two",
            "; Creating a Priority Queue\ntasks: []\n\n; add tasks with priorities\n'tasks ++ #[priority: 3 task: \"Low priority\"]\n'tasks ++ #[priority: 1 task: \"Urgent!\"]\n'tasks ++ #[priority: 2 task: \"Important\"]\n\n; sort by priority\nsorted: sort.by: 'priority tasks\nloop sorted 'item ->\n    print [item\\priority \":\" item\\task]\n; 1 : Urgent!\n; 2 : Important\n; 3 : Low priority",
            "spanishWords: [\"uno\",\"dos\",\"tres\",\"Uno\",\"perversión\",\"ábaco\",\"abismo\", \"aberración\"]\nsort.as: 'es spanishWords\n; => [\"ábaco\" \"aberración\" \"abismo\" \"dos\" \"perversión\" \"tres\" \"uno\" \"Uno\"]",
            "sort.sensitive [\"c\" \"C\" \"CoffeeScript\" \"nim\" \"Arturo\" \"coffeescript\" \"arturo\" \"Nim\"]\n; => [\"Arturo\" \"C\" \"CoffeeScript\" \"Nim\" \"arturo\" \"c\" \"coffeescript\" \"nim\"]",
            "sort.values #[ name: \"John\" surname: \"Doe\" age: 35 income: 5000]\n; => #[age: 35 income: 5000 surname: \"Doe\" name: \"John\" ]",
        ],
        attrs={"sensitive": {"types": [":logical"], "description": "case-sensitive sorting"}, "descending": {"types": [":logical"], "description": "sort in descending order"}, "values": {"types": [":logical"], "description": "sort dictionary by values"}, "by": {"types": [":string", ":literal"], "description": "sort array of dictionaries by given key"}})
@impl("sort")
def _sort(ev, args):
    collection = args[0]
    setter = None
    collection, setter = inplace(ev, collection)

    descending = attr_true(ev, "descending")
    # ``sort`` is case-insensitive unless ``.sensitive`` is given
    sensitive = attr_true(ev, "sensitive")
    by = attr(ev, "by", None)
    by_values = attr_true(ev, "values")
    lang = attr(ev, "as", None)
    if lang is not None:
        # `.as: 'xx` uses upstream's language-aware (accent-folding) ordering
        lang_name = lang.data if isinstance(lang, (V.Literal, V.String, V.Word)) else V.to_string(lang)
        from functools import cmp_to_key as _ctk

        def _unicode_cmp(a, b):
            av = a[1] if by_values else V.String(a[0]) if isinstance(a, tuple) else a
            bv = b[1] if by_values else V.String(b[0]) if isinstance(b, tuple) else b
            c = _unisort_compare(V.to_string(av), V.to_string(bv), sensitive,
                                 lang_name)
            return -c if descending else c

        if collection.kind in ("block", "inline"):
            collection.data.sort(key=_ctk(_unicode_cmp))
        elif collection.kind == "dictionary":
            items = sorted(collection.data.items(), key=_ctk(_unicode_cmp))
            collection = V.Dictionary(dict(items))
        else:
            fail("cannot sort value", "Type Error")
        result = collection
        if setter:
            setter(result)
        return result

    key_parts = None
    if by is not None:
        if isinstance(by, (V.Literal, V.String, V.Char, V.Word, V.Integer)):
            key_parts = [by]
        elif isinstance(by, V.Block):
            key_parts = list(by.data)

    def keyfunc(item):
        target = item
        if key_parts:
            for part in key_parts:
                target = get_value(ev, target, part)
            return _sort_key_value(target, sensitive=sensitive)
        if is_num(item):
            return (0, to_number(item))
        if item.kind in ("string", "char"):
            text = item.data
            return (1, text if sensitive else text.lower())
        if item.kind == "logical":
            return (2, 1 if item.data is True else (0 if item.data is False else -1))
        if item.kind in ("block", "inline"):
            return (3, tuple(_sort_key_value(x) for x in item.data))
        return (4, V.to_string(item))

    if collection.kind in ("block", "inline"):
        if key_parts:
            # ``sort.by: 'field`` works on dictionaries/objects by fetching
            # the key from every item, whether it is an object, a dictionary
            # or plain data (upstream: sortedByKey fetches the key once per
            # item and sorts by cmp of the fetched values)
            from functools import cmp_to_key
            from . import compare as _cmp

            def _by_key(item):
                target = item
                for part in key_parts:
                    if target.kind not in ("dictionary", "object", "store",
                                           "environment", "block", "inline",
                                           "string", "range", "binary", "date",
                                           "complex", "errorkind", "error",
                                           "bytecode"):
                        # `sort.by: 'x` on plain numbers/strings: there is no
                        # field to fetch, so the item itself is the key
                        return target
                    target = get_value(ev, target, part, sort_key=True)
                return target

            collection.data.sort(
                key=cmp_to_key(lambda a, b: _cmp(_by_key(a), _by_key(b), sensitive, ev)),
                reverse=descending)
        elif any(item.kind == "object" for item in collection.data):
            # objects order through their prototype's ``compare`` method
            # (upstream's CompareM magic); a stable, total fallback otherwise
            from functools import cmp_to_key
            from . import compare as _cmp
            from . import object_compare as _ocmp

            def _cmp_all(a, b):
                if a.kind == "object" and b.kind == "object":
                    return _ocmp(ev, a, b)
                return _cmp(a, b, sensitive, ev)

            collection.data.sort(key=cmp_to_key(_cmp_all), reverse=descending)
        else:
            collection.data.sort(key=keyfunc, reverse=descending)
        result = collection
    elif collection.kind == "dictionary":
        if by_values:
            items = sorted(collection.data.items(), key=lambda kv: keyfunc(kv[1]), reverse=descending)
        else:
            items = sorted(collection.data.items(), key=lambda kv: keyfunc(V.String(kv[0])), reverse=descending)
        result = V.Dictionary(dict(items))
    else:
        fail("cannot sort value", "Type Error")

    if setter:
        setter(result)
    return result


@pymeta(args={"collection": [":block"]}, returns=":logical",
        doc="check if given collection is already sorted",
        example=[
            "sorted? [1 2 3 4 5]         ; => true\nsorted? [4 3 2 1 5]         ; => false\nsorted? [5 4 3 2 1]         ; => false",
            "sorted?.descending [5 4 3 2 1]      ; => true\nsorted?.descending [4 3 2 1 5]      ; => false\nsorted?.descending [1 2 3 4 5]      ; => false",
        ],
        attrs=[])
@impl("sorted?")
def _sorted_q(ev, args):
    items = _items_of(ev, args[0])
    descending = attr_true(ev, "descending")
    for a, b in zip(items, items[1:]):
        c = compare(a, b, ev=ev)
        if (c < 0) if descending else (c > 0):
            return V.Logical(False)
    return V.Logical(True)


@pymeta(args={"collection": [":literal", ":pathliteral", ":block"]}, returns=[":block", ":nothing"],
        doc="randomize the order of elements in given collection",
        example=[
            "shuffle [1 2 3 4 5 6]         ; => [1 5 6 2 3 4 ]",
            "arr: [2 5 9]\nshuffle 'arr\nprint arr                     ; 5 9 2",
        ],
        attrs={})
@impl("shuffle")
def _shuffle(ev, args):
    value = args[0]
    setter = None
    value, setter = inplace(ev, value)
    if value.kind in ("block", "inline"):
        _random.shuffle(value.data)
        result = value
    elif value.kind == "string":
        chars = list(value.data)
        _random.shuffle(chars)
        result = V.String("".join(chars))
    else:
        fail("cannot shuffle value", "Type Error")
    if setter:
        setter(result)
    return result


@pymeta(args={"collection": [":string", ":literal", ":pathliteral", ":block"]}, returns=[":string", ":block", ":nothing"],
        doc="get given collection without duplicates",
        example=[
            "arr: [1 2 4 1 3 2]\nprint unique arr              ; 1 2 4 3",
            "arr: [1 2 4 1 3 2]\nunique 'arr\nprint arr                     ; 1 2 4 3",
            "unique.id \"user-\"   ; => user-67915b7a409e222b2f9a6bed",
        ],
        attrs={"id": {"types": [":logical"], "description": "generate unique id using given prefix"}})
@impl("unique")
def _unique(ev, args):
    arg = args[0]
    cls = arg.__class__
    if attr_true(ev, "id"):
        # upstream: unique.id "prefix" generates a fresh unique id string
        import secrets
        return V.String(V.to_string(arg) + secrets.token_hex(12))
    if isinstance(arg, V.String):
        # upstream: dedupe individual (unicode) characters, first occurrence wins
        return V.String("".join(dict.fromkeys(arg.data)))
    if cls is not V.Literal and cls is not V.PathLiteral:
        # a plain argument is never mutated, so skip the defensive copy
        if arg.kind not in ("block", "inline"):
            fail("cannot get unique items of non-block", "Type Error")
        return V.Block(_dedupe(arg.data))
    value, setter = inplace(ev, arg)
    if value.kind in ("block", "inline"):
        value.data[:] = _dedupe(value.data)
    elif value.kind == "string":
        value.data = "".join(dict.fromkeys(value.data))
    else:
        fail("cannot get unique items of non-block", "Type Error")
    if setter:
        setter(value)
    return value


@pyword(name="distinct")
def distinct(ev: "Evaluator", x: V.Value) -> V.Value:
    """return the collection with duplicates removed (pyart alias of `unique`)"""
    return _unique(ev, [x])


@pymeta(args={"collection": [":literal", ":pathliteral", ":block"]}, returns=":block",
        doc="flatten given collection by recursively eliminating nested blocks",
        example=[
            "arr: [[1 2 3] [4 5 6]]\nprint flatten arr\n; 1 2 3 4 5 6",
            "arr: [[1 2 3] [4 5 6]]\nflatten 'arr\n; arr: [1 2 3 4 5 6]",
            "flatten [1 [2 3] [4 [5 6]]]\n; => [1 2 3 4 5 6]",
            "flatten.once [1 [2 3] [4 [5 6]]]\n; => [1 2 3 4 [5 6]]",
        ],
        attrs={"once": {"types": [":logical"], "description": "do not perform recursive flattening"}, "depth": {"types": [":integer"], "description": "limit recursion to given depth"}})
@impl("flatten")
def _flatten(ev, args):
    """Flatten nested blocks (deep by default, ``.once`` for one level)."""
    value = args[0]
    setter = None
    value, setter = inplace(ev, value)
    depth = attr(ev, "depth", None)
    limit = to_int(depth) if depth is not None else -1
    if attr_true(ev, "once"):
        limit = 1
    # Level-by-level expansion: list operations are C-level, so this beats a
    # Python-level recursive walk over every item.
    level = list(_items_of(ev, value))
    depth = 0
    while True:
        nxt: List[V.Value] = []
        extend = nxt.extend
        append = nxt.append
        nested = False
        expand = limit < 0 or depth < limit
        for item in level:
            if item.kind == "block" or item.kind == "inline":
                data = item.data
                if not data:
                    continue
                if expand:
                    extend(data)
                    nested = True
                    continue
            append(item)
        if not nested:
            result = V.Block(nxt)
            break
        level = nxt
        depth += 1
    if setter:
        setter(result)
    return result


@pymeta(args={"value": [":literal", ":pathliteral", ":any"], "times": [":integer"]}, returns=[":string", ":block"],
        doc="repeat value the given number of times and return new one",
        example=[
            "print repeat \"hello\" 3\n; hellohellohello",
            "repeat [1 2 3] 3\n; => [1 2 3 1 2 3 1 2 3]",
            "repeat 5 3\n; => [5 5 5]",
            "repeat [[1 2 3]] 3\n; => [[1 2 3] [1 2 3] [1 2 3]]",
        ],
        attrs={})
@impl("repeat")
def _repeat(ev, args):
    value, count = args[0], args[1]
    setter = None
    value, setter = inplace(ev, value)
    n = to_int(count)
    if value.kind == "string":
        result = V.String(value.data * n)
    elif value.kind in ("block", "inline"):
        result = V.Block(value.data * n)
    elif value.kind == "binary":
        result = V.Binary(bytes(value.data) * n)
    elif value.kind == "char":
        result = V.String(value.data * n)
    else:
        result = V.Block([value] * n)
    if setter:
        setter(result)
        return V.NOTHING
    return result


@pymeta(args={"from": [":integer", ":char"], "to": [":integer", ":floating", ":char"]}, returns=":range",
        doc="get list of values in given range (inclusive)",
        example=[
            "; range of :integers\n\nrange 0 5           ; 0..5\n0..5                ; 0..5\n@0..5               ; [0 1 2 3 4 5]",
            "; range of :chars\n\n'a'..'e'            ; 'a'..'e'\n@'a'..'e'           ; [a b c d e]",
            "; range with steps\n\n@range.step: 2 1 5   ; [1 3 5]",
            "; iterate a range\n\n0..5 | loop 'i -> print ~\"|i|. hello\"\n; 0. hello\n; 1. hello\n; 2. hello\n; 3. hello\n; 4. hello\n; 5. hello",
            "; check bounds\n\nin? 5 0..10     ; => true",
        ],
        attrs={"step": {"types": [":integer"], "description": "use step between range values"}})
@impl("range")
def _range(ev, args):
    a, b = args[0], args[1]
    step = attr(ev, "step", None)
    n = to_int(step) if step is not None else 1
    if n == 0:
        # upstream refuses a zero step outright
        raise ArturoError("Value Error",
                          "Problem when creating Range\n \n"
                          "Attribute step can't be 0!")
    def bound(value):
        if value.kind == "floating" and value.data in (float("inf"), float("-inf")):
            return value.data
        return to_int(value)

    _NUMERIC_KINDS = ("integer", "floating", "rational")
    numeric = a.kind in _NUMERIC_KINDS and b.kind in _NUMERIC_KINDS
    if isinstance(a, V.Range):
        return V.Range(a.start, a.stop, n, getattr(a, "numeric", True),
                       getattr(a, "char", False))
    char = a.kind == "char" and b.kind == "char"
    return V.Range(bound(a), bound(b), n, numeric, char)


def _fill(dims: List[int], value: V.Value, level: int = 0) -> V.Block:
    if level >= len(dims):
        return V.copy_value(value)
    return V.Block([_fill(dims, value, level + 1) for _ in range(dims[level])])


def _array_values(ev, args):
    value = args[0]
    of = attr(ev, "of", None)
    if value.kind == "string" and of is None:
        # upstream reads the given file's lines (``array "script.art"``)
        import os

        from ..errormsg import file_not_found

        if not os.path.isfile(value.data):
            raise file_not_found(value.data)
        with open(value.data, "r", encoding="utf-8") as fh:
            return V.Block([V.String(line) for line in fh.read().splitlines()])
    if of is not None:
        if of.kind in ("block", "inline"):
            dims = [to_int(x) for x in of.data]
        else:
            dims = [to_int(of)]
        return _fill(dims, value)
    if isinstance(value, V.Block):
        return V.Block(ev.collect_block(value))
    if value.kind == "range":
        return V.Block(range_items(value))
    return V.Block([value])


@pymeta(args={"source": [":any"]}, returns=":block",
        doc="create array from given block, by reducing/calculating all internal values",
        example=[
            "none: @[]               ; none: []\na: @[1 2 3]             ; a: [1 2 3]\n\nb: 5\nc: @[b b+1 b+2]         ; c: [5 6 7]\n\nd: @[\n    3+1\n    print \"we are in the block\"\n    123\n    print \"yep\"\n]\n; we are in the block\n; yep\n; => [4 123]",
            "; initializing empty array with initial value\nx: array.of: 2 \"done\"\ninspect.muted x\n; [ :block\n;     done :string\n;     done :string\n; ]",
            "; initializing empty n-dimensional array with initial value\nx: array.of: [3 4] 0          ; initialize a 3x4 2D array\n                                ; with zeros\n; => [[0 0 0 0] [0 0 0 0] [0 0 0 0]]",
        ],
        attrs={"of": {"types": [":integer", ":block"], "description": "initialize an empty n-dimensional array with given dimensions"}})
@impl("array")
def _array(ev, args):
    return _array_values(ev, args)


# ---------------------------------------------------------------------------
# set operations
# ---------------------------------------------------------------------------


def _dedupe(items):
    """Remove duplicates keeping the first occurrence (O(n) for keyable values)."""
    seen = set()
    out = []
    try:
        for item in items:
            key = V.eq_key(item)
            if key not in seen:
                seen.add(key)
                out.append(item)
        return out
    except TypeError:
        pass
    out: List[V.Value] = []
    for item in items:
        if not any(V.same_value(item, x) for x in out):
            out.append(item)
    return out


# ---------------------------------------------------------------------------
# zip / unzip / tally / total / rotate / clip
# ---------------------------------------------------------------------------


@pymeta(args={"collection": [":string", ":block"]}, returns=":dictionary",
        doc="find number of occurrences of each value within given block and return as dictionary",
        example=[
            "tally \"helloWorld\"\n; => [h:1 e:1 l:3 o:2 W:1 r:1 d:1]",
            "tally [1 2 4 1 3 5 6 2 6 3 5 7 2 4 2 4 5 6 2 1 1 1]\n; => [1:5 2:5 4:3 3:2 5:3 6:3 7:1]",
        ],
        attrs={})
@impl("tally")
def _tally(ev, args):
    items = _items_of(ev, args[0])
    result = V.Dictionary({})
    for item in items:
        key = V.to_string(item)
        if key in result.data:
            result.data[key] = V.Integer(to_int(result.data[key]) + 1)
        else:
            result.data[key] = V.Integer(1)
    return result


@pyword(name="total")
def total(ev: "Evaluator", x: V.Value) -> int:
    """count the items of a collection (pyart extension)"""
    return len(_items_of(ev, x))


@pymeta(args={"collection": [":string", ":literal", ":pathliteral", ":block"], "offset": [":integer"]}, returns=[":string", ":block", ":nothing"],
        doc="rotate collection elements by given offset",
        example=[
            "rotate [a b c d e] 1            ; => [e a b c d]\nrotate.left [a b c d e] 1       ; => [b c d e a]\n\nrotate 1..6 4                   ; => [3 4 5 6 1 2]",
        ],
        attrs={"left": {"types": [":logical"], "description": "left rotation"}})
@impl("rotate")
def _rotate(ev, args):
    collection = args[0]
    setter = None
    collection, setter = inplace(ev, collection)
    amount = args[1]
    items = _items_of(ev, collection)
    if not items:
        return collection
    n = to_int(amount) % len(items)
    if attr_true(ev, "left"):
        rotated = items[n:] + items[:n]
    else:
        rotated = items[-n:] + items[:-n] if n else items[:]
    if collection.kind == "string":
        result = V.String("".join(V.to_string(x) for x in rotated))
    else:
        result = V.Block(rotated)
    if setter:
        setter(result)
    return result


@pyword(name="clip")
def clip(ev: "Evaluator", collection: V.Value, minimum: V.Value, maximum: V.Value) -> V.Value:
    """clamp every numeric item of a collection into [MINIMUM, MAXIMUM] (pyart extension)"""
    out = []
    for item in _items_of(ev, collection):
        value = to_number(item)
        if value < to_number(minimum):
            item = minimum
        elif value > to_number(maximum):
            item = maximum
        out.append(item)
    return V.Block(out)


@pymeta(args={"collection": [":block", ":range"]}, returns=[":null", ":any"],
        doc="get a random element from given collection",
        example=[
            "sample [1 2 3]        ; (return a random number from 1 to 3)\nprint sample [\"apple\" \"appricot\" \"banana\"]\n; apple",
        ],
        attrs={})
@impl("sample")
def _sample(ev, args):
    items = _items_of(ev, args[0])
    if not items:
        return V.NULL
    return _random.choice(items)


@pymeta(args={"collection": [":block"]}, returns=":block",
        doc="get all possible permutations of the elements in given collection",
        example=[
            "permutate [A B C]\n; => [[A B C] [A C B] [B A C] [B C A] [C A B] [C B A]]\n\npermutate.repeated [A B C]\n; => [[A A A] [A A B] [A A C] [A B A] [A B B] [A B C] [A C A] [A C B] [A C C] [B A A] [B A B] [B A C] [B B A] [B B B] [B B C] [B C A] [B C B] [B C C] [C A A] [C A B] [C A C] [C B A] [C B B] [C B C] [C C A] [C C B] [C C C]]",
            "permutate.by:2 [A B C]\n; => [[A B] [A C] [B A] [B C] [C A] [C B]]\n\npermutate.repeated.by:2 [A B C]\n; => [[A A] [A B] [A C] [B A] [B B] [B C] [C A] [C B] [C C]]\n\npermutate.repeated.by:3 [A B]\n; => [[A A A] [A A B] [A B A] [A B B] [B A A] [B A B] [B B A] [B B B]]",
            "permutate.count [A B C]\n; => 6\n\npermutate.count.repeated.by:2 [A B C]\n; => 9",
        ],
        attrs={"by": {"types": [":integer"], "description": "number of elements per permutation"},
               "repeated": {"types": [":logical"], "description": "allow repetitions"},
               "count": {"types": [":logical"], "description": "return the total number of permutations"}})
@impl("permutate")
def _permutate(ev, args):
    from itertools import permutations, product

    items = _items_of(ev, args[0])
    by = attr(ev, "by", None)
    size = to_int(by) if by is not None else len(items)
    repeated = attr_true(ev, "repeated")
    if attr_true(ev, "count"):
        return V.Integer(_count_permutations(len(items), size, repeated))
    if size < 0 or (size > len(items) and not repeated):
        return V.Block([])
    if repeated:
        combos = product(items, repeat=size)
    else:
        combos = permutations(items, size)
    return V.Block([V.Block(list(c)) for c in combos])


def _count_permutations(n: int, size: int, repeated: bool) -> int:
    """Upstream ``countPermutations`` (helpers/combinatorics.nim)."""
    from math import factorial

    if size < 0 or (size > n and not repeated):
        return 0
    if repeated:
        return n ** size
    return factorial(n) // factorial(n - size)


def _take_text(collection, chunk):
    if collection.kind == "string":
        return V.String("".join(V.to_string(x) for x in chunk))
    if collection.kind == "binary":
        return V.Binary(bytes(to_int(x) for x in chunk))
    if collection.kind in ("block", "inline"):
        return V.Block(list(chunk))
    return V.Block(list(chunk))


@pymeta(args={"collection": [":string", ":literal", ":pathliteral", ":object", ":block", ":range"], "number": [":integer"]}, returns=[":string", ":object", ":block", ":nothing"],
        doc="keep first N elements from given collection",
        example=[
            "str: \"some text\"\ntake str 4              ; => some\ntake str neg 4          ; => text\n\ntake 1..3 2             ; => [1 2]",
            "arr: @1..10\ntake 'arr 3                   \narr                     ; => arr: [1 2 3]",
            "take [1 2 3] 3          ; => [1 2 3]\ntake [1 2 3] 4          ; => [1 2 3]",
            "it: iterator 1..6\ntake it 3               ; => [1 2 3]",
        ],
        attrs={"last": {"types": [":logical"], "description": ""}, "times": {"types": [":logical"], "description": ""}})
@builtin("take", arity=2)
def _take(ev, args):
    collection = args[0]
    value, setter = inplace(ev, collection)
    times = attr(ev, "times", None)
    n = to_int(args[1]) if len(args) > 1 else (to_int(times) if times is not None else 1)
    if attr_true(ev, "last"):
        # `.last` takes from the end; a negative count flips it back
        n = -abs(n) if n >= 0 else abs(n)
    k = value.kind
    if k == "string":
        # upstream: a negative count takes the LAST |n| characters and
        # saturates to the whole string when |n| exceeds its length
        text = value.data
        if n >= 0:
            result = V.String(text[:n])
        else:
            result = V.String(text if -n >= len(text) else text[len(text) + n:])
    elif k == "range":
        items = range_items(value)
        if n >= 0:
            chunk = items[:n]
        else:
            chunk = items[len(items) + n:] if len(items) >= -n else items
        result = V.Block(chunk)
    else:
        items = _items_of(ev, value)
        if n >= 0:
            chunk = items[:n]
        else:
            chunk = items[len(items) + n:] if len(items) >= -n else items
        result = _take_text(value, chunk)
    if setter:
        setter(result)
        return V.NOTHING
    return result


@pymeta(args={"collection": [":string", ":literal", ":pathliteral", ":object", ":block"]}, returns=[":string", ":object", ":block", ":nothing"],
        doc="remove first item from given collection",
        example=[
            "drop \"xhello\"               ; => \"hello\"\ndrop drop \"xhello\"          ; => \"ello\"",
            "str: \"some text\"\ndrop.times:5 str            ; => text\ndrop.times: neg 5 str       ; => some",
            "arr: @1..10\ndrop.times:3 'arr\narr                         ; => [4 5 6 7 8 9 10]",
            "drop [1 2 3]                ; => [2 3]",
            "drop.times:1 [1 2 3]        ; => [2 3]\ndrop.times:2 [1 2 3]        ; => [3]\ndrop.times:3 [1 2 3]        ; => []\ndrop.times:4 [1 2 3]        ; => []",
            "drop.times: neg 1 [1 2 3]   ; => [1 2]\ndrop.times: neg 2 [1 2 3]   ; => [1]",
            "it: iterator 1..6\ndrop.times:2 it\nto :block it                ; => [3 4 5 6]",
        ],
        attrs={"last": {"types": [":logical"], "description": ""}, "times": {"types": [":integer"], "description": "remove multiple items"}})
@builtin("drop", arity=1)
def _drop(ev, args):
    collection = args[0]
    value, setter = inplace(ev, collection)
    times = attr(ev, "times", None)
    n = to_int(times) if times is not None else 1
    k = value.kind
    if attr_true(ev, "last"):
        # `.last` drops from the end; a negative count flips it back
        n = -abs(n) if n >= 0 else abs(n)
    count = -n if n < 0 else n
    if k == "string":
        text = value.data
        total = len(text)
        if n >= 0:
            chunk = text[min(n, total):]
        else:
            chunk = text[:max(total - count, 0)]
        result = V.String(chunk)
    else:
        items = _items_of(ev, value)
        total = len(items)
        if n >= 0:
            chunk = items[min(n, total):]
        else:
            chunk = items[:max(total - count, 0)]
        result = _take_text(value, chunk)
    if setter:
        setter(result)
        return V.NOTHING
    return result


@pymeta(args={"collection": [":string", ":literal", ":pathliteral", ":block"]}, returns=[":string", ":block", ":nothing"],
        doc="remove last item from given collection",
        example=[
            "chop \"hellox\"               ; => \"hello\"\nchop chop \"hellox\"          ; => \"hell\"",
            "str: \"some text\"\nchop.times:5 str            ; => some\nchop.times: neg 5 str       ; => text",
            "arr: @1..10\nchop.times:3 'arr\narr                         ; => [1 2 3 4 5 6 7]",
            "chop [1 2 3]                ; => [1 2]",
            "chop.times:1 [1 2 3]        ; => [1 2]\nchop.times:2 [1 2 3]        ; => [1]\nchop.times:3 [1 2 3]        ; => []\nchop.times:4 [1 2 3]        ; => []",
            "chop.times: neg 1 [1 2 3]   ; => [2 3]\nchop.times: neg 2 [1 2 3]   ; => [3]",
        ],
        attrs=[])
@impl("chop")
def _chop(ev, args):
    value = args[0]
    setter = None
    value, setter = inplace(ev, value)
    times = attr(ev, "times", None)
    n = to_int(times) if times is not None else 1
    # upstream: `.times: k` chops like `drop.times: neg k` does
    if value.kind in ("block", "inline") and value.data:
        total = len(value.data)
        if n < 0:
            del value.data[:min(-n, total)]
        else:
            del value.data[max(total - n, 0):]
        result = value
    elif value.kind == "string":
        text = value.data
        if n < 0:
            result = V.String(text[min(-n, len(text)):])
        else:
            result = V.String(text[:max(len(text) - n, 0)])
    else:
        result = value
    if setter:
        setter(result)
    return result


@pymeta(args={"parent": [":literal", ":pathliteral", ":dictionary"], "additional": [":dictionary"]}, returns=":dictionary",
        doc="merge given dictionary into parent",
        example=[
            "person: #[ name: \"john\" surname: \"doe\" ]\n\nprint extend person #[ age: 35 ]\n; [name:john surname:doe age:35]",
        ],
        attrs={})
@impl("extend")
def _extend(ev, args):
    a, b = args[0], args[1]
    if a.kind in ("literal", "pathliteral"):
        # in-place form: `extend 'path dict` merges into the bound value
        # (upstream: mutate ``InPlaced.d`` and push nothing)
        if b.kind not in ("dictionary", "object"):
            fail("cannot extend value", "Type Error")
        getter, setter = ev.inplace_target(a)
        target = getter()
        if type(target) is not V.Dictionary and not isinstance(target, V.Object):
            fail("cannot extend value", "Type Error")
        for k, v in b.data.items():
            target.data[k] = v
        setter(target)
        return VOID
    if a.kind in ("dictionary", "object") and b.kind in ("dictionary", "object"):
        a.data.update(b.data)
        return a
    if a.kind in ("block", "inline") and b.kind in ("block", "inline"):
        a.data.extend(b.data)
        return a
    fail("cannot extend value", "Type Error")


@pymeta(args={"collection": [":string", ":literal", ":pathliteral", ":block"]}, returns=[":string", ":block", ":nothing"],
        doc="reduce adjacent duplicate elements in given collection",
        example=[
            "print squeeze [1 1 2 3 4 2 3 4 4 5 5 6 7]\n; 1 2 3 4 2 3 4 5 6 7",
            "arr: [4 2 1 1 3 6 6]\nsqueeze 'arr            ; a: [4 2 1 3 6]",
            "print squeeze \"hello world\"\n; helo world",
        ],
        attrs={})
@impl("squeeze")
def _squeeze(ev, args):
    """Collapse adjacent duplicate elements."""
    value = args[0]
    setter = None
    value, setter = inplace(ev, value)
    if value.kind == "string":
        out = []
        for ch in value.data:
            if not out or out[-1] != ch:
                out.append(ch)
        result = V.String("".join(out))
    else:
        items = _items_of(ev, value)
        out = []
        for item in items:
            if not out or not V.same_value(out[-1], item):
                out.append(item)
        result = V.Block(out)
    if setter:
        setter(result)
    return result


@pymeta(args={"collection": [":literal", ":pathliteral"]}, returns=":any",
        doc="remove and return the last item from given collection",
        example=[
            "a: [0 1 2 3 4 5]\nb: pop 'a\n\ninspect a\n; [ :block\n;         0 :integer\n;         1 :integer\n;         2 :integer\n;         3 :integer\n;         4 :integer\n; ]\ninspect b     ; 5 :integer\n\n\nb: pop.n: 2 'a\n\ninspect a\n; [ :block\n;         0 :integer\n;         1 :integer\n;         2 :integer\n; ]\ninspect b\n; [ :block\n;         3 :integer\n;         4 :integer\n; ]",
            "a: \"Arturoo\"\nb: pop 'a\n\ninspect a     ; Arturo :string\ninspect b     ; o :char\n\nb: pop.n: 3 'a\n\ninspect a     ; Art :string\ninspect b     ; uro :string",
        ],
        attrs={"n": {"types": [":integer"], "description": "remove multiple items. (Must be greater than 0.)"}})
@builtin("pop")
def _pop(ev, args):
    value, setter = inplace(ev, args[0])
    if setter is None:
        # upstream takes {Literal, PathLiteral} only: `pop [1 2 3]` is a Type Error
        fail("cannot pop from a temporary value", "Type Error")
    n = attr(ev, "n", None)
    count = to_int(n) if n is not None else 1
    if count <= 0:
        fail("attribute 'n' can't be 0 or negative", "Value Error")
    if value.kind in ("block", "inline"):
        # asking for more than there is gets us whatever there is
        taken = value.data[-count:]
        del value.data[-count:]
        if setter:
            setter(value)
        if n is None:
            return taken[-1] if taken else V.NULL
        return V.Block(taken)
    if value.kind == "string":
        taken = value.data[-count:]
        value.data = value.data[:-count]
        if setter:
            setter(value)
        if n is None:
            return V.Char(taken[-1]) if taken else V.NULL
        return V.String(taken)
    fail("cannot pop from value", "Type Error")


@pyword(name="dump")
def dump(x: V.Value) -> V.Value:
    """identity - evaluate to the given value (pyart extension)"""
    return x

@pymeta(args={"source": [":string", ":block"]}, returns=":dictionary",
        doc="create dictionary from given block or file, by evaluating and retrieving all defined symbols",
        example=[
            "none: #[]               ; none: []\na: #[\n    name: \"John\"\n    age: 34\n]\n; a: [name: \"John\", age: 34]\n\nd: #[\n    name: \"John\"\n    print \"we are in the block\"\n    age: 34\n    print \"yep\"\n]\n; we are in the block\n; yep\n; d: [name: \"John\", age: 34]",
            "inspect fromBlock: #.raw [a b c d]\n; [ :dictionary\n;         a  :        b :word\n;         c  :        d :word\n; ]",
            "e: #.lower [\n    Name: \"John\"\n    suRnaMe: \"Doe\"\n    AGE: 35\n]\n; e: [name:John, surname:Doe, age:35]",
            "entity: \"EU\"\n\nlocation: dictionary.with: [entity][\n    country: \"Spain\"\n]\n\nprint location\\entity   ; => EU",
        ],
        attrs={"with": {"types": [":block"], "description": "embed given symbols"},
               "raw": {"types": [":logical"], "description": "create dictionary from raw block"},
               "lower": {"types": [":logical"], "description": "automatically convert all keys to lowercase"}})
@builtin("dictionary", arity=1)
def _dictionary(ev, args):
    value = args[0]
    if value.kind == "dictionary":
        return value
    if value.kind == "string":
        # upstream loads a json file (``dictionary "data.json"``)
        import json
        import os

        from ..errormsg import file_not_found

        if not os.path.isfile(value.data):
            raise file_not_found(value.data)
        with open(value.data, "r", encoding="utf-8") as fh:
            from ..marshal import to_value

            return to_value(json.load(fh))
    if not isinstance(value, V.Block):
        fail("cannot convert to dictionary", "Type Error")
    if attr_true(ev, "raw"):
        raw = V.Dictionary({})
        items = value.data
        index = 0
        while index + 1 < len(items):
            key = items[index]
            name = key.data if isinstance(key, (V.Word, V.Literal, V.String,
                                                V.Label, V.Symbol)) else V.to_string(key)
            raw.data[name] = items[index + 1]
            index += 2
        return raw
    result = V.Dictionary({})
    items = value.data
    i = 0
    while i < len(items):
        item = items[i]
        if not isinstance(item, V.Label):
            i += 1
            continue
        key = item.data
        j = i + 1
        group: List[V.Value] = []
        while j < len(items) and not isinstance(items[j], V.Label):
            group.append(items[j])
            j += 1
        if not group:
            result.data[key] = V.NULL
        elif len(group) == 1 and isinstance(group[0], (V.Block, V.Inline)):
            # blocks are lazy values: they are *not* executed here
            result.data[key] = group[0]
        else:
            # internal evaluation must not leak onto the shared value stack -
            # an enclosing `@[...]` would sweep the intermediate pushes in
            ctx = ev.ctx
            saved = ctx.no_push
            ctx.no_push = True
            try:
                result.data[key] = ev.do_block(V.Block(group))
            finally:
                ctx.no_push = saved
        i = j
    # `.with` embeds the *current* values of the given symbols
    with_attr = attr(ev, "with", None)
    if isinstance(with_attr, V.Block):
        for item in with_attr.data:
            if not isinstance(item, (V.Word, V.Literal)):
                fail("cannot embed non-symbol in dictionary", "Type Error")
            name = item.data
            if name not in ev.ctx.syms:
                from ..errormsg import symbol_not_found
                raise symbol_not_found(name)
            result.data[name] = ev.ctx.syms[name]
    if attr_true(ev, "lower"):
        result = V.Dictionary({k.lower(): v for k, v in result.data.items()})
    return result

@pymeta(args={"collection": [":block"]}, returns=[":integer", ":block"],
        doc="get all possible combinations of the elements in given collection",
        example=[
            "combine [A B C]\n; => [[A B C]]\n\ncombine.repeated [A B C]\n; => [[A A A] [A A B] [A A C] [A B B] [A B C] [A C C] [B B B] [B B C] [B C C] [C C C]]",
            "combine.by:2 [A B C]\n; => [[A B] [A C] [B C]]\n\ncombine.repeated.by:2 [A B C]\n; => [[A A] [A B] [A C] [B B] [B C] [C C]]\n\ncombine.repeated.by: 3 [A B]\n; => [[A A A] [A A B] [A B B] [B B B]]",
            "combine.count [A B C]\n; => 1\n\ncombine.count.repeated.by:2 [A B C]\n; => 6",
        ],
        attrs={"by": {"types": [":integer"], "description": "define size of each set"}, "repeated": {"types": [":logical"], "description": "allow for combinations with repeated elements"}, "count": {"types": [":logical"], "description": "just count the number of combinations"}})
@impl("combine")
def _combine(ev, args):
    """All combinations of the given block (``.by`` / ``.repeated``)."""
    import itertools

    collection = args[0]
    items = (list(collection.data) if collection.kind in ("block", "inline")
             else seq_of(collection))
    by = attr(ev, "by", None)
    size = to_int(by) if by is not None else len(items)
    if size < 0:
        size = 0
    if attr_true(ev, "repeated"):
        combos = list(itertools.combinations_with_replacement(items, size))
    else:
        combos = list(itertools.combinations(items, size))
    if attr_true(ev, "count"):
        return V.Integer(len(combos))
    return V.Block([V.Block(list(c)) for c in combos])

@pymeta(args={"collectionA": [":block"], "collectionB": [":block"]}, returns=":block",
        doc="combine elements of given collections into an array of tuples",
        example=[
            "couple [\"one\" \"two\" \"three\"] [1 2 3]\n; => [[1 \"one\"] [2 \"two\"] [3 \"three\"]]",
        ],
        attrs={})
@impl("couple")
def _couple(ev, args):
    a, b = args[0], args[1]
    left = list(a.data) if a.kind in ("block", "inline") else [a]
    right = list(b.data) if b.kind in ("block", "inline") else [b]
    return V.Block([V.Block([x, y]) for x, y in zip(left, right)])

@pymeta(args={"collection": [":literal", ":pathliteral", ":block"]}, returns=":block",
        doc="separate a collection of tuples into a tuple of collections",
        example=[
            "c: couple [\"one\" \"two\" \"three\"] [1 2 3]\n; c: [[1 \"one\"] [2 \"two\"] [3 \"three\"]]\n\ndecouple c\n; => [\"one\" \"two\" \"three\"] [1 2 3]",
        ],
        attrs={})
@impl("decouple")
def _decouple(ev, args):
    """Transpose a block of blocks: ``[[1 2] [3 4]]`` => ``[[1 3] [2 4]]``."""
    block = args[0]
    if not isinstance(block, V.Block):
        return V.Block([block])
    rows = [list(r.data) if isinstance(r, V.Block) else [r] for r in block.data]
    if not rows:
        return V.Block([])
    width = min(len(rows), min(len(r) for r in rows))
    return V.Block([V.Block([r[i] for r in rows]) for i in range(width)])

def _minmax(ev, value, want_max: bool):
    """Shared body of ``min``/``max``, including the ``.index`` attribute."""
    from . import compare

    if value.kind == "range":
        # upstream: ranges are ordered along their direction, not by comparing
        start, stop, step = value.data
        is_inf = (isinstance(stop, float) and abs(stop) == float("inf")) \
            or (isinstance(start, float) and abs(start) == float("inf"))
        forward = start <= stop
        if is_inf:
            if want_max:
                return V.Integer(0) if attr_true(ev, "index") else (
                    V.Floating(float("inf")) if forward else _range_element(value, 0))
            return V.Integer(0) if attr_true(ev, "index") else (
                _range_element(value, 0) if forward else V.Floating(float("-inf")))
        total = len(range_values(value))
        at_end = want_max == forward
        idx = total - 1 if at_end else 0
        if attr_true(ev, "index"):
            return V.Integer(idx)
        return _range_element(value, idx)
    if value.kind in ("block", "inline"):
        items = value.data
    elif value.kind in ("dictionary", "object"):
        items = list(value.data.values())
    else:
        # upstream takes {Block,Range} only: no strings, no scalars
        fail("cannot get maximum/minimum of value", "Type Error")
    if not items:
        return V.NULL
    best = items[0]
    best_i = 0
    for i, item in enumerate(items[1:], 1):
        c = compare(item, best, ev=ev)
        if c > 0 if want_max else c < 0:
            best = item
            best_i = i
    if attr_true(ev, "index"):
        return V.Integer(best_i)
    return best


@pymeta(args={"collection": [":block", ":range"]}, returns=[":null", ":any"],
        doc="get minimum element in given collection",
        example=[
            "print min [4 2 8 5 1 9]       ; 1",
        ],
        attrs={"index": {"types": [":logical"], "description": "get index of the minimum element"}})
@impl("min")
def _min(ev, args):
    return _minmax(ev, args[0], False)

@pymeta(args={"collection": [":block", ":range"]}, returns=[":null", ":any"],
        doc="get maximum element in given collection",
        example=[
            "print max [4 2 8 5 1 9]       ; 9",
        ],
        attrs={"index": {"types": [":logical"], "description": "get index of the maximum element"}})
@impl("max")
def _max(ev, args):
    return _minmax(ev, args[0], True)

_pred("zero?", lambda x: x == 0)

_pred("one?", lambda x: x == 1)

@pymeta(args={"number": [":null", ":integer", ":floating", ":string", ":dictionary", ":block", ":range"]}, returns=":logical",
        doc="check if given number or collection size is one",
        example=[
            "one? 5              ; => false\none? 4-3            ; => true",
            "one? 1.0            ; => true\none? 0.0            ; => false",
            "items: [\"apple\"]\none? items          ; => true\n\nitems: [1 2 3]\none? items          ; => false",
            "one? ø              ; => false",
        ],
        attrs={})
@impl("one?")
def _one_q(ev, args):
    value = args[0]
    k = value.kind
    if k in ("string", "block", "inline", "range", "dictionary", "object", "binary"):
        return V.Logical(collection_size(value) == 1)
    if is_num(value):
        return V.Logical(to_number(value) == 1)
    # upstream: every other kind (null, nothing, ...) is `false`
    return V.Logical(False)

@pymeta(args={"number": [":null", ":integer", ":floating", ":string", ":dictionary", ":block", ":range"]}, returns=":logical",
        doc="check if given number or collection size is zero",
        example=[
            "zero? 5-5           ; => true\nzero? 4             ; => false",
            "zero? 1.0           ; => false\nzero? 0.0           ; => true",
            "items: [1 2 3]\nzero? items         ; => false    \n\nitems: []\nzero? items         ; => true",
            "zero? ø             ; => true",
        ],
        attrs={})
@impl("zero?")
def _zero(ev, args):
    value = args[0]
    k = value.kind
    # upstream: numbers compare against 0, collections against their size,
    # everything else (null, nothing, ...) is `true`
    if k in ("string", "block", "inline", "range", "dictionary", "object", "binary"):
        return V.Logical(collection_size(value) == 0)
    if is_num(value):
        return V.Logical(to_number(value) == 0)
    return V.Logical(True)

@pymeta(args={"collection": [":string", ":literal", ":pathliteral", ":block"]}, returns=[":block", ":nothing"],
        doc="split collection into parts based on criteria",
        example=[
            "split \"hello\"                 ; => [`h` `e` `l` `l` `o`]",
            "split.words \"hello world\"     ; => [\"hello\" \"world\"]\nsplit.by: \",\" \"hello,world\"   ; => [\"hello\" \"world\"]\nsplit.lines \"hello\\nworld\"    ; => [\"hello\" \"world\"]\nsplit.path \"/usr/bin\"         ; => [\"usr\" \"bin\"]\n\n; windows only:\nsplit.path \"\\\\usr\\\\bin\"       ; => [\"usr\" \"bin\"]",
            "split.every: 2 \"helloworld\"\n; => [\"he\" \"ll\" \"ow\" \"or\" \"ld\"]",
            "split.at: 4 \"helloworld\"\n; => [\"hell\" \"oworld\"]",
            "arr: 1..9\nsplit.at:3 'arr\n; => [ [1 2 3 4] [5 6 7 8 9] ]",
        ],
        attrs={"words": {"types": [":logical"], "description": "split string by whitespace"}, "lines": {"types": [":logical"], "description": "split string by lines"}, "by": {"types": [":char", ":string", ":regex", ":block"], "description": "split using given separator"}, "at": {"types": [":integer"], "description": "split collection at given position"}, "every": {"types": [":integer"], "description": "split collection every *n* elements"}, "path": {"types": [":logical"], "description": "split path components in string"}, "whitespace": {"types": [":logical"], "description": "split string by whitespace"}, "regex": {"types": [":regex", ":string"], "description": "split using given regex"}})
@impl("split")
def _split_builtin(ev, args):
    return _split(ev, args)


def _split(ev, args):
    """`split` - split a collection/string into parts (see Collections.nim)."""
    text = args[0]
    setter = None
    text, setter = inplace(ev, text)
    by = attr(ev, "by", None)
    words = attr_true(ev, "words")
    lines = attr_true(ev, "lines")
    whitespace = attr_true(ev, "whitespace")
    regex = attr(ev, "regex", None)
    every = attr(ev, "every", None)
    at = attr(ev, "at", None)
    want_path = attr(ev, "path", None) is not None

    def finish(out):
        if setter:
            setter(out)
        return out

    if text.kind in ("block", "inline") and by is None and regex is None \
            and every is None and at is None and not words and not lines \
            and not whitespace and not want_path:
        # upstream: without any criterion a block is returned unchanged
        return text

    # upstream evaluates string criteria in this order: words, lines, path,
    # by, at, every -- whichever comes first wins
    if text.kind == "string":
        s_now = text.data
        if words:
            return finish(V.Block([V.String(x) for x in s_now.split()]))
        if lines:
            return finish(V.Block([V.String(x) for x in s_now.splitlines()]))
        if want_path:
            import os

            return finish(V.Block([V.String(part) for part in s_now.split(os.sep) if part]))
        if by is not None and not isinstance(by, V.Regex) and by.kind not in ("block", "inline"):
            sep = V.to_string(by)
            if sep == "":
                return finish(V.Block([V.String(c) for c in s_now]))
            return finish(V.Block([V.String(x) for x in s_now.split(sep)]))
        if by is not None and isinstance(by, V.Regex):
            return finish(V.Block([V.String(x) for x in by.compiled.split(s_now)]))
        if at is not None:
            index = to_int(at)
            return finish(V.Block([V.String(s_now[:index]), V.String(s_now[index:])]))
        if every is not None:
            n = to_int(every)
            if n <= 0:
                fail("chunk size must be greater than 0", "Value Error")
            return finish(V.Block([V.String(s_now[i:i + n]) for i in range(0, len(s_now), n)]))

    if every is not None:
        n = to_int(every)
        if n <= 0:
            # upstream raises: this is not a silent no-op
            fail("chunk size must be greater than 0", "Value Error")
        if text.kind in ("block", "inline"):
            items = list(text.data)
            return finish(V.Block([V.Block(items[i:i + n]) for i in range(0, len(items), n)]))
        s = V.to_string(text)
        return finish(V.Block([V.String(s[i:i + n]) for i in range(0, len(s), n)]))

    if at is not None:
        index = to_int(at)
        if text.kind in ("block", "inline"):
            items = list(text.data)
            return finish(V.Block([V.Block(items[:index]), V.Block(items[index:])]))
        s = V.to_string(text)
        return finish(V.Block([V.String(s[:index]), V.String(s[index:])]))

    s = V.to_string(text)

    if by is not None:
        if isinstance(by, V.Regex):
            return finish(_split_keep(V.String(x) for x in by.compiled.split(s)))
        if by.kind in ("block", "inline"):
            seps = [V.to_string(sep) for sep in by.data]
            seps = [x for x in seps if x]
            if not seps:
                return finish(V.Block([V.String(s)]))
            return finish(V.Block([V.String(x) for x in _tokenize(s, seps)]))
        sep = V.to_string(by)
        if sep == "":
            return finish(V.Block([V.String(c) for c in s]))
        # a single separator keeps empty parts (upstream uses plain `split`)
        return finish(V.Block([V.String(x) for x in s.split(sep)]))

    if regex is not None:
        pattern = regex.compiled if isinstance(regex, V.Regex) else _re.compile(V.to_string(regex))
        return finish(_split_keep(V.String(x) for x in pattern.split(s)))
    if words:
        return finish(V.Block([V.String(x) for x in s.split()]))
    if lines:
        return finish(V.Block([V.String(x) for x in s.splitlines()]))
    if whitespace:
        return finish(V.Block([V.String(x) for x in s.split()]))
    if want_path:
        import os

        return finish(V.Block([V.String(part) for part in s.split(os.sep) if part]))
    # no criteria: split into single-character strings
    return finish(V.Block([V.String(c) for c in s]))


def _split_keep(items):
    """Wrap split parts into a block, preserving empty strings (upstream keeps them)."""
    return V.Block(list(items))


def _tokenize(text: str, seps: List[str]) -> List[str]:
    """Upstream ``strings.tokenize``: split on the first matching separator.

    Matching is tried separator by separator at every byte, and empty tokens
    are dropped -- exactly like the Nim iterator.
    """
    out = []
    i = 0
    last = 0
    n = len(text)
    while i < n:
        for sep in seps:
            if text.startswith(sep, i):
                if i > last:
                    out.append(text[last:i])
                last = i + len(sep)
                i += len(sep) - 1
                break
        i += 1
    if i > last:
        out.append(text[last:i])
    return out

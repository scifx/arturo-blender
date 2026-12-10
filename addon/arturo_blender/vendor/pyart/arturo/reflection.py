"""Arturo-compatible runtime reflection and user-function documentation.

All builtin metadata (description, parameter types, returns, attributes and
examples) is declared inline at the definition site via ``@pymeta`` - there is
no external metadata store. Unimplemented words (stubs) are documented as
such by the stub factory itself.
"""
from __future__ import annotations

import re
from typing import Any

from . import values as V
from .signatures import SIGNATURES


def _implementation_module(value: V.Value) -> str | None:
    """Name of the ``arturo.builtins`` submodule implementing ``value``.

    pyart's builtins are split the same way upstream Arturo's library is
    (``numbers.py`` ports ``Numbers.nim`` and so on), so the submodule stem,
    capitalized, is an honest analogue of upstream's ``module:`` field.
    Stubs (bare ``arturo.builtins``) and non-builtins carry no module claim.
    """
    impl = getattr(value, "impl", None)
    module = getattr(impl, "__module__", "") or ""
    prefix = "arturo.builtins."
    if not module.startswith(prefix):
        return None
    stem = module[len(prefix):].split(".", 1)[0]
    if not stem:
        return None
    return stem[:1].upper() + stem[1:]


def _data_value(item: V.Value):
    """Value conversion used by upstream ``parseAsDictionary``."""
    k = item.kind
    if k in ("string", "char"):
        return V.String(item.data if k == "string" else item.data)
    if k in ("word", "literal", "label", "attribute", "symbol", "symbolliteral"):
        return V.String(item.data)
    if k == "block":
        return parse_data_block(item)
    return item


def parse_data_block(blk):
    """Parse a ``;;`` data block the way upstream's ``parseDataBlock`` does.

    The re-parsed tokens come from Arturo's own parser. If the first token is
    a label, the result is a dictionary (values: >1 -> block, 1 -> value,
    none -> null); otherwise it is a block.
    """
    if not isinstance(blk, V.Block):
        return V.NULL
    items = list(blk.data)
    if not items:
        return V.NULL
    if items[0].kind == "label":
        out: dict[str, V.Value] = {}
        i = 0
        while i < len(items):
            item = items[i]
            if item.kind != "label":
                i += 1
                continue
            key = item.data
            i += 1
            values = []
            while i < len(items) and items[i].kind != "label":
                values.append(_data_value(items[i]))
                i += 1
            if len(values) > 1:
                out[key] = V.Block(values)
            elif values:
                out[key] = values[0]
            else:
                out[key] = V.NULL
        return V.Dictionary(out)
    return V.Block([_data_value(x) for x in items])


def script_info_from_comments(lines) -> V.Dictionary | None:
    """Build the ``script`` builtin's value from the root block's ``;;`` lines."""
    if not lines:
        return None
    # Upstream copies the raw bytes of each doc-comment line into the script
    # string and appends an extra newline after the line terminator it just
    # copied, so every line ends up followed by a doubled newline. Mirror
    # that exactly: the re-parsed curly strings contain twice as many line
    # breaks as the original source.
    text = "".join(line + "\n\n" for line in lines)
    try:
        from .parser import Parser

        parsed = Parser(text).parse()
    except Exception:
        return None
    info = parse_data_block(parsed)
    return info if isinstance(info, V.Dictionary) else V.Dictionary({})


def parse_user_doc_comments(block: V.Block) -> dict[str, Any]:
    """Parse Arturo ``;;`` data comments attached to a function body.

    Supported fields follow Arturo's documented function contract: description,
    options, returns and example. Unknown keys are retained as plain strings so
    custom documentation can be extended without losing information.
    """
    lines = list(getattr(block, "doc_comments", ()))
    result: dict[str, Any] = {}
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        i += 1
        match = re.match(r"([^\W\d][\w?-]*)\s*:\s*(.*)$", line, re.UNICODE)
        if not match:
            continue
        key, value = match.group(1), match.group(2).strip()
        if value.startswith("«"):
            result[key] = value[1:].strip()
            continue
        if value.startswith("[") or value.startswith("{"):
            opening, closing = value[0], "]" if value[0] == "[" else "}"
            collected = [value[1:]]
            depth = value.count(opening) - value.count(closing)
            while depth > 0 and i < len(lines):
                part = lines[i]
                i += 1
                collected.append(part)
                depth += part.count(opening) - part.count(closing)
            if collected:
                collected[-1] = collected[-1].rsplit(closing, 1)[0]
            payload = "\n".join(collected).strip()
            if key == "options":
                result[key] = _parse_options(payload)
            elif key == "example":
                result[key] = _split_examples(payload)
            else:
                result[key] = payload
            continue
        if key == "returns":
            result[key] = re.findall(r":[^\W\d][\w?]*", value, re.UNICODE)
        elif len(value) >= 2 and value[0] == value[-1] == '"':
            # a quoted doc value is an Arturo string: keep the text, not quotes
            result[key] = _unquote(value)
        else:
            result[key] = value
    return result


def _unquote(text: str) -> str:
    """Strip the surrounding quotes of a doc-comment string value."""
    body = text[1:-1]
    out = []
    i = 0
    while i < len(body):
        char = body[i]
        if char == "\\" and i + 1 < len(body):
            nxt = body[i + 1]
            out.append({"n": "\n", "t": "\t", '"': '"', "\\": "\\"}.get(nxt, nxt))
            i += 2
            continue
        out.append(char)
        i += 1
    return "".join(out)


def _parse_options(payload: str) -> list[dict[str, Any]]:
    options = []
    for raw in payload.splitlines():
        line = raw.strip().rstrip(",")
        if not line:
            continue
        match = re.match(r"([^\W\d][\w?-]*)\s*:\s*(.*)$", line, re.UNICODE)
        if not match:
            continue
        name, spec = match.groups()
        desc = ""
        if "«" in spec:
            spec, desc = spec.split("«", 1)
            desc = desc.strip()
        else:
            # `doSomething: :integer "what it does"` - the description may be
            # a plain (quoted) string instead of the `«` shorthand
            quoted = re.search(r'"((?:[^"\\]|\\.)*)"', spec)
            if quoted:
                desc = _unquote(quoted.group(0))
                spec = spec[:quoted.start()] + spec[quoted.end():]
        # `withoutAnythingElse: "..."` has no declared type: upstream defaults
        # it to :logical (an option is a flag unless said otherwise)
        types = [t[1:] for t in
                 re.findall(r":[^\W\d][\w?]*", spec, re.UNICODE)] or ["logical"]
        options.append({"name": name, "types": [":" + x for x in types],
                        "description": desc})
    return options


def _split_examples(text: str) -> list[str]:
    result = []
    current = []
    for line in text.splitlines():
        if re.search(r"\.{4,}", line):
            example = "\n".join(current).strip()
            if example:
                result.append(example)
            current = []
        else:
            current.append(line)
    example = "\n".join(current).strip()
    if example:
        result.append(example)
    return result


def _types(values: list[str]) -> V.Block:
    return V.Block([V.Type(name.removeprefix(":")) for name in values])


def _reverse_alias(name: str, requested: str):
    from . import ast as A
    from . import parser as P

    for symbol, target in A.DYNAMIC_INFIX.items():
        if target == name:
            return requested if requested == symbol else symbol, True
    for symbol, target in A.DYNAMIC_PREFIX.items():
        if target == name:
            return requested if requested == symbol else symbol, False
    for table, infix in ((P.INFIX_ALIASES, True), (P.PREFIX_ALIASES, False)):
        for symbol, target in table.items():
            if target == name:
                return requested if requested == symbol else symbol, infix
    return None, None


def resolve_info_target(ev, value: V.Value):
    """Resolve literals, strings, aliases and runtime values for ``info``."""
    if isinstance(value, V.PathLiteral):
        parts = value.data
        if not parts:
            name = ""
            target_value = None
        else:
            name = V.to_string(parts[-1])
            first = V.to_string(parts[0])
            target_value = ev.ctx.syms.get(first)
            if target_value is None:
                target_value = ev.ctx.library.lookup(first) or ev.ctx.library.constant(first)
            for part in parts[1:]:
                key = V.to_string(part)
                if isinstance(target_value, (V.Dictionary, V.Object)):
                    member = target_value.data.get(key)
                    if member is None and isinstance(target_value, V.Object) \
                            and isinstance(target_value.proto, V.Type):
                        spec = ev.ctx.library.lookup_type(target_value.proto.data) or {}
                        member = (spec.get("methods") or {}).get(key)
                    target_value = member
                else:
                    target_value = None
                    break
    elif isinstance(value, (V.Literal, V.Word, V.Symbol, V.String)):
        name = value.data
        target_value = None
    elif isinstance(value, V.Function):
        name = value.name
        target_value = value
    else:
        raise ValueError("info expects a symbol, path literal, string, or function")

    from . import ast as A
    from . import parser as P
    canonical = (A.DYNAMIC_INFIX.get(name) or A.DYNAMIC_PREFIX.get(name)
                 or P.INFIX_ALIASES.get(name)
                 or P.PREFIX_ALIASES.get(name) or name)
    if target_value is None:
        target_value = ev.ctx.syms.get(canonical)
        if target_value is None:
            target_value = ev.ctx.library.lookup(canonical)
        if target_value is None:
            target_value = ev.ctx.library.constant(canonical)
    if target_value is None:
        return name, canonical, None
    return name, canonical, target_value


def _signature_args(fn: V.Function, name: str) -> dict[str, list[str]]:
    # inline declarations only: the word's own @pymeta/@pyword/factory
    # metadata is the source of truth. Words with nothing declared fall
    # back to the raw arity signature.
    param_types = getattr(fn, "param_types", None)
    if param_types:
        # pyword/pymeta registrations carry a ready-made {name: [:type, ...]} map
        return dict(param_types)
    user_args = getattr(fn, "doc", {}).get("args")
    if user_args:
        # plain Arturo ``function`` values keep their parameter map on doc
        return {key: list(value) for key, value in user_args.items()}
    signature = SIGNATURES.get(name)
    if signature and signature[0] > 0:
        return {f"arg{i + 1}": [":any"] for i in range(signature[0])}
    if getattr(fn, "arity", None) == 0:
        return {}
    return {"": [":nothing"]}


def _attribute_specs(fn: V.Function, name: str) -> list[dict]:
    """Attributes the word *actually implements*, declared inline.

    Strict honesty (user directive 2026-11-30): an attribute is shown only
    when the word declares it (``@pymeta(..., attrs=...)``). Words declaring
    nothing expose nothing; unimplemented attrs stay commented out at the
    definition site until they are wired up."""
    user = getattr(fn, "doc", {}).get("options", [])
    if user:
        return user
    declared = getattr(fn, "attrs", None) or set()
    if declared:
        return [{"name": n, "types": [":logical"], "description": ""} for n in sorted(declared)]
    # nothing declared: nothing implemented, nothing documented
    return []


def metadata_for(name: str, requested: str, value: V.Value) -> V.Dictionary:
    """Construct an ``info.get`` dictionary with Arturo's documented fields."""
    info: dict[str, V.Value] = {
        "name": V.String(name),
        "address": V.String(f"0x{id(value):X}"),
        "type": V.Type(value.kind),
    }
    if not isinstance(value, V.Function):
        return V.Dictionary(info)

    user = getattr(value, "doc", {})
    description = user.get("description")
    # inline declaration wins; otherwise derive from the implementing submodule
    module = user.get("module") or _implementation_module(value)
    if description:
        info["description"] = V.String(str(description))
    if module:
        info["module"] = V.String(module)
    event_dictionary = user.get("event_dictionary")
    if isinstance(event_dictionary, V.Dictionary):
        info["event_dictionary"] = event_dictionary

    arg_map = _signature_args(value, name)
    info["args"] = V.Dictionary({key: _types(types) for key, types in arg_map.items()})
    attrs = _attribute_specs(value, name)
    info["attrs"] = V.Dictionary({
        attr["name"]: V.Dictionary({
            "types": _types(attr.get("types", [])),
            "description": V.String(attr.get("description", "")),
        }) for attr in attrs
    })
    returns = user.get("returns") or [":nothing"]
    info["returns"] = _types(returns)

    # binary key order: ... returns, alias, infix?, example
    alias, infix = _reverse_alias(name, requested)
    if alias:
        info["alias"] = V.String(alias)
        info["infix?"] = V.Logical(bool(infix))

    examples = user.get("example") or []
    if isinstance(examples, str):
        examples = _split_examples(examples)
    info["example"] = V.Block([V.String(example) for example in examples])
    return V.Dictionary(info)


def _type_text(value: V.Value) -> str:
    if isinstance(value, V.Block):
        return " ".join(V.to_string(item) for item in value.data) or ":nothing"
    return V.to_string(value)


def _line(label: str, text: str) -> str:
    # Arturo's helper right-aligns labels in an eleven-character column.
    return "|    " + label.rjust(11) + "  " + text + "\n"


def _short_data(initial: str, cutoff: int = 50) -> list[str]:
    """Port of upstream ``getShortData``: if the text is longer than
    ``cutoff`` characters, split it in two at the word-count middle
    (not by width)."""
    if len(initial) <= cutoff:
        return [initial]
    parts = initial.split()
    middle = len(parts) // 2
    return [" ".join(parts[:middle + 1]), " ".join(parts[middle + 1:])]


def _wrap_lines(initial: str, limit: int) -> list[str]:
    """Port of upstream ``wrapLines``: greedy word wrap that pops the
    last word of the first line onto the second (never more than two
    lines)."""
    if len(initial) <= limit:
        return [initial]
    words = initial.split()
    line_one: list[str] = []
    cnt = 0
    while cnt < len(words):
        if sum(len(w) for w in line_one) + len(line_one) - 1 < limit:
            line_one.append(words[cnt])
            cnt += 1
        else:
            break
    line_two = [line_one.pop()]
    line_two.extend(words[cnt:])
    return [" ".join(line_one), " ".join(line_two)]


def format_info(metadata: V.Dictionary) -> str:
    """Render the same sections/labels as Arturo's `info` help display.

    Layout mirrors upstream's helpers/helper.nim (no colour): content starts
    in column 18, wrapped types continuation lines align under the first type,
    option descriptions wrap in two lines at the word-count middle with a
    hanging indent of maxLen - 3.
    """
    data = metadata.data
    name = V.to_string(data["name"])
    kind = V.to_string(data["type"])
    module = V.to_string(data.get("module", V.String("")))
    header_data = kind.ljust(30) + (module.rjust(32) if module else V.to_string(data["address"]).rjust(32))
    out = "|" + "-" * 80 + "\n" + _line(name, header_data)
    if "alias" in data:
        out += _line("alias", V.to_string(data["alias"]))
    out += "|" + "-" * 80 + "\n"
    if "description" in data:
        for line in _short_data(V.to_string(data["description"]), 50):
            out += _line("", line)
        out += "|" + "-" * 80 + "\n"

    event_dictionary = data.get("event_dictionary")
    if isinstance(event_dictionary, V.Dictionary) and event_dictionary.data:
        out += _line("事件字典", "规范名 -> 本地名")
        for event_name, localized_name in event_dictionary.data.items():
            out += _line("", f'{event_name}: "{V.to_string(localized_name)}"')
        out += "|" + "-" * 80 + "\n"

    if isinstance(data.get("args"), V.Dictionary):
        args = data["args"].data
        if not args:
            args = {"": V.Block([V.Type("nothing")])}
        name_field = " " * (len(name) + 1)
        first = True
        for arg, types in args.items():
            type_str = _type_text(types)
            if first:
                head = name + (" " + arg if arg else "")
            else:
                head = name_field + arg
            limit = 80 - 11 - 4 - len(head)
            lines = _wrap_lines(type_str, limit)
            out += _line("usage" if first else "", head + " " + lines[0])
            if len(lines) > 1:
                continuation = " " * (len(head) + 1)
                out += _line("", continuation + lines[1])
            first = False

    attrs = data.get("attrs")
    if isinstance(attrs, V.Dictionary) and attrs.data:
        rows = []
        max_len = 0
        for attr, spec in attrs.data.items():
            types = _type_text(spec.data.get("types", V.Block([])))
            left = "." + attr if types == ":logical" else "." + attr + " " + types
            rows.append((attr, spec, left))
            max_len = max(max_len, len(left))
        out += "|\n"
        for index, (attr, spec, left) in enumerate(rows):
            desc = V.to_string(spec.data.get("description", V.String("")))
            desc_lines = _short_data(desc, 50)
            out += _line("options" if index == 0 else "",
                         left.ljust(max_len) + " -> " + desc_lines[0])
            if len(desc_lines) > 1:
                out += _line("", " " * (max_len - 3) + desc_lines[1])

    returns = data.get("returns", V.Block([V.Type("nothing")]))
    if isinstance(returns, V.Block):
        joined = _type_text(returns)
    else:
        joined = V.to_string(returns)
    if joined:
        out += "|\n"
    for index, line in enumerate(_short_data(joined, 50)):
        out += _line("returns" if index == 0 else "", line)
    out += "|" + "-" * 80 + "\n"
    return out

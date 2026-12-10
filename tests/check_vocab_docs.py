#!/usr/bin/env python3
"""Vocabulary documentation coverage, signature parity, and example lint.

The zh-Hans benchmark is deliberately per word: 119 visible registered ops
plus the four runtime event words, with one and only one example each. English
and Portuguese are checked against the same runtime signatures and every
attribute description/example they currently publish.

    python3 tests/check_vocab_docs.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "addon"))
sys.path.insert(0, str(ROOT / "tests" / "fakebpy"))
sys.path.insert(0, str(ROOT / "tools"))

from arturo_blender.core import artwords, attrlint, vocab  # noqa: E402
from arturo_blender.core.events import HANDLER_MAP, VIRTUAL_EVENTS  # noqa: E402
from arturo_blender.core.registry import REGISTRY  # noqa: E402
from arturo_blender.ops import _bl  # noqa: E402,F401
from gen_docs import collect as collect_docs, usage as doc_usage  # noqa: E402


def load_vocab(locale: str) -> dict:
    path = ROOT / "addon" / "arturo_blender" / "vocab" / f"{locale}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def unpack(value):
    """Convert the small reflection value types used by info.get to Python."""
    kind = getattr(value, "kind", None)
    if kind == "dictionary":
        return {str(key): unpack(item) for key, item in value.data.items()}
    if kind in ("block", "inline"):
        return [unpack(item) for item in value.data]
    if kind == "type":
        return ":" + str(value.data)
    if kind in ("string", "char"):
        return value.data
    if kind == "logical":
        return bool(value.data)
    if kind == "integer":
        return int(value.data)
    if kind == "floating":
        return float(value.data)
    if kind == "null":
        return None
    from arturo import values as V  # noqa: PLC0415
    return V.to_string(value)


def build_interp(pyart, locale: str):
    interp = pyart.Interpreter()
    invoke_stub = lambda _op_id, _args, _opts: None
    artwords.register_ops(interp, locale, invoke_stub)
    # Introspection does not invoke the closures; an empty runtime stub is enough.
    artwords.register_events(interp, locale, object())
    return interp


def expected_op_args(locale: str, op_id: str, op) -> dict:
    expected = {
        vocab.param_word(locale, op_id, param.name): param.art_type().split()
        for param in op.args
    }
    # Arturo's attribute capture requires an arity for zero-argument ops that
    # have options. artwords registers a synthetic, discarded placeholder.
    if not op.args and op.opts:
        placeholder = vocab.param_word(locale, op_id, "placeholder")
        expected[placeholder] = [":any"]
    return expected


def expected_op_attrs(locale: str, op_id: str, op) -> dict:
    out = {}
    for param in op.opts:
        text = vocab.param_doc(locale, op_id, param.name) or param.doc
        if param.choices:
            label = {"zh-Hans": "可用值：", "pt-BR": "Valores permitidos: "}.get(
                locale, "Allowed values: ")
            text = text.rstrip() + " " + label + " / ".join(param.choices)
        out[vocab.param_word(locale, op_id, param.name)] = {
            "types": param.art_type().split(),
            "description": text,
        }
    return out


def expected_runtime_args(locale: str, spec: dict) -> dict:
    return {
        vocab.runtime_word(locale, arg["key"]): [":" + arg["type"]]
        for arg in spec.get("args", [])
    }


def expected_runtime_attrs(locale: str, spec: dict) -> dict:
    out = {}
    for option in spec.get("opts", []):
        out[vocab.runtime_word(locale, option["key"])] = {
            "types": [":" + option.get("type", "logical")],
            "description": option.get("doc", ""),
        }
    return out


def example_list(entry: dict) -> list[str]:
    raw = entry.get("example") or []
    return [raw] if isinstance(raw, str) else list(raw)


def main() -> int:
    pyart = artwords.load_pyart()
    failures: list[str] = []
    report: dict[str, dict[str, int]] = {}
    packs = {locale: load_vocab(locale) for locale in ("zh-Hans", "en", "pt-BR")}
    hidden = set(packs["zh-Hans"].get("hidden") or ())
    visible_ops = [op_id for op_id in sorted(REGISTRY)
                   if op_id not in hidden
                   and not (packs["zh-Hans"].get("ops", {}).get(op_id) or {}).get("hidden")]
    runtime_docs = packs["zh-Hans"].get("runtimeDocs") or {}
    if (packs["zh-Hans"].get("paramWords", {}).get("edges") != "边"
            or packs["zh-Hans"].get("fields", {}).get("edges") != "边"):
        failures.append("zh-Hans edges parameter/field labels must both be 边")
    expected_events = set(HANDLER_MAP) | set(VIRTUAL_EVENTS)
    if set(packs["zh-Hans"].get("events") or {}) != expected_events:
        failures.append("zh-Hans event dictionary does not match the EventBus")
    if set(runtime_docs) != {"on", "off", "emit", "listen"}:
        failures.append("zh-Hans runtime docs must cover on/off/emit/listen exactly")

    # Exact per-word example benchmark for the user-selected zh-Hans scope.
    zh_example_count = 0
    public_words: list[str] = []
    for op_id in visible_ops:
        entry = packs["zh-Hans"]["ops"].get(op_id) or {}
        word = entry.get("word") or vocab.word("zh-Hans", op_id)
        public_words.append(word)
        count = len(example_list(entry))
        zh_example_count += count
        if count != 1:
            failures.append(f"zh-Hans {op_id} ({word}) has {count} examples; expected exactly one")
    for key, spec in runtime_docs.items():
        word = vocab.runtime_word("zh-Hans", key)
        public_words.append(word)
        count = len(spec.get("examples") or [])
        zh_example_count += count
        if count != 1:
            failures.append(f"zh-Hans runtime.{key} ({word}) has {count} examples; expected exactly one")
    if len(visible_ops) != 119 or len(runtime_docs) != 4:
        failures.append(f"zh-Hans scope is {len(visible_ops)} ops + {len(runtime_docs)} runtime words; expected 119 + 4")
    if len(public_words) != 123 or zh_example_count != len(public_words):
        failures.append(f"zh-Hans words/examples mismatch: {len(public_words)} words, {zh_example_count} examples")
    if len(set(public_words)) != len(public_words):
        failures.append("zh-Hans public vocabulary contains duplicate word names")

    # Load the repository's unknown-word scanner so examples are checked for
    # both misplaced attributes and unregistered head words.
    helper_spec = importlib.util.spec_from_file_location(
        "check_examples_helper", ROOT / "tests" / "check_examples.py")
    helper = importlib.util.module_from_spec(helper_spec)
    assert helper_spec and helper_spec.loader
    helper_spec.loader.exec_module(helper)
    stdlib = helper.stdlib_words()

    for locale, pack in packs.items():
        interp = build_interp(pyart, locale)
        parse = pyart.parser.parse
        known = attrlint.known_words(interp)
        examples_checked = 0
        for op_id in sorted(REGISTRY):
            entry = pack.get("ops", {}).get(op_id) or {}
            if op_id in set(pack.get("hidden") or ()) or entry.get("hidden"):
                continue
            word = entry.get("word") or vocab.word(locale, op_id)
            if word not in interp.library.names():
                failures.append(f"{locale} {op_id}: word {word!r} was not registered")
                continue
            try:
                meta = unpack(interp.exec(f"info.get '{word}"))
            except Exception as exc:  # noqa: BLE001
                failures.append(f"{locale} info.get {word!r} failed: {exc}")
                continue
            op = REGISTRY[op_id]
            expected_args = expected_op_args(locale, op_id, op)
            expected_attrs = expected_op_attrs(locale, op_id, op)
            got_args = meta.get("args") or {}
            got_attrs = meta.get("attrs") or {}
            if got_args != expected_args:
                failures.append(f"{locale} {op_id} signature mismatch: expected {expected_args}, got {got_args}")
            if got_attrs != expected_attrs:
                failures.append(f"{locale} {op_id} attribute metadata mismatch")
            if locale in ("en", "pt-BR"):
                for name, spec in got_attrs.items():
                    text = spec.get("description") or ""
                    if not text.strip():
                        failures.append(f"{locale} {op_id}.{name}: empty attribute description")
                    if re.search(r"[\u3400-\u9fff]", text):
                        failures.append(f"{locale} {op_id}.{name}: untranslated Chinese in attribute description")
            for param in op.opts:
                if param.choices:
                    local_name = vocab.param_word(locale, op_id, param.name)
                    desc = (got_attrs.get(local_name) or {}).get("description", "")
                    for choice in param.choices:
                        if choice not in desc:
                            failures.append(f"{locale} {op_id}.{local_name}: missing documented value {choice}")

            for example in example_list(entry):
                examples_checked += 1
                found = attrlint.check(example, parse, known)
                if found:
                    failures.append(f"{locale} {op_id} example has attribute-lint errors: {attrlint.describe(found)}")
                unknown = helper.unknown_words(
                    example, parse, known,
                    helper.declared_names(example) | (stdlib if locale == "zh-Hans" else set()))
                if unknown:
                    failures.append(f"{locale} {op_id} example has unknown words: {unknown}")

        # The runtime event words are a public part of zh-Hans but are not ops.
        if locale == "zh-Hans":
            for key, spec in runtime_docs.items():
                word = vocab.runtime_word(locale, key)
                try:
                    meta = unpack(interp.exec(f"info.get '{word}"))
                except Exception as exc:  # noqa: BLE001
                    failures.append(f"zh-Hans info.get runtime.{key} failed: {exc}")
                    continue
                expected_args = expected_runtime_args(locale, spec)
                expected_attrs = expected_runtime_attrs(locale, spec)
                if (meta.get("args") or {}) != expected_args:
                    failures.append(f"zh-Hans runtime.{key} signature mismatch")
                if (meta.get("attrs") or {}) != expected_attrs:
                    failures.append(f"zh-Hans runtime.{key} attribute metadata mismatch")
                for example in spec.get("examples") or []:
                    examples_checked += 1
                    found = attrlint.check(example, parse, known)
                    if found:
                        failures.append(f"zh-Hans runtime.{key} example has attribute-lint errors: {attrlint.describe(found)}")
                    unknown = helper.unknown_words(
                        example, parse, known,
                        helper.declared_names(example) | stdlib)
                    if unknown:
                        failures.append(f"zh-Hans runtime.{key} example has unknown words: {unknown}")

        report[locale] = {"registered_ops": len(REGISTRY),
                          "visible_ops": sum(1 for oid in REGISTRY
                              if oid not in set(pack.get("hidden") or ())
                              and not (pack.get("ops", {}).get(oid) or {}).get("hidden")),
                          "examples_linted": examples_checked}

    # Confirm every fixed-choice declaration is present in generated reference
    # descriptions, and (for attributes) in info's localized option docs.
    docs = collect_docs()["rows"]
    by_id = {row["id"]: row for row in docs}
    expected_visibility_usage = "关键帧显示 .视图 .渲染 <帧> <物体集> <显示>"
    key_visibility = by_id.get("anim.keyVisibility")
    if (key_visibility is None
            or not key_visibility.get("attributes_at_start")
            or key_visibility.get("attributes_before_last")
            or doc_usage(key_visibility) != expected_visibility_usage):
        failures.append("anim.keyVisibility docs must show channel switches before frame/object/state")
    if len(docs) != 123:
        failures.append(f"generated reference has {len(docs)} words; expected 123")
    for op_id in visible_ops:
        row = by_id.get(op_id)
        expected = example_list(packs["zh-Hans"]["ops"].get(op_id) or {})
        if row is None:
            failures.append(f"generated reference is missing visible word {op_id}")
        elif row.get("例子") != expected:
            failures.append(f"generated reference examples for {op_id} differ from zh-Hans vocabulary")
    for key, spec in runtime_docs.items():
        row = by_id.get(f"runtime.{key}")
        expected = list(spec.get("examples") or [])
        if row is None:
            failures.append(f"generated reference is missing runtime.{key}")
        elif row.get("例子") != expected:
            failures.append(f"generated reference examples for runtime.{key} differ from zh-Hans vocabulary")

    # The checked-in reference is generated output, so catch stale docs as well
    # as a source-level collector regression.
    generated_path = ROOT / "docs" / "词典" / "词典.json"
    generated_by_id = {}
    try:
        generated = json.loads(generated_path.read_text(encoding="utf-8"))
        generated_rows = generated.get("词") or []
        generated_by_id = {row["id"]: row for row in generated_rows}
        if generated.get("词数") != 123 or len(generated_rows) != 123:
            failures.append("checked-in docs/词典/词典.json is stale or does not contain 123 words")
        saved_visibility = generated_by_id.get("anim.keyVisibility")
        if (saved_visibility is None
                or doc_usage(saved_visibility) != expected_visibility_usage):
            failures.append("checked-in reference must show key visibility channel switches before positional arguments")
        for op_id in visible_ops:
            expected = example_list(packs["zh-Hans"]["ops"].get(op_id) or {})
            row = generated_by_id.get(op_id)
            if row is None or row.get("例子") != expected:
                failures.append(f"checked-in reference examples for {op_id} are stale")
        for key, spec in runtime_docs.items():
            expected = list(spec.get("examples") or [])
            row = generated_by_id.get(f"runtime.{key}")
            if row is None or row.get("例子") != expected:
                failures.append(f"checked-in reference examples for runtime.{key} are stale")
    except Exception as exc:  # noqa: BLE001
        failures.append(f"could not read generated docs/词典/词典.json: {exc}")

    for op_id, op in REGISTRY.items():
        row = by_id.get(op_id)
        if row is None:
            continue
        for group, params in (("参数", op.args), ("属性", op.opts)):
            rendered = {item["name"]: item["说明"] for item in row[group]}
            saved_row = generated_by_id.get(op_id) or {}
            saved_rendered = {item["name"]: item["说明"]
                              for item in saved_row.get(group, [])}
            for param in params:
                if not param.choices:
                    continue
                text = rendered.get(param.name, "")
                saved_text = saved_rendered.get(param.name, "")
                for choice in param.choices:
                    if choice not in text:
                        failures.append(f"generated docs {op_id}.{param.name}: missing value {choice}")
                    if choice not in saved_text:
                        failures.append(f"checked-in docs {op_id}.{param.name}: missing value {choice}")

    print("=" * 72)
    print("词汇文档与例子覆盖审计")
    for locale, stats in report.items():
        print(f"{locale}: {stats['visible_ops']} visible ops; "
              f"{stats['examples_linted']} existing examples linted")
    print(f"zh-Hans public scope: {len(public_words)} words / {zh_example_count} examples")
    print(f"Fixed-value parameters documented: "
          f"{sum(bool(p.choices) for op in REGISTRY.values() for p in (*op.args, *op.opts))}")
    if failures:
        print(f"FAILED: {len(failures)} issue(s)")
        for failure in failures:
            print("  ✗ " + failure)
        return 1
    print("PASS: signatures match info.get; attribute descriptions are complete; "
          "all examples pass static lint; every zh-Hans word has exactly one example.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

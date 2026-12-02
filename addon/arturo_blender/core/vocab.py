"""可插拔词汇包 (Vocabulary Packs)
=================================

一个词汇包 = 一份 JSON，把**规范操作 id**（如 ``mesh.cube``）映射到某种自然
语言的**普通 Arturo 标识符**（如 ``创建立方体`` / ``cube`` / ``cubo``）。

要点：词汇包只换"词"，不换"语法"。生成出来的始终是标准 Arturo 代码——
前缀调用、右到左、`.属性`、`#[...]`、块。没有任何预处理器或自定义解析器。

JSON 结构::

    {
      "locale": "zh-Hans",
      "name": "简体中文",
      "ops": {
        "mesh.cube": {
          "word": "创建立方体",
          "doc":  "创建一个立方体网格物体",
          "params": { "size": "大小", "name": "名称" },
          "example": ["创建立方体 2"]
        }
      },
      "fields":  { "name": "名称", "type": "类型" },   // 返回值字典键的本地化
      "errors":  { "unknown_op": "没有这个操作：{op}" },
      "runtime": { "listen": "监听", "on": "当" }       // 运行期词（事件循环等）
    }
"""

from __future__ import annotations

import json
import os
from typing import Any

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILTIN_DIR = os.path.join(HERE, "vocab")

ERRORS_FALLBACK = {
    "unknown_op": "unknown operation: {op}",
    "missing_param": "'{op}' needs parameter '{param}'",
    "unknown_option": "'{op}' has no option '{param}' (known: {known})",
    "bad_type": "'{op}': parameter '{param}' expects {expect}, got {got}",
    "no_object": "object not found: {name}",
    "no_mesh": "object '{name}' is not a mesh",
    "no_material": "material not found: {name}",
    "no_selection": "nothing selected on '{name}' — select vertices/edges/faces first",
    "bad_index": "index out of range: {index} (count {count})",
    "no_modifier": "modifier not found: {name}",
    "blender_error": "Blender refused the operation: {detail}",
    "timeout": "operation timed out after {seconds}s",
    "unknown_event": "unknown event: {name}",
}

_RUNTIME_FALLBACK = {
    "listen": "listen",
    "on": "on",
    "off": "off",
    "emit": "emit",
    "every": "every",
    "events": "events",
    "capabilities": "capabilities",
    "event_arg": "event",
    "seconds_arg": "seconds",
    "name_arg": "name",
    "handler_arg": "handler",
    "data_arg": "data",
    "options_arg": "options",
}

_cache: dict[str, dict] = {}
_extra_dirs: list[str] = []


def add_search_dir(path: str) -> None:
    if path and os.path.isdir(path) and path not in _extra_dirs:
        _extra_dirs.append(path)
        _cache.clear()


def search_dirs() -> list[str]:
    return [BUILTIN_DIR] + _extra_dirs


def available() -> list[str]:
    found: list[str] = []
    for d in search_dirs():
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            if fn.endswith(".json"):
                loc = fn[:-5]
                if loc not in found:
                    found.append(loc)
    return found


def load(locale: str) -> dict:
    """读取词汇包；找不到时退回一个空包（= 纯英文规范名）。"""
    if locale in _cache:
        return _cache[locale]
    data: dict[str, Any] = {}
    for d in reversed(search_dirs()):  # 用户目录覆盖内置
        path = os.path.join(d, f"{locale}.json")
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            break
    data.setdefault("locale", locale)
    data.setdefault("name", locale)
    data.setdefault("ops", {})
    data.setdefault("fields", {})
    data.setdefault("errors", {})
    rt = dict(_RUNTIME_FALLBACK)
    rt.update(data.get("runtime", {}))
    data["runtime"] = rt
    _cache[locale] = data
    return data


# ------------------------------------------------------------------ 查询

def word(locale: str, op_id: str, fallback: str | None = None) -> str:
    entry = load(locale)["ops"].get(op_id)
    if entry and entry.get("word"):
        return entry["word"]
    return fallback or _camel(op_id)


def op_doc(locale: str, op_id: str, fallback: str = "") -> str:
    entry = load(locale)["ops"].get(op_id) or {}
    return entry.get("doc") or fallback


def op_examples(locale: str, op_id: str) -> list[str]:
    entry = load(locale)["ops"].get(op_id) or {}
    ex = entry.get("example") or []
    return [ex] if isinstance(ex, str) else list(ex)


def param_word(locale: str, op_id: str, canonical: str) -> str:
    """参数名：先看 op 自己的 params，再看包级 paramWords，最后用规范名。"""
    pack = load(locale)
    entry = pack["ops"].get(op_id) or {}
    per_op = (entry.get("params") or {}).get(canonical)
    if per_op:
        return per_op
    return (pack.get("paramWords") or {}).get(canonical, canonical)


def param_doc(locale: str, op_id: str, canonical: str, fallback: str = "") -> str:
    """参数说明文字：先查 op 自己的 paramDocs，再查包级 paramDocs，最后退回注册表。"""
    pack = load(locale)
    entry = pack["ops"].get(op_id) or {}
    per_op = (entry.get("paramDocs") or {}).get(canonical)
    if per_op:
        return per_op
    shared = (pack.get("paramDocs") or {}).get(canonical)
    if shared:
        return shared
    return fallback


def options_arg(locale: str, op_id: str) -> str:
    """零参数但有选项的 op，合成出来的尾参叫什么；op 级可覆盖。"""
    entry = load(locale)["ops"].get(op_id) or {}
    return (entry.get("params") or {}).get("options") or runtime_word(locale, "options_arg")


def canonical_param(locale: str, op_id: str, localized: str) -> str:
    """本地化参数名 → 规范名（属性名由用户在 Arturo 侧写出）。"""
    pack = load(locale)
    entry = pack["ops"].get(op_id) or {}
    for canon, loc in (entry.get("params") or {}).items():
        if loc == localized:
            return canon
    for canon, loc in (pack.get("paramWords") or {}).items():
        if loc == localized:
            return canon
    return localized


def canonical_opts(locale: str, op_id: str, opts: dict) -> dict:
    if not opts:
        return {}
    return {canonical_param(locale, op_id, k): v for k, v in opts.items()}


def localize_fields(locale: str, value: Any) -> Any:
    """递归把返回值字典的键换成本地词（纯数据映射，不碰结构）。"""
    fields = load(locale)["fields"]
    if not fields:
        return value
    if isinstance(value, dict):
        return {fields.get(k, k): localize_fields(locale, v) for k, v in value.items()}
    if isinstance(value, list):
        return [localize_fields(locale, v) for v in value]
    return value


def _reverse_fields(locale: str) -> dict:
    """本地词 → 规范名。同一个词被多个规范名共用时，**先出现的赢**，
    这样 name/label 都叫「名称」时也不会把物体引用弄丢。"""
    pack = load(locale)
    cache = pack.get("_rev")
    if cache is None:
        cache = {}
        for canon, local in pack["fields"].items():
            cache.setdefault(local, canon)
        pack["_rev"] = cache
    return cache


def canonical_fields(locale: str, value: Any) -> Any:
    """localize_fields 的逆运算：用户把返回的字典再传回来时用。"""
    if not isinstance(value, dict):
        return value
    rev = _reverse_fields(locale)
    if not rev:
        return value
    return {rev.get(k, k): (canonical_fields(locale, v) if isinstance(v, dict) else v)
            for k, v in value.items()}


def error_text(locale: str, code: str, ctx: dict) -> str:
    pack = load(locale)
    tmpl = pack["errors"].get(code) or ERRORS_FALLBACK.get(code) or code
    try:
        return tmpl.format(**ctx)
    except Exception:
        return f"{tmpl} {ctx}"


def runtime_word(locale: str, key: str) -> str:
    return load(locale)["runtime"].get(key, _RUNTIME_FALLBACK.get(key, key))


def _camel(op_id: str) -> str:
    parts = op_id.replace(".", "_").split("_")
    return parts[0] + "".join(p.capitalize() for p in parts[1:])

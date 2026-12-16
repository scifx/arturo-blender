"""操作注册表 (Operation Registry)
=================================

插件的**唯一真相来源**。每一个要暴露给 Arturo 的 Python/bpy 接口，都用
``@op`` 登记为一个"操作"。注册表同时服务于三件事：

1. **词层（artwords.py）** —— 校验参数、做类型转换、在主线程调用 Python 函数；
2. **代码生成器** —— 产出标准 Arturo 词汇库（函数签名 + ``;;`` 数据注释）；
3. **自省** —— ``sys.ops`` 让 Arturo 侧能列出"我现在有哪些能力"。

设计约定
--------
* ``args``  = 必填位置参数  → Arturo 里就是函数的位置参数（带类型标注）
* ``opts``  = 可选项        → Arturo 里就是属性 ``.名称:值``（由 ``attrs`` 收集）
* 返回值统一是 JSON 可序列化的 dict / list / 标量 → Arturo 侧直接是 :dictionary / :block
"""

from __future__ import annotations

import inspect as _pyinspect
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Sequence

_MISSING = object()

# Arturo 类型标注：供生成的函数签名使用
TYPE_TO_ART = {
    "number": ":integer :floating",
    "int": ":integer",
    "string": ":string",
    "bool": ":logical",
    "vec3": ":block",
    "vec2": ":block",
    "vectors": ":block",
    "matrices": ":block",
    "ints": ":block :integer",
    "numbers": ":block :integer :floating",
    "positions": ":block",
    "color": ":block :string",
    "block": ":block",
    "dict": ":dictionary",
    "object": ":string :dictionary",
    "objects": ":string :dictionary :block",
    "any": ":any",
    "function": ":function",
    "null": ":null",
}

# 属性(options)在 ;; options: 注释里的类型标注
TYPE_TO_ART_OPT = {
    "number": ":floating",
    "int": ":integer",
    "string": ":string",
    "bool": "",  # 布尔属性写成 .平滑 即可，无需值
    "vec3": ":block",
    "vec2": ":block",
    "vectors": ":block",
    "matrices": ":block",
    "ints": ":block",
    "numbers": ":block",
    "positions": ":block",
    "color": ":block :string",
    "block": ":block",
    "dict": ":dictionary",
    "object": ":string :dictionary",
    "objects": ":string :dictionary :block",
    "any": ":any",
}


class OpError(Exception):
    """带错误码的操作错误。消息文本由词汇包按语言渲染。"""

    def __init__(self, code: str, **ctx: Any):
        self.code = code
        self.ctx = ctx
        super().__init__(f"{code}: {ctx}")


@dataclass
class Param:
    name: str
    type: str = "any"
    default: Any = _MISSING
    doc: str = ""
    nullable: bool = False
    choices: tuple[str, ...] = ()

    @property
    def required(self) -> bool:
        return self.default is _MISSING and not self.nullable

    def art_type(self) -> str:
        t = TYPE_TO_ART.get(self.type, ":any")
        if self.nullable or (not self.required and self.default is None):
            t += " :null"
        return t


def A(name: str, type: str = "any", doc: str = "", nullable: bool = False,
      *, choices: tuple[str, ...] = ()) -> Param:
    """必填位置参数；nullable=True 表示「位置上必须写，但可以写 null」"""
    return Param(name=name, type=type, doc=doc, nullable=nullable,
                 default=None if nullable else _MISSING, choices=tuple(choices))


def O(name: str, type: str = "any", default: Any = None, doc: str = "",
      *, choices: tuple[str, ...] = ()) -> Param:
    """可选属性参数"""
    return Param(name=name, type=type, default=default, doc=doc,
                 choices=tuple(choices))


@dataclass
class Op:
    id: str
    func: Callable[..., Any]
    args: list[Param] = field(default_factory=list)
    opts: list[Param] = field(default_factory=list)
    returns: str = "dict"
    doc: str = ""
    examples: list[str] = field(default_factory=list)
    main_thread: bool = True
    attributes_before_last: bool = False
    attributes_at_start: bool = False

    @property
    def domain(self) -> str:
        return self.id.split(".", 1)[0]

    def art_returns(self) -> str:
        return {
            "dict": ":dictionary",
            "block": ":block",
            "string": ":string",
            "number": ":floating",
            "int": ":integer",
            "bool": ":logical",
            "nothing": ":nothing",
            "any": ":any",
        }.get(self.returns, ":any")

    def param(self, name: str) -> Param | None:
        for p in list(self.args) + list(self.opts):
            if p.name == name:
                return p
        return None


REGISTRY: dict[str, Op] = {}


def op(
    op_id: str,
    *,
    args: Sequence[Param] = (),
    opts: Sequence[Param] = (),
    returns: str = "dict",
    doc: str = "",
    examples: Iterable[str] = (),
    main_thread: bool = True,
    attributes_before_last: bool = False,
    attributes_at_start: bool = False,
):
    """把一个 Python 函数登记为 Arturo 可调用的操作。"""

    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        if op_id in REGISTRY:
            raise RuntimeError(f"duplicate op id: {op_id}")
        REGISTRY[op_id] = Op(
            id=op_id,
            func=fn,
            args=list(args),
            opts=list(opts),
            returns=returns,
            doc=doc or (fn.__doc__ or "").strip().splitlines()[0] if fn.__doc__ else doc,
            examples=list(examples),
            main_thread=main_thread,
            attributes_before_last=attributes_before_last,
            attributes_at_start=attributes_at_start,
        )
        return fn

    return deco


# ---------------------------------------------------------------- 类型转换

def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def fuse_signs(value: Any) -> Any:
    """修复 Arturo 块字面量里的「游离负号」。

    标准 Arturo 的 ``[0 0 -1]`` 在词法上是四个记号：``0 0 - 1``（负号是个词，
    不是数字的一部分；``@[...]`` 求值块里才会算成 -1）。3D 坐标里负数太常见，
    所以词层在做数值转换前把 ``["-", 1]`` 这类序列重新粘回 ``-1``。
    这只是数据修复，不改变任何语法。
    """
    if not isinstance(value, (list, tuple)):
        return value
    out: list = []
    pending = 0
    for item in value:
        if isinstance(item, str) and item in ("-", "+"):
            pending += 1 if item == "-" else 0
            continue
        if pending and _is_num(item):
            item = -item if pending % 2 else item
        pending = 0
        out.append(item)
    return out


def coerce(value: Any, ptype: str, pname: str, op_id: str) -> Any:
    """把 JSON 过来的值转换成 Python/bpy 需要的形态；失败抛 OpError。"""
    if value is None:
        return None
    if ptype in ("vec3", "vec2", "color", "ints", "numbers"):
        value = fuse_signs(value)
    elif ptype in ("vectors", "matrices"):
        # 一个 `[x y z]` 或一批 `[[x y z] ...]`、一个 4x4 或一批 4x4 都收。
        # 负号在**嵌套** block 里不会被词法粘回去（`[[0 0 -1]]` 里的 `-1`
        # 会变成两个记号），所以这里必须递归修一遍。
        value = _fuse_nested_signs(value)
    elif ptype == "positions":
        value = _fuse_nested_signs(value)
    try:
        if ptype in ("number",):
            if _is_num(value):
                return float(value)
            if isinstance(value, str):
                return float(value)
        elif ptype == "int":
            if isinstance(value, bool):
                raise TypeError
            if isinstance(value, int):
                return value
            if isinstance(value, float) and value.is_integer():
                return int(value)
            if isinstance(value, str):
                return int(value)
        elif ptype == "string":
            if isinstance(value, str):
                return value
            if _is_num(value):
                return str(value)
        elif ptype == "bool":
            if isinstance(value, bool):
                return value
            if isinstance(value, str):
                return value.lower() in ("true", "yes", "1", "是", "真")
            if _is_num(value):
                return bool(value)
        elif ptype in ("vec3", "vec2"):
            n = 3 if ptype == "vec3" else 2
            if isinstance(value, dict):
                keys = "xyz"[:n]
                value = [value.get(k, 0) for k in keys]
            if isinstance(value, (list, tuple)):
                if len(value) == 1 and _is_num(value[0]):
                    return tuple(float(value[0]) for _ in range(n))
                if len(value) >= n and all(_is_num(v) for v in value[:n]):
                    return tuple(float(v) for v in value[:n])
            if _is_num(value):
                return tuple(float(value) for _ in range(n))
        elif ptype == "color":
            return _coerce_color(value)
        elif ptype in ("ints", "numbers"):
            if _is_num(value):
                value = [value]
            if isinstance(value, (list, tuple)):
                if ptype == "ints":
                    return [int(v) for v in value]
                return [float(v) for v in value]
        elif ptype == "positions":
            if isinstance(value, (list, tuple)):
                return list(value)
        elif ptype == "block":
            if isinstance(value, (list, tuple)):
                return list(value)
            return [value]
        elif ptype == "dict":
            if isinstance(value, dict):
                return value
        elif ptype in ("object", "objects"):
            # 由 resolve_object / resolve_objects 处理。
            # `objects` 收「一个或一堆」：名字、字典、或它们的列表。
            return value
        else:  # any
            return value
    except (TypeError, ValueError):
        pass
    raise OpError("bad_type", op=op_id, param=pname, expect=ptype, got=_typename(value))


def _coerce_color(value: Any) -> tuple:
    if isinstance(value, str):
        s = value.strip().lstrip("#")
        if len(s) in (6, 8):
            vals = [int(s[i : i + 2], 16) / 255.0 for i in range(0, len(s), 2)]
            while len(vals) < 4:
                vals.append(1.0)
            return tuple(vals[:4])
        raise ValueError(value)
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        vals = [float(v) for v in value[:4]]
        while len(vals) < 4:
            vals.append(1.0)
        return tuple(vals)
    raise ValueError(value)


def _fuse_nested_signs(value: Any) -> Any:
    """Recursively repair negative numbers in a coordinate list."""
    if not isinstance(value, (list, tuple)):
        return value
    if all(not isinstance(item, (list, tuple)) for item in value):
        return fuse_signs(value)
    return [_fuse_nested_signs(item) for item in value]


def _typename(v: Any) -> str:
    return {
        bool: ":logical",
        int: ":integer",
        float: ":floating",
        str: ":string",
        list: ":block",
        dict: ":dictionary",
        type(None): ":null",
    }.get(type(v), type(v).__name__)


# ---------------------------------------------------------------- 调用

def build_kwargs(o: Op, params: dict, opts: dict) -> dict:
    """校验 + 转换，产出 Python 关键字参数。"""
    kwargs: dict[str, Any] = {}
    for p in o.args:
        if p.name not in params or params[p.name] is None:
            if p.required:
                raise OpError("missing_param", op=o.id, param=p.name)
            kwargs[p.name] = p.default
        else:
            kwargs[p.name] = coerce(params[p.name], p.type, p.name, o.id)

    known = {p.name: p for p in o.opts}
    for key, raw in (opts or {}).items():
        p = known.get(key)
        if p is None:
            # 未知属性：不静默吞掉，明确报错（便于拼写纠错）
            raise OpError("unknown_option", op=o.id, param=key,
                          known=", ".join(sorted(known)) or "-")
        kwargs[p.name] = coerce(raw, p.type, p.name, o.id)

    for p in o.opts:
        kwargs.setdefault(p.name, p.default)
    return kwargs


def invoke(op_id: str, params: dict | None, opts: dict | None) -> Any:
    o = REGISTRY.get(op_id)
    if o is None:
        raise OpError("unknown_op", op=op_id)
    kwargs = build_kwargs(o, params or {}, opts or {})
    return o.func(**kwargs)


def describe(op_id: str) -> dict:
    o = REGISTRY[op_id]
    return {
        "id": o.id,
        "domain": o.domain,
        "doc": o.doc,
        "args": [{"name": p.name, "type": p.type, "doc": p.doc,
                  **({"choices": list(p.choices)} if p.choices else {})}
                 for p in o.args],
        "opts": [
            {"name": p.name, "type": p.type, "doc": p.doc, "default": p.default,
             **({"choices": list(p.choices)} if p.choices else {})}
            for p in o.opts
        ],
        "returns": o.returns,
        "attributes_before_last": o.attributes_before_last,
        "attributes_at_start": o.attributes_at_start,
    }


def all_ops() -> list[str]:
    return sorted(REGISTRY)

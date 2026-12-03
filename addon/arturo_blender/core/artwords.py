# SPDX-License-Identifier: GPL-3.0-or-later
"""把注册表里的 95 个 op 和事件词，注册成 **pyart 的原生 Arturo 词**。

这是「词层」——  解释器和 Blender 之间唯一的接缝：

    .art ──函数调用──> 这里 ──> registry.invoke ──> bpy

它只负责三件事：值的互转、把调用交给注册表、把错误翻译成人话。
注册表（`registry.py`）是操作的唯一真相来源，词表（`vocab/*.json`）
是名字的唯一真相来源，这里两样都不另起炉灶。

语言本身的行为由 pyart 提供（`vendor/pyart`），这里一个语法都不碰。
"""
from __future__ import annotations

import os
import sys

from . import vocab
from .registry import REGISTRY, OpError

_VENDOR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vendor", "pyart")


class StubWordError(RuntimeError):
    """脚本用到了 pyart 里还没实现的内置词。"""


def pyart_available() -> bool:
    return os.path.isdir(os.path.join(_VENDOR, "arturo"))


def load_pyart():
    """导入随插件分发的 pyart。失败时给一句人能看懂的话。"""
    if not pyart_available():
        raise RuntimeError(
            "没有找到内置的 Arturo 解释器（vendor/pyart）。"
            "请重新完整安装插件 —— 0.4.0 起解释器随插件分发，不再有外部运行方式。")
    if _VENDOR not in sys.path:
        sys.path.insert(0, _VENDOR)
    import arturo  # noqa: PLC0415
    return arturo


# --------------------------------------------------------------- 值的互转
def to_py(v):
    """pyart 的值 -> 普通 Python。"""
    kind = v.kind
    if kind in ("integer", "floating", "string", "logical", "char"):
        return v.data
    if kind == "null":
        return None
    if kind in ("block", "inline"):
        return [to_py(x) for x in v.data]
    if kind == "dictionary":
        return {k: to_py(x) for k, x in v.data.items()}
    if kind == "floating?":  # 兼容将来可能出现的别名
        return float(v.data)
    from arturo import values as V  # noqa: PLC0415
    return V.to_string(v)


def to_art(x):
    """普通 Python -> pyart 的值。刻意和 JSON 的类型映射保持一致。"""
    from arturo import values as V  # noqa: PLC0415
    if x is None:
        return V.NULL
    if isinstance(x, bool):          # 必须在 int 之前：bool 是 int 的子类
        return V.TRUE if x else V.FALSE
    if isinstance(x, int):
        return V.Integer(x)
    if isinstance(x, float):
        return V.Floating(x)
    if isinstance(x, str):
        return V.String(x)
    if isinstance(x, (list, tuple)):
        return V.Block([to_art(i) for i in x])
    if isinstance(x, dict):
        return V.Dictionary({str(k): to_art(v) for k, v in x.items()})
    return V.String(str(x))


# ------------------------------------------------------------------- 注册
def _canon(locale: str, got):
    """把本地化键换回规范键 —— 字典、列表、嵌套列表都要走到。"""
    if isinstance(got, dict):
        return vocab.canonical_fields(locale, got)
    if isinstance(got, list):
        return [_canon(locale, x) for x in got]
    return got


def _op_impl(op, optmap, locale, invoke):
    """一个 op -> 一个 Arturo 词的实现。"""
    from arturo.builtins import attr  # noqa: PLC0415
    from arturo.evaluator import ArturoError  # noqa: PLC0415

    argnames = [a.name for a in op.args]

    def impl(ev, args):
        params = {}
        for name, val in zip(argnames, args):
            # 物体字典：用户拿到的是本地化键，回传时换回规范键。
            # **列表里的字典也要还原** —— 批量词收的就是字典列表
            # （`找物体 "x*" | 隐藏`），只还原顶层会让 resolve_object
            # 找不到 `name` 键，报「找不到物体：(null)」。
            params[name] = _canon(locale, to_py(val))

        opts = {}
        for canon, word in optmap.items():
            got = attr(ev, word, None)
            if got is not None and getattr(got, "kind", None) != "null":
                opts[canon] = _canon(locale, to_py(got))

        try:
            result = invoke(op.id, params, opts)
        except OpError as exc:
            # 错误文案统一走词表
            raise ArturoError("Blender Error",
                              vocab.error_text(locale, exc.code, exc.ctx)) from None
        except TimeoutError as exc:
            raise ArturoError("Blender Error",
                              vocab.error_text(locale, "timeout",
                                               {"seconds": str(exc)})) from None
        return to_art(vocab.localize_fields(locale, result))

    return impl


def register_ops(interp, locale: str, invoke) -> int:
    """把注册表里所有（非隐藏的）op 注册成原生词，返回注册数量。

    没翻译的 op **不会被跳过**，而是回退到规范名的驼峰写法
    （`vocab.word()` 自带这个逻辑）。否则一个只译了 9 条的语言包
    会让用户只剩 9 个操作可用 —— 还不如用英文 id。
    """
    pack = vocab.load(locale)
    ops_spec = pack.get("ops") or {}
    # 顶层 `hidden` 列的是「整条都不要注册」的 op。过去只看 op 级的
    # spec["hidden"]，导致顶层这份声明从来没生效过。
    hidden_top = set(pack.get("hidden") or ())
    count = 0
    for op_id, op in REGISTRY.items():
        spec = ops_spec.get(op_id) or {}
        if op_id in hidden_top or spec.get("hidden"):
            continue
        word = vocab.word(locale, op_id)
        optmap = {o.name: vocab.param_word(locale, op_id, o.name) for o in op.opts}
        # info'词 要能显示完整签名，所以把注册表里现成的
        # 参数名/类型/说明一并交给解释器。
        param_types = {vocab.param_word(locale, op_id, a.name): a.art_type().split()
                       for a in op.args}

        # ── 占位参数：零参数的词收不到属性 ──────────────────────────
        # Arturo 在「最后一个位置参数之前」才捕获属性，所以一个参数都
        # 不收的词，属性永远落不进来（语言作者原话：it *has to* have
        # an argument）。标准解法是给它一个占位参数，调用时填 null：
        #
        #     刚体世界.倍速: 2.0 null
        #
        # `impl` 里的 `zip(argnames, args)` 会自动把这个多出来的实参
        # 丢掉，所以 op 本身的签名不用动。
        # 没有选项的零参数词不受影响，照旧裸写（`场景信息`、`检查连接`）。
        arity = len(op.args)
        if arity == 0 and op.opts:
            arity = 1
            ph = vocab.param_word(locale, op_id, "placeholder")
            param_types[ph] = ["any"]
        doc = {
            "description": vocab.op_doc(locale, op_id) or op.doc,
            "options": [{"name": optmap[o.name],
                         "types": o.art_type().split(),
                         "description": vocab.param_doc(locale, op_id, o.name) or o.doc}
                        for o in op.opts],
            "returns": op.art_returns().split(),
        }
        interp.library.register(word, arity,
                                _op_impl(op, optmap, locale, invoke),
                                attrs=list(optmap.values()),
                                param_types=param_types, doc=doc)
        count += 1
    return count


def _visible_ops(locale: str):
    """这个语言下真正会被注册的 op，产出 (op_id, 词)。"""
    pack = vocab.load(locale)
    ops_spec = pack.get("ops") or {}
    hidden_top = set(pack.get("hidden") or ())
    for op_id in REGISTRY:
        spec = ops_spec.get(op_id) or {}
        if op_id in hidden_top or spec.get("hidden"):
            continue
        yield op_id, vocab.word(locale, op_id)


def count_ops(locale: str) -> int:
    """这个语言下能用的操作词总数（含回退到英文名的）。"""
    return sum(1 for _ in _visible_ops(locale))


def count_untranslated(locale: str) -> int:
    """其中有多少个是没翻译、靠回退顶上的。"""
    ops_spec = vocab.load(locale).get("ops") or {}
    return sum(1 for op_id, _ in _visible_ops(locale)
               if not (ops_spec.get(op_id) or {}).get("word"))


def register_events(interp, locale: str, runtime) -> int:
    """事件词：当 / 取消监听 / 发出事件 / 监听。

    直接接到 `core/events.py` 的 `EventBus` 上。
    """
    from arturo import values as V  # noqa: PLC0415
    from arturo.builtins import attr  # noqa: PLC0415

    from .events import HANDLER_MAP, VIRTUAL_EVENTS  # noqa: PLC0415

    pack = vocab.load(locale)
    # 词汇包里是「规范名 -> 本地名」，用户写的是本地名，这里要反过来查。
    ev_map = pack.get("events") or {}
    ev_names = {ev_map.get(canon, canon): canon
                for canon in set(HANDLER_MAP) | set(VIRTUAL_EVENTS)}
    rw = lambda k: vocab.runtime_word(locale, k)  # noqa: E731
    interval_opt = (pack.get("runtime") or {}).get("interval_opt", "interval")

    def canon_event(name: str) -> str:
        """本地事件名 → 规范名；表里没有的当作用户自定义事件，原样用。"""
        return ev_names.get(name, name)

    def w_on(ev, args):
        name = V.to_string(args[0])
        handler = args[1]
        got = attr(ev, interval_opt, None)
        every = float(to_py(got)) if got is not None and got.kind != "null" else 1.0
        runtime.subscribe(canon_event(name), every)
        runtime.handlers[canon_event(name)] = handler
        return V.String(name)

    def w_off(ev, args):
        name = V.to_string(args[0])
        runtime.unsubscribe(canon_event(name))
        runtime.handlers.pop(canon_event(name), None)
        return V.String(name)

    def w_emit(ev, args):
        name = V.to_string(args[0])
        data = to_py(args[1]) if len(args) > 1 else {}
        return to_art(runtime.emit(canon_event(name), data or {}))

    def w_listen(ev, args):
        seconds = float(to_py(args[0]))
        return to_art(runtime.listen(seconds, interp))

    interp.library.register(rw("on"), 2, w_on, attrs=[interval_opt])
    interp.library.register(rw("off"), 1, w_off)
    interp.library.register(rw("emit"), 2, w_emit)
    interp.library.register(rw("listen"), 1, w_listen)
    return 4


def translate_error(exc) -> str:
    """把 pyart 的报错变成用户能看懂的一行中文。"""
    kind = getattr(exc, "kind", "") or ""
    msg = str(getattr(exc, "message", "") or exc)
    if "not implemented yet in the Python port" in msg or kind == "Not Implemented":
        word = msg.split("'")[1] if "'" in msg else "?"
        return (f"内置解释器还没实现 `{word}` 这个词。"
                "换个写法绕开它，或者到项目仓库提一个 issue。")
    if kind:
        return f"{kind}: {msg}"
    return msg

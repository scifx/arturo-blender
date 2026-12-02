"""词汇库代码生成：注册表 + 词汇包 → 标准 Arturo 模块
=====================================================

生成的 ``.art`` 文件是**普通 Arturo 源码**，没有一行自定义语法：

* 每个操作是一个 ``function``，带类型化参数签名；
* 可选项走 Arturo 原生的属性机制（``.名称: 值``），函数体里用 ``attrs`` 收取；
* 用官方的 ``;;`` 数据注释写文档，于是 ``info '创建立方体`` 就能查到用法；
* 文件可以直接打开阅读 / 版本管理 / 交给别人在终端里跑。

一句话：插件提供的是**词汇**，不是方言。
"""

from __future__ import annotations

import datetime
import os
import re
import shutil

from . import vocab
from .registry import REGISTRY, TYPE_TO_ART_OPT, Op

HEADER = """\
;; =========================================================================
;;  arturo-blender · 词汇库「{pack_name}」（{locale}）
;;  自动生成：{stamp}
;;  共 {count} 个词 —— 全部是标准 Arturo 函数，用 info '词名 可查用法。
;;
;;  三条就够用：
;;    1. 一句话一件事，必须说清楚的东西就写在词后面：
;;           {sample}
;;    2. 细节才用 .属性：
;;           {sample_opt}
;;    3. 接着对同一个东西做事，用管道 |（左边做完交给右边）：
;;           {sample_pipe}
;;
;;  注意：管道只写在语句层面。不要把 | 塞进 [ ... ] 里。
;;  本库只提供「领域词汇」：控制流、打印、循环一律用 Arturo 原生写法。
;; =========================================================================
"""

BRIDGE_IMPORT = 'import relative "bridge.art"!\n\n'


def _indent_doc(lines: list[str]) -> str:
    return "\n".join(f"    ;; {ln}" if ln else "    ;;" for ln in lines)


_RATIO = re.compile(r"(?<=\d)\s*:\s*(?=\d)")


def _one_line(text: str) -> str:
    """压成一行，并拆掉会被 Arturo 误读的写法。

    ``;;`` 是**数据注释**：里面的内容真的会被解析。``13:00:57`` 这种
    「数字:数字」会被当成有理数字面量（分母为 0 时直接报 Arithmetic Error），
    所以统一换成「数字.数字」。
    """
    out = " ".join(str(text or "").split())
    return _RATIO.sub(".", out)


def generate_module(locale: str, ops: list[str] | None = None) -> str:
    pack = vocab.load(locale)
    hidden = set(pack.get("hidden") or ())
    op_ids = [i for i in (ops or sorted(REGISTRY)) if i not in hidden]
    chunks: list[str] = []

    sample_word = vocab.word(locale, "mesh.cube")
    cube = vocab.word(locale, "mesh.cube")
    name_w = vocab.param_word(locale, "mesh.cube", "name")
    smooth_w = vocab.word(locale, "mesh.smooth")
    paint_w = vocab.word(locale, "material.paint")
    template = pack.get("header") or HEADER        # 词汇包可以自带本语言的抬头
    if isinstance(template, list):
        template = "\n".join(template) + "\n\n"
    chunks.append(template.format(
        pack_name=pack.get("name", locale), locale=locale, count=len(op_ids),
        stamp=datetime.datetime.now().strftime("%Y-%m-%d %H.%M.%S"),
        sample=f"{cube} 2 [0 0 1]",
        sample_opt=f'{cube}.{name_w}:"A" 2 [0 0 1]',
        sample_pipe=f'{cube} 2 [0 0 1] | {smooth_w} | {paint_w} "#C0392B"',
    ))
    chunks.append(BRIDGE_IMPORT)

    # 领域分组，生成时保持稳定顺序，便于 diff
    by_domain: dict[str, list[str]] = {}
    for op_id in op_ids:
        by_domain.setdefault(REGISTRY[op_id].domain, []).append(op_id)

    for domain in sorted(by_domain):
        title = DOMAIN_TITLES.get(domain, domain)
        chunks.append(f";; ---------------------------------------------- {title}\n")
        for op_id in by_domain[domain]:
            chunks.append(generate_function(locale, REGISTRY[op_id]))
            chunks.append("")

    chunks.append(generate_events(locale))
    return "\n".join(chunks)


DOMAIN_TITLES = {
    "sys": "系统 / 自省",
    "scene": "场景",
    "object": "物体",
    "collection": "集合",
    "mesh": "建模 · 点线面",
    "modifier": "修改器",
    "material": "材质",
    "anim": "动画",
    "render": "渲染",
    "event": "事件",
}


def generate_function(locale: str, o: Op) -> str:
    word = vocab.word(locale, o.id)
    doc = _one_line(vocab.op_doc(locale, o.id, o.doc))
    examples = vocab.op_examples(locale, o.id)

    # --- 签名
    params: list[tuple[str, str]] = []  # (本地词, 规范名)
    sig_lines: list[str] = []
    for p in o.args:
        local = vocab.param_word(locale, o.id, p.name)
        params.append((local, p.name))
        sig_lines.append(f"    {local} {p.art_type()}")

    placeholder = None
    if not o.args and o.opts:
        # 没有必填参数但有选项：Arturo 的函数至少要有 1 个参数才能收到属性，
        # 于是给一个可为 null 的「选项」参数，顺便支持直接传字典。
        placeholder = vocab.options_arg(locale, o.id)
        sig_lines.append(f"    {placeholder} :dictionary :null")

    # --- 文档注释
    doc_lines: list[str] = [f"description: « {doc}" if doc else "description: « -"]
    if o.opts:
        doc_lines.append("options: [")
        for p in o.opts:
            local = vocab.param_word(locale, o.id, p.name)
            t = TYPE_TO_ART_OPT.get(p.type, ":any")
            t = f" {t}" if t else ""
            pdoc = _one_line(vocab.param_doc(locale, o.id, p.name, p.doc))
            doc_lines.append(f"     {local}:{t} « {pdoc}")
        doc_lines.append("]")
    doc_lines.append(f"returns: {o.art_returns()}")
    if examples:
        doc_lines.append("example: {")
        for ex in examples:
            doc_lines.append(f"     {ex}")
        doc_lines.append("}")

    # --- 函数体
    pairs = " ".join(f"{canon}: {local}" for local, canon in params)
    payload = f"#[{pairs}]" if pairs else "#[]"
    body: list[str] = []
    if sig_lines:
        body.append("    _o: attrs")
        if placeholder:
            body.append(f"    if not? null? {placeholder} ->")
            body.append(f"        loop keys {placeholder} 'k -> set _o k get {placeholder} k")
        body.append(f'    return _rpc "{o.id}" {payload} _o')
    else:
        body.append(f'    return _rpc "{o.id}" {payload} #[]')

    sig = "\n".join(sig_lines)
    sig_block = f"[\n{sig}\n]" if sig_lines else "[]"
    return (f"{word}: function {sig_block}[\n"
            f"{_indent_doc(doc_lines)}\n"
            f"{chr(10).join(body)}\n"
            f"]\n")


def generate_events(locale: str) -> str:
    """事件词：当 / 监听 / 停止监听 / 发出事件。"""
    from .events import HANDLER_MAP, VIRTUAL_EVENTS

    pack = vocab.load(locale)
    ev_map = pack.get("events") or {}
    rw = lambda k: vocab.runtime_word(locale, k)  # noqa: E731

    rows = []
    for canon in sorted(set(HANDLER_MAP) | set(VIRTUAL_EVENTS)):
        local = ev_map.get(canon, canon)
        rows.append(f'"{local}": "{canon}"')
    table = " ".join(rows)

    on, listen = rw("on"), rw("listen")
    stop, emit = rw("off"), rw("emit")
    ev_arg, name_arg = rw("event_arg"), rw("name_arg")
    handler_arg, sec_arg = rw("handler_arg"), rw("seconds_arg")
    data_arg = rw("data_arg")
    interval = (pack.get("runtime") or {}).get("interval_opt", "interval")
    sample_ev = ev_map.get("frame", "frame")
    sample_custom = ev_map.get("custom", "custom")

    return f""";; ---------------------------------------------- 事件 handle / 触发器
;;  事件处理逻辑留在 Arturo 脚本里：注册块 → 进事件循环 → Blender 一发生
;;  什么事，块就被调用。改逻辑只要改脚本，不用重装插件。

_bbEventNames: #[{table}]

{on}: function [
    {name_arg} :string
    {handler_arg} :function
][
    ;; description: « 注册事件处理：当某事发生时执行给定的函数块
    ;; options: [
    ;;      {interval}: :floating « 定时器事件的间隔秒数
    ;; ]
    ;; returns: :string
    ;; example: {{
    ;;      {on} "{sample_ev}" $[{ev_arg}][ print ["frame:" {ev_arg}\\data\\frame] ]
    ;; }}
    ;; 提示：处理块通常直接内联写成 $[{ev_arg}][ ... ]；若先存进了一个词 h，
    ;; 传参时要写 (var 'h)，因为裸写 h 在 Arturo 里等于调用它。
    _o: attrs
    _every: 1.0
    if key? _o "{interval}" -> _every: get _o "{interval}"
    _name: {name_arg}
    if key? _bbEventNames {name_arg} -> _name: get _bbEventNames {name_arg}
    return _bbOn _name (var '{handler_arg}) _every
]

{stop}: function [
    {name_arg} :string
][
    ;; description: « 注销一个事件处理
    ;; returns: :string
    _o: attrs
    _name: {name_arg}
    if key? _bbEventNames {name_arg} -> _name: get _bbEventNames {name_arg}
    return _bbOff _name
]

{emit}: function [
    {name_arg} :string
    {data_arg} :dictionary
][
    ;; description: « 发出一个自定义事件（脚本之间、面板按钮都能收到）
    ;; returns: :dictionary
    ;; example: {{
    ;;      {emit} "{sample_custom}" #[object: "A"]
    ;; }}
    return _bbEmit {name_arg} {data_arg}
]

{listen}: function [
    {sec_arg} :integer :floating
][
    ;; description: « 进入事件循环，持续若干秒，把 Blender 事件派发给已注册的块
    ;; returns: :dictionary
    ;; example: {{
    ;;      {listen} 30
    ;; }}
    _o: attrs
    return _bbListen {sec_arg}
]
"""


# ------------------------------------------------------------------ 落盘

def write_library(out_dir: str, locales: list[str]) -> dict:
    """生成 bridge.art + 每种语言一个模块，返回路径表。"""
    os.makedirs(out_dir, exist_ok=True)
    src_bridge = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              "lib", "bridge.art")
    dst_bridge = os.path.join(out_dir, "bridge.art")
    shutil.copyfile(src_bridge, dst_bridge)

    out: dict[str, str] = {"bridge": dst_bridge}
    for loc in locales:
        name = vocab.module_name(loc)
        path = os.path.join(out_dir, f"{name}.art")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(generate_module(loc))
        out[loc] = path
    return out


def collisions(locale: str, builtins: set[str]) -> list[tuple[str, str]]:
    """检查词汇包里的词是否会遮蔽 Arturo 内置词（运行器会给出警告）。"""
    hits = []
    for op_id in REGISTRY:
        w = vocab.word(locale, op_id)
        if w in builtins:
            hits.append((op_id, w))
    return hits

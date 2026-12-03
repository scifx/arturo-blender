"""属性位置体检 —— 把两个静默故障变成运行前的一行提示。

## Arturo 的属性是怎么工作的

属性**不是**跟在某个词上的语法糖，而是「推进一个共享栈」：

1. 写 `.质量: 2.0` 就是往栈里压一条 `质量 = 2.0`；
2. 函数调用时去栈里捞自己认识的属性名；
3. **捞到就出栈，没了** —— 和 CSS 不同，它不会一直生效。

关键在于**什么时候捞**：属性是在**最后一个位置参数之前**被捕获的。
（已对原生 Arturo 0.10.1 与 pyart 逐例比对，9/9 行为一致。）

```
f2: $[a b][ print attr 'opt ]

f2.opt: "X" 1 2     ; ✓ 属性在最前
f2 1 .opt: "X" 2    ; ✓ 夹在中间也行 —— 还没轮到最后一个参数
f2 1 2 .opt: "X"    ; ✗ 参数已经齐了，属性落在了调用后面
```

## 两个会静默出错的写法

**坑一：属性写在最后一个参数之后。** 不报错，但坏法分三段：

```
设刚体 "甲" .质量: 99.0    ; 甲 用了默认 1.0   —— 本句失效
设刚体.形状: "盒" "乙"      ; 乙 变成了 99.0    —— 污染下一句！
设刚体 "丙"                ; 丙 又是默认 1.0   —— 出栈，消失
```

**坑二：零参数的词根本收不到属性。** 属性在「最后一个参数之前」捕获，
一个参数都没有的词就没有捕获点。语言作者的原话是
「it *has to* have an argument」—— 这是 AST 构造约束，不是 bug。
解法是给它一个**占位参数**，调用时填 `null`（填 `""` 或别的也行，
写 `null` 只是为了一眼看出这是占位）：

```
刚体世界.倍速: 2.0          ; ✗ 属性落不进来
刚体世界.倍速: 2.0 null     ; ✓
```

本仓库在 `core/artwords.py` 里给「零参数 + 有选项」的词自动补了这个
占位参数，所以这类词调用时需要在末尾写一个 `null`。

## 检查怎么做

运行时分不出对错（调用发生时属性确实不在栈里），但 **token 流里看得见**。
按 arity 模拟一遍取参过程：

- 词的参数还没取满 → 这时出现属性，**没问题**
- 参数已经取满 → 再出现属性就是**写晚了**（坑一）
- 一行结束时参数还没取满、而且这个词挂了属性 → **忘了占位参数**（坑二）
- 属性**单独占一行** → 合法的「先声明、留给下一个调用」写法，放行
"""

from __future__ import annotations

_ATTR_KINDS = ("attribute", "attributelabel")
_VALUE_KINDS = ("block", "inline")


def known_words(interp) -> dict:
    """已注册的词 → 它要吃几个位置参数。

    真正的词库在 `library._fns`（含全部内置词和我们注册的操作词）。
    """
    out: dict = {}
    lib = getattr(interp, "library", None)
    ctx = getattr(interp, "context", None)
    # `library._fns` 是内置词和我们注册的操作词；
    # `context.syms` 里才有成品词（`stdlib/*.art` 用 `function` 定义的）。
    for table in (getattr(lib, "_fns", None), getattr(ctx, "syms", None)):
        if not isinstance(table, dict):
            continue
        for name, fn in table.items():
            arity = getattr(fn, "arity", None)
            if arity is None:          # syms 里也有普通变量，跳过
                continue
            try:
                out[str(name)] = (int(arity), getattr(fn, "attrs", None))
            except Exception:  # noqa: BLE001
                continue
    return out


def _local_funcs(items, arities: dict) -> None:
    """把脚本里自己定义的词也算上（`摆平: function [物体集][…]`）。"""
    for i, tok in enumerate(items):
        if getattr(tok, "kind", None) != "label":
            continue
        nxt = items[i + 1] if i + 1 < len(items) else None
        blk = items[i + 2] if i + 2 < len(items) else None
        if nxt is None or blk is None:
            continue
        marker = str(getattr(nxt, "data", ""))
        if marker not in ("function", "$"):
            continue
        if getattr(blk, "kind", None) != "block":
            continue
        params = getattr(blk, "data", None)
        if isinstance(params, (list, tuple)):
            # 和 known_words() 保持同一形状：(参数个数, 合法属性或 None)。
            # 自定义函数是用 `attr '名字` 动态取属性的，没法静态知道有哪些，
            # 所以合法属性给 None —— 不查属性名，只查位置。
            arities[str(getattr(tok, "data", ""))] = (len(params), None)


def _scan(block, out: list, arities: dict, depth: int = 0) -> None:
    items = getattr(block, "data", None)
    if not isinstance(items, (list, tuple)):
        return
    _local_funcs(items, arities)

    # 正在等参数的调用：[词, 还差几个参数, 挂了属性吗, 有几个参数由管道在末尾补上]
    pending: list = []
    prev_ln = None
    skip_next = False
    piped = False

    def feed_value() -> None:
        """一个位置参数到位了。"""
        if pending:
            pending[-1][1] -= 1
            # 管道喂进来的那个参数是**最后**才到的，所以只要还欠着它，
            # 这个调用就一直算「没取满」—— 期间出现的属性都来得及。
            if pending[-1][1] <= 0 and pending[-1][3] == 0:
                pending.pop()

    for idx, tok in enumerate(items):
        kind = getattr(tok, "kind", None)
        ln = getattr(tok, "ln", None)
        line_start = (ln is None) or (ln != prev_ln)

        # 换行了：上一行要是还有「挂着属性却没取满参数」的调用，
        # 多半是忘了写占位参数。
        if line_start and prev_ln is not None:
            for word, left, had_attr, from_pipe, _lg in pending:
                if had_attr and left - from_pipe > 0:
                    out.append({"name": word, "line": prev_ln,
                                "why": "missing_placeholder", "left": left})
            pending = []
        prev_ln = ln

        if skip_next:                      # 上一个是 `.名字:`，这是它的值
            skip_next = False
            continue

        if kind in _ATTR_KINDS:
            aname = str(getattr(tok, "data", "?"))
            if pending:
                pending[-1][2] = True      # 参数还没取满 —— 属性来得及
                # 顺手查一下这个词认不认识这个属性名。写错名字和写错
                # 位置一样是静默忽略的（`.隐藏` vs `.隐藏切割物体`）。
                legal = pending[-1][4]
                if legal and aname not in legal:
                    out.append({"name": aname, "line": ln, "why": "unknown_attr",
                                "word": pending[-1][0],
                                "legal": sorted(str(x) for x in legal)})
            elif not line_start:
                out.append({"name": aname, "line": ln, "why": "too_late"})
            if kind == "attributelabel":
                skip_next = True
            continue

        if kind in _VALUE_KINDS:
            _scan(tok, out, arities, depth + 1)   # 函数体/循环体是惰性块
            feed_value()
            continue

        if kind == "symbol":
            if str(getattr(tok, "data", "")) == "|":
                piped = True               # 管道会喂给右边的词一个参数
                pending = []
            else:
                pending = []               # 别的符号：保守退出，不乱报
            continue

        if kind == "word":
            name = str(getattr(tok, "data", ""))
            spec = arities.get(name)
            if spec is None:               # 没见过的词：当成一个值
                feed_value()
                continue
            arity, legal = spec
            from_pipe = 1 if piped else 0
            piped = False
            if arity > 0:
                pending.append([name, arity, False, from_pipe, legal])
            else:
                feed_value()               # 零参数词 = 立刻就调用完了
            continue

        # 字面量（字符串、数字、路径…）
        feed_value()

    for word, left, had_attr, from_pipe, _lg in pending:
        if had_attr and left - from_pipe > 0:
            out.append({"name": word, "line": prev_ln,
                        "why": "missing_placeholder", "left": left})


def check(source: str, parse, known: dict | None = None) -> list[dict]:
    """返回位置可疑的属性清单。`parse` 传 pyart 的 parser.parse。

    `known` 是「词 → 参数个数」；不给就只能做最保守的判断。
    """
    try:
        block = parse(source)
    except Exception:  # noqa: BLE001 —— 真有语法错，交给解释器去报
        return []
    out: list[dict] = []
    _scan(block, out, dict(known or {}))
    return out


def describe(found: list[dict]) -> list[str]:
    """把检查结果变成给人看的几行话。"""
    if not found:
        return []
    lines: list[str] = []

    late = [f for f in found if f.get("why") == "too_late"]
    if late:
        names = "、".join(
            f"第 {f['line']} 行的 .{f['name']}" if f.get("line") else f".{f['name']}"
            for f in late[:6])
        more = f" 等 {len(late)} 处" if len(late) > 6 else ""
        lines += [
            f"--- 注意：有属性写晚了（{names}{more}）---",
            "    属性要在「最后一个位置参数之前」才会被捞走，"
            "写在参数后面就落到下一个调用上了。",
            "    改成  词.属性: 值 参数   或者  上一步 | 词 .属性: 值",
        ]

    bad = [f for f in found if f.get("why") == "unknown_attr"]
    if bad:
        for f in bad[:4]:
            where = f"第 {f['line']} 行" if f.get("line") else ""
            lines.append(
                f"--- 注意：{where} 的 {f['word']} 不认识属性 .{f['name']} ---")
            lines.append("    它认识的是：" + "、".join("." + x for x in f["legal"]))
        lines.append("    属性名写错不会报错，直接被忽略 —— 照抄上面的名字即可。")

    miss = [f for f in found if f.get("why") == "missing_placeholder"]
    if miss:
        names = "、".join(
            f"第 {f['line']} 行的 {f['name']}" if f.get("line") else str(f["name"])
            for f in miss[:6])
        more = f" 等 {len(miss)} 处" if len(miss) > 6 else ""
        lines += [
            f"--- 注意：{names}{more} 带了属性，但位置参数没给够 ---",
            "    零参数的词收不到属性，所以这类词补了一个占位参数。"
            "在末尾补一个 null 即可：",
            "    刚体世界.倍速: 2.0 null",
        ]
    return lines

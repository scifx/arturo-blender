# -*- coding: utf-8 -*-
"""方案 B 原型：把 95 个 Blender 操作注册成 pyart 的**原生词**，不经过 HTTP/JSON-RPC。

这是调研时的一次性验证代码，**不是产品代码**，保留下来是为了让
`../方案B-嵌入式运行时-pyart.md` 里的结论可以被复现和质疑。

它证明的事：
  * 注册表里的 95 个 op 可以一次性注册成 pyart 的原生词（95/95 成功）；
  * 示例 01、02 **一个字不改**就能在这条路径上跑通；
  * `registry.invoke()` 和 `vocab.localize_fields()` 原样复用，传输层确实是可替换的。

它没做的事（所以示例 03–06 跑不过，详见报告 2.1 节）：
  * 事件词（`当` / `监听` / `发出事件`）—— 这些本来由 bridge.art 提供；
  * 英文包的辅助词；
  * `ARTURO_BLENDER_OUT` 等环境变量。

用法：
    PYART=/path/to/pyart python3 backend_shim.py ../../examples/01-建模.art
"""
import json
import os
import sys

PYART = os.environ.get("PYART", "/tmp/pyart")
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, PYART)
sys.path.insert(0, os.path.join(ROOT, "tests", "fakebpy"))  # 离线用替身 bpy
sys.path.insert(0, os.path.join(ROOT, "addon"))

from arturo import Interpreter                      # noqa: E402
from arturo import values as V                      # noqa: E402
from arturo.builtins import attr                    # noqa: E402

from arturo_blender.core import registry as R       # noqa: E402
from arturo_blender.core import vocab as VOC        # noqa: E402

LOCALE = os.environ.get("LOCALE", "zh-Hans")
VOCAB = json.load(open(
    os.path.join(ROOT, "addon", "arturo_blender", "vocab", f"{LOCALE}.json"),
    encoding="utf-8"))


# --------------------------------------------------------- 值转换 pyart <-> Python
def py(v):
    k = v.kind
    if k in ("integer", "floating", "string", "logical", "char"):
        return v.data
    if k == "null":
        return None
    if k == "block":
        return [py(x) for x in v.data]
    if k == "dictionary":
        return {kk: py(vv) for kk, vv in v.data.items()}
    return V.to_string(v)


def art(x):
    if x is None:
        return V.NULL
    if isinstance(x, bool):
        return V.TRUE if x else V.FALSE
    if isinstance(x, int):
        return V.Integer(x)
    if isinstance(x, float):
        return V.Floating(x)
    if isinstance(x, str):
        return V.String(x)
    if isinstance(x, (list, tuple)):
        return V.Block([art(i) for i in x])
    if isinstance(x, dict):
        return V.Dictionary({k: art(v) for k, v in x.items()})
    return V.String(str(x))


def make_impl(op, optmap):
    """一个 op -> 一个 pyart 内置词的实现。"""
    argnames = {a.name for a in op.args}

    def impl(ev, args):
        kw = {}
        for a, v in zip(op.args, args):
            val = py(v)
            if isinstance(val, dict):            # 物体字典：本地化键 -> 规范键
                val = VOC.canonical_fields(LOCALE, val)
            kw[a.name] = val
        for canon, word in optmap.items():       # .选项: 走属性栈
            got = attr(ev, word, None)
            if got is not None and getattr(got, "kind", None) != "null":
                kw[canon] = py(got)
        # 关键：复用注册表自己的入口，拿到 coerce()/fuse_signs() 等全部既有逻辑
        res = R.invoke(op.id,
                       {k: v for k, v in kw.items() if k in argnames},
                       {k: v for k, v in kw.items() if k not in argnames})
        return art(VOC.localize_fields(LOCALE, res))

    return impl


def build(out=None):
    ip = Interpreter(out=out)
    n = 0
    for oid, op in R.REGISTRY.items():
        spec = VOCAB["ops"].get(oid) or {}
        word = spec.get("word")
        if not word or spec.get("hidden"):
            continue
        optmap = {o.name: (spec.get("params", {}) or {}).get(o.name, o.name)
                  for o in op.opts}
        ip.library.register(word, len(op.args), make_impl(op, optmap),
                            attrs=list(optmap.values()))
        n += 1
    return ip, n


if __name__ == "__main__":
    interp, count = build()
    print(f"注册了 {count} 个原生词")
    if len(sys.argv) > 1:
        src = open(sys.argv[1], encoding="utf-8").read()
        # 原型没有 bridge.art，所以去掉那一行 import
        src = "\n".join(l for l in src.splitlines()
                        if not l.strip().startswith("import ("))
    else:
        src = '记录日志 "ok"'
    interp.exec(src)

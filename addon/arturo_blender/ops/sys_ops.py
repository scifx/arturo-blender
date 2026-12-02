"""系统 / 自省操作。

``sys.ops`` 很重要：它让 Arturo 侧（和 AI）可以在运行时问
"你现在都能干什么"，和 Arturo 自己的 `info`/`symbols` 查字典风格一致。
"""

from __future__ import annotations

from ..core import vocab
from ..core.registry import A, O, REGISTRY, describe, op

LOG_SINK = []  # 由插件 UI 接管


@op("sys.ping", args=(), opts=(), returns="dict",
    doc="检查解释器是否活着，并返回能力摘要")
def sys_ping():
    try:
        import bpy  # type: ignore
        ver = ".".join(str(x) for x in bpy.app.version)
        blend = bpy.data.filepath or "(unsaved)"
    except Exception:  # noqa: BLE001
        ver, blend = "offline", "(no bpy)"
    return {"service": "arturo-blender", "blender": ver, "file": blend,
            "ops": len(REGISTRY)}


@op("sys.ops", args=(), opts=(O("domain", "string", None, "只列某个领域，如 mesh"),),
    returns="block", doc="列出当前可用的全部操作（自省）")
def sys_ops(domain=None):
    out = []
    for op_id in sorted(REGISTRY):
        o = REGISTRY[op_id]
        if domain and o.domain != domain:
            continue
        out.append(describe(op_id))
    return out


@op("sys.vocab", args=(), opts=(O("locale", "string", None, "语言代码"),),
    returns="dict", doc="查看某个词汇包的「规范 id 到词」对照表")
def sys_vocab(locale=None):
    loc = locale or "en"
    pack = vocab.load(loc)
    return {
        "locale": pack.get("locale"),
        "name": pack.get("name"),
        "words": {k: (v.get("word") or k) for k, v in pack.get("ops", {}).items()},
    }


@op("sys.log", args=(A("message", "string", "要打印的内容"),),
    opts=(O("level", "string", "info", "info / warn / error"),),
    returns="dict", doc="把一行日志写进 Blender 的信息面板与系统控制台")
def sys_log(message, level="info"):
    LOG_SINK.append(f"[arturo:{level}] {message}")
    del LOG_SINK[:-500]
    # 走服务日志，这样它和脚本的 print 一样能进信息面板。
    # 延迟导入：避免 ops 在模块加载期就把服务层拖进来。
    from ..core.service import SERVICE
    SERVICE.log("error" if str(level).lower() in ("error", "warn") else "script",
                str(message))
    return {"logged": message}


@op("sys.undoPush", args=(A("label", "string", "撤销步骤名称"),), opts=(),
    returns="dict", doc="压入一个撤销步骤，便于用户一键回退脚本所做的修改")
def sys_undo_push(label):
    try:
        import bpy  # type: ignore
        bpy.ops.ed.undo_push(message=label)
        ok = True
    except Exception:  # noqa: BLE001
        ok = False
    return {"label": label, "pushed": ok}

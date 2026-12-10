"""事件侦听与触发器。

Arturo 侧用 ``注册事件`` 登记处理块，用 ``监听事件`` 进入限时事件循环；
这里负责把 Blender 的 ``bpy.app.handlers`` 挂上并把事件排队。事件处理逻辑
始终留在 Arturo 脚本里——可读、可审计、改完重跑即可，不用重装插件。
"""

from __future__ import annotations

from ..core.events import BUS, HANDLER_MAP, VIRTUAL_EVENTS
from ..core.registry import A, O, op


@op("event.on", args=(A("name", "string", "事件名，如 frame / depsgraph / render.complete"),),
    opts=(O("interval", "number", 1.0, "timer 事件的间隔秒数"),),
    returns="dict", doc="安装一个 Blender 事件源侦听器")
def event_on(name, interval=1.0):
    return BUS.subscribe(str(name), float(interval))


@op("event.off", args=(A("name", "string", "事件名"),), opts=(),
    returns="dict", doc="停止监听某个事件")
def event_off(name):
    return BUS.unsubscribe(str(name))


@op("event.emit", args=(A("name", "string", "自定义事件名"),
                        A("data", "dict", "随事件送出的数据，没有就写 #[]")),
    opts=(), returns="dict", doc="发出一个自定义事件（脚本之间、面板按钮都收得到）",
    examples=('触发事件 "质检" #[object: "柱子"]',))
def event_emit(name, data=None):
    seq = BUS.emit(str(name), data or {})
    return {"name": str(name), "seq": seq}


@op("event.list", args=(), opts=(), returns="dict",
    doc="列出可监听的事件，以及当前已挂载的事件")
def event_list():
    return {"available": sorted(HANDLER_MAP) + sorted(VIRTUAL_EVENTS),
            "installed": BUS.installed()}


@op("event.clear", args=(), opts=(), returns="dict", doc="卸载全部事件监听")
def event_clear():
    BUS.clear()
    return {"installed": BUS.installed()}

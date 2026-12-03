"""
events.py - port of the Arturo ``Events`` library module.

Upstream source : `src/library/Events.nim` (arturo-lang/arturo, revision c39990de95b7bdc0b99ad58bc072bafa33b9f43f)
Documentation   : https://arturo-lang.io/documentation/library/events
Tracking        : docs/ARTURO_PORT_PLAN.md

The dispatcher is a plain FIFO queue: ``emit`` enqueues one call per
registered handler, ``drain_dispatcher`` runs the queue (bounded, like
upstream's tick counter) and every handler runs *unscoped*, with the payload
bound to the `.with` parameter when one was declared.  Handlers still queued
when the program ends are run on the way out (see ``run_pending_handlers``).
"""
from __future__ import annotations

from typing import Dict, List, Optional

from .. import values as V
from ..py import pymeta
from . import VOID, attr, builtin, fail

__all__ = ["drain_dispatcher", "run_pending_handlers"]


class _Handler:
    __slots__ = ("param", "body", "once", "id")

    def __init__(self, param: Optional[str], body: V.Value, once: bool, hid: int):
        self.param = param
        self.body = body
        self.once = once
        self.id = hid


#: event name -> registered handlers (upstream's ``subscribers`` table)
_SUBSCRIBERS: Dict[str, List[_Handler]] = {}
#: queued (handler, payload) pairs waiting for the next tick
_PENDING: List[tuple] = []
_NEXT_ID = 0


def _run_handler(ev, handler: _Handler, payload: V.Value) -> None:
    """Run one handler unscoped; errors are reported, never propagated."""
    ctx = ev.ctx
    saved = None
    if handler.param:
        saved = ctx.syms.get(handler.param, _MISSING)
        ctx.set(handler.param, payload)
    try:
        ev.do_block_unscoped(handler.body)
    except Exception as exc:  # upstream: showError(toVError(e))
        from ..evaluator import ArturoError

        if isinstance(exc, ArturoError):
            import sys

            print(f"{exc.kind}: {exc.message}", file=sys.stderr)
        else:
            raise
    finally:
        if handler.param and saved is not None:
            if saved is _MISSING:
                ctx.syms.pop(handler.param, None)
            else:
                ctx.syms[handler.param] = saved


class _Missing:
    pass


_MISSING = _Missing()


def _enqueue(name: str, payload: V.Value) -> None:
    """Queue every handler of ``name`` for the next tick."""
    handlers = _SUBSCRIBERS.get(name)
    if not handlers:
        return
    one_shot = []
    for handler in handlers:
        _PENDING.append((handler, payload))
        if handler.once:
            one_shot.append(handler.id)
    if one_shot:
        _SUBSCRIBERS[name] = [h for h in handlers if h.id not in one_shot]


def drain_dispatcher(ev, max_ticks: int = 100) -> None:
    """Run the queued handlers (bounded, so a producer cannot livelock us)."""
    ticks = 0
    while _PENDING and ticks < max_ticks:
        handler, payload = _PENDING.pop(0)
        _run_handler(ev, handler, payload)
        ticks += 1


def run_pending_handlers(ev) -> None:
    """Flush whatever is still queued when the program ends."""
    drain_dispatcher(ev)


# ---------------------------------------------------------------------------
# event / on / emit / off
# ---------------------------------------------------------------------------
@pymeta(args={"name": [":string", ":literal"]}, returns=":event",
        doc="create a new event with given name",
        example=[
            "DataReady: event 'data-ready\n; => <event>(data-ready)",
        ],
        attrs={})
@builtin("event", arity=1)
def _event(ev, args):
    value = args[0]
    name = value.data if isinstance(value, (V.Literal, V.String, V.Word)) else V.to_string(value)
    return V.Event(name)


@pymeta(args={"target": [":event"], "action": [":block"]}, returns=[":nothing", ":integer"],
        doc="register a handler block to fire whenever given event settles",
        example=[
            "DataReady: event 'data-ready\non.with:'payload DataReady [ print [\"got:\" payload] ]",
            "on CtrlC [ print \"graceful shutdown...\" ]",
        ],
        attrs={"with": {"types": [":literal"], "description": "bind the emitted payload to given symbol inside the handler"},
               "id": {"types": [":logical"], "description": "return an :integer id identifying this registration (for use with `off`)"},
               "once": {"types": [":logical"], "description": "with `:event`: auto-remove the handler after its first fire"},
               "done": {"types": [":logical"], "description": "with `:task`: fire only when the task ends successfully"},
               "failed": {"types": [":logical"], "description": "with `:task`: fire only when the task ends with an error"},
               "cancelled": {"types": [":logical"], "description": "with `:task`: fire only when the task ends by cancellation"},
               "finished": {"types": [":logical"], "description": "with `:task`: fire on any termination (default)"}})
@builtin("on", arity=2)
def _on(ev, args):
    global _NEXT_ID
    target, action = args[0], args[1]
    with_attr = attr(ev, "with", None)
    param = None
    if with_attr is not None:
        param = with_attr.data if isinstance(with_attr, (V.Literal, V.Word)) else V.to_string(with_attr)
    once = attr(ev, "once", None) is not None
    wants_id = attr(ev, "id", None) is not None
    # task callbacks are not implemented (no async runtime in this port)
    for name in ("done", "failed", "cancelled", "finished"):
        attr(ev, name, None)
    if target.kind != "event":
        fail("'on' expects an :event (task callbacks need the task runtime)",
             "Not Implemented")
    if not isinstance(action, V.Block):
        fail("handler must be a block", "Type Error")
    _NEXT_ID += 1
    handler = _Handler(param, action, once, _NEXT_ID)
    _SUBSCRIBERS.setdefault(target.data, []).append(handler)
    if wants_id:
        return V.Integer(handler.id)
    return V.NOTHING


@pymeta(args={"event": [":event"]}, returns=":nothing",
        doc="fire given event, scheduling each registered handler on the next dispatcher tick",
        example=[
            "DataReady: event 'data-ready\non.with:'p DataReady [ print [\"got:\" p] ]\nemit.with: \"hello\" DataReady\n; → got: hello   (fires on next dispatcher tick)",
            "; no payload, just emit:\nemit CtrlC",
        ],
        attrs={"with": {"types": [":any"], "description": "pass given value as the event's payload"}})
@builtin("emit", arity=1)
def _emit(ev, args):
    target = args[0]
    if target.kind != "event":
        fail("'emit' expects an :event", "Type Error")
    payload = attr(ev, "with", None)
    _enqueue(target.data, V.NULL if payload is None else payload)
    return V.NOTHING


@pymeta(args={"target": [":event", ":integer"]}, returns=":nothing",
        doc="remove registered handler(s), either every handler for given event, or the one with given id",
        example=[
            "E: event 'tick\non E [ print \"tick!\" ]\nemit E\noff E\nemit E   ; → no-op; nothing prints",
            "id: on.id E [ print \"first\" ]\non E [ print \"second\" ]\noff id          ; drops only the \"first\" handler\nemit E          ; → second",
        ],
        attrs={})
@builtin("off", arity=1)
def _off(ev, args):
    target = args[0]
    if target.kind == "event":
        _SUBSCRIBERS.pop(target.data, None)
        return V.NOTHING
    if target.kind == "integer":
        wanted = target.data
        for name, handlers in list(_SUBSCRIBERS.items()):
            for idx, handler in enumerate(handlers):
                if handler.id == wanted:
                    del handlers[idx]
                    if not handlers:
                        del _SUBSCRIBERS[name]
                    return V.NOTHING
        return V.NOTHING
    fail("'off' expects an :event or an :integer id", "Type Error")

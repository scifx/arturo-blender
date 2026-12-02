"""
sockets - port placeholder for the Arturo `Sockets` documentation page.

Upstream source : there is no `src/library/Sockets.nim` in arturo-lang/arturo
                  (revision c39990de95b7bdc0b99ad58bc072bafa33b9f43f).
Documentation   : https://arturo-lang.io/documentation/library/sockets
                  Network/socket functionality lives in Net.nim and Streams.nim.
Tracking        : docs/ARTURO_PORT_PLAN.md

This file exists so the documented library surface is not missed in the port.
Socket-related builtins are declared by the upstream `Net` module
(`connect`/`listen`/`accept` in Streams.nim in this revision):

  Net.nim      -> arturo/builtins/net.py      (browse, download, mail, request, serve)
  Streams.nim  -> arturo/builtins/streams.py  (channel, accept, connect, listen,
                                                receive, send, unplug, send?)

No implementations are registered from this file.
"""

__all__: list[str] = []

"""
builtins - the Arturo standard library, implemented in Python.

Every module in this package registers functions on a shared
:class:`~arturo.library.Library` through :func:`builtin`.

A builtin implementation has the signature ``impl(ev, args) -> Value`` where
``ev`` is the :class:`~arturo.evaluator.Evaluator` (giving access to the
context, attributes and block evaluation) and ``args`` the evaluated
arguments in declaration order.
"""
from __future__ import annotations

import math
from typing import Callable, Dict, List, Optional

from .. import values as V
from ..evaluator import ArturoError, BreakSignal, ContinueSignal, MISSING, ReturnSignal
from ..library import Library
from ..signatures import ARITY

VOID = V.VOID


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------
def fail(message: str, kind: str = "Value Error") -> None:
    raise ArturoError(kind, message)


def name_error(name: str) -> None:
    raise ArturoError("Name Error", f"Identifier not found: {name}")


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------
# Documentation-only metadata for words that exist upstream but are not
# implemented here. Migrated verbatim from the deleted builtin_docs.json
# snapshot (pinned upstream declarations) so no documentation is lost with
# the JSON. These words keep `attrs=[]` - unimplemented words expose nothing.
# Each stub's info.get description is prefixed with "not implemented yet".
_STUB_UPSTREAM_META = {
    '__generatorMake': {
        'args': {'arguments': [':block'], 'body': [':block']},
        'doc': 'internal helper for generator invocation',
        'returns': [':object'],
        'module': 'Iterators',
    },
    'accept': {
        'args': {'server': [':socket']},
        'doc': 'accept incoming connection and return corresponding socket',
        'returns': [':socket'],
        'module': 'Streams',
        'example': [
            'server: listen 18966\nprint "started server connection..."\n\nclient: accept server\nprint ["accepted incoming connection from:" client]',
        ],
    },
    'blend': {
        'args': {'colorA': [':literal', ':pathliteral', ':color'], 'colorB': [':color']},
        'doc': 'blend given colors and get result',
        'returns': [':color'],
        'module': 'Colors',
        'example': [
            'blend #red #CCCCCC                  ; => #E66666',
            'blend .balance: 0.75 #red #CCCCCC   \n; => #D99999',
        ],
    },
    'browse': {
        'args': {'url': [':string']},
        'doc': 'open given URL with default browser',
        'returns': [':nothing'],
        'module': 'Net',
        'example': [
            'browse "https://arturo-lang.io"\n; opens Arturo\'s official website in a new browser window',
        ],
    },
    'bytecode?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :bytecode',
        'returns': [':logical'],
        'module': 'Types',
        'example': [
            'code: [print 1 + 2]\nbcode: to :bytecode code\n\nprint bytecode? bcode      ; true\nprint bytecode? code       ; false',
        ],
    },
    'cancel': {
        'args': {'task': [':task']},
        'doc': 'abort given task if still pending',
        'returns': [':nothing'],
        'module': 'Tasks',
        'example': [
            '; cancel a long-running task\ns: serve.async.silent.port: 9000 [\n    GET "/" -> "hi"\n]',
            'pause 1000\ncancel s          ; actually kills the child process',
        ],
    },
    'cd': {
        'args': {'directory': [':string']},
        'doc': 'change current working directory',
        'returns': [':nothing'],
        'module': 'System',
        'example': [
            'print path\\current\n; /Users/drkameleon\n\ncd "Documents"\nprint path\\current\n; /Users/drkameleon/Documents',
            '; absolute paths work just as well\ncd "/tmp"\nprint path\\current\n; /tmp',
            '; the working directory is shared with any child process\ncd "/tmp"\nprint execute "pwd"\n; /tmp',
        ],
    },
    'channel': {
        'args': {'name': [':string', ':literal']},
        'doc': 'create a new channel with given name',
        'returns': [':channel'],
        'module': 'Streams',
        'example': [
            "Jobs: channel 'jobs              ; unbuffered",
            "Jobs: channel.bounded: 10 'jobs  ; bounded",
            "Jobs: channel.unbounded 'jobs    ; never blocks send",
        ],
    },
    'config': {
        'doc': 'get local or global configuration',
        'returns': [':store'],
        'module': 'System',
        'example': [
            '; `config` searches for `config.art` into your current directory. \n; if not found, it returns from `~/.arturo/stores/config.art`\n\nconfig\n; => []\n; `config.art` is empty at first, but we can change this manually\n\nwrite.append path\\home ++ normalize ".arturo/stores/config.art" \n             "language: {Arturo}"\nconfig\n; => []\n\n; this stills empty, but now try to relaunch Arturo:\nexit',
            'config\n; => [language:Arturo]',
        ],
    },
    'connect': {
        'args': {'port': [':integer']},
        'doc': 'create new socket connection to given server port',
        'returns': [':socket', ':task'],
        'module': 'Streams',
        'example': [
            '; connect to local server on port 18966\nserver: connect 18966',
            '; "connect" to a udp server on port 12345\nserver: connect.udp 12345',
            '; connect to a remote server on port 18966\nserver: connect.to:"123.456.789.123" 18966',
            "; parallel connect to many hosts\ntasks: map hosts 'h -> connect.async.to: h 80\nsockets: wait.all tasks",
        ],
    },
    'cursor': {
        'args': {'visible': [':logical']},
        'doc': 'turn cursor visibility on/off',
        'returns': [':nothing'],
        'module': 'Io',
        'example': [
            'cursor false    ; (hides the cursor)\ncursor true     ; (shows the cursor)',
        ],
    },
    'darken': {
        'args': {'color': [':literal', ':pathliteral', ':color'], 'percent': [':floating']},
        'doc': 'darken color by given percentage (0.0-1.0)',
        'returns': [':color'],
        'module': 'Colors',
        'example': [
            'darken #red 0.2         ; => #CC0000\ndarken #red 0.5         ; => #7F0000\n\ndarken #9944CC 0.3      ; => #6B308F',
        ],
    },
    'database?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :database',
        'returns': [':logical'],
        'module': 'Types',
        'example': [
            'database? open "my.db"\n; => true',
        ],
    },
    'desaturate': {
        'args': {'color': [':literal', ':pathliteral', ':color'], 'percent': [':floating']},
        'doc': 'desaturate color by given percentage (0.0-1.0)',
        'returns': [':color'],
        'module': 'Colors',
        'example': [
            'desaturate #red 0.2         ; => #E61919\ndesaturate #red 0.5         ; => #BF4040\n\ndesaturate #9944CC 0.3      ; => #9558B8',
        ],
    },
    'download': {
        'args': {'url': [':string']},
        'doc': 'download file from url to disk',
        'returns': [':task', ':nothing'],
        'module': 'Net',
        'example': [
            'download "https://github.com/arturo-lang/arturo/raw/master/logo.png"\n; (downloads file as "logo.png")',
            'download.as:"arturoLogo.png"\n            "https://github.com/arturo-lang/arturo/raw/master/logo.png"\n\n; (downloads file with a different name)',
        ],
    },
    'drain': {
        'args': {'iterator': [':object']},
        'doc': 'compatibility helper: materialize all remaining iterator items into a block (prefer `to :block`)',
        'returns': [':block'],
        'module': 'Iterators',
        'example': [
            'it: iterator 1..5\nnext it\nprint to :block it     ; [2 3 4 5]',
        ],
    },
    'emit': {
        'args': {'event': [':event']},
        'doc': 'fire given event, scheduling each registered handler on the next dispatcher tick',
        'returns': [':nothing'],
        'module': 'Events',
        'example': [
            'DataReady: event \'data-ready\non.with:\'p DataReady [ print ["got:" p] ]\nemit.with: "hello" DataReady\n; → got: hello   (fires on next dispatcher tick)',
            '; no payload, just emit:\nemit CtrlC',
        ],
    },
    'errorKind?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :errorKind',
        'returns': [':logical'],
        'module': 'Types',
        'example': [
            'errorKind? to :errorKind "Some error kind"\n; => true\nerrorKind? genericError\n; => true',
        ],
    },
    'eval': {
        'args': {'js': [':string']},
        'doc': 'Evaluate JavaScript code in active webview',
        'returns': [':integer', ':nothing'],
        'module': 'Ui',
    },
    'event': {
        'args': {'name': [':string', ':literal']},
        'doc': 'create a new event with given name',
        'returns': [':event'],
        'module': 'Events',
        'example': [
            "DataReady: event 'data-ready\n; => <event>(data-ready)",
        ],
    },
    'failed?': {
        'args': {'task': [':task']},
        'doc': 'check if given task ended in failure',
        'returns': [':logical'],
        'module': 'Tasks',
        'example': [
            '; t: do.async [1 / 0]\n; wait t\n; failed? t   ; => true',
        ],
    },
    'finished?': {
        'args': {'task': [':task']},
        'doc': 'check if given task has finished (successfully, with error, or cancelled)',
        'returns': [':logical'],
        'module': 'Tasks',
        'example': [
            '; (draft) poll a task without blocking\n;\n; t: request.async "https://example.com"\n; while [not? finished? t][ pause 100 ]',
        ],
    },
    'generator': {
        'args': {'arguments': [':literal', ':block'], 'body': [':block']},
        'doc': 'create a generator factory; each call returns a lazy iterator',
        'returns': [':function'],
        'module': 'Iterators',
        'example': [
            "odds: generator [n] [\n    loop 1..n 'i [\n        if odd? i -> yield i\n    ]\n]\n\nprint to :block call 'odds [10]      ; [1 3 5 7 9]",
        ],
    },
    'goto': {
        'args': {'x': [':null', ':integer'], 'y': [':null', ':integer']},
        'doc': 'move cursor to given coordinates',
        'returns': [':nothing'],
        'module': 'Io',
        'example': [
            'goto 10 15      ; (move cursor to column 10, line 15)\ngoto 10 ø       ; (move cursor to column 10, same line)',
        ],
    },
    'grayscale': {
        'args': {'color': [':literal', ':pathliteral', ':color']},
        'doc': 'convert color to grayscale',
        'returns': [':color'],
        'module': 'Colors',
        'example': [
            'grayscale #red              ; => #808080\ngrayscale #green            ; => #404040\n\ngrayscale #FF44CC           ; => #A2A2A2',
        ],
    },
    'invert': {
        'args': {'color': [':literal', ':pathliteral', ':color']},
        'doc': 'get complement for given color',
        'returns': [':color'],
        'module': 'Colors',
        'example': [
            'print #orange               ; #FFA500\n\ninvert #orange              ; => #0059FF',
        ],
    },
    'iterator': {
        'args': {'source': [':integer', ':string', ':dictionary', ':object', ':inline', ':block', ':range']},
        'doc': 'lazily convert a source into an iterator',
        'returns': [':object'],
        'module': 'Iterators',
        'example': [
            'it: iterator 1..3\n\nprint next it      ; 1\nprint next it      ; 2\nprint peek it      ; 3\nprint next it      ; 3',
        ],
    },
    'iterator?': {
        'args': {'value': [':any']},
        'doc': 'check whether given value is an iterator object',
        'returns': [':logical'],
        'module': 'Iterators',
        'example': [
            'print iterator? iterator 1..3     ; true\nprint iterator? [1 2 3]           ; false',
        ],
    },
    'lighten': {
        'args': {'color': [':literal', ':pathliteral', ':color'], 'percent': [':floating']},
        'doc': 'lighten color by given percentage (0.0-1.0)',
        'returns': [':color'],
        'module': 'Colors',
        'example': [
            'print #lightblue            ; #ADD8E6\n\nlighten #lightblue 0.2      ; => #D0FFFF\nlighten #lightblue 0.5      ; => #FFFFFF\n\nlighten #9944CC 0.3         ; => #C758FF',
        ],
    },
    'listen': {
        'args': {'port': [':integer']},
        'doc': 'start listening on given port and return new socket',
        'returns': [':socket'],
        'module': 'Streams',
        'example': [
            '; start a server listening on port 18966\nserver: listen 18966',
        ],
    },
    'mail': {
        'args': {'recipient': [':string'], 'subject': [':string'], 'message': [':string']},
        'doc': 'send mail using given subject and message to selected recipient',
        'returns': [':task', ':nothing'],
        'module': 'Net',
        'example': [
            'mail .using: #[\n        server: "mymailserver.com"\n        username: "myusername"\n        password: "mypass123"\n    ]\n    "recipient@somemail.com" "Hello from Arturo" "Arturo rocks!"',
        ],
    },
    'method?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :method',
        'returns': [':logical'],
        'module': 'Types',
        'example': [
            'greet: method [name :string][print ~"How are you, |name|?"]\nreply: function [name :string][print ~"Hi, I\'m fine |name|!"]\n\nmethod? greet\n; => true\n\nmethod? reply\n; => false',
        ],
    },
    'next': {
        'args': {'iterator': [':object']},
        'doc': 'consume and return the next item from an iterator',
        'returns': [':null', ':any'],
        'module': 'Iterators',
        'example': [
            'it: iterator [10 20]\nprint next it      ; 10\nprint next it      ; 20\nprint next it      ; null',
        ],
    },
    'off': {
        'args': {'target': [':integer', ':event']},
        'doc': 'remove registered handler(s), either every handler for given event, or the one with given id',
        'returns': [':nothing'],
        'module': 'Events',
        'example': [
            'E: event \'tick\non E [ print "tick!" ]\nemit E\noff E\nemit E   ; → no-op; nothing prints',
            '; per-handler removal via the id `on.id` returns:\nid: on.id E [ print "first" ]\non E [ print "second" ]\noff id          ; drops only the "first" handler\nemit E          ; → second',
        ],
    },
    'on': {
        'args': {'target': [':task', ':event'], 'action': [':block', ':bytecode']},
        'doc': 'register a handler block to fire whenever given event or task settles',
        'returns': [':integer', ':nothing'],
        'module': 'Events',
        'example': [
            'DataReady: event \'data-ready\non.with:\'payload DataReady [ print ["got:" payload] ]',
            'on CtrlC [ print "graceful shutdown..." ]',
            '; task callbacks\nt: do.async [pause 200 42]\non.done.with:\'r t [ print ["ok:" r] ]\non.failed.with:\'e t [ print ["fail:" e] ]',
            'on.once E [ print "fires once" ]',
        ],
    },
    'palette': {
        'args': {'color': [':color']},
        'doc': 'create palette using given base color',
        'returns': [':block'],
        'module': 'Colors',
        'example': [
            'palette.triad #red      ; => [#FF0000 #00FF00 #0000FF]\npalette.tetrad #red     ; => [#FF0000 #80FF00 #00FFFF #7F00FF]',
            'palette.split #red      ; => [#FF0000 #CCFF00 #0066FF]',
            'palette.monochrome #red\n; => [#FF0000 #D40000 #AA0000 #7F0000 #550000 #2A0000]\n\npalette.monochrome.size:10 #red\n; => [#FF0000 #E50000 #CC0000 #B20000 #990000 #7F0000 #660000 #4C0000 #330000 #190000]',
            'palette.analogous #red\n; => [#FF0099 #FF0066 #FF0033 #FF0000 #FF3300 #FF6600]\n\npalette.analogous.size:10 #red\n; => [#FF00FF #FF00CC #FF0099 #FF0066 #FF0033 #FF0000 #FF3300 #FF6600 #FF9900 #FFCC00]',
            'palette.random #red\n; => [#FF0000 #00EC00 #0000D2 #00F000 #0000FF #00FF00]\n\npalette.random.size:10 #red\n; => [#FF0000 #00FF00 #0000FF #00FE00 #F30000 #00FD00 #0000ED #EC0000 #00F800 #0000D8]',
        ],
    },
    'peek': {
        'args': {'iterator': [':object']},
        'doc': 'inspect the next iterator item without consuming it',
        'returns': [':null', ':any'],
        'module': 'Iterators',
        'example': [
            'it: iterator [10 20]\nprint peek it      ; 10\nprint next it      ; 10',
        ],
    },
    'receive': {
        'args': {'origin': [':socket', ':channel']},
        'doc': 'receive next message from selected socket or channel',
        'returns': [':string', ':task', ':any'],
        'module': 'Streams',
        'example': [
            'client: accept server\nmessage: receive client',
            '; with deadline\nt: receive.async client\nr: wait.timeout: 5000 t      ; :error on timeout',
            "; from a channel\nJobs: channel 'jobs\nv: receive Jobs              ; parks until something sent",
        ],
    },
    'rewind': {
        'args': {'iterator': [':object']},
        'doc': 'reset an iterator back to its beginning',
        'returns': [':object'],
        'module': 'Iterators',
        'example': [
            'it: iterator 1..3\nnext it\nrewind it\nprint next it      ; 1',
        ],
    },
    'saturate': {
        'args': {'color': [':literal', ':pathliteral', ':color'], 'percent': [':floating']},
        'doc': 'saturate color by given percentage (0.0-1.0)',
        'returns': [':color'],
        'module': 'Colors',
        'example': [
            'print #lightblue            ; #ADD8E6\n\nsaturate #lightblue 0.2     ; => #A7DBEC\nsaturate #lightblue 0.5     ; => #9FDFF4\n\nsaturate #9944CC 0.3        ; => #A030E0',
        ],
    },
    'seek': {
        'args': {'iterator': [':object'], 'position': [':integer']},
        'doc': 'move a seekable iterator to the given byte offset',
        'returns': [':object'],
        'module': 'Iterators',
        'example': [
            'chunks: read.buffer:4 "data.txt"\nseek chunks 8\nprint first chunks\n; => "ijkl"',
            'chunks: read.buffer:4 "data.txt"\nseek.relative chunks 4\nprint first chunks\n; => "efgh"',
            'chunks: read.buffer:4 "data.txt"\nseek.end chunks 2\nprint first chunks\n; => "ij"',
        ],
    },
    'send': {
        'args': {'destination': [':socket', ':channel'], 'message': [':any']},
        'doc': 'send given message to selected socket or channel',
        'returns': [':nothing'],
        'module': 'Streams',
        'example': [
            '; connect to a local server on port 256\nsocket: connect.to:"localhost" 256\n\n; send a message to the server\nsend socket "Hello Socket World"',
            "; send a value through a channel\nJobs: channel 'jobs\nsend Jobs 42",
        ],
    },
    'send?': {
        'args': {'destination': [':socket'], 'message': [':string']},
        'doc': 'send given message to selected socket and return true if successful',
        'returns': [':logical'],
        'module': 'Streams',
        'example': [
            '; connect to a local server on port 256\nsocket: connect.to:"localhost" 256\n\n; send a message to the server\n; and check if it was successful\nsent?: send? socket "Hello Socket World"\n\nprint ["Message was sent successfully:" sent?]',
        ],
    },
    'serve': {
        'args': {'routes': [':function', ':block']},
        'doc': 'start web server using given routes',
        'returns': [':task', ':nothing'],
        'module': 'Net',
        'example': [
            'serve .port: 9000 [\n\n    ; simple static routes\n    GET "/"             -> "Welcome to my site!"\n    GET "/about"        -> "About us"\n\n    ; regex route with a named capture group\n    GET {//user/(?<name>[a-z]+)/}  $[name][ \n        emit.html ~"Hello, |name|!" \n    ]\n\n    ; POST with JSON body\n    POST "/login"  $[username, password][\n        emit.json write.json #[\n            msg: ~"Welcome back, |username|!"\n        ] ø\n    ]\n\n    GET {//.*/}         -> "catch-all fallback"\n]\n\n; $> curl localhost:9000/\n; Welcome to my site!%\n\n; $> curl localhost:9000/about\n; About us%\n\n; $> curl localhost:9000/user/john\n; Hello, john!%\n\n; $> curl -X POST localhost:9000/login -d "username=admin&password=secret"\n; {\n;     "msg": "Welcome back, admin!"\n; }%\n\n; $>  curl localhost:9000/something-else\n; catch-all fallback%',
            'serve $[req][\n    inspect req\n    ;[ :dictionary\n    ;    method   :        GET :string\n    ;    path     :        / :string\n    ;    uri      :        / :string\n    ;    body     :         :string\n    ;    query    :        [ :dictionary\n    ;    ]\n    ;    headers  :        [ :dictionary\n    ;        ...\n    ;    ]\n\n    ; we have to return either a string\n    ; or a dictionary like:\n    #[\n        body: "..."\n        status: 200\n        headers: #[\n            ;...\n        ]\n    ]\n]',
        ],
    },
    'socket?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :socket',
        'returns': [':logical'],
        'module': 'Types',
        'example': [
            'server: listen 18966\nsocket? server\n; => true',
        ],
    },
    'spin': {
        'args': {'color': [':literal', ':pathliteral', ':color'], 'amount': [':integer']},
        'doc': 'spin color around the hue wheel by given amount',
        'returns': [':color'],
        'module': 'Colors',
        'example': [
            'spin #red 90            ; => #80FF00\nspin #red 180           ; => #00FFFF\n\nspin #123456 45         ; => #231256\nspin #123456 360        ; => #123456',
        ],
    },
    'store': {
        'args': {'path': [':string', ':literal']},
        'doc': 'create or load a persistent store on disk',
        'returns': [':range'],
        'module': 'Databases',
        'example': [
            '; create a new store with the name `mystore`\n; it will be automatically live-stored in a file in the same folder\n; using the native Arturo format\ndata: store "mystore"\n\n; store some data\ndata\\name: "John"\ndata\\surname: "Doe"\ndata\\age: 36\n\n; and let\'s retrieve our data\ndata\n; => [name:"John" surname:"Doe" age:36]',
            '; create a new "global" configuration store\n; that will be saved automatically in ~/.arturo/stores\nglobalStore: store.global "configuration"\n\n; we are now ready to add or retrieve some persistent data!',
            '; create a new JSON store with the name `mystore`\n; it will be automatically live-stored in a file in the same folder\n; with the name `mystore.json`\ndata: store.json "mystore"\n\n; store some data\nda\\people: []\n\n; data can be as complicated as in any normal dictionary\nda\\people: da\\people ++ #[name: "John" surname: "Doe"]\n\n; check some specific store value\nda\\people\\0\\name\n; => "John"',
            '; create a new deferred store with the name `mystore`\n; it will be automatically saved in a file in the same folder\n; using the native Arturo format\ndefStore: store.deferred "mystore"\n\n; let\'s save some data\ndefStore\\name: "John"\ndefStore\\surname: "Doe"\n\n; and print it\nprint defStore\n; [name:John surname:Doe]\n\n; in this case, all data is available at any given moment\n; but will not be saved to disk for each and every operation;\n; instead, it will be saved in its totality just before\n; the program terminates!',
        ],
    },
    'store?': {
        'args': {'value': [':any']},
        'doc': 'checks if given value is of type :store',
        'returns': [':logical'],
        'module': 'Types',
        'example': [
            'store? config\n; => true',
        ],
    },
    'tell': {
        'args': {'iterator': [':object']},
        'doc': 'get the current byte offset of a seekable iterator',
        'returns': [':integer'],
        'module': 'Iterators',
        'example': [
            'chunks: read.buffer:4 "data.txt"\nprint tell chunks       ; 0\nfirst chunks\nprint tell chunks       ; 4',
        ],
    },
    'terminal': {
        'doc': 'get info about terminal',
        'returns': [':dictionary'],
        'module': 'Io',
        'example': [
            'print terminal      ; [width:107 height:34]\nterminal\\width      ; => 107',
        ],
    },
    'unplug': {
        'args': {'target': [':object', ':socket', ':channel']},
        'doc': 'close given socket, channel or stream',
        'returns': [':nothing'],
        'module': 'Streams',
        'example': [
            '; connect to a local server on port 256\nsocket: connect.to:"localhost" 256\n\n; send a message to the server\nsend socket "Hello Socket World"\n\n; disconnect from the server\nunplug socket',
            "; close a channel, parked recvs wake with :null, sends fail\nJobs: channel 'jobs\nunplug Jobs",
            '; stop pulling from a stream and release what\'s behind it\n; (here: terminate the child process)\ns: execute.stream "yes"\nprint take s 3\nunplug s',
        ],
    },
    'wait': {
        'args': {'task': [':block', ':task']},
        'doc': 'block until given task is finished and return its result',
        'returns': [':block', ':any'],
        'module': 'Tasks',
        'example': [
            't: request.async "https://example.com" #[]\ndata: wait t',
            "; fan-out: settle all\ntasks: map urls 'u -> request.async u #[]\nresults: wait.all tasks",
            '; settle for first N (completion order)\ntop3: wait.any: 3 tasks\ntop3: wait.any.cancel: 3 tasks       ; abort remaining',
        ],
    },
    'yield': {
        'args': {'value': [':any']},
        'doc': 'emit one value from inside a generator body',
        'returns': [':nothing'],
        'module': 'Iterators',
        'example': [
            "odds: generator [n] [\n    loop 1..n 'i [\n        if odd? i -> yield i\n    ]\n]",
        ],
    },
}


REGISTRY: Dict[str, Callable] = {}
DECLARED_ARITY: Dict[str, int] = {}


def impl(name: str):
    """Register a Python implementation for an existing Arturo builtin."""

    def deco(fn):
        REGISTRY[name] = fn
        return fn

    return deco


def builtin(name: str, arity: int = -1):
    """Declare a brand new builtin (name, arity).

    Attribute metadata is declared inline at the definition site via
    ``@pymeta(..., attrs=...)`` (or omitted entirely - see docs/EXTENDING.md)."""

    def deco(fn):
        REGISTRY[name] = fn
        if arity >= 0:
            DECLARED_ARITY[name] = arity
        return fn

    return deco


def install(library: Library) -> None:
    """Register every implemented builtin on ``library``."""
    from . import (core, arithmetic, bitwise, comparison, logic, exceptions,
                   types, collections, sets, strings, iterators, numbers,
                   statistics, io, files, dates, paths, system, crypto,
                   reflection, quantities, modules, net)  # noqa: F401
    # placeholders for not-yet-ported upstream modules (register nothing yet)
    from . import (colors, databases, events, sockets,
                   streams, tasks)  # noqa: F401
    # `events` registers event/on/emit/off

    names = set(REGISTRY) | set(ARITY) | set(DECLARED_ARITY)
    for name in sorted(names):
        arity = DECLARED_ARITY.get(name, ARITY.get(name, _arity_default(name)))
        fn = REGISTRY.get(name)
        attrs: set = set()
        if fn is None:
            # stubs expose no attributes: nothing implemented, nothing shown
            fn = _make_stub(name)
        else:
            meta = getattr(fn, "_arturo_meta", None) or {}
            if meta.get("attrs_explicit"):
                # explicitly declared inline (possibly empty): exactly those
                attrs = set(meta.get("attrs") or set())
        library.register(name, arity, fn, attrs=attrs,
                         param_types=(getattr(fn, "_arturo_meta", None) or {}).get("param_types"),
                         doc=(getattr(fn, "_arturo_meta", None) or {}).get("doc"))


def _arity_default(name: str) -> int:
    return 1


def _make_stub(name: str):
    """Unimplemented upstream word.

    Carries honest inline metadata so ``info.get`` / the REPL never claim an
    implementation exists: the description says so explicitly, attributes
    stay hidden, and the upstream contract (migrated verbatim from the
    deleted docs snapshot) is shown alongside, labelled as upstream.
    """
    from ..py import pymeta

    upstream = _STUB_UPSTREAM_META.get(name) or {}
    upstream_desc = upstream.get("doc", "")
    if upstream_desc:
        description = (f"'{name}' is not implemented yet in the Python port "
                       f"(upstream: {upstream_desc})")
    else:
        description = f"'{name}' is not implemented yet in the Python port"

    def stub(ev, args):
        fail(f"'{name}' is not implemented yet in the Python port", "Not Implemented")

    stub.__name__ = f"stub_{name}"
    pymeta(args=upstream.get("args") or {},
           returns=upstream.get("returns") or ":nothing",
           doc=description,
           example=upstream.get("example"),
           attrs=[],
           module=upstream.get("module"))(stub)
    return stub


def arity_of(name: str) -> int:
    return ARITY.get(name, -1)


# ---------------------------------------------------------------------------
# Numeric helpers
# ---------------------------------------------------------------------------
def is_num(v: V.Value) -> bool:
    return v.kind in ("integer", "floating", "rational", "complex")


def is_plain_num(v: V.Value) -> bool:
    """Integer/Floating/Rational only - Quantity/Color/Unit opcodes in
    upstream's operator lattice never combine with :complex."""
    return v.kind in ("integer", "floating", "rational")


def to_number(v: V.Value, what: str = "value"):
    if v.kind == "integer":
        return v.data
    if v.kind == "floating":
        return v.data
    if v.kind == "rational":
        return v.data
    if v.kind == "complex":
        return v.data
    if v.kind == "char":
        return ord(v.data) if len(v.data) == 1 else 0
    fail(f"cannot use {v.kind} as a number")


def to_int(v: V.Value) -> int:
    if v.kind == "integer":
        return v.data
    if v.kind == "floating":
        return int(v.data)
    if v.kind == "rational":
        return int(v.data)
    if v.kind == "logical":
        return 1 if v.data is True else 0
    if v.kind == "char":
        return ord(v.data)
    if v.kind == "string":
        try:
            return int(v.data.strip())
        except ValueError:
            fail(f"cannot convert to integer: {v.data!r}")
    fail(f"cannot convert {v.kind} to integer")


def to_float(v: V.Value) -> float:
    if v.kind == "floating":
        return v.data
    if v.kind == "integer":
        return float(v.data)
    if v.kind == "rational":
        return float(v.data)
    if v.kind == "string":
        try:
            return float(v.data.strip())
        except ValueError:
            fail(f"cannot convert to floating: {v.data!r}")
    fail(f"cannot convert {v.kind} to floating")


def num_result(value, like: V.Value = None) -> V.Value:
    """Wrap a Python number back into the most appropriate Arturo value."""
    if isinstance(value, bool):
        return V.Logical(value)
    if isinstance(value, int):
        return V.Integer(value)
    if isinstance(value, float):
        return V.Floating(value)
    if isinstance(value, complex):
        return V.Complex(value)
    from fractions import Fraction

    if isinstance(value, Fraction):
        return V.Rational(value)
    return V.Integer(int(value))


# ---------------------------------------------------------------------------
# Collection helpers
# ---------------------------------------------------------------------------
def is_collection(v: V.Value) -> bool:
    return v.kind in ("block", "inline", "dictionary", "object", "range", "string", "binary")


def seq_of(v: V.Value) -> List[V.Value]:
    """Return the elements of a collection as a list of values."""
    k = v.kind
    if k in ("block", "inline"):
        return list(v.data)
    if k == "dictionary":
        return list(v.data.values())
    if k == "environment":
        return list(v.data.values())
    if k == "object":
        return list(v.data.values())
    if k == "range":
        return range_items(v)
    if k == "string":
        return [V.Char(c) for c in v.data]
    if k == "binary":
        return [V.Integer(b) for b in v.data]
    if k == "null":
        return []
    fail(f"cannot use {k} as a collection")


def range_items(v: V.Range) -> List[V.Value]:
    """Materialise a range into values (char-aware)."""
    if getattr(v, "char", False):
        return [V.Char(chr(i)) for i in range_values(v)]
    return [V.Integer(i) for i in range_values(v)]


def range_values(v: V.Range) -> range:
    """Expand an Arturo range; ``10..1`` counts down automatically."""
    start, stop, step = v.data
    if isinstance(stop, float) or isinstance(start, float):
        fail("cannot expand an infinite range", "Value Error")
    if step == 0:
        step = 1
    if step > 0 and start > stop:
        step = -step
    if step > 0:
        return range(int(start), int(stop) + 1, int(step))
    return range(int(start), int(stop) - 1, int(step))


def as_block(v: V.Value) -> V.Block:
    if isinstance(v, V.Block):
        return v
    if is_collection(v):
        return V.Block(seq_of(v))
    return V.Block([v])


def collection_size(v: V.Value) -> int:
    k = v.kind
    if k in ("block", "inline"):
        return len(v.data)
    if k in ("dictionary", "environment", "object"):
        return len(v.data)
    if k == "string":
        return len(v.data)
    if k == "binary":
        return len(v.data)
    if k == "range":
        return len(range_values(v))
    if k == "null":
        return 0
    fail(f"cannot get size of {k}", "Type Error")


# ---------------------------------------------------------------------------
# Comparison helpers
# ---------------------------------------------------------------------------
_TYPE_ORDER = {
    "integer": 0, "floating": 0, "rational": 0, "complex": 0,
    "char": 1, "string": 1, "logical": 2, "null": 3, "block": 4,
    "inline": 4, "dictionary": 5, "object": 5, "function": 6, "type": 7,
}


def compare_versions(left: str, right: str) -> int:
    """Compare dotted versions numerically, including pre-release suffixes."""
    import re

    def split(text):
        main, _, build = text.partition("+")
        core, dash, prerelease = main.partition("-")
        nums = tuple(int(part) if part.isdigit() else part
                     for part in re.findall(r"\d+|[A-Za-z]+", core))
        pre = tuple(int(part) if part.isdigit() else part.lower()
                    for part in re.findall(r"\d+|[A-Za-z]+", prerelease)) if dash else None
        return nums, pre

    a, apre = split(left)
    b, bpre = split(right)
    length = max(len(a), len(b))
    a = a + (0,) * (length - len(a))
    b = b + (0,) * (length - len(b))
    for x, y in zip(a, b):
        if x == y:
            continue
        if isinstance(x, int) and isinstance(y, int):
            return (x > y) - (x < y)
        return (str(x) > str(y)) - (str(x) < str(y))
    if apre is None or bpre is None:
        return 0 if apre is bpre else (1 if apre is None else -1)
    for x, y in zip(apre, bpre):
        if x == y:
            continue
        if isinstance(x, int) and isinstance(y, str):
            return -1
        if isinstance(x, str) and isinstance(y, int):
            return 1
        return (x > y) - (x < y)
    return (len(apre) > len(bpre)) - (len(apre) < len(bpre))


def spec_for_object(ctx, v: V.Value):
    """Look up the registered prototype spec for an object/module value."""
    proto = getattr(v, "proto", None)
    pname = getattr(proto, "data", None) if proto is not None else None
    if not pname:
        return None
    try:
        return ctx.library.lookup_type(pname)
    except Exception:
        return None


def object_compare(ev, a: V.Value, b: V.Value) -> int:
    """Order two objects/modules through their prototype's ``compare``
    method (upstream's CompareM magic): returns -1/0/1. Returns 0 when
    either object has no compare method (upstream's `<` gives false)."""
    if a.kind != "object" or b.kind != "object":
        return 0
    spec = spec_for_object(ev.ctx, a)
    meth = (spec or {}).get("methods", {}).get("compare") if spec else None
    # instance-level compare method also counts
    inst = a.data.get("compare") if isinstance(getattr(a, "data", None), dict) else None
    if isinstance(inst, V.Function):
        meth = inst
    if not isinstance(meth, V.Function):
        return 0
    prev_this = ev.ctx.this_obj
    ev.ctx.this_obj = a
    try:
        res = ev.call(meth, [b], name="compare")
    finally:
        ev.ctx.this_obj = prev_this
    if res.kind == "integer":
        return (1 if res.data > 0 else (-1 if res.data < 0 else 0))
    if res.kind == "logical":
        return 1 if res.data is True else (0 if res.data is False else 0)
    return 0


def compare(a: V.Value, b: V.Value, sensitive: bool = True, ev=None) -> int:
    """Arturo's total ordering, used by ``<``/``>``/``sort``."""
    if a.kind == "object" and b.kind == "object":
        if ev is not None:
            return object_compare(ev, a, b)
        return 0
    if a.kind == "quantity" or b.kind == "quantity":
        from ..quantities import quantity_compare
        if a.kind == "quantity" and b.kind == "quantity":
            return quantity_compare(a, b)
        # a bare number against a quantity: upstream compares the quantity's
        # numeric value with it, ignoring the unit (`compare 1`usd 1` -> 0,
        # `compare 2`usd 1` -> 1)
        q, num = (a, b) if a.kind == "quantity" else (b, a)
        if not is_num(num):
            return 0
        qv = to_number(q.value) if hasattr(q.value, "kind") else q.value
        nv = to_number(num)
        c = (qv > nv) - (qv < nv)
        return c if a.kind == "quantity" else -c
    if a.kind == "complex" or b.kind == "complex":
        if a.kind != b.kind:
            return 0
        # upstream compares the real part first, then the imaginary one
        ra, ia = a.data.real, a.data.imag
        rb, ib = b.data.real, b.data.imag
        if ra != rb:
            return (ra > rb) - (ra < rb)
        return (ia > ib) - (ia < ib)
    if is_num(a) and is_num(b):
        x, y = to_number(a), to_number(b)
        return (x > y) - (x < y)
    if a.kind != b.kind:
        ra = _TYPE_ORDER.get(a.kind, 9)
        rb = _TYPE_ORDER.get(b.kind, 9)
        if ra != rb:
            return (ra > rb) - (ra < rb)
        ka, kb = a.kind, b.kind
        return (ka > kb) - (ka < kb)
    k = a.kind
    if k == "string":
        # Arturo compares the raw text (case-sensitively) unless ``.sensitive``
        # is explicitly disabled by the caller
        x, y = a.data, b.data
        if not sensitive:
            x, y = x.lower(), y.lower()
        return (x > y) - (x < y)
    if k == "char":
        return (a.data > b.data) - (a.data < b.data)
    if k in ("literal", "word", "label", "pathliteral", "pathlabel", "symbolliteral"):
        # literals compare by their textual name, like strings
        x, y = a.data, b.data
        if not sensitive:
            x, y = x.lower(), y.lower()
        return (x > y) - (x < y)
    if k == "logical":
        x = 1 if a.data is True else (0 if a.data is False else -1)
        y = 1 if b.data is True else (0 if b.data is False else -1)
        return (x > y) - (x < y)
    if k == "quantity":
        from ..quantities import quantity_compare, quantities_conformable
        if not quantities_conformable(a, b):
            return 0
        return quantity_compare(a, b)
    if k in ("block", "inline"):
        for x, y in zip(a.data, b.data):
            c = compare(x, y, sensitive, ev)
            if c:
                return c
        return (len(a.data) > len(b.data)) - (len(a.data) < len(b.data))
    if k == "binary":
        x, y = bytes(a.data), bytes(b.data)
        return (x > y) - (x < y)
    if k == "regex":
        x, y = V.to_string(a), V.to_string(b)
        return (x > y) - (x < y)
    if k == "unit":
        # upstream compares unit names lexicographically
        x, y = a.data, b.data
        return (x > y) - (x < y)
    if k == "date":
        return (a.data > b.data) - (a.data < b.data)
    if k == "version":
        return compare_versions(a.data, b.data)
    return 0


def equals(a: V.Value, b: V.Value) -> bool:
    return V.same_value(a, b)


# ---------------------------------------------------------------------------
# Attribute helpers
# ---------------------------------------------------------------------------
def int_to_binary(n):
    """Convert a Python int to bytes following upstream ``numberToBinary``.

    minimal big-endian magnitude bytes with at least one byte for
    non-negative values; two's-complement 8-byte big-endian for negatives
    (upstream casts a 64-bit int); values exceeding int64 are rejected.
    """
    if n == 0:
        return b"\x00"
    if n < 0:
        if n < -(1 << 63):
            fail("cannot convert big integer values to binary", "Conversion Error")
        return n.to_bytes(8, "big", signed=True)
    if n.bit_length() > 64:
        fail("cannot convert big integer values to binary", "Conversion Error")
    return n.to_bytes((n.bit_length() + 7) // 8, "big", signed=False)


def inplace(ev, arg):
    """Resolve a literal/path-literal argument to ``(value, setter)``.

    Arturo values are references, but builtins only mutate *in place* when the
    argument is a literal (``'xs ++ 4``); a plain expression argument gets a
    copy (``y: sort xs`` leaves ``xs`` untouched).
    """
    cls = arg.__class__
    if cls is V.Literal:
        # the hot in-place case (``inc 'a`` etc.): one closure instead of
        # two, no intermediate ``(getter, setter)`` tuple plumbing
        name = arg.data
        ctx = ev.ctx
        return ctx.get(name), (lambda v, _n=name: ctx.set(_n, v))
    if cls is V.PathLiteral:
        getter, setter = ev.inplace_target(arg)
        return getter(), setter
    if (cls is V.Block or cls is V.Inline or cls is V.Dictionary
            or cls is V.Object or cls is V.String or cls is V.Binary):
        # a plain expression argument is never mutated in place: mutating
        # builtins work on a copy of it (``sort xs`` leaves ``xs`` untouched)
        return V.copy_value(arg, deep=False), None
    if getattr(arg, "frozen", False):
        return V.copy_value(arg, deep=False), None
    return arg, None


def attr(ev, name: str, default=MISSING):
    """Pop ``name`` from the attribute stack (None when absent)."""
    val = ev.ctx.pop_attr(name, MISSING)
    if val is MISSING:
        return default
    return val


def attr_true(ev, name: str) -> bool:
    val = ev.ctx.pop_attr(name, MISSING)
    if val is MISSING:
        return False
    return V.is_true(val)


def attr_present(ev, name: str):
    return ev.ctx.pop_attr(name, MISSING)


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
def write_out(ev, text: str) -> None:
    out = ev.ctx.out
    if out is None:
        print(text, end="")
    else:
        out.write(text)


def print_value(ev, value: V.Value, newline: bool = True, lines: bool = False) -> None:
    if lines and isinstance(value, V.Block):
        for item in value.data:
            write_out(ev, V.print_str(item) + "\n")
        return
    text = V.print_str(value)
    write_out(ev, text + ("\n" if newline else ""))


# ---------------------------------------------------------------------------
# Shared aggregate helpers (used by the Numbers/Statistics/Iterators ports)
# ---------------------------------------------------------------------------
def _aggregate(ev, args, fn, identity=None):
    values = args[0]
    if values.kind in ("block", "inline"):
        items = list(values.data)
    elif values.kind == "dictionary":
        items = list(values.data.values())
    elif values.kind == "range":
        items = range_items(values)
    else:
        items = [values]
    if not items:
        return identity if identity is not None else V.Integer(0)
    return fn(items)


def _int_items(data):
    """``data`` as a list of Python ints, or ``None`` when it is not all ints.

    Used by the numeric aggregates to avoid boxing/unboxing every element.
    """
    Integer = V.Integer
    out = []
    append = out.append
    for item in data:
        if item.__class__ is not Integer:
            return None
        append(item.data)
    return out


def _concat(a, b):
    if a.kind == "string":
        return V.String(a.data + V.to_string(b))
    if a.kind in ("block", "inline"):
        return V.Block(a.data + (b.data if isinstance(b, V.Block) else [b]))
    return V.String(V.to_string(a) + V.to_string(b))

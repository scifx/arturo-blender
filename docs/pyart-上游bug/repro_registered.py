import sys
path = sys.argv[1]
sys.path.insert(0, path)
from arturo import Interpreter
from arturo import values as V
from arturo.builtins import attr

ip = Interpreter()
def paint(ev, args):
    m = attr(ev, "m", None); r = attr(ev, "r", None)
    print(f"  paint: b={V.to_string(args[1])} | .m={m and V.to_string(m)} | .r={r and V.to_string(r)}")
    return V.NULL
def note(ev, args):
    m = attr(ev, "m", None)
    print(f"  note: {V.to_string(args[0])} | .m={m and V.to_string(m)}")
    return V.NULL
def sel(ev, args): return V.String("SEL")
ip.library.register("paint", 2, paint, attrs=["m","r"])
ip.library.register("note", 1, note, attrs=["m"])
ip.library.register("sel", 2, sel)
ip.exec('''sel "x" [0 0 1] | paint.m:1.0.r:0.18 [0.95 0.78 0.26]
note "下一句"
''')

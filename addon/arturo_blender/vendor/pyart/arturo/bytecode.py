"""bytecode.py - Arturo's bytecode representation.

A direct port of upstream ``vm/opcodes.nim`` (the opcode table) and of the
constant-pool/instruction-stream encoder in ``vm/eval.nim``: a block is
compiled to a *translation* - a constant pool plus a byte stream referring
to it by index - which is what ``to :bytecode`` produces.

The encoding matters down to the byte: ``to.intrepid :bytecode [print "hello"]``
must report ``[32 189 224]`` (``opPush0``, ``opPrint``, ``opEnd``), which is
what upstream's own test suite checks.
"""

OPCODES = {
    "opConstI1M": 0x00,
    "opConstI0": 0x01,
    "opConstI1": 0x02,
    "opConstI2": 0x03,
    "opConstI3": 0x04,
    "opConstI4": 0x05,
    "opConstI5": 0x06,
    "opConstI6": 0x07,
    "opConstI7": 0x08,
    "opConstI8": 0x09,
    "opConstI9": 0x0A,
    "opConstI10": 0x0B,
    "opConstI11": 0x0C,
    "opConstI12": 0x0D,
    "opConstI13": 0x0E,
    "opConstI14": 0x0F,
    "opConstI15": 0x10,
    "opConstF1M": 0x11,
    "opConstF0": 0x12,
    "opConstF1": 0x13,
    "opConstF2": 0x14,
    "opConstBT": 0x15,
    "opConstBF": 0x16,
    "opConstBM": 0x17,
    "opConstS": 0x18,
    "opConstA": 0x19,
    "opConstD": 0x1A,
    "opConstN": 0x1B,
    "opDStore": 0x1C,
    "opDStoreX": 0x1D,
    "opPush0": 0x20,
    "opPush1": 0x21,
    "opPush2": 0x22,
    "opPush3": 0x23,
    "opPush4": 0x24,
    "opPush5": 0x25,
    "opPush6": 0x26,
    "opPush7": 0x27,
    "opPush8": 0x28,
    "opPush9": 0x29,
    "opPush10": 0x2A,
    "opPush11": 0x2B,
    "opPush12": 0x2C,
    "opPush13": 0x2D,
    "opPush": 0x2E,
    "opPushX": 0x2F,
    "opStore0": 0x30,
    "opStore1": 0x31,
    "opStore2": 0x32,
    "opStore3": 0x33,
    "opStore4": 0x34,
    "opStore5": 0x35,
    "opStore6": 0x36,
    "opStore7": 0x37,
    "opStore8": 0x38,
    "opStore9": 0x39,
    "opStore10": 0x3A,
    "opStore11": 0x3B,
    "opStore12": 0x3C,
    "opStore13": 0x3D,
    "opStore": 0x3E,
    "opStoreX": 0x3F,
    "opLoad0": 0x40,
    "opLoad1": 0x41,
    "opLoad2": 0x42,
    "opLoad3": 0x43,
    "opLoad4": 0x44,
    "opLoad5": 0x45,
    "opLoad6": 0x46,
    "opLoad7": 0x47,
    "opLoad8": 0x48,
    "opLoad9": 0x49,
    "opLoad10": 0x4A,
    "opLoad11": 0x4B,
    "opLoad12": 0x4C,
    "opLoad13": 0x4D,
    "opLoad": 0x4E,
    "opLoadX": 0x4F,
    "opStorl0": 0x50,
    "opStorl1": 0x51,
    "opStorl2": 0x52,
    "opStorl3": 0x53,
    "opStorl4": 0x54,
    "opStorl5": 0x55,
    "opStorl6": 0x56,
    "opStorl7": 0x57,
    "opStorl8": 0x58,
    "opStorl9": 0x59,
    "opStorl10": 0x5A,
    "opStorl11": 0x5B,
    "opStorl12": 0x5C,
    "opStorl13": 0x5D,
    "opStorl": 0x5E,
    "opStorlX": 0x5F,
    "opCall0": 0x60,
    "opCall1": 0x61,
    "opCall2": 0x62,
    "opCall3": 0x63,
    "opCall4": 0x64,
    "opCall5": 0x65,
    "opCall6": 0x66,
    "opCall7": 0x67,
    "opCall8": 0x68,
    "opCall9": 0x69,
    "opCall10": 0x6A,
    "opCall11": 0x6B,
    "opCall12": 0x6C,
    "opCall13": 0x6D,
    "opCall": 0x6E,
    "opCallX": 0x6F,
    "opAttr0": 0x70,
    "opAttr1": 0x71,
    "opAttr2": 0x72,
    "opAttr3": 0x73,
    "opAttr4": 0x74,
    "opAttr5": 0x75,
    "opAttr6": 0x76,
    "opAttr7": 0x77,
    "opAttr8": 0x78,
    "opAttr9": 0x79,
    "opAttr10": 0x7A,
    "opAttr11": 0x7B,
    "opAttr12": 0x7C,
    "opAttr13": 0x7D,
    "opAttr": 0x7E,
    "opAttrX": 0x7F,
    "opAdd": 0x80,
    "opSub": 0x81,
    "opMul": 0x82,
    "opDiv": 0x83,
    "opFdiv": 0x84,
    "opMod": 0x85,
    "opPow": 0x86,
    "opNeg": 0x87,
    "opInc": 0x88,
    "opDec": 0x89,
    "opBNot": 0x8A,
    "opBAnd": 0x8B,
    "opBOr": 0x8C,
    "opShl": 0x8D,
    "opShr": 0x8E,
    "opNot": 0x90,
    "opAnd": 0x91,
    "opOr": 0x92,
    "opEq": 0x93,
    "opNe": 0x94,
    "opGt": 0x95,
    "opGe": 0x96,
    "opLt": 0x97,
    "opLe": 0x98,
    "opGet": 0x99,
    "opSet": 0x9A,
    "opIf": 0xA0,
    "opUnless": 0xA1,
    "opSwitch": 0xA2,
    "opWhile": 0xA3,
    "opReturn": 0xA4,
    "opBreak": 0xA5,
    "opContinue": 0xA6,
    "opTo": 0xAA,
    "opToS": 0xAB,
    "opToI": 0xAC,
    "opArray": 0xB0,
    "opDict": 0xB1,
    "opFunc": 0xB2,
    "opRange": 0xB3,
    "opLoop": 0xB4,
    "opMap": 0xB5,
    "opSelect": 0xB6,
    "opSize": 0xB7,
    "opReplace": 0xB8,
    "opSplit": 0xB9,
    "opJoin": 0xBA,
    "opReverse": 0xBB,
    "opAppend": 0xBC,
    "opPrint": 0xBD,
    "opNop": 0xC0,
    "opPop": 0xC1,
    "opDup": 0xC2,
    "opOver": 0xC3,
    "opSwap": 0xC4,
    "opJmpIf": 0xC5,
    "opJmpIfX": 0xC6,
    "opJmpIfNot": 0xC7,
    "opJmpIfNotX": 0xC8,
    "opJmpIfEq": 0xC9,
    "opJmpIfEqX": 0xCA,
    "opJmpIfNe": 0xCB,
    "opJmpIfNeX": 0xCC,
    "opJmpIfGt": 0xCD,
    "opJmpIfGtX": 0xCE,
    "opJmpIfGe": 0xCF,
    "opJmpIfGeX": 0xD0,
    "opJmpIfLt": 0xD1,
    "opJmpIfLtX": 0xD2,
    "opJmpIfLe": 0xD3,
    "opJmpIfLeX": 0xD4,
    "opInvokeF": 0xD5,
    "opInvokeM": 0xD6,
    "opExec": 0xD7,
    "opGoto": 0xD8,
    "opGotoX": 0xD9,
    "opGoup": 0xDA,
    "opGoupX": 0xDB,
    "opRet": 0xDC,
    "opEol": 0xDD,
    "opEolX": 0xDE,
    "opEolY": 0xDF,
    "opEnd": 0xE0,
}

#: reverse lookup (handy for tests / error messages)
NAMES = {v: k for k, v in OPCODES.items()}

# -- encoding helpers -------------------------------------------------------
#
# Upstream (``vm/eval.nim``) has three shorthand families: an operand that
# fits in one byte gets a dedicated opcode when it is small (``<-0x0E + n>``,
# i.e. ``opPush0``+n), otherwise a *long* form (``oper+1``, big endian 16
# bit) is used.

def encode_number(op: int, num: int, shortcut: bool = True):
    """Upstream ``addOpWithNumber``: emit ``op`` with a (possibly long) operand."""
    if num < 0:
        # negative operands (``opConstI1M``) have no shorthand form
        return bytes([op, num & 0xFF])
    if num > 0xFF:
        return bytes([op + 1, (num >> 8) & 0xFF, num & 0xFF])
    if shortcut and num <= 13:
        return bytes([(op - 0x0E + num) & 0xFF])
    return bytes([op, num & 0xFF])


class _Emit:
    """Byte-stream sink that reproduces upstream's shorthand encodings."""

    __slots__ = ("out",)

    def __init__(self):
        self.out = bytearray()

    def byte(self, value: int) -> None:
        self.out.append(value & 0xFF)

    def number(self, op: int, num: int, shortcut: bool = True) -> None:
        self.out += encode_number(op, num, shortcut)

    def raw(self, data) -> None:
        self.out += bytes(data)

    def __len__(self) -> int:
        return len(self.out)

    def __setitem__(self, index, value):
        self.out[index] = value & 0xFF

    def __getitem__(self, index):
        return self.out[index]

    def value(self) -> bytes:
        return bytes(self.out)


#: builtins that carry a dedicated opcode (``op`` in their ``builtin``
#: declaration): calling one emits that single byte instead of ``opCall`` +
#: a pool index.  Ported from ``src/library/*.nim``.
BUILTIN_OPS = {
    "add": 0x80, "sub": 0x81, "mul": 0x82, "div": 0x83, "mod": 0x85,
    "pow": 0x86, "neg": 0x87, "inc": 0x88, "dec": 0x89,
    "not": 0x8A, "and": 0x8B, "or": 0x8C, "shl": 0x8D, "shr": 0x8E,
    "not?": 0x90, "and?": 0x91, "or?": 0x92,
    "equal?": 0x93, "notEqual?": 0x94, "greater?": 0x95,
    "greaterOrEqual?": 0x96, "less?": 0x97, "lessOrEqual?": 0x98,
    "get": 0x99, "set": 0x9A,
    "if": 0xA0, "unless": 0xA1, "switch": 0xA2, "while": 0xA3,
    "return": 0xA4, "break": 0xA5, "continue": 0xA6,
    "to": 0xAA,
    "array": 0xB0, "dictionary": 0xB1, "function": 0xB2, "range": 0xB3,
    "loop": 0xB4, "map": 0xB5, "select": 0xB6, "size": 0xB7,
    "replace": 0xB8, "split": 0xB9, "join": 0xBA, "reverse": 0xBB,
    "append": 0xBC, "print": 0xBD,
}

#: the four ``SpecialCall`` builtins: their conditional forms are optimised
#: into jump instructions instead of a call.
SPECIAL_OPS = {"if": 0xA0, "unless": 0xA1, "switch": 0xA2, "while": 0xA3}


class _Pool:
    """The constant pool: values are deduplicated by value (upstream's
    ``indexOfValue`` - an already present constant simply gets reused)."""

    __slots__ = ("items", "_index")

    def __init__(self):
        self.items = []
        self._index = {}

    @staticmethod
    def _key(value):
        kind = value.kind
        if kind in ("block", "inline"):
            # blocks compare by content but keep their own identity in the pool
            return None
        try:
            return (kind, hash(value), value.data)
        except TypeError:      # unhashable payload (dictionary, object, ...)
            return None

    def add(self, value) -> int:
        key = self._key(value)
        if key is not None and key in self._index:
            return self._index[key]
        self.items.append(value)
        index = len(self.items) - 1
        if key is not None:
            self._index[key] = index
        return index


def _shortcut(em: _Emit, op: int, index: int) -> None:
    """Emit ``op`` with a pool index, using the 0..13 shorthand when possible."""
    em.number(op, index, True)


def _emit_const(em: _Emit, pool: _Pool, value) -> None:
    """One ``ConstantValue`` node: inline constants first, then the pool."""
    kind = value.kind
    if kind == "null":
        em.byte(OPCODES["opConstN"]); return
    if kind == "logical":
        if value.data is True:
            em.byte(OPCODES["opConstBT"]); return
        if value.data is False:
            em.byte(OPCODES["opConstBF"]); return
        em.byte(OPCODES["opConstBM"]); return
    if kind == "integer":
        number = value.data
        if -1 <= number <= 15:
            # upstream: ``byte(opConstI0) + byte(iv.i)`` - a plain offset,
            # which also lands -1 on ``opConstI1M``
            em.byte(OPCODES["opConstI0"] + number); return
    elif kind == "floating":
        number = value.data
        for special, name in ((-1.0, "opConstF1M"), (0.0, "opConstF0"),
                              (1.0, "opConstF1"), (2.0, "opConstF2")):
            if number == special:
                em.byte(OPCODES[name]); return
    elif kind == "string":
        if value.data == "":
            em.byte(OPCODES["opConstS"]); return
    elif kind in ("block", "inline"):
        if len(value.data) == 0:
            em.byte(OPCODES["opConstA"]); return
    _shortcut(em, OPCODES["opPush"], pool.add(value))


def compile_block(tree, pool: _Pool = None):
    """Compile a generated tree into ``(constants, instructions)``.

    Mirrors upstream ``evaluateBlock``: nodes are visited in reverse
    post-order (``traverse``), so arguments are emitted before their call.
    ``omitNewlines`` (``.intrepid``) is the only mode pyart supports, so no
    ``opEol`` markers are produced - which is also what the reference build
    does for both ``to :bytecode`` variants.
    """
    if pool is None:
        pool = _Pool()
    em = _Emit()

    def walk(node) -> None:
        kind = node.kind
        if kind == "constant":
            _emit_const(em, pool, node.value)
            return
        if kind == "variable":
            em.number(OPCODES["opLoad"], pool.add(node.value), True)
            return
        if kind == "store":
            walk(node.children[0])
            em.number(OPCODES["opStore"], pool.add(node.value), True)
            return
        if kind == "attribute":
            walk(node.children[0])
            _shortcut(em, OPCODES["opAttr"], pool.add(node.value))
            return
        if kind == "call":
            for child in node.children:
                walk(child)
            op = BUILTIN_OPS.get(node.name)
            if op is not None and node.name not in SPECIAL_OPS:
                em.byte(op)
            else:
                _shortcut(em, OPCODES["opCall"], pool.add(node.value or _word(node.name)))
            return
        for child in node.children:
            walk(child)

    def _word(name):
        from . import values as V
        return V.Word(name)

    for child in tree.children:
        walk(child)
    em.byte(OPCODES["opEnd"])
    return pool.items, em.value()

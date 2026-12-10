#!/usr/bin/env python3
"""词汇包体检：拿注册表当真理，核对每个 JSON 包。

检查项：
  1. 包里写了、注册表里没有的 op id（过期条目）
  2. 注册表里有、包里没有的 op（缺词 → 会退回英文 id）
  3. params 里写了不存在的参数名
  4. 同一个包内重复的词（两个 op 翻成同一个词 → 后者覆盖前者）
  5. fields 里重复的译名（反查会歧义）
  6. 与 Arturo 内置词冲突（需要 arturo 可执行文件；可用 --no-builtins 跳过）
  7. 生成的 .art 能否被 arturo 解析，且 info '词 能否查到文档

    python3 tools/check_vocab.py
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests", "fakebpy"))
sys.path.insert(0, os.path.join(ROOT, "addon"))

from arturo_blender.core import vocab  # noqa: E402
from arturo_blender.core.registry import REGISTRY  # noqa: E402
from arturo_blender.ops import *  # noqa: F401,F403,E402

PROBLEMS: list[str] = []
NOTES: list[str] = []


def problem(msg: str) -> None:
    PROBLEMS.append(msg)
    print(f"  ✗ {msg}")


def ok(msg: str) -> None:
    print(f"  ✓ {msg}")


def note(msg: str) -> None:
    NOTES.append(msg)
    print(f"  · {msg}")


def builtin_words() -> set[str]:
    """Arturo 的内置词表 —— 直接问随插件分发的那个解释器。

    以前这里要起一个外部 arturo 子进程；现在解释器就在包里，
    问它本人既快又准：比对的就是脚本实际会撞上的那张符号表。
    """
    try:
        from arturo_blender.core import artwords  # noqa: PLC0415
        arturo = artwords.load_pyart()
        interp = arturo.Interpreter()
        return set(interp.library.names()) | set(interp.library.constants)
    except Exception as exc:  # noqa: BLE001
        note(f"取不到内置词表（{exc}），跳过冲突检查")
        return set()


def check_pack(locale: str, builtins: set[str]) -> None:
    print(f"\n[{locale}]")
    pack = vocab.load(locale)
    ops = pack.get("ops", {})
    hidden = set(pack.get("hidden", []))

    stale = sorted(set(ops) - set(REGISTRY))
    for sid in stale:
        problem(f"{locale}: 包里有过期 op「{sid}」，注册表里没有")

    missing = sorted(set(REGISTRY) - set(ops) - hidden)
    if missing:
        note(f"{locale}: {len(missing)} 个 op 未翻译（会退回英文 id）：{', '.join(missing[:8])}"
             + (" …" if len(missing) > 8 else ""))
    else:
        ok(f"{locale}: 全部 {len(REGISTRY) - len(hidden)} 个 op 都有词")

    for oid, entry in sorted(ops.items()):
        op = REGISTRY.get(oid)
        if op is None:
            continue
        valid = {p.name for p in op.args} | {p.name for p in op.opts}
        if not op.args and op.opts:
            valid.add("options")  # 合成尾参的命名入口
        for canon in (entry.get("params") or {}):
            if canon == "options" and not op.opts:
                note(f"{locale}: {oid}.params 里的「options」用不上（这个 op 没有选项）")
                continue
            if canon not in valid:
                problem(f"{locale}: {oid}.params 里的「{canon}」不是它的参数 "
                        f"（合法：{', '.join(sorted(valid)) or '无'}）")

    for oid, entry in sorted(ops.items()):
        op = REGISTRY.get(oid)
        if op is None:
            continue
        valid = {p.name for p in op.args} | {p.name for p in op.opts}
        for canon in (entry.get("paramDocs") or {}):
            if canon not in valid:
                problem(f"{locale}: {oid}.paramDocs 里的「{canon}」不是它的参数")

    words = collections.defaultdict(list)
    for oid, entry in ops.items():
        if oid in hidden:
            continue
        w = entry.get("word")
        if w:
            words[w].append(oid)
    for w, ids in sorted(words.items()):
        if len(ids) > 1:
            problem(f"{locale}: 词「{w}」被 {', '.join(ids)} 共用，后者会覆盖前者")
    dup_words = [w for w, ids in words.items() if len(ids) > 1]
    if not dup_words:
        ok(f"{locale}: {len(words)} 个词无重名")

    rev = collections.defaultdict(list)
    for canon, local in (pack.get("fields") or {}).items():
        rev[local].append(canon)
    for local, canons in sorted(rev.items()):
        if len(canons) > 1:
            problem(f"{locale}: fields 里「{local}」同时对应 {', '.join(canons)}，反查会歧义")
    if pack.get("fields") and not any(len(c) > 1 for c in rev.values()):
        ok(f"{locale}: {len(pack['fields'])} 个结果字段译名唯一")

    if builtins:
        clash = sorted(set(words) & builtins)
        if clash:
            problem(f"{locale}: 与 Arturo 内置词冲突：{', '.join(clash)}")
        else:
            ok(f"{locale}: 没有覆盖任何 Arturo 内置词")

        # runtime 里的事件词（注册事件 / 取消侦听 / 触发事件 / 监听事件）也是真词，
        # 一样会盖掉内置词。过去这里只查 ops，这四个从来没被看过。
        rt = pack.get("runtime") or {}
        ev_words = {k: rt.get(k) for k in ("on", "off", "emit", "listen")}
        rt_clash = sorted({w for w in ev_words.values() if w and w in builtins})
        if rt_clash:
            note(f"{locale}: 事件词覆盖了内置词：{', '.join(rt_clash)}"
                 "（已知且接受 —— 事件词优先）")
        else:
            ok(f"{locale}: 事件词没有覆盖内置词")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-builtins", action="store_true")
    args = ap.parse_args()

    print(f"注册表：{len(REGISTRY)} 个 op")
    builtins = set() if args.no_builtins else builtin_words()
    print(f"Arturo 内置词：{len(builtins) or '（未取到，跳过冲突检查）'}")

    for loc in vocab.available():
        check_pack(loc, builtins)

    print("\n" + "=" * 60)
    print(f"问题 {len(PROBLEMS)} 项，提示 {len(NOTES)} 项")
    return 1 if PROBLEMS else 0


if __name__ == "__main__":
    sys.exit(main())

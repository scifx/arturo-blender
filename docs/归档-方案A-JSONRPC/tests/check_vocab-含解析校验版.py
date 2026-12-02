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

    python3 tools/check_vocab.py [--binary /path/to/arturo]
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests", "fakebpy"))
sys.path.insert(0, os.path.join(ROOT, "addon"))

from arturo_blender.core import codegen, vocab  # noqa: E402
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


def have_binary(binary: str) -> bool:
    """有没有一个能跑的 arturo。没有就只做结构检查，而不是直接崩掉。"""
    if shutil.which(binary):
        return True
    return os.path.isfile(binary) and os.access(binary, os.X_OK)


def builtin_words(binary: str) -> set[str]:
    try:
        out = subprocess.run([binary, "--no-color", "-e", "loop sort keys symbols 'w [print w]"],
                             capture_output=True, text=True, timeout=30)
        words = {w.strip() for w in out.stdout.splitlines() if w.strip()}
        return words
    except Exception:  # noqa: BLE001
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


def check_parse(locale: str, out_dir: str, binary: str) -> None:
    path = codegen.write_library(out_dir, [locale])[locale]
    size = os.path.getsize(path)
    probe = os.path.join(out_dir, f"probe-{locale}.art")
    pack = vocab.load(locale)
    sample = None
    for oid in ("mesh.cube", "mesh.extrude", "material.create"):
        if oid in pack.get("ops", {}):
            sample = pack["ops"][oid]["word"]
            break
    with open(probe, "w", encoding="utf-8") as fh:
        fh.write(f'import "{path}"!\n')
        fh.write("print [\"words:\" size keys symbols]\n")
        if sample:
            fh.write(f"info '{sample}\n")
    env = dict(os.environ, ARTURO_BLENDER_URL="http://127.0.0.1:1",
               ARTURO_BLENDER_TOKEN="x", ARTURO_BLENDER_LOCALE=locale)
    res = subprocess.run([binary, "--no-color", probe], capture_output=True,
                         text=True, timeout=60, env=env)
    if res.returncode != 0:
        problem(f"{locale}: 生成的 .art 解析/加载失败\n{res.stdout[-800:]}{res.stderr[-400:]}")
        return
    ok(f"{locale}: {size // 1024} KB 的词汇库被 arturo 成功解析并导入")
    if sample:
        has_doc = "description" in res.stdout.lower() or "usage" in res.stdout.lower() \
            or sample in res.stdout
        (ok if has_doc else problem)(
            f"{locale}: info '{sample} 能查到文档" if has_doc
            else f"{locale}: info '{sample} 没有输出文档")
        head = [ln for ln in res.stdout.splitlines() if ln.strip()][:12]
        for ln in head:
            print(f"      {ln}")

    # 真调用一次（服务器故意是死的）：证明词确实接到了桥接层，
    # 而不是只能解析、一调用就 Name Error。
    live = os.path.join(out_dir, f"live-{locale}.art")
    with open(live, "w", encoding="utf-8") as fh:
        fh.write(f'import "{path}"!\n{vocab.word(locale, "mesh.cube")} 1 [0 0 0]\n')
    res2 = subprocess.run([binary, "--no-color", live], capture_output=True,
                          text=True, timeout=60, env=env)
    wired = "[arturo-blender]" in (res2.stdout + res2.stderr)
    (ok if wired else problem)(
        f"{locale}: 词确实连到了桥接层" if wired
        else f"{locale}: 调用词时没走到桥接层\n{(res2.stdout + res2.stderr)[-500:]}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--binary", default=os.environ.get("ARTURO_BIN", "arturo"))
    ap.add_argument("--no-builtins", action="store_true")
    args = ap.parse_args()

    print(f"注册表：{len(REGISTRY)} 个 op")
    usable = have_binary(args.binary)
    if not usable:
        note(f"找不到可执行的 arturo（{args.binary}）——"
             " 只做结构检查，跳过内置词冲突与解析检查。"
             "装好后用 --binary 或 ARTURO_BIN 指定。")
    builtins = set() if (args.no_builtins or not usable) else builtin_words(args.binary)
    print(f"Arturo 内置词：{len(builtins) or '（未取到，跳过冲突检查）'}")

    locales = vocab.available()
    for loc in locales:
        check_pack(loc, builtins)

    if usable:
        print("\n[解析与文档]")
        with tempfile.TemporaryDirectory() as tmp:
            for loc in locales:
                check_parse(loc, tmp, args.binary)

    print("\n" + "=" * 60)
    print(f"问题 {len(PROBLEMS)} 项，提示 {len(NOTES)} 项")
    return 1 if PROBLEMS else 0


if __name__ == "__main__":
    sys.exit(main())

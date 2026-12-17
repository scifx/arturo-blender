#!/usr/bin/env python3
"""批量能力审计：注册表里每个词，谁已经能「吃一个也吃一批」，谁还不行。

产出 `docs/提案-原语统一.md` 里那张矩阵（**表格由这个脚本生成，别手改**）。

为什么把它做成脚本而不是一次性统计：分类是**结论**，会随实现变化。
今天 `移动` 是批量、`倒角` 是批量、`读取顶点` 只收一个物体 ——
这些事实都应该能一条命令重新算出来，而不是抄在文档里慢慢过期。

用法::

    python3 tools/audit_batch.py               # 人看的清单
    python3 tools/audit_batch.py --markdown    # 文档里的那张表
    python3 tools/audit_batch.py --stats       # 各类计数
    python3 tools/audit_batch.py --check       # 有没有词没被分类（新增词必须分类）
    python3 tools/audit_batch.py --verify docs/提案-原语统一.md   # 文档里的表和这里一致吗
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# ------------------------------------------------------------------ 分类
#: A 已是批量 —— 参数声明成 objects / vectors / matrices …，给一个还一个，给一批还一批
#: B 单物体，应当逐物体展开 —— 语义在物体之间互不影响，套 fan_out 就完了
#: C 聚合/配对 —— 一次输入多个、输出一个或另一批，语义不是「逐项」，要单独设计
#: D 逐项参数 —— 物体已经能收一批，但它的 vec3 / number 参数还是单值（广播 or 逐项）
#: E 全局 —— 场景 / 渲染 / 系统 / 事件，一次只有一件，不该批量
#: F 创建 —— 一次建一个物体；可以收一批位置变成「一次建一排」，但要配命名模板
CATEGORIES = {
    "A": ("已是批量", "P0", "保持；新词一律按这个形状写"),
    "B": ("逐物体展开", "P1", "把 object 改成 objects，接 _bl.fan_out，返回形状跟着输入"),
    "C": ("聚合 / 配对", "P3", "不是逐项语义，要单独设计（见提案第四节）"),
    "D": ("逐项参数", "P2", "物体已批量，把 vec3 / number 参数升成 vectors / numbers"),
    "E": ("保持单个", "—", "全局状态，一次只有一件"),
    "F": ("创建", "P4", "收一批位置 + 命名模板，一次建一排"),
}

#: 明确要覆盖的：语义不对称、或者虽然签名像批量但语义不是逐项的词。
OVERRIDES: dict[str, tuple[str, str]] = {
    # ---- 聚合 / 配对：输入一批，输出一个或另一批
    "mesh.join": ("C", "合并成一个（.名称 决定结果名）；批量词合并成一批会打架"),
    "mesh.separate": ("C", "一 → 多：一个物体按元素岛拆成一批，天生不是逐项"),
    "modifier.boolean": ("C", "主物体一批 + 切割物体一个：按对广播，但要保证 cutter 不被自己切"),
    "object.parent": ("C", "子物体一批、父物体一个：典型的「一对多」广播，不能反着来"),
    "object.pairNearby": ("C", "跨物体配对，输出对表（不是每物体一份）"),
    "io.export": ("C", "导出目标是一批物体 + 一个路径；.分开 时一物一文件，天然聚合"),
    "io.import": ("A", "已经收文件夹 / 多个路径"),
    "rigidbody.constrain": ("C", "吃对表，输出的是约束（跨物体），不是每物体一份"),
    # ---- 已经批量、但批量藏在共用底座里（静态看签名看不出来）
    "modifier.add": ("A", "批量在共用底座 `_add` 里（resolve_objects + shaped）"),
    "modifier.array": ("A", "同上，走 `_add`"),
    "modifier.solidify": ("A", "同上，走 `_add`"),
    "modifier.subsurf": ("A", "同上，走 `_add`"),
    "object.hide": ("A", "批量在共用底座 `_vis` 里"),
    "object.show": ("A", "同上，走 `_vis`"),
    "mesh.toLevel": ("A", "选区层级逐物体转换，已经收一批"),
    "mesh.selected": ("A", "读当前选择；一批物体 ⇒ 一批选区字典（已收一批）"),
    # ---- 改词：0.4.23 收批（会改场景的那一批，R8 预检 + R9 各管各的）
    "mesh.subdivide": ("A", "逐物体细分；cuts 可逐项给"),
    "mesh.merge": ("A", "逐物体按距离合并；阈值可逐项给"),
    "mesh.recalcNormals": ("A", "逐物体按自己的几何中心判内外（R9）"),
    "mesh.addVertex": ("A", "逐物体加点；position 逐项给（D 的参数并进 objects 入口）"),
    "mesh.addEdge": ("A", "逐物体连边；indices 逐项给，长度先全批验过（R8）"),
    "mesh.addFace": ("A", "逐物体造面；indices 逐项给，长度先全批验过（R8）"),
    "mesh.loopCut": ("A", "逐物体环切；种子边取各自选区，刀数可逐项给"),
    "modifier.apply": ("A", "逐物体烘修改器；.名称 指定的项缺了就跳过那一件"),
    "modifier.remove": ("A", "逐物体删；同名修改器缺一个就一个都不动（R8）"),
    "modifier.move": ("A", "逐物体调栈序；目标位置可逐项给"),
    "modifier.set": ("A", "逐物体改参数；设置字典可逐项给，键名先全批验过（R8）"),
    "anim.clear": ("A", "逐物体清动画"),
    "anim.interpolation": ("A", "逐物体改插值"),
    "anim.key": ("A", "逐物体打关键帧；帧号可逐项给"),
    "anim.keyLocation": ("A", "同上；帧号与坐标都可逐项给"),
    "anim.keyRotation": ("A", "同上"),
    "anim.keyScale": ("A", "同上"),
    "material.assign": ("A", "一个材质、一批物体：材质先查一次再逐物体上"),
    # ---- 全局 / 场景 / 系统：不该批量
    "scene.info": ("E", "场景只有一张"),
    "scene.now": ("E", "当前时间"),
    "scene.objects": ("E", "本来就是「列出」（输出是批量的读词）"),
    "render.still": ("E", "一次渲染一张；要批量请用 渲染动画"),
    "render.animation": ("E", "渲染的是时间轴，不是物体集合"),
    "render.camera": ("E", "场景只有一台工作相机（重复调用会覆盖）"),
    "render.engine": ("E", "全局设置"),
    "render.output": ("E", "全局设置"),
    "render.resolution": ("E", "全局设置"),
    "render.world": ("E", "世界只有一个"),
    "sys.log": ("E", "打一行日志；要多行请循环"),
    "sys.ops": ("E", "自省"),
    "sys.ping": ("E", "自省"),
    "sys.vocab": ("E", "自省"),
    "sys.undoPush": ("E", "撤销点是一次标记"),
    "event.on": ("E", "监听器按名字注册，一个名字一个"),
    "event.off": ("E", "同上"),
    "event.emit": ("E", "一次发一个事件"),
    "event.list": ("E", "列表本身是批量读词"),
    "event.clear": ("E", "清空是全局动作"),
    "anim.frame": ("E", "时间轴只有一个当前位置"),
    "anim.range": ("E", "全局设置"),
    "anim.marker": ("E", "标记挂在时间轴上"),
    "rigidbody.world": ("E", "刚体世界是全局设置"),
    "material.create": ("E", "名字唯一；要建多个请循环或用 材质设置"),
    "material.set": ("E", "按名字改材质（材质不是物体）"),
    "material.remove": ("E", "按名字删"),
    "material.list": ("E", "本身是批量读词"),
    "collection.create": ("E", "集合只有一个名字"),
    "collection.objects": ("E", "本身是批量读词"),
    "io.formats": ("E", "能力清单"),
    # ---- 逐项参数（0.4.24 收批）：姿态与创建词也能一人一套
    "mesh.rotate": ("A", "rotation 逐物体给（per_object），一套就广播"),
    "mesh.scale": ("A", "factor 逐物体给，一套就广播"),
    "modifier.array": ("A", "count 逐物体（per_scalar）、offset 逐物体（per_object）"),
    "modifier.mirror": ("A", "position 逐物体；每件各建一个隐藏 Empty 当镜像平面"),
    "object.origin": ("A", "position 逐物体给，各落各的点"),
    "object.duplicate": ("A", "一批物体 × 一批位置；.名称 支持 ### 模板；"
                          "四个开关 .实例（共享网格）/ .修改器 / .物理 / .粒子，"
                          "缺省复制出与原件毫无关系的一份"),
    "render.light": ("F", "location 是 vec3：一批位置 ⇒ 一片灯（配 .名称 模板）"),
    "mesh.text": ("F", "文本是字符串；批量意义不大，保持"),
    "mesh.text": ("E", "文本是一串字符串；「建一排同样的字」用循环更清楚"),
    "rigidbody.set": ("A", "objects + 属性：已批量"),
    "rigidbody.enable": ("A", "objects + state：已批量"),
    "rigidbody.clear": ("A", "objects：已批量"),
    "constraint.add": ("A", "objects：已批量"),
    "constraint.clear": ("A", "objects：已批量"),
    "constraint.list": ("A", "objects：已批量"),
    "anim.keyVisibility": ("A", "objects：已批量"),
    "collection.link": ("A", "objects：已批量"),
}

#: 创建词的参数表（radius/depth/size + location）：位置改成一批就是「建一排」
CREATORS = {
    "mesh.cube", "mesh.plane", "mesh.grid", "mesh.circle", "mesh.cylinder",
    "mesh.cone", "mesh.sphere", "mesh.torus", "mesh.fromData", "mesh.loft",
    "mesh.text",
}


#: B 类的子批次。0.4.23 起**空了** —— 现在没有一个词只收单个物体。
#: 留着这个壳是因为文档里有一块生成区、审计里有一条 --check：
#: 将来若有新词按老样子只收一个物体，分类会退回 B，这里就该重新登记。
B_SPLIT: dict[str, dict[str, str]] = {}


def b_split_markdown(ops, words) -> str:
    """B 类三个子批次的清单（文档里那张分发表）。"""
    lines = []
    if not B_SPLIT:
        return (f"B 类已清空：{len(ops)} 个词全部收批完成（一个也吃、一批也吃）。\n"
                "新词若只收单个物体，`--check` 会把它重新判成 B，再回这里登记。\n")
    for group, payload in B_SPLIT.items():
        rows = payload["ops"]
        lines.append(f"**{group}（{len(rows)} 个）** —— {payload['理由']}")
        lines.append("")
        for oid, note in rows.items():
            word = words.get(oid, "?")
            lines.append(f"- `{word}`（`{oid}`）：{note}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def check_b_split(ops) -> list[str]:
    """B 类必须被三个子批次完整覆盖，且不重复。"""
    b_ops = {op["id"] for op in ops if category_of(op)[0] == "B"}
    seen: dict[str, str] = {}
    dupes = []
    for group, payload in B_SPLIT.items():
        for oid in payload["ops"]:
            if oid in seen:
                dupes.append(f"{oid}（{seen[oid]} 与 {group}）")
            seen[oid] = group
    unknown = sorted(set(seen) - b_ops)
    uncovered = sorted(b_ops - set(seen))
    problems = []
    if dupes:
        problems.append("重复登记：" + "、".join(dupes))
    if unknown:
        problems.append("登记了但不是 B 类：" + "、".join(unknown))
    if uncovered:
        problems.append("B 类里没归到子批次：" + "、".join(uncovered))
    return problems


def category_of(op) -> tuple[str, str]:
    """(类别, 说明)。OVERRIDES 优先，其次按签名推。"""
    if op["id"] in OVERRIDES:
        return OVERRIDES[op["id"]][0], OVERRIDES[op["id"]][1]
    types = {t for _n, t, _r in op["args"]}
    if op["id"] in CREATORS:
        return "F", "建一个；收一批 location 就是建一排（配 .名称 的 ### 模板）"
    if types & {"objects", "vectors", "matrices", "positions", "numbers", "ints"}:
        if "object" in types:
            return "D", "已收一批物体，但还有一个单物体参数"
        return "A", "已批量：形状进、形状出"
    if "object" in types:
        return "B", "只收一个物体：语义上逐物体独立，直接 fan_out"
    if types & {"vec3", "number", "int", "color", "string", "block", "dict", "any"}:
        if "vec3" in types:
            return "D", "坐标是单值：批量意义看场景（见提案第五节）"
        return "E", "不是物体词，一次一件"
    return "E", "无参数或全局词"


def load_ops() -> list[dict]:
    """从注册表读出全部 op。

    需要真正的 ``bpy``：在 Blender 里跑（``blender -b --python tools/audit_batch.py``），
    或者装了 PyPI 的 ``bpy`` 包时直接在 python3 里跑。**没有替身这条路了** ——
    替身会替真 bug 打掩护，门禁只认 Blender。
    """
    sys.path.insert(0, os.path.join(ROOT, "addon"))
    import arturo_blender.ops  # noqa: F401  —— 导入即注册
    from arturo_blender.core.registry import REGISTRY

    out = []
    for oid in sorted(REGISTRY):
        o = REGISTRY[oid]
        out.append({
            "id": oid,
            "domain": o.domain,
            "returns": o.returns,
            "args": [(p.name, p.type, p.required) for p in o.args],
            "opts": [(p.name, p.type) for p in o.opts],
            "doc": o.doc,
        })
    return out


def load_words() -> dict[str, str]:
    """op id -> 中文词（从生成好的词表读，不重复实现一遍翻译）。"""
    path = os.path.join(ROOT, "addon", "arturo_blender", "vocab", "zh-Hans.json")
    pack = json.load(open(path, encoding="utf-8"))
    return {oid: entry["word"] for oid, entry in pack["ops"].items()}


def signature(op) -> str:
    parts = []
    for name, ptype, required in op["args"]:
        parts.append(f"{name}:{ptype}" + ("" if required else "?"))
    return " ".join(parts) or "—"


def render_markdown(ops, words) -> str:
    lines = []
    buckets: dict[str, list] = {}
    for op in ops:
        cat, note = category_of(op)
        buckets.setdefault(cat, []).append((op, note))
    for cat in "ABCDEF":
        rows = buckets.get(cat, [])
        if not rows:
            continue
        title, prio, rule = CATEGORIES[cat]
        lines.append(f"### {cat}·{title}（{len(rows)} 个，{prio}）")
        lines.append("")
        lines.append(f"> {rule}")
        lines.append("")
        lines.append("| 词 | op | 位置参数 | 现状 / 建议 |")
        lines.append("| --- | --- | --- | --- |")
        for op, note in sorted(rows, key=lambda r: r[0]["id"]):
            word = words.get(op["id"], "?")
            lines.append(f"| `{word}` | `{op['id']}` | {signature(op)} | {note} |")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--markdown", action="store_true", help="输出文档用的表格")
    ap.add_argument("--stats", action="store_true", help="只打分类计数")
    ap.add_argument("--check", action="store_true", help="有词没分类就失败")
    ap.add_argument("--b-split", action="store_true", help="B 类三个子批次的清单")
    ap.add_argument("--verify", metavar="MD", help="文档里的表与这里生成的是否一致")
    args = ap.parse_args()

    ops = load_ops()
    words = load_words()

    if args.stats or args.check:
        counts: dict[str, int] = {}
        for op in ops:
            cat, _ = category_of(op)
            counts[cat] = counts.get(cat, 0) + 1
        for cat in "ABCDEF":
            title = CATEGORIES[cat][0]
            print(f"  {cat}·{title:<8s} {counts.get(cat, 0):3d}")
        print(f"  合计            {len(ops):3d}")
        if args.check:
            missing = [op["id"] for op in ops if words.get(op["id"]) is None]
            if missing:
                print("✗ 没有中文词：" + "、".join(missing))
                return 1
            problems = check_b_split(ops)
            if problems:
                for line in problems:
                    print("✗ " + line)
                return 1
            total = sum(len(payload["ops"]) for payload in B_SPLIT.values())
            a_count = sum(1 for op in ops if category_of(op)[0] == "A")
            if B_SPLIT:
                print(f"✓ B 类剩下的 {total} 个词全部归到子批次，无重复无遗漏")
            else:
                print(f"✓ B 类 0 个：{a_count} 个词已是批量（一个也吃、一批也吃）")
        return 0

    table = render_markdown(ops, words)

    if args.b_split:
        sys.stdout.write(b_split_markdown(ops, words))
        return 0

    if args.verify:
        import difflib

        doc = open(args.verify, encoding="utf-8").read()
        failures = 0
        for label, marker, expected, hint in (
                ("批量矩阵", "audit-batch", table, "--markdown"),
                ("B 类子批次", "b-split", b_split_markdown(ops, words), "--b-split")):
            begin, end = f"<!-- {marker}:begin -->", f"<!-- {marker}:end -->"
            if begin not in doc or end not in doc:
                print(f"✗ {args.verify} 里没有 {begin} / {end} 标记")
                failures += 1
                continue
            body = doc.split(begin, 1)[1].split(end, 1)[0].strip()
            if body == expected.strip():
                print(f"✓ {label}：文档与注册表一致")
                continue
            failures += 1
            print(f"✗ {label}过期了 —— 用 `python3 tools/audit_batch.py {hint}` 重新生成，别手改")
            for line in list(difflib.unified_diff(
                    body.splitlines(), expected.strip().splitlines(),
                    "文档", "注册表", lineterm=""))[:30]:
                print("  " + line)
        if not failures:
            print("问题 0 项 —— 文档里的批量矩阵与注册表一致")
        return 1 if failures else 0

    sys.stdout.write(table if args.markdown else table)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""批量能力审计：141 个词，谁已经能「吃一个也吃一批」，谁还不行。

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
    "mesh.selected": ("B", "读当前选择；一批物体 ⇒ 一批选区字典"),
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
    # ---- 逐项参数：物体已批量，位置 / 尺寸还是单值
    "mesh.rotate": ("D", "rotation 还是 vec3：一批物体转不同角度要写成 vectors"),
    "mesh.scale": ("D", "factor 还是 vec3：同上"),
    "modifier.array": ("D", "offset 是 vec3：逐物体不同偏移要写成 vectors"),
    "modifier.mirror": ("D", "position 是 vec3（镜像轴心）"),
    "object.origin": ("D", "position 是 vec3（新原点坐标）"),
    "object.duplicate": ("D", "location 是 vec3：一批位置 ⇒ 一次复制成一排（最像几何节点的地方）"),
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


#: B 类内部再分三批推进：只读最安全，选区有 R9 的坑，改动作要 R8 预检。
B_SPLIT: dict[str, dict[str, str]] = {
    "读词": {
        "理由": "只读，最安全；先把 R6 的平铺形状定下来",
        "ops": {
            "mesh.vertex": "读完一批 ⇒ 平铺流 + 物体字段",
            "mesh.edge": "同上",
            "mesh.face": "同上",
            "mesh.data": "每物体一份网格载荷 ⇒ 一批（shaped），不平铺",
            "mesh.stats": "每物体一份统计 ⇒ 一批",
            "mesh.selected": "每物体一份当前选区 ⇒ 一批",
            "anim.keys": "每物体一串关键帧 ⇒ 一批",
            "modifier.list": "每物体一份修改器栈 ⇒ 一批",
        },
    },
    "选区词": {
        "理由": "有 R9（选择集不串味）的坑，独立一批推进",
        "ops": {
            "mesh.selectIndices": "按物体各自的编号表选",
            "mesh.selectBoxVerts": "范围是物体局部坐标，逐物体独立",
            "mesh.selectBoxFaces": "同上",
            "mesh.selectByArea": "逐物体按面积选",
            "mesh.selectFacing": "方向一个、物体一批（广播）",
            "mesh.selectLinked": "逐物体扩岛",
            "mesh.selectLoop": "逐物体环选",
            "mesh.selectRing": "逐物体并排选",
            "mesh.setNormal": "逐物体写点法线",
        },
    },
    "改词": {
        "理由": "会真改场景，必须有 R8 预检 + 批量用例",
        "ops": {
            "mesh.addVertex": "position 是逐项参数（D），和 objects 一起做",
            "mesh.addEdge": "indices 逐物体对应",
            "mesh.addFace": "同上",
            "mesh.loopCut": "逐物体环切",
            "mesh.merge": "逐物体合并顶点",
            "mesh.recalcNormals": "逐物体重算法线",
            "mesh.subdivide": "逐物体细分",
            "modifier.apply": "逐物体应用修改器",
            "modifier.move": "逐物体调修改器顺序",
            "modifier.remove": "逐物体删修改器",
            "modifier.set": "逐物体改修改器参数",
            "anim.clear": "逐物体清动画",
            "anim.interpolation": "逐物体改插值",
            "anim.key": "逐物体打关键帧（frame 可逐项）",
            "anim.keyLocation": "同上",
            "anim.keyRotation": "同上",
            "anim.keyScale": "同上",
            "material.assign": "一对多广播：物体一批、材质一个",
        },
    },
}


def b_split_markdown(ops, words) -> str:
    """B 类三个子批次的清单（文档里那张分发表）。"""
    lines = []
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
    """从注册表读出 141 个 op（用替身 bpy，不需要 Blender）。"""
    sys.path.insert(0, os.path.join(ROOT, "tests", "fakebpy"))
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
            print("✓ B 类 35 个词全部归到三个子批次，无重复无遗漏")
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

#!/usr/bin/env python3
"""从 REGISTRY + 词表生成词典文档。

产出三样东西，用途不同：

  docs/词典/README.md      模块索引，先看这个
  docs/词典/<模块>.md      每个模块一份，人翻阅用
  docs/词典/词典.json      一份扁平的全量索引，给 AI / 脚本查

**唯一真源是 `tools/authoring/*.py` 和 `ops/*.py` 里的 `@op`。**
这里只负责把它们摆出来，所以别手改生成的文件 —— 改了下次就没了。

    python3 tools/gen_docs.py
"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "addon"))
sys.path.insert(0, os.path.join(ROOT, "tests", "fakebpy"))

from arturo_blender.core.events import HANDLER_MAP, VIRTUAL_EVENTS  # noqa: E402
from arturo_blender.core.registry import REGISTRY  # noqa: E402

OUT = os.path.join(ROOT, "docs", "词典")

# 模块怎么分组、怎么排序、怎么介绍。
# 分组按「干活时想到的类别」，不是按源码文件 —— 源码里 mesh 有 38 个词，
# 一股脑列出来没人看得下去，所以拆成「建模型」和「改网格」两段。
GROUPS = [
    ("01-场景与物体", ["scene", "object", "collection"],
     "场景里有什么、物体在哪、怎么找怎么选怎么归类。\n"
     "**批量操作的入口几乎都在这里** —— `找物体` 支持通配符，"
     "拿到的一批东西可以直接喂给后面的词。"),
    ("02-建模型", ["mesh.cube", "mesh.sphere", "mesh.plane", "mesh.cylinder",
                   "mesh.cone", "mesh.torus", "mesh.circle", "mesh.grid",
                   "mesh.monkey", "mesh.empty", "mesh.text", "mesh.curve",
                   "mesh.fromData"],
     "从无到有造几何体。参数一律是**米**和**度**，不是弧度。"),
    ("03-改网格", ["mesh", "meshedit"],
     "已经有了网格，改它的点、边、面：选面、挤出、内插、细分、合并……\n"
     "选择类的词返回 `数量`，不叫「面数」—— 因为同一个词也能选点和边。"),
    ("04-修改器", ["modifier"],
     "Blender 的修改器栈。加上去的修改器不改原网格，随时能删、能调顺序。\n"
     "`立即应用` 这个选项是把它烙进网格，之后就改不回去了。"),
    ("05-材质与渲染", ["material", "render"],
     "上色、调粗糙度金属度，布灯、架相机、出图。"),
    ("06-动画与时间", ["anim"],
     "关键帧、帧范围、插值方式。\n"
     "**时间在 Blender 里只存帧，不存秒** —— 要秒数用 `当前`，它替你除了帧率。"),
    ("07-物理与约束", ["rigidbody", "constraint"],
     "刚体、刚体约束（会断的那种）、物体约束（29 种，跟随/限制/追踪）。\n"
     "刚体没有数据 API，底下只能走 `bpy.ops`，所以这些词替你办了脏活。\n"
     "**物理的结果只落在世界坐标上** —— 读 `选中的\\\\世界位置`，不是 `\\\\位置`。"),
    ("08-事件", ["event", "runtime"],
     "用运行时词注册、触发、取消和限时监听事件；监听结束后自动清理本次侦听。"),
    ("09-系统", ["sys"],
     "日志、撤销点、连接检查、词表自查。"),
    ("10-矢量与矩阵", ["vec", "rot", "matrix", "object.matrix"],
     "矢量、旋转、矩阵的算术。这一组不碰场景，只算数，所以能随便往管道里塞。\n"
     "约定两条：角度一律是**度**；矩阵是**四行四列**的嵌套 block，平移在第四列。\n"
     "欧拉角顺序固定 XYZ —— 跟物体上的 `rotation_euler` 是同一个意思。"),
]

TYPE_ZH = {
    "objects": "一批物体", "object": "物体", "string": "文本", "int": "整数",
    "number": "数字", "bool": "开关", "block": "列表", "dict": "字典",
    "any": "任意", "vector": "三个数", "positions": "坐标或坐标表", "color": "颜色",
    "vectors": "矢量或矢量表", "matrices": "矩阵或矩阵表",
}


def zh_type(t: str) -> str:
    return TYPE_ZH.get(t, t)


def load_vocab(locale: str) -> dict:
    p = os.path.join(ROOT, "addon", "arturo_blender", "vocab", f"{locale}.json")
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


def group_of(op_id: str) -> str:
    """op 落到哪一组。先按全名精确匹配，再按模块前缀。"""
    module = op_id.split(".")[0]
    for name, keys, _intro in GROUPS:
        if op_id in keys:
            return name
    for name, keys, _intro in GROUPS:
        if module in keys:
            return name
    return "09-系统"


def collect() -> dict:
    zh = load_vocab("zh-Hans")
    en = load_vocab("en")
    event_dictionary = zh.get("events") or {}
    actual_events = set(HANDLER_MAP) | set(VIRTUAL_EVENTS)
    if set(event_dictionary) != actual_events:
        missing = sorted(actual_events - set(event_dictionary))
        stale = sorted(set(event_dictionary) - actual_events)
        raise ValueError(f"zh-Hans 事件字典与 EventBus 不一致：缺少 {missing}，多出 {stale}")
    if len(set(event_dictionary.values())) != len(event_dictionary):
        raise ValueError("zh-Hans 事件字典有重名，注册事件无法唯一反查")
    runtime_docs = zh.get("runtimeDocs") or {}
    expected_runtime = {"on", "off", "emit", "listen"}
    if set(runtime_docs) != expected_runtime:
        raise ValueError(f"运行期事件词说明应为 {sorted(expected_runtime)}，实际为 {sorted(runtime_docs)}")
    if not expected_runtime <= set(zh.get("runtime") or {}):
        raise ValueError("zh-Hans runtime 词表缺少事件运行词名")
    rows = []
    hidden = set(zh.get("hidden") or ())
    for op_id in sorted(REGISTRY):
        op = REGISTRY[op_id]
        zh_entry = zh["ops"].get(op_id, {})
        en_entry = en["ops"].get(op_id, {})
        if op_id in hidden or zh_entry.get("hidden"):
            continue
        params = zh.get("paramWords", {})
        fields = zh.get("fields", {})

        def pw(name: str, _entry=zh_entry) -> str:
            # 查名顺序必须跟运行时（vocab.param_word）一模一样：
            # **先看这个词自己的 params 覆盖**，再退到包级 paramWords。
            # 漏了前一步的话，凡是用了 OVERRIDE 的词，文档上印的属性名
            # 跟实际能用的名字对不上 —— 而属性名写错是**静默失效**，
            # 照着文档抄的人只会看到「这个选项没反应」。
            per_op = (_entry.get("params") or {}).get(name)
            return per_op or params.get(name, name)

        def param_doc(param):
            text = param.doc or ""
            if param.choices:
                text = (text.rstrip() + "；可用值："
                        + " / ".join(param.choices))
            return text

        rows.append({
            "id": op_id,
            "组": group_of(op_id),
            "词": zh_entry.get("word", op_id),
            "word": en_entry.get("word", op_id),
            "说明": zh_entry.get("doc", op.doc or ""),
            "参数": [{"名": pw(a.name), "name": a.name, "类型": zh_type(a.type),
                      "说明": param_doc(a)} for a in op.args],
            "属性": [{"名": pw(o.name), "name": o.name, "类型": zh_type(o.type),
                      "默认": o.default, "说明": param_doc(o)} for o in op.opts],
            "返回": op.returns,
            # Public examples are locale-specific. Prefer the zh-Hans vocabulary
            # package (the artifact users copy from) over registry fallback text.
            "例子": list(zh_entry.get("example") or op.examples or ()),
            **({"attributes_before_last": True} if op.attributes_before_last else {}),
            **({"attributes_at_start": True} if op.attributes_at_start else {}),
            "返回字段": fields,
        })

    # 事件运行词由 register_events() 动态注册，不在 @op 注册表里；
    # 从词汇包中的权威说明源生成，避免文档误把内部 event.* 操作当成语言词。
    zh_runtime = zh.get("runtime") or {}
    en_runtime = en.get("runtime") or {}
    for key, spec in (zh.get("runtimeDocs") or {}).items():
        rows.append({
            "id": f"runtime.{key}",
            "组": spec.get("group", "08-事件"),
            "词": zh_runtime.get(key, key),
            "word": en_runtime.get(key, key),
            "说明": spec.get("doc", ""),
            "参数": [{
                "名": zh_runtime.get(arg["key"], arg["key"]),
                "name": arg["key"], "类型": zh_type(arg["type"]),
                "说明": arg.get("doc", ""),
            } for arg in spec.get("args", [])],
            "属性": [{
                "名": zh_runtime.get(opt["key"], opt["key"]),
                "name": opt["key"], "类型": zh_type(opt["type"]),
                "默认": opt.get("default"), "说明": opt.get("doc", ""),
            } for opt in spec.get("opts", [])],
            "返回": spec.get("returns", "nothing"),
            "例子": list(spec.get("examples", [])),
            "attributes_before_last": bool(spec.get("attributes_before_last")),
            "attributes_at_start": bool(spec.get("attributes_at_start")),
            "返回字段": zh.get("fields", {}),
        })
    return {"rows": rows, "zh": zh, "en": en,
            "event_dictionary": zh.get("events") or {}}


def option_syntax(option: dict) -> str:
    """布尔属性是无值开关，其余属性需要值。"""
    suffix = "" if option["类型"] == "开关" else ":"
    return f".{option['名']}{suffix}"


def usage(row: dict) -> str:
    """生成一行用法示意；根据词条声明的位置摆放属性。"""
    args = [f"<{a['名']}>" for a in row["参数"]]
    attrs = [option_syntax(o) for o in row["属性"]]
    if row.get("attributes_at_start") and attrs:
        args = attrs + args
    elif row.get("attributes_before_last") and args:
        args = args[:-1] + attrs + args[-1:]
    else:
        args += attrs
    return " ".join([row["词"], *args])


def md_for_group(name: str, intro: str, rows: list,
                 event_dictionary: dict | None = None) -> str:
    out = [f"# {name[3:]}", "", intro, "",
           f"共 **{len(rows)}** 个词。", "",
           "> 自动生成，别手改 —— 改 `tools/authoring/zh.py` 或 `ops/*.py` 里的 `@op`，"
           "再跑 `python3 tools/gen_docs.py`。", "",
           "| 词 | 用法 | 做什么 |", "| --- | --- | --- |"]
    for r in rows:
        doc = r["说明"].replace("\n", " ").replace("|", "\\|")
        out.append(f"| **{r['词']}** | `{usage(r)}` | {doc} |")
    out += ["", "---", ""]

    for r in rows:
        out.append(f"## {r['词']}")
        out.append("")
        out.append(r["说明"])
        out.append("")
        out.append(f"```\n{usage(r)}\n```")
        out.append("")
        if r["参数"]:
            out.append("**参数**（按顺序写，不能省）")
            out.append("")
            out.append("| 位置 | 名字 | 类型 | 说明 |")
            out.append("| --- | --- | --- | --- |")
            for i, a in enumerate(r["参数"], 1):
                out.append(f"| {i} | {a['名']} | {a['类型']} | {a['说明']} |")
            out.append("")
        if r["属性"]:
            if r.get("attributes_at_start"):
                placement = "写在位置参数**之前**"
            else:
                placement = "写在最后一个参数**之前**"
            out.append(f"**属性**（可选，{placement}）")
            out.append("")
            out.append("| 属性 | 类型 | 不写时 | 说明 |")
            out.append("| --- | --- | --- | --- |")
            for o in r["属性"]:
                d = "—" if o["默认"] is None else f"`{o['默认']}`"
                out.append(f"| `{option_syntax(o)}` | {o['类型']} | {d} | {o['说明']} |")
            out.append("")
        if r["例子"]:
            out.append("**例子**")
            out.append("")
            out.append("```arturo")
            out += list(r["例子"])
            out.append("```")
            out.append("")
        out.append(f"<sub>英文 `{r['word']}` · 返回 `{r['返回']}` · id `{r['id']}`</sub>")
        out.append("")

    if name == "08-事件" and event_dictionary:
        out += ["## 内置事件字典", "",
                "字典键是事件规范名，值是简体中文输入名；`注册事件` 可写任一侧的名字。",
                "未列出的名字会作为自定义事件处理，可用 `触发事件` 发送。", "",
                "| 规范名 | 简体中文 |", "| --- | --- |"]
        for canonical, localized in sorted(event_dictionary.items()):
            out.append(f"| `{canonical}` | {localized} |")
        out.append("")
    return "\n".join(out)


def main() -> int:
    data = collect()
    rows = data["rows"]
    os.makedirs(OUT, exist_ok=True)

    by_group: dict[str, list] = {}
    for r in rows:
        by_group.setdefault(r["组"], []).append(r)

    # ---- 每个模块一份 md ----
    for name, _keys, intro in GROUPS:
        group_rows = sorted(by_group.get(name, []), key=lambda r: r["词"])
        if not group_rows:
            continue
        with open(os.path.join(OUT, f"{name}.md"), "w", encoding="utf-8") as fh:
            event_dictionary = data["event_dictionary"] if name == "08-事件" else None
            fh.write(md_for_group(name, intro, group_rows, event_dictionary))

    # ---- 索引 ----
    idx = ["# 词典", "",
           f"**{len(rows)} 个词**，按干活时会想到的类别分成 "
           f"{len([g for g in GROUPS if by_group.get(g[0])])} 组。", "",
           "每个词条都有：参数表、属性表（含不写时的默认值）、能直接抄的例子。",
           "",
           "| 模块 | 词数 | 装了什么 |", "| --- | --- | --- |"]
    for name, _keys, intro in GROUPS:
        group_rows = by_group.get(name, [])
        if not group_rows:
            continue
        first = intro.split("\n")[0].replace("**", "")
        idx.append(f"| [{name[3:]}]({name}.md) | {len(group_rows)} | {first} |")
    idx += ["", "## 机器读的那份", "",
            "`词典.json` 是同一批数据的扁平版，给 AI 和脚本用：",
            "",
            "```json",
            '{ "id": "rigidbody.enable", "词": "刚体开关",',
            '  "参数": [...], "属性": [...], "例子": [...] }',
            "```", "",
            "## 想加词、改词", "",
            "翻 [`_审阅.md`](_审阅.md) —— 全部词挤在一张表里，一屏能扫完几十个。",
            "看着别扭的、少了的、名字不顺口的，直接在那份文件里标出来就行。", "",
            "---", "",
            "> 整个文件夹是 `python3 tools/gen_docs.py` 生成的，别手改。",
            "> 词名和说明改 `tools/authoring/zh.py`；参数、属性、例子改 `ops/*.py` 里的 `@op`。",
            ""]
    with open(os.path.join(OUT, "README.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(idx))

    # ---- 审阅用的紧凑总表 ----
    rev = ["# 审阅表", "",
           "全部词一张表，专门给「扫一遍看看哪里别扭」用。",
           "觉得某个词该改名、该删、或者缺了什么，在**备注**列直接写。", "",
           f"共 {len(rows)} 个词。", "",
           "| 组 | 词 | 用法 | 做什么 | 备注 |",
           "| --- | --- | --- | --- | --- |"]
    for name, _keys, _intro in GROUPS:
        for r in sorted(by_group.get(name, []), key=lambda r: r["词"]):
            doc = r["说明"].split("\n")[0].replace("|", "\\|")
            if len(doc) > 38:
                doc = doc[:37] + "…"
            rev.append(f"| {name[3:]} | **{r['词']}** | `{usage(r)}` | {doc} |  |")
    rev += ["", "## 还缺什么", "",
            "想到但现在没有的词，写在这儿：", "",
            "| 想要的词 | 用来干什么 | 现在只能怎么绕 |",
            "| --- | --- | --- |",
            "|  |  |  |", ""]
    with open(os.path.join(OUT, "_审阅.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(rev))

    # ---- JSON ----
    flat = []
    for r in rows:
        flat.append({k: v for k, v in r.items() if k != "返回字段"})
    payload = {
        "版本": "由 tools/gen_docs.py 生成",
        "词数": len(flat),
        "分组": [{"名": n[3:], "文件": f"{n}.md",
                  "词数": len(by_group.get(n, []))}
                 for n, _k, _i in GROUPS if by_group.get(n)],
        "事件字典": data["event_dictionary"],
        "返回字段译名": data["zh"].get("fields", {}),
        "参数译名": data["zh"].get("paramWords", {}),
        "词": flat,
    }
    with open(os.path.join(OUT, "词典.json"), "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)

    print(f"✓ docs/词典/  {len(rows)} 个词 · "
          f"{len([g for g in GROUPS if by_group.get(g[0])])} 个模块文件 + 索引 + 审阅表 + JSON")
    return 0


if __name__ == "__main__":
    sys.exit(main())

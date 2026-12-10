"""模型文件的导入 / 导出。

一句话设计：**格式按后缀认，批量是默认能力。**

Blender 每种格式一个算子，参数名还各不相同 —— 同样是「只导出选中的」，
obj 叫 `export_selected_objects`，fbx 叫 `use_selection`，usd 叫
`selected_objects_only`。这种事不该让写脚本的人记。这里按后缀查表，
参数名的差异在 `FORMATS` 里对齐一次，外面只有一个「导出模型」。
"""

from __future__ import annotations

import glob
import os

from ..core.registry import A, O, OpError, op
from . import _bl

# 后缀 → (导出算子路径, 导出"只要选中"的参数名, 导入算子路径, 额外导出参数)
FORMATS = {
    "obj": ("wm.obj_export", "export_selected_objects", "wm.obj_import", {}),
    "stl": ("wm.stl_export", "export_selected_objects", "wm.stl_import", {}),
    "ply": ("wm.ply_export", "export_selected_objects", "wm.ply_import", {}),
    "fbx": ("export_scene.fbx", "use_selection", "wm.fbx_import", {}),
    "glb": ("export_scene.gltf", "use_selection", "import_scene.gltf",
            {"export_format": "GLB"}),
    "gltf": ("export_scene.gltf", "use_selection", "import_scene.gltf",
             {"export_format": "GLTF_SEPARATE"}),
    "usd": ("wm.usd_export", "selected_objects_only", "wm.usd_import", {}),
    "usdc": ("wm.usd_export", "selected_objects_only", "wm.usd_import", {}),
    "usda": ("wm.usd_export", "selected_objects_only", "wm.usd_import", {}),
    "usdz": ("wm.usd_export", "selected_objects_only", "wm.usd_import", {}),
    "abc": ("wm.alembic_export", "selected", "wm.alembic_import", {}),
}

ALIASES = {"obj": "obj", "stl": "stl", "ply": "ply", "fbx": "fbx",
           "glb": "glb", "gltf": "gltf", "usd": "usd", "abc": "abc",
           "alembic": "abc", "gltf2": "glb"}
FORMAT_IDS = tuple(sorted(FORMATS))


def _ext_of(path: str) -> str:
    return os.path.splitext(str(path))[1].lstrip(".").lower()


def _fmt_for(path: str, explicit=None) -> str:
    key = (str(explicit).strip().lower() if explicit else _ext_of(path))
    key = ALIASES.get(key, key)
    if key not in FORMATS:
        raise OpError("bad_argument", param="format",
                      expect="obj / stl / ply / fbx / glb / gltf / usd / abc",
                      got=key or "（没有后缀，也没指定格式）")
    return key


def _resolve_op(dotted: str):
    import bpy

    mod, name = dotted.split(".", 1)
    return getattr(getattr(bpy.ops, mod), name)


def _call(fn, **kwargs):
    """只把算子真认得的参数传进去。

    各版本 Blender 的导入导出参数增增减减，硬传一个不认识的名字会直接
    抛 TypeError 把整个脚本带崩。宁可悄悄少传一个选项，也不能炸。
    """
    try:
        known = {p.identifier for p in fn.get_rna_type().properties}
    except Exception:  # noqa: BLE001  —— 替身 bpy 上没有 rna，全传
        known = None
    use = kwargs if known is None else {k: v for k, v in kwargs.items()
                                        if k in known}
    return fn(**use)


def _as_paths(paths) -> list:
    if paths is None:
        raise OpError("bad_argument", param="paths", expect="文件路径", got="null")
    if isinstance(paths, (str, bytes)):
        return [str(paths)]
    if isinstance(paths, dict):
        p = paths.get("path") or paths.get("file")
        if p:
            return [str(p)]
        raise OpError("bad_argument", param="paths", expect="文件路径",
                      got="字典里没有 path")
    return [str(p) for p in paths]


def _collection_named(name: str):
    """按名字拿集合，没有就新建并挂到场景根上。

    `_bl.target_collection()` 给的是「当前活动集合」，不收名字 ——
    导入时要的是「放进叫这个名字的集合」，是两件事。
    """
    import bpy

    coll = bpy.data.collections.get(name)
    if coll is None:
        coll = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(coll)
    return coll


def _expand(paths, pattern=None) -> list:
    """目录 → 展开成里面的文件；通配符 → 展开成匹配到的文件。

    「把这个文件夹里的模型全导进来」是最常见的批量诉求，
    不该让用户先自己列目录。
    """
    out = []
    for p in _as_paths(paths):
        p = os.path.expanduser(p)
        if os.path.isdir(p):
            pats = [pattern] if pattern else [f"*.{e}" for e in FORMATS]
            hits = []
            for pat in pats:
                hits += glob.glob(os.path.join(p, pat))
            out += sorted(set(hits))
        elif any(c in p for c in "*?["):
            out += sorted(glob.glob(p))
        else:
            out.append(p)
    # 去重但保持顺序：同一个文件导两遍只会白白多出一堆重名物体
    seen, uniq = set(), []
    for p in out:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return uniq


@op("io.import",
    args=(A("paths", "any", "文件路径；一个、一串，或一个文件夹"),),
    opts=(O("pattern", "string", None, '在文件夹里只挑这类，比如 "*.obj"'),
          O("collection", "string", None, "全部放进这个集合，没有就新建"),
          O("format", "string", None,
            "强制格式；ID 为 obj/stl/ply/fbx/glb/gltf/usd/usdc/usda/usdz/abc；"
            "别名 alembic→abc、gltf2→glb",
            choices=FORMAT_IDS)),
    returns="dict", main_thread=True,
    doc="导入模型文件。给文件夹就把里面的模型全导进来",
    examples=('导入模型 "~/模型/椅子.obj"',
              '导入模型 ["~/a.obj" "~/b.stl"]',
              '导入模型.模式: "*.obj" "~/模型"',
              '导入模型.集合: "外来件" "~/模型"'))
def io_import(paths, pattern=None, collection=None, format=None):  # noqa: A002
    import bpy

    files = _expand(paths, pattern)
    if not files:
        raise OpError("bad_argument", param="paths",
                      expect="至少一个存在的模型文件", got="一个都没找到")

    coll = _collection_named(collection) if collection else None
    out = []
    for f in files:
        if not os.path.exists(f):
            raise OpError("bad_argument", param="paths",
                          expect="存在的文件", got=f)
        fmt = _fmt_for(f, format)
        fn = _resolve_op(FORMATS[fmt][2])
        # 导入前后对一下名单，差集就是这个文件带进来的物体。
        # 各家导入算子返回值五花八门，有的压根不告诉你导进了什么，
        # 比名单是唯一靠得住的办法。
        before = {o.name for o in bpy.data.objects}
        _call(fn, filepath=f)
        fresh = [o for o in bpy.data.objects if o.name not in before]
        if coll is not None:
            for ob in fresh:
                for c in list(ob.users_collection):
                    c.objects.unlink(ob)
                coll.objects.link(ob)
        # 源头节点：交出物体本身，**文件信息当成属性挂在物体上**。
        # 这就是属性流 —— 想按来源分组就 `select 结果 'o -> o\文件 = ...`，
        # 不需要再开一个「给我文件清单」的开关。
        for ob in fresh:
            out.append(dict(_bl.obj_info(ob), file=f, format=fmt))
    return out


@op("io.export",
    args=(A("objects", "objects", "要导出的物体；null = 整个场景", nullable=True),
          A("path", "string", "目标文件，或目标文件夹（配合 .分开）")),
    opts=(O("format", "string", None,
            "强制格式；ID 为 obj/stl/ply/fbx/glb/gltf/usd/usdc/usda/usdz/abc；"
            "别名 alembic→abc、gltf2→glb",
            choices=FORMAT_IDS),
          O("separate", "bool", False, "一个物体存一个文件，存进 path 文件夹"),
          O("applyModifiers", "bool", True, "把修改器烘进去再导出"),
          O("scale", "number", None, "整体缩放")),
    returns="dict", main_thread=True,
    doc="导出模型。可以整批存一个文件，也可以一个物体一个文件",
    examples=('导出模型 椅子 "~/out/椅子.obj"',
              '导出模型 null "~/out/全场景.glb"',
              '导出模型.分开.格式: "obj" 零件表 "~/out"'))
def io_export(objects, path, format=None, separate=False,  # noqa: A002
              applyModifiers=True, scale=None):  # noqa: N803
    import bpy

    target = os.path.expanduser(str(path))
    obs = _bl.resolve_objects(objects) if objects is not None else list(
        bpy.context.scene.objects)
    if not obs:
        raise OpError("bad_argument", param="objects",
                      expect="至少一个物体", got="空")

    def _shoot(fmt: str, out_path: str, picked: list) -> dict:
        op_path, sel_flag, _imp, extra = FORMATS[fmt]
        fn = _resolve_op(op_path)
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        # 所有导出算子都只认「当前选中」，没有"导出这几个物体"的参数。
        # 所以先动选择集，导完还原 —— 不还原的话用户辛苦选的东西没了。
        keep = [o for o in bpy.context.scene.objects if o.select_get()]
        active = bpy.context.view_layer.objects.active
        try:
            bpy.ops.object.select_all(action="DESELECT")
            for ob in picked:
                ob.select_set(True)
            bpy.context.view_layer.objects.active = picked[0]
            kw = dict(extra)
            kw["filepath"] = out_path
            kw[sel_flag] = True
            kw["apply_modifiers"] = bool(applyModifiers)
            kw["use_mesh_modifiers"] = bool(applyModifiers)  # fbx 用这个名
            if scale is not None:
                kw["global_scale"] = float(scale)
            _call(fn, **kw)
        finally:
            bpy.ops.object.select_all(action="DESELECT")
            for ob in keep:
                try:
                    ob.select_set(True)
                except (ReferenceError, RuntimeError):
                    pass
            bpy.context.view_layer.objects.active = active
        size = os.path.getsize(out_path) if os.path.exists(out_path) else 0
        return {"file": out_path, "format": fmt,
                "names": [o.name for o in picked], "bytes": size}

    if separate:
        fmt = _fmt_for(target, format or _ext_of(target))
        os.makedirs(target, exist_ok=True)
        rows = []
        for ob in obs:
            r = _shoot(fmt, os.path.join(target, f"{ob.name}.{fmt}"), [ob])
            rows.append(dict(_bl.obj_info(ob), savedTo=r["file"],
                             bytes=r["bytes"]))
    else:
        r = _shoot(_fmt_for(target, format), target, obs)
        rows = [dict(_bl.obj_info(ob), savedTo=r["file"], bytes=r["bytes"])
                for ob in obs]
    # 导出不该让流断掉：导入 | 缩放 | 导出模型 … | 倒角 … 还想接着改。
    # 「存到哪、多大」当属性挂在物体上。**不能叫 file** —— 导入写的
    # 「文件」是**来源**，导出要是也用这个键，一条 导入|导出 的流下来
    # 来源就被悄悄冲掉了（实测过，筛来源直接变 0 条）。
    return rows if objects is None else _bl.shaped(objects, rows)


@op("io.formats", args=(), opts=(),
    returns="dict", doc="能导入导出哪些格式",
    examples=("模型格式",))
def io_formats():
    return {"formats": sorted(FORMATS),
            "note": "格式按文件后缀自动识别，也可以用 .格式 指定"}

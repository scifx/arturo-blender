"""bpy 访问辅助层：所有 ops 共用的小工具。

把 bpy 的"脾气"（上下文依赖、名称查找、网格读写）收敛在这一个文件里，
ops 模块就能写得像业务描述。也让离线测试只需要替身 bpy 的一小块表面。
"""

from __future__ import annotations

from typing import Any, Iterable, Sequence

from ..core.meshkernel import derive_edges
from ..core.registry import OpError

try:  # pragma: no cover
    import bpy as _bpy  # type: ignore
except Exception:  # noqa: BLE001
    _bpy = None  # type: ignore


def bpy():
    if _bpy is None:
        raise OpError("blender_error", detail="bpy is not available (not running inside Blender)")
    return _bpy


# ------------------------------------------------------------------ 场景
def scene():
    return bpy().context.scene


def target_collection():
    ctx = bpy().context
    coll = getattr(ctx, "collection", None)
    if coll is not None:
        return coll
    return ctx.scene.collection


# ------------------------------------------------------------------ 物体
def resolve_object(ref: Any, required: bool = True):
    """接受物体名字符串，或上一步操作返回的字典（含 name 键）。"""
    name = ref
    if isinstance(ref, dict):
        name = ref.get("name") or ref.get("object") or ref.get("物体")
    if ref is None or name is None:
        if not required:
            return None
        raise OpError("no_object", name="(null)")
    ob = bpy().data.objects.get(str(name))
    if ob is None:
        if not required:
            return None
        raise OpError("no_object", name=str(name))
    return ob


def mesh_of(ob):
    data = getattr(ob, "data", None)
    if data is None or not hasattr(data, "vertices"):
        raise OpError("no_mesh", name=ob.name)
    return data


def obj_info(ob, with_mesh: bool = True) -> dict:
    info: dict[str, Any] = {
        "name": ob.name,
        "type": getattr(ob, "type", "OBJECT"),
        "location": [round(float(v), 6) for v in ob.location],
        "rotation": [round(float(v), 6) for v in getattr(ob, "rotation_euler", (0, 0, 0))],
        "scale": [round(float(v), 6) for v in ob.scale],
        "parent": getattr(getattr(ob, "parent", None), "name", None),
    }
    data = getattr(ob, "data", None)
    if with_mesh and data is not None and hasattr(data, "vertices"):
        info["mesh"] = {
            "verts": len(data.vertices),
            "edges": len(data.edges),
            "faces": len(data.polygons),
        }
        info["materials"] = [m.name for m in data.materials if m]
    mods = getattr(ob, "modifiers", None)
    if mods is not None:
        info["modifiers"] = [m.name for m in mods]
    return info


def new_mesh_object(name: str, verts, edges, faces, collection=None):
    b = bpy()
    me = b.data.meshes.new(name)
    me.from_pydata([list(v) for v in verts], [tuple(e) for e in edges],
                   [tuple(f) for f in faces])
    me.update(calc_edges=True)
    ob = b.data.objects.new(name, me)
    (collection or target_collection()).objects.link(ob)
    return ob


def read_mesh(ob):
    me = mesh_of(ob)
    verts = [[float(c) for c in v.co] for v in me.vertices]
    edges = [tuple(int(i) for i in e.vertices) for e in me.edges]
    faces = [tuple(int(i) for i in p.vertices) for p in me.polygons]
    return verts, edges, faces


def write_mesh(ob, verts, edges, faces, keep_materials: bool = True):
    me = mesh_of(ob)
    smooth = bool(me.polygons and getattr(me.polygons[0], "use_smooth", False))
    mats = [m for m in me.materials] if keep_materials else []
    me.clear_geometry()
    if faces:
        edges = []
    me.from_pydata([list(v) for v in verts], [tuple(e) for e in edges],
                   [tuple(f) for f in faces])
    me.update(calc_edges=True)
    if keep_materials:
        for m in mats:
            if m is not None and m.name not in [x.name for x in me.materials if x]:
                me.materials.append(m)
    if smooth:
        for p in me.polygons:
            p.use_smooth = True
    return me


# ------------------------------------------------------------------ 动画数据
def action_channelbags(ob) -> list:
    """返回若干个「装着 F 曲线的容器」，每个都有 .fcurves（可迭代、可 remove）。

    Blender 4.4 起 Action 改成了「层 / 片段 / 通道包(slot)」结构，
    ``action.fcurves`` 在 5.x 里已经不存在。这里把两代 API 抹平，
    调用方只管拿 F 曲线。
    """
    ad = getattr(ob, "animation_data", None)
    action = getattr(ad, "action", None) if ad is not None else None
    if action is None:
        return []
    if getattr(action, "fcurves", None) is not None:      # Blender ≤ 4.3
        return [action]
    bags = []
    slot = getattr(ad, "action_slot", None)
    for layer in getattr(action, "layers", []):
        for strip in getattr(layer, "strips", []):
            if getattr(strip, "type", "KEYFRAME") != "KEYFRAME":
                continue
            bag = None
            if slot is not None and hasattr(strip, "channelbag"):
                try:
                    bag = strip.channelbag(slot)
                except Exception:  # noqa: BLE001
                    bag = None
            if bag is not None:
                bags.append(bag)
            else:
                bags.extend(list(getattr(strip, "channelbags", [])))
    return bags


def action_fcurves(ob) -> list:
    return [fc for bag in action_channelbags(ob) for fc in bag.fcurves]


def mesh_counts(ob) -> dict:
    me = mesh_of(ob)
    return {"verts": len(me.vertices), "edges": len(me.edges), "faces": len(me.polygons)}


# ------------------------------------------------------------------ 选择集
# 选择状态存在插件侧（按物体名 + 元素类型），这样 Arturo 脚本可以在
# 「物体模式」下安全地做点线面编辑，不依赖 Blender 的编辑模式上下文。
_SELECTION: dict[str, dict[str, list[int]]] = {}


def selection_for(name: str) -> dict[str, list[int]]:
    return _SELECTION.setdefault(name, {"verts": [], "edges": [], "faces": []})


def set_selection(name: str, kind: str, indices: Iterable[int]) -> list[int]:
    sel = selection_for(name)
    sel[kind] = sorted(set(int(i) for i in indices))
    _LAST_KIND[name] = kind          # 记住"刚才挑的是点还是面"
    return sel[kind]


_LAST_KIND: dict[str, str] = {}


def last_kind(name: str, default: str = "faces") -> str:
    """最近一次选择用的元素类型。

    这样「框选点 → 移动选区」不用再写 .元素:"verts"：
    你挑的是什么，接着动的就是什么。
    """
    return _LAST_KIND.get(name, default)


def get_selection(ob, kind: str, required: bool = True) -> list[int]:
    sel = selection_for(ob.name).get(kind) or []
    if not sel and required:
        raise OpError("no_selection", name=ob.name)
    return list(sel)


def forget_kind(name: str) -> None:
    _LAST_KIND.pop(name, None)


def clear_selection(name: str) -> None:
    _SELECTION.pop(name, None)


def sync_selection_flags(ob) -> None:
    """把插件侧选择集同步到 mesh 元素的 .select 标志（在 Blender 里可见）。"""
    try:
        me = mesh_of(ob)
    except OpError:
        return
    sel = selection_for(ob.name)
    for coll, key in ((getattr(me, "vertices", []), "verts"),
                      (getattr(me, "edges", []), "edges"),
                      (getattr(me, "polygons", []), "faces")):
        chosen = set(sel.get(key) or [])
        for i, el in enumerate(coll):
            try:
                el.select = i in chosen
            except Exception:  # noqa: BLE001
                break


def ensure_edges(faces, edges):
    return edges if edges else derive_edges(faces)


# ------------------------------------------------------------------ 其它
def as_name(x: Any) -> str:
    if isinstance(x, dict):
        return str(x.get("name") or "")
    return str(x)


def clamp_index(i: int, count: int) -> int:
    if i < 0:
        i += count
    if not (0 <= i < count):
        raise OpError("bad_index", index=i, count=count)
    return i


def vec3(v: Sequence[float] | None, default=(0.0, 0.0, 0.0)) -> tuple:
    if v is None:
        return tuple(default)
    return (float(v[0]), float(v[1]), float(v[2]))

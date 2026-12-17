"""bpy 访问辅助层：所有 ops 共用的小工具。

把 bpy 的"脾气"（上下文依赖、名称查找、网格读写）收敛在这一个文件里，
ops 模块就能写得像业务描述。也让离线测试只需要替身 bpy 的一小块表面。
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

from ..core.meshkernel import derive_edges, mesh_elements
from ..core.registry import OpError, fuse_signs

try:  # pragma: no cover
    import bpy as _bpy  # type: ignore
except Exception:  # noqa: BLE001
    _bpy = None  # type: ignore


def bpy():
    if _bpy is None:
        raise OpError("blender_error", detail="bpy is not available (not running inside Blender)")
    return _bpy


# ------------------------------------------------------------ 依赖图刷新
#: 批量作用域深度。> 0 时逐项代码里的 sync() 不真的刷新 —— 见 batch_sync()。
_batch_depth = 0


def sync(force: bool = False) -> None:
    """刷新依赖图，让 ``matrix_world`` 反映刚写进去的变换。

    批量循环里**不该**逐项刷 —— 见 :func:`batch_sync`。没有 Blender 的那套
    依赖图（离线替身 / 物体矩阵不可写）就直接跳过，和历史行为一致。
    """
    if _batch_depth and not force:
        return
    try:
        bpy().context.view_layer.update()
    except Exception:  # noqa: BLE001 —— 替身 bpy / 没有依赖图的环境
        pass


class batch_sync:
    """把 N 次依赖图刷新压成 1 次。

    为什么要有这个：``matrix_world`` 只有 ``view_layer.update()`` 之后才是
    最新的，于是「搬物体」这类词过去是**逐物体刷两遍**。一次刷新要遍历整个
    场景，所以 N 个物体就是 O(N²)：实测 500 个立方体 ``移动`` 一次 860ms，
    300 个就要 26ms —— 而真正改动属性的开销是 0.6ms 量级，全花在重复刷新上。

    进作用域刷一次（保证读到的 ``matrix_world`` 是准的），出作用域再刷一次
    （保证之后读到的是最终结果），中间那些 ``sync()`` 全部变成空操作。

    **父子关系是唯一需要小心的地方**：一批里既有父又有子、且父先动过，
    子的世界矩阵在批内就是旧的。所以这类物体走 ``sync(force=True)`` ——
    见 ``meshedit_ops._set_object_world_position``。
    """

    def __enter__(self):
        global _batch_depth
        if _batch_depth == 0:
            sync(force=True)
        _batch_depth += 1
        return self

    def __exit__(self, *exc):
        global _batch_depth
        _batch_depth -= 1
        if _batch_depth == 0:
            sync(force=True)
        return False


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
    """接受物体名字符串，或上一步操作返回的字典（含 name 键）。

    选择查询的结果还带着 ``kind`` / ``indices``；管道把它交给网格操作时，
    在这里恢复成下游操作使用的选择集，不能只抽出名字而丢掉面 / 边 / 点编号。

    **只有一个元素的列表会自动拆开。** 节点流里上游常常吐的是集合
    （`导入模型` `找物体` `选中的`），哪怕里面只有一个东西。下游如果
    是单物体的词，不拆就断在这儿 —— 而用户看到的会是
    「找不到物体：[#[name:Cube]]」这种没法读的报错。

    真给了多个，就明确说清楚，别偷偷只处理第一个。
    """
    selection_kind = None
    selection_indices = None
    selection_ref = (ref[0] if isinstance(ref, (list, tuple)) and len(ref) == 1
                     else ref)
    if isinstance(selection_ref, dict):
        kind = selection_ref.get("kind")
        indices = selection_ref.get("indices")
        if (kind in {"verts", "edges", "faces", "elements"}
                and isinstance(indices, (list, tuple))
                and all(isinstance(i, int) and not isinstance(i, bool)
                        for i in indices)):
            selection_kind = kind
            selection_indices = indices

    if isinstance(ref, (list, tuple)):
        # 先按身份收敛：`读取顶点` 会吐几百行，但它们说的是同一个物体。
        # 不收敛的话，一条 `读取顶点 … | 挤出 …` 就会被误判成「给了几百个物体」。
        seen = []
        for item in ref:
            n = (item.get("name") or item.get("名称") or item.get("object")
                 or item.get("物体")) if isinstance(item, dict) else item
            if n is not None and n not in seen:
                seen.append(n)
        if len(seen) == 1:
            ref = seen[0]
        elif len(seen) > 1:
            raise OpError("too_many_objects", count=len(seen),
                          detail="这个词一次只收一个物体；要整批处理请换批量词")
        elif not ref:
            ref = None
    name = ref
    if isinstance(ref, dict):
        name = (ref.get("name") or ref.get("名称") or ref.get("object")
                or ref.get("物体"))
    elif not isinstance(ref, str):
        # 内部调用会把已经是 bpy 物体对象的东西递进来（批量底座逐项展开时）。
        # 认它，但只认真的还活着的那种 —— 别把任意结构的 .name 当物体名。
        candidate = getattr(ref, "name", None)
        if candidate is not None and bpy().data.objects.get(str(candidate)) is ref:
            return ref
    if ref is None or name is None:
        if not required:
            return None
        raise OpError("no_object", name="(null)")
    ob = bpy().data.objects.get(str(name))
    if ob is None:
        if not required:
            return None
        raise OpError("no_object", name=str(name))
    if selection_kind is not None:
        set_selection(ob.name, selection_kind, selection_indices)
    return ob


def resolve_objects(ref: Any, required: bool = True) -> list:
    """把「一个或一堆物体」统一成物体列表 —— 所有批量词的入口。

    接受物体名、上一步返回的字典、以及它们的（可嵌套）列表。
    **单个物体只是 N=1 的特例**，所以 `隐藏 "柱子"` 和
    `隐藏 (找物体 #[类型:"MESH"])` 走的是同一个词。

    按名字去重并保持原顺序：同一个物体在集合里出现两次，只处理一次。
    """
    if ref is None:
        if required:
            raise OpError("no_object", name="(null)")
        return []
    items = list(ref) if isinstance(ref, (list, tuple)) else [ref]
    out: list = []
    seen: set[str] = set()
    for item in items:
        if isinstance(item, (list, tuple)):
            found = resolve_objects(item, required=required)
        else:
            ob = resolve_object(item, required=required)
            found = [ob] if ob is not None else []
        for ob in found:
            if ob.name not in seen:
                seen.add(ob.name)
                out.append(ob)
    if required and not out:
        raise OpError("no_object", name="(empty)")
    return out


def shaped(ref: Any, results: list):
    """输入什么形状，就还什么形状。

    给一个物体 → 还一个字典；给一个列表 → 还一个列表。
    这样 `改名 柱子 "主柱"` 还能照常 `\\名称` 取字段，而
    `找物体 ... | 改名 ...` 拿到的是能继续 `|` 下去的集合。
    """
    if isinstance(ref, (list, tuple)):
        return results
    return results[0] if results else {}


def fan_out(ref: Any, work) -> Any:
    """一个也行，一批也行 —— 把「只会处理一个物体」的活摊到整批上。

    为什么要有这个：节点流里上游吐的常常是**一批**物体
    （`找物体` `导入模型` `选中的`），而下游一堆词历史上只收一个。
    于是

        找物体 "灯*" | 倒角 0.02 2 | 移动 [0 0 0.2]
                                     ↑ 这里报 too_many_objects

    链在半路断掉，用户得为了挪一下自己 loop 一圈。

    `work(ob)` 对单个物体干活、返回一个字典；结果交给 `shaped()`
    还原形状：**给一个还一个字典，给一批还一批**。因此 `移动 柱子 [0 0 1]`
    与物体数组管道使用同一入口，结果形状也会保留。
    """
    obs = resolve_objects(ref)
    return shaped(ref, [work(ob) for ob in obs])


def read_objects(ref: Any) -> list:
    """读词的入口：**空表进，空表出**。

    写词遇到空表要报错（用户多半是上游断了），但读词不同 ——
    `读取顶点 找物体 "灯_*" null` 在场景里一个灯都没有时，答案是「没有点」，
    不是一句报错。其余情况与 `resolve_objects()` 一致（按名去重、保持顺序）。
    """
    if isinstance(ref, (list, tuple)) and not ref:
        return []
    return resolve_objects(ref)


def per_object(value: Any, count: int, index: int) -> Any:
    """把「一个或一批」的参数摊到第 index 个物体上（R2 广播 / R3 等长）。

    三种写法都要认：

    * `null` / 单个数字 → 每个物体都用它（广播）；
    * `[[0 1] [3 4]]` → 第几个物体用第几个（长度必须等于物体数）；
    * `物体数 == 1` → 原样给过去，不做任何拆包（老行为不变）。

    判别「逐物体」的规矩是**每个元素都是列表或 null** —— 因为 `[0 1 2]`
    对单物体来说是「三个编号」，对三个物体来说才可能是「一人一个」，
    只看长度会把它认错。
    """
    if count <= 1:
        return value
    if isinstance(value, (list, tuple)) and len(value) == count and all(
            isinstance(item, (list, tuple)) or item is None for item in value):
        return value[index]
    return value


def per_scalar(value: Any, count: int, index: int) -> Any:
    """**标量**参数摊到第 index 个物体上 —— 与 :func:`per_object` 分开是有原因的。

    `[1 2 3]` 这种"一排数"的归属只能靠参数本身的形状定：

    * 参数是标量（刀数、帧号、栈位置）→ 它**不可能**是"一个值"，
      所以长度等于物体数时就是「一人一个」；
    * 参数本身是向量（`[0 0 1]` 坐标、`[x y z]` 缩放）→ 三个数是**一个值**，
      这时绝不能再拆，否则 `关键帧位置 球们 12 [0 0 1]` 会在三个物体上
      各拿到 0、0、1。这正是 :func:`per_object` 只认「元素是列表或 null」的原因。

    所以两个函数并存：结构化参数走 `per_object`，标量参数走这里。
    """
    if count <= 1:
        return value
    if (isinstance(value, (list, tuple)) and len(value) == count
            and all(isinstance(v, (int, float, str, bool)) for v in value)):
        return value[index]
    return value


def stream_out(ref: Any, work) -> Any:
    """读词专用：`work(ob, 第几个) -> (rows, single)`，批量时**平铺**成一个流（R6）。

    读词和改词形状不一样：改词一个物体还一个字典，读词一个物体还一串记录。
    所以这里不套 `shaped()`，而是：

    * 单个物体 → 保持老形状：编号是标量就还一个字典，是表就还一串；
    * 一批物体 → 全部记录平铺成一个流，顺序 = 输入顺序。

    平铺而不是嵌套，是因为下游几乎都是 `select` / `map` / 数学词；
    每一行本来就带 `object`（物体名）字段，归属信息没丢。
    这也让 `读取顶点 灯们 null | 按编号选 …` 这种接法不需要先 flatten。
    """
    obs = read_objects(ref)
    batch = isinstance(ref, (list, tuple))
    rows: list = []
    singles: list = []
    for position, ob in enumerate(obs):
        got, single = work(ob, position)
        rows.extend(got)
        singles.append(single)
    if not batch:
        return rows[0] if (singles and singles[0]) else rows
    return rows


def mesh_of(ob):
    data = getattr(ob, "data", None)
    if data is None or not hasattr(data, "vertices"):
        raise OpError("no_mesh", name=ob.name)
    return data


def _world_xyz(ob):
    """世界坐标。刚体 / 父子关系 / 约束的结果都落在 matrix_world 上。"""
    mw = getattr(ob, "matrix_world", None)
    if mw is None:
        return ob.location
    return getattr(mw, "translation", None) or ob.location


def apply_matrix(m, v) -> list:
    """拿 4x4 矩阵变换一个点（含平移，所以是 4 维齐次那一套）。

    手算而不是 `m @ Vector(v)`：真 Blender 的 Matrix 和替身 bpy 的
    实现不一样，但两边都能按行迭代，手算对谁都成立。
    """
    if m is None:
        return [float(c) for c in v]
    rows = [list(r) for r in m]
    x, y, z = float(v[0]), float(v[1]), float(v[2])
    return [rows[i][0] * x + rows[i][1] * y + rows[i][2] * z + rows[i][3]
            for i in range(3)]


def world_inverse(ob):
    """物体世界矩阵的逆。没有矩阵（替身 bpy）时回 None，调用方按单位阵处理。"""
    mw = getattr(ob, "matrix_world", None)
    if mw is None:
        return None
    try:
        return mw.inverted()
    except Exception:  # noqa: BLE001
        return None


def remove_object(ob) -> None:
    """从场景里彻底删掉一个物体（连同它的选择集记录）。"""
    clear_selection(ob.name)
    forget_kind(ob.name)
    bpy().data.objects.remove(ob, do_unlink=True)


def numbered(template: str, index: int) -> str:
    """把名字模板里的 ### 换成序号，位数照写了几个 #。

    和 `改名` 用的是同一套规矩 —— 两处要是各写各的，
    「碎块_001」和「碎块_1」就会同时存在。
    """
    import re  # noqa: PLC0415
    pat = re.search(r"#+", str(template))
    if not pat:
        return str(template)
    num = str(index).zfill(len(pat.group(0)))
    return str(template)[:pat.start()] + num + str(template)[pat.end():]


def obj_info(ob, with_mesh: bool = True) -> dict:
    info: dict[str, Any] = {
        "name": ob.name,
        "type": getattr(ob, "type", "OBJECT"),
        "location": [round(float(v), 6) for v in ob.location],
        # 刚体解算的结果**只写进 matrix_world，不回写 location** ——
        # 只读 location 的话，物理跑完了也看不出任何变化（箱子落了地，
        # 「位置」还停在出发点）。所以额外给一个世界坐标。
        # 没有父物体、没有物理时，这俩值相同。
        "worldLocation": [round(float(v), 6) for v in _world_xyz(ob)],
        # 输入一律按**度**（各处 math.radians），读出来也必须是度，
        # 否则 `旋转 物体 (选中的 物体)\旋转` 这种往返会得到垃圾。
        "rotation": [round(math.degrees(float(v)), 6)
                     for v in getattr(ob, "rotation_euler", (0, 0, 0))],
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
    # 身上装了刚体才有这一项 —— 没装的物体不该平白多出一个空字典。
    # 「设刚体」「刚体开关」的返回值里也有同样的内容，但那是写完才拿得到；
    # 想单纯查一下现在是什么状态，只能从这里读。
    rb = getattr(ob, "rigid_body", None)
    if rb is not None:
        info["rigidBody"] = {
            "type": rb.type,
            "mass": round(float(rb.mass), 6),
            "shape": rb.collision_shape,
            "enabled": bool(getattr(rb, "enabled", True)),
            "kinematic": bool(getattr(rb, "kinematic", False)),
            "friction": round(float(getattr(rb, "friction", 0.5)), 6),
        }
    # 粒子系统在 Blender 里只是一枚 PARTICLE_SYSTEM 修改器，光看修改器表分不出
    # 「这是粒子」还是「这是一枚普通修改器」；补一个数字，`.粒子` 开没开也就能读回来。
    psys = getattr(ob, "particle_systems", None)
    if psys is not None and len(psys):
        info["particles"] = len(psys)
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


# ------------------------------------------------------- 网格数据保全
#: 网格的骨架本身，由 from_pydata 重建，不能也不该照抄。
_STRUCTURAL_ATTRS = {"position", ".edge_verts", ".corner_vert", ".corner_edge"}
#: 这两个走 polygon API 单独处理（替身 bpy 里没有 attributes 集合）。
_ATTRS_HANDLED_ELSEWHERE = {"material_index", "sharp_face"}


def _attr_field(datum) -> str:
    """属性值挂在 .value / .vector / .color 哪个字段上。"""
    for f in ("value", "vector", "color"):
        if hasattr(datum, f):
            return f
    return ""


def _face_key(face) -> tuple:
    return tuple(sorted(int(i) for i in face))


def _edge_key(a, b) -> tuple:
    a, b = int(a), int(b)
    return (a, b) if a < b else (b, a)


def _topology_same(me, verts, faces, edges=None) -> bool:
    """新旧拓扑一模一样？是的话根本不用重建网格。

    **边必须一起比。** 这里曾经只看点数和面数：于是给一个「点数、面数都没变、
    只多了一条边」的网格走快路，新边被整个忽略 —— `添加边` 静默失效，
    返回的字典还老实说 `edges: 5`，而网格里还是 4 条。

    传进来的 `edges` 通常是 `read_mesh()` 读回来的（等于现有边），那种情况
    两边集合相同，快路照走；只有真要增删边时才重建。
    """
    if len(verts) != len(me.vertices) or len(faces) != len(me.polygons):
        return False
    for p, f in zip(me.polygons, faces):
        if tuple(int(i) for i in p.vertices) != tuple(int(i) for i in f):
            return False
    if edges:
        want = {_edge_key(int(a), int(b)) for a, b in edges}
        have = {_edge_key(*e.vertices) for e in me.edges}
        if want != have:
            return False
    return True


def _snapshot_mesh(ob, me) -> dict:
    """把 clear_geometry() 会抹掉的一切先抄下来。

    `from_pydata` 只会重建点、边、面；UV、颜色属性、顶点组、尖锐边、缝合边、
    逐面材质、自定义属性、形态键 —— 一个都不会回来。所以得自己存自己恢复。
    """
    snap: dict = {
        "faces": [tuple(int(i) for i in p.vertices) for p in me.polygons],
        "smooth": [bool(getattr(p, "use_smooth", False)) for p in me.polygons],
        "mat_idx": [int(getattr(p, "material_index", 0)) for p in me.polygons],
        "edges": [_edge_key(*e.vertices) for e in me.edges],
        "nverts": len(me.vertices),
        "coords": [tuple(v.co) for v in me.vertices],
        "attrs": [], "vgroups": {}, "props": {}, "shape_keys": [],
        "vg_names": [],
    }

    # 通用属性（UV / 颜色 / 自定义属性层 / sharp_edge / uv_seam …）
    for a in list(getattr(me, "attributes", None) or ()):
        if a.name in _STRUCTURAL_ATTRS or a.name in _ATTRS_HANDLED_ELSEWHERE:
            continue
        try:
            data = list(a.data)
            fld = _attr_field(data[0]) if data else ""
            if not fld:
                continue
            vals = []
            for d in data:
                v = getattr(d, fld)
                vals.append(tuple(v) if hasattr(v, "__len__") else v)
            snap["attrs"].append({"name": a.name, "domain": a.domain,
                                  "type": a.data_type, "field": fld, "vals": vals})
        except Exception:  # noqa: BLE001 —— 单个属性抄不下来，不该连累整次写回
            continue

    # 顶点组：Blender 4.x 起组本身也挂在网格数据上，clear_geometry() 会一起抹掉。
    # 按**名字**存，别存索引 —— 重建之后索引未必还是原来那个。
    vgs = getattr(ob, "vertex_groups", None) or ()
    gname_of = {int(g.index): g.name for g in vgs}
    snap["vg_names"] = [g.name for g in vgs]
    for v in me.vertices:
        gs = [(gname_of.get(int(g.group), ""), float(g.weight))
              for g in getattr(v, "groups", ()) or ()]
        gs = [(n, w) for n, w in gs if n]
        if gs:
            snap["vgroups"][v.index] = gs

    # 网格数据块上的自定义属性
    try:
        snap["props"] = {k: me[k] for k in me.keys() if not k.startswith("_")}
    except Exception:  # noqa: BLE001
        pass

    keys = getattr(me, "shape_keys", None)
    for kb in (getattr(keys, "key_blocks", None) or ()):
        try:
            snap["shape_keys"].append({"name": kb.name, "value": float(kb.value),
                                       "co": [tuple(d.co) for d in kb.data]})
        except Exception:  # noqa: BLE001
            continue
    return snap


def _restore_mesh(ob, me, snap: dict, faces, prov: dict | None = None) -> None:
    """按索引 / 顶点元组把快照里的数据贴回新网格。

    顶点：网格内核保证原顶点索引是稳定前缀（新点一律追加），所以直接按下标对。
    面　：按「顶点集合」反查原来是哪张面 —— 没动过的面能精确对上。
    边　：按顶点对反查。
    角　：面对上了、角数也一致，就按角的先后顺序对。
    """
    nverts_old = snap["nverts"]
    nfaces_new = len(faces)
    prov = prov or {}

    # ---- 面：新下标 → 原下标
    face_src = list(prov.get("faces") or ())
    if len(face_src) != nfaces_new:
        # 内核没给来源表，退而求其次：按顶点集合反查。没动过的面能对上，
        # 整张都由新点构成的面（比如全选挤出的顶盖）对不上，只能认了。
        old_by_key: dict[tuple, int] = {}
        for i, f in enumerate(snap["faces"]):
            old_by_key.setdefault(_face_key(f), i)
        face_src = [old_by_key.get(_face_key(f), -1) for f in faces]

    # ---- 点：新下标 → 原下标
    vert_src = list(prov.get("verts") or ())
    if len(vert_src) != len(me.vertices):
        # 没有来源表时只敢认「原索引是稳定前缀」这一种情况。
        # compact() 之类会重编号，硬按下标贴会把数据贴到别的点上 ——
        # 那比丢掉还糟，所以宁可不贴。
        if snap.get("coords_stable"):
            vert_src = [i if i < nverts_old else -1
                        for i in range(len(me.vertices))]
        else:
            vert_src = [-1] * len(me.vertices)

    for j, src in enumerate(face_src):
        if src < 0 or j >= len(me.polygons):
            continue
        p = me.polygons[j]
        try:
            p.use_smooth = snap["smooth"][src]
            p.material_index = snap["mat_idx"][src]
        except Exception:  # noqa: BLE001
            pass

    # ---- 边：顶点对 → 原下标
    edge_src: dict[int, int] = {}
    old_edge_at = {k: i for i, k in enumerate(snap["edges"])}
    for i, e in enumerate(me.edges):
        src = old_edge_at.get(_edge_key(*e.vertices))
        if src is not None:
            edge_src[i] = src

    # ---- 角：新角下标 → 原角下标
    corner_src: dict[int, int] = {}
    old_loop_start: list[int] = []
    pos = 0
    for f in snap["faces"]:
        old_loop_start.append(pos)
        pos += len(f)
    for j, src in enumerate(face_src):
        if src < 0 or j >= len(me.polygons):
            continue
        old_face = snap["faces"][src]
        # 新面的顶点先翻回「原来是哪个点」再比。挤出的顶盖整张都是新点，
        # 不翻译的话永远对不上，UV 就白白丢了。
        new_face = tuple(vert_src[v] if 0 <= v < len(vert_src) else -1
                         for v in faces[j])
        if len(old_face) != len(new_face) or -1 in new_face:
            continue
        try:
            rot = old_face.index(new_face[0])
        except ValueError:
            continue
        if tuple(old_face[(rot + k) % len(old_face)]
                 for k in range(len(old_face))) != new_face:
            continue  # 不是简单旋转，角对不上就别硬贴
        start = getattr(me.polygons[j], "loop_start", None)
        if start is None:
            continue
        for k in range(len(new_face)):
            corner_src[start + k] = old_loop_start[src] + (rot + k) % len(old_face)

    index_map = {
        "POINT": lambda i: vert_src[i] if i < len(vert_src) else -1,
        "FACE": lambda i: face_src[i] if i < nfaces_new else -1,
        "EDGE": lambda i: edge_src.get(i, -1),
        "CORNER": lambda i: corner_src.get(i, -1),
    }

    # ---- 通用属性
    attrs = getattr(me, "attributes", None)
    for spec in snap["attrs"]:
        pick = index_map.get(spec["domain"])
        if pick is None or attrs is None:
            continue
        try:
            a = attrs.get(spec["name"])
            if a is None:
                a = attrs.new(name=spec["name"], type=spec["type"],
                              domain=spec["domain"])
            vals, fld = spec["vals"], spec["field"]
            for i, d in enumerate(a.data):
                src = pick(i)
                if 0 <= src < len(vals):
                    setattr(d, fld, vals[src])
        except Exception:  # noqa: BLE001
            continue

    # ---- 顶点组：组本身（4.x 起挂在网格数据上）和权重都要恢复
    vgs = getattr(ob, "vertex_groups", None)
    if vgs is not None and snap["vg_names"]:
        have = {g.name for g in vgs}
        for nm in snap["vg_names"]:
            if nm not in have:
                try:
                    vgs.new(name=nm)
                except Exception:  # noqa: BLE001
                    pass
        by_name = {g.name: g for g in vgs}
        for new_i, old_i in enumerate(vert_src):
            if old_i < 0:
                continue
            for gname, w in snap["vgroups"].get(old_i, ()):  # noqa: B007
                g = by_name.get(gname)
                if g is None:
                    continue
                try:
                    g.add([new_i], w, "REPLACE")
                except Exception:  # noqa: BLE001
                    continue

    # ---- 数据块自定义属性
    for k, v in (snap["props"] or {}).items():
        try:
            me[k] = v
        except Exception:  # noqa: BLE001
            continue

    # ---- 形态键：点数对不上的部分只能放弃，能救的前缀要救回来
    for spec in snap["shape_keys"]:
        try:
            keys = getattr(me, "shape_keys", None)
            kb = None
            if keys is not None:
                kb = keys.key_blocks.get(spec["name"])
            if kb is None:
                kb = ob.shape_key_add(name=spec["name"], from_mix=False)
                kb.value = spec["value"]
            co = spec["co"]
            for new_i, old_i in enumerate(vert_src):
                if 0 <= old_i < len(co) and new_i < len(kb.data):
                    kb.data[new_i].co = co[old_i]
        except Exception:  # noqa: BLE001
            continue


def write_mesh(ob, verts, edges, faces, keep_materials: bool = True,
               prov: dict | None = None):
    """把新几何写回物体，**尽最大努力保住网格上附着的所有数据**。

    分两条路：
    - 拓扑没变（只挪了点）：原地改坐标，什么都不会丢。
    - 拓扑变了：先把 UV / 属性 / 顶点组 / 边标记 / 逐面材质 / 自定义属性 /
      形态键抄下来，重建之后按来源映射贴回去。

    `prov` 是网格内核给出的来源表（`{"verts": [...], "faces": [...]}`，
    值为原下标，-1 表示全新元素）。没有它就只能靠「顶点元组反查」猜，
    像「全选挤出」这种新面全由新点构成的情形就猜不出来了。
    """
    me = mesh_of(ob)

    # ---- 快路：拓扑一个字都没变，碰都不要碰几何
    if _topology_same(me, verts, faces, edges):
        for v, co in zip(me.vertices, verts):
            v.co = list(co)
        me.update()
        return me

    snap = _snapshot_mesh(ob, me)
    # 没有来源表时，判断「原顶点索引是不是还指向同一个点」——
    # 坐标一致才敢按下标贴数据。
    old_co = snap["coords"]
    snap["coords_stable"] = (
        len(verts) >= len(old_co)
        and all(tuple(round(c, 6) for c in verts[i]) == tuple(round(c, 6) for c in old_co[i])
                for i in range(len(old_co))))
    mats = [m for m in me.materials] if keep_materials else []

    # 原来这里是 `if faces: edges = []` —— 有面就把松散边全扔了。
    # 顶点索引是稳定前缀时，原网格里那些不属于任何新面的边要留下来。
    edges = [tuple(int(i) for i in e) for e in edges]
    if faces and not edges and len(verts) >= snap["nverts"]:
        covered = set()
        for f in faces:
            n = len(f)
            for i in range(n):
                covered.add(_edge_key(f[i], f[(i + 1) % n]))
        edges = [e for e in snap["edges"]
                 if e not in covered and e[0] < len(verts) and e[1] < len(verts)]

    me.clear_geometry()
    me.from_pydata([list(v) for v in verts], edges, [tuple(f) for f in faces])
    me.update(calc_edges=True)

    if keep_materials:
        for m in mats:
            if m is not None and m.name not in [x.name for x in me.materials if x]:
                me.materials.append(m)
    _restore_mesh(ob, me, snap, faces, prov)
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
# 「物体模式」下安全地做点 / 边 / 面编辑，不依赖 Blender 的编辑模式上下文。
_SELECTION: dict[str, dict[str, list[int]]] = {}


def selection_for(name: str) -> dict[str, list[int]]:
    return _SELECTION.setdefault(name, {
        "verts": [], "edges": [], "faces": [], "elements": [],
    })


def set_selection(name: str, kind: str, indices: Iterable[int]) -> list[int]:
    sel = selection_for(name)
    sel[kind] = sorted(set(int(i) for i in indices))
    _LAST_KIND[name] = kind          # 记住刚才挑的是点、边还是面
    return sel[kind]


_LAST_KIND: dict[str, str] = {}


def last_kind(name: str, default: str = "faces") -> str:
    """最近一次选择用的元素类型。

    记住最近一次的网格层级，供「当前选区」和层级转换等读取操作复用。
    """
    return _LAST_KIND.get(name, default)


def get_selection(ob, kind: str, required: bool = True) -> list[int]:
    """读取插件为脚本操作保存的选择集。"""
    sel = selection_for(ob.name).get(kind) or []
    if not sel and required:
        raise OpError("no_selection", name=ob.name)
    return list(sel)


def read_selection(ob, kind: str, required: bool = True) -> list[int]:
    """读取 Blender 当前网格选择；编辑模式优先从 BMesh 取实时选择。

    `get_selection` 是 Arturo 修改操作自己的选择缓存；用户在 Blender 编辑模式
    里手选组件时不会更新这份缓存。因此只读查询必须看 Blender 本身的 `.select`
    标志，才能返回 UI 当前选中的编号。替身 bpy 或不支持该接口时回退到缓存。
    """
    selected = None
    collections = {
        "verts": "vertices",
        "edges": "edges",
        "faces": "polygons",
    }
    collection_name = collections.get(kind)
    if collection_name is not None:
        try:
            me = mesh_of(ob)
            if getattr(ob, "mode", "") == "EDIT":
                import bmesh  # noqa: PLC0415
                bm = bmesh.from_edit_mesh(me)
                sequence = {"verts": bm.verts, "edges": bm.edges,
                            "faces": bm.faces}[kind]
                sequence.ensure_lookup_table()
                sequence.index_update()
                selected = [int(item.index) for item in sequence if item.select]
            else:
                coll = getattr(me, collection_name, None)
                if coll is not None:
                    selected = [i for i, item in enumerate(coll)
                                if bool(getattr(item, "select", False))]
        except Exception:  # noqa: BLE001 — 非网格物体或替身 API 不完整
            selected = None

    if selected is None:
        selected = get_selection(ob, kind, required=False)
    if not selected and required:
        raise OpError("no_selection", name=ob.name)
    return list(selected)


def forget_kind(name: str) -> None:
    _LAST_KIND.pop(name, None)


def clear_selection(name: str) -> None:
    _SELECTION.pop(name, None)
    forget_kind(name)


def sync_selection_flags(ob) -> None:
    """把插件侧选择集同步到 mesh 元素的 .select 标志（在 Blender 里可见）。"""
    try:
        me = mesh_of(ob)
    except OpError:
        return
    sel = selection_for(ob.name)
    verts, edges, faces = read_mesh(ob)
    vsel = set(sel.get("verts") or [])
    esel = set(sel.get("edges") or [])
    fsel = set(sel.get("faces") or [])
    elements = mesh_elements(verts, edges, faces) if sel.get("elements") else []
    for element_index in sel.get("elements") or []:
        if 0 <= element_index < len(elements):
            element = elements[element_index]
            vsel.update(element["verts"])
            esel.update(element["edges"])
            fsel.update(element["faces"])
    for coll, chosen in ((getattr(me, "vertices", []), vsel),
                         (getattr(me, "edges", []), esel),
                         (getattr(me, "polygons", []), fsel)):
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


def lookup(table: dict, value, field: str) -> str:
    """枚举容错：中文名、英文名、大小写、空格下划线都认。

    用户写 "刚体约束" / "rigid body" / "RIGID_BODY" 都该成立，
    不该因为一个下划线就报错。
    """
    key = str(value).strip().lower().replace(" ", "").replace("_", "")
    got = table.get(str(value).strip()) or table.get(key)
    if got:
        return got
    canon = str(value).strip().upper().replace(" ", "_")
    if canon in set(table.values()):
        return canon
    raise OpError("blender_error", detail=f"不认识的{field}：{value}")


def clamp_index(i: int, count: int) -> int:
    if i < 0:
        i += count
    if not (0 <= i < count):
        raise OpError("bad_index", index=i, count=count)
    return i


def vec3_rows(value: Any, *, op_id: str = "", param: str = "location") -> list:
    """`[x y z]` 或 `[[x y z] …]` → 位置表（每行都已粘好游离负号）。

    为什么要有它：`location` 这类参数升级成 `any` 之后就不再经过词层的
    `vec3` 转换，而 Arturo 的 `[0 0 -1]` 是**四个记号**（负号是单独的）。
    不收这一层，`[4 -4 6]` 会原样变成 `[4, '-', 4, 6]` 砸到 Blender 脸上。
    """
    value = fuse_signs(value)
    if value is None:
        return [None]

    def row_of(item):
        item = fuse_signs(item)
        if (not isinstance(item, (list, tuple)) or len(item) != 3
                or not all(isinstance(c, (int, float)) and not isinstance(c, bool)
                           for c in item)):
            raise OpError("bad_type", op=op_id or "?", param=param,
                          expect="三维坐标 [x y z]", got=str(item))
        return tuple(float(c) for c in item)

    if (isinstance(value, (list, tuple)) and len(value) == 3
            and all(isinstance(c, (int, float)) and not isinstance(c, bool)
                    for c in value)):
        return [row_of(value)]
    if not isinstance(value, (list, tuple)):
        raise OpError("bad_type", op=op_id or "?", param=param,
                      expect="三维坐标 [x y z] 或一批坐标", got=str(value))
    if not value:
        raise OpError("bad_type", op=op_id or "?", param=param,
                      expect="三维坐标 [x y z] 或一批坐标", got="空表")
    return [row_of(item) for item in value]


def vec3(v: Sequence[float] | None, default=(0.0, 0.0, 0.0)) -> tuple:
    if v is None:
        return tuple(default)
    return (float(v[0]), float(v[1]), float(v[2]))


# --------------------------------------------------------- 单个 or 一批
def indices(value, count: int) -> tuple[list[int], bool]:
    """把「一个编号」或「一串编号」统一成下标表。

    返回 `(下标表, 是不是单个)`。第二个值决定返回形状 ——
    传一个编号就回一个字典，传一串就回一串字典，调用方不用自己分支。

    为什么要有这个：改 1000 个顶点如果写成 1000 次调用，就是 1000 次
    整网格读写（`write_mesh` 每次都要重建拓扑并搬运 UV / 顶点组 / 材质）。
    一次调用传一串，只重建一次 —— 这是数量级的差别，不是省几行代码。

    `null` 表示「全部」，省得为了改所有点先去数一遍有多少个。
    """
    if value is None:
        return list(range(count)), False
    if isinstance(value, bool):  # bool 是 int 的子类，必须先判
        raise OpError("bad_index", index=str(value), count=count)
    if isinstance(value, (int, float)):
        return [clamp_index(int(value), count)], True
    if isinstance(value, dict):
        # 读取类的词返回的字典里带 index，允许直接回传
        if "index" in value:
            return [clamp_index(int(value["index"]), count)], True
        raise OpError("bad_index", index="字典里没有 index", count=count)
    try:
        items = list(value)
    except TypeError:
        raise OpError("bad_index", index=str(value), count=count) from None
    out = []
    for it in items:
        if isinstance(it, dict) and "index" in it:
            it = it["index"]
        out.append(clamp_index(int(it), count))
    return out, False


def shape_result(rows: list, single: bool):
    """单个就脱掉外层列表，一批就原样给。"""
    if single:
        return rows[0] if rows else None
    return rows

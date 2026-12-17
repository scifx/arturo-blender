"""材质 (Materials)。

默认走 Principled BSDF 节点；节点不可用时退回 ``diffuse_color``，
保证在任何渲染器/版本下脚本都不会崩。
"""

from __future__ import annotations

from ..core.registry import A, O, OpError, op
from . import _bl

BSDF_INPUTS = {
    "color": "Base Color",
    "metallic": "Metallic",
    "roughness": "Roughness",
    "ior": "IOR",
    "alpha": "Alpha",
    "emission": "Emission Color",
    "emissionStrength": "Emission Strength",
}

_PROPS_NO_COLOR = (
    O("metallic", "number", None, "金属度 0-1"),
    O("roughness", "number", None, "粗糙度 0-1"),
    O("alpha", "number", None, "不透明度 0-1"),
    O("ior", "number", None, "折射率"),
    O("emission", "color", None, "自发光颜色"),
    O("emissionStrength", "number", None, "自发光强度"),
)

_PROPS = (
    O("color", "color", None, "基础色 [r g b] 或 \"#RRGGBB\""),
    O("metallic", "number", None, "金属度 0-1"),
    O("roughness", "number", None, "粗糙度 0-1"),
    O("alpha", "number", None, "不透明度 0-1"),
    O("ior", "number", None, "折射率"),
    O("emission", "color", None, "自发光颜色"),
    O("emissionStrength", "number", None, "自发光强度"),
)


def _bsdf(mat):
    tree = getattr(mat, "node_tree", None)
    if tree is None:
        return None
    for node in tree.nodes:
        if getattr(node, "type", "") == "BSDF_PRINCIPLED" or \
                getattr(node, "name", "") == "Principled BSDF":
            return node
    return None


def _set_props(mat, props: dict) -> list[str]:
    changed = []
    node = _bsdf(mat)
    for key, value in props.items():
        if value is None:
            continue
        changed.append(key)
        socket = BSDF_INPUTS.get(key)
        done = False
        if node is not None and socket:
            try:
                node.inputs[socket].default_value = value
                done = True
            except Exception:  # noqa: BLE001
                done = False
        if not done:  # 退路：直接写材质属性
            fallback = {"color": "diffuse_color", "metallic": "metallic",
                        "roughness": "roughness"}.get(key)
            if fallback and hasattr(mat, fallback):
                setattr(mat, fallback, value)
    return changed


def _info(mat) -> dict:
    node = _bsdf(mat)
    out = {"name": mat.name, "nodes": node is not None}
    if node is not None:
        try:
            out["color"] = [round(float(c), 4)
                            for c in node.inputs["Base Color"].default_value]
            out["metallic"] = round(float(node.inputs["Metallic"].default_value), 4)
            out["roughness"] = round(float(node.inputs["Roughness"].default_value), 4)
        except Exception:  # noqa: BLE001
            pass
    return out


def _create_or_reuse(name, props):
    b = _bl.bpy()
    mat = b.data.materials.get(name)
    if mat is None:
        mat = b.data.materials.new(name)
        try:
            mat.use_nodes = True
        except Exception:  # noqa: BLE001
            pass
    _set_props(mat, props)
    return mat


def _assign(ob, mat, faces=None, selected=False):
    me = _bl.mesh_of(ob)
    names = [m.name for m in me.materials if m]
    if mat.name in names:
        slot = names.index(mat.name)
    else:
        me.materials.append(mat)
        slot = len(me.materials) - 1
    target = list(faces or [])
    if selected:
        target = _bl.get_selection(ob, "faces")
    if target:
        for i in target:
            idx = _bl.clamp_index(int(i), len(me.polygons))
            me.polygons[idx].material_index = slot
    else:
        for p in me.polygons:
            p.material_index = slot
    return slot, len(target) if target else len(me.polygons)


@op("material.paint",
    args=(A("objects", "objects", "一个或一批物体"),
          A("color", "color", '颜色："#C0392B" 或 [r g b]')),
    opts=(O("name", "string", None, "材质名字，省略就按颜色自动起"),
          O("roughness", "number", None, "粗糙度 0-1"),
          O("metallic", "number", None, "金属度 0-1"),
          O("selected", "bool", False, "只涂当前选中的面")),
    returns="any", doc="给一个或一批物体上色：建材质并涂上，一步到位",
    examples=('上色 柱子 "#C0392B"',
              '上色.粗糙度:0.2.选中面 柱子 [0.95 0.78 0.26]',
              '找物体 "翼_*" | 上色.粗糙度:0.2 "#C0392B"'))
def material_paint(objects, color, name=None, roughness=None, metallic=None,
                   selected=False):
    # 允许「有意为空」的数组透传；但数组里写错了物体名仍要报错。
    if isinstance(objects, (list, tuple)) and not objects:
        return _bl.shaped(objects, [])
    obs = _bl.resolve_objects(objects)
    if not name:
        rgb = color if isinstance(color, (list, tuple)) else (0.8, 0.8, 0.8, 1.0)
        name = "色-" + "".join(f"{int(round(float(c) * 255)):02X}" for c in rgb[:3])
    props = {"color": color}
    if roughness is not None:
        props["roughness"] = roughness
    if metallic is not None:
        props["metallic"] = metallic
    mat = _create_or_reuse(name, props)
    out = []
    for ob in obs:
        _assign(ob, mat, selected=selected)
        out.append(dict(_bl.obj_info(ob), material=mat.name))
    return _bl.shaped(objects, out)


@op("material.create", args=(A("name", "string", "材质名称"),
                             A("color", "color", '颜色："#C0392B" 或 [r g b]')),
    opts=_PROPS_NO_COLOR,
    returns="dict", doc="新建材质（同名已存在就直接复用）",
    examples=('创建材质 "红陶" "#C0392B"',))
def material_create(name, color=None, **props):
    props["color"] = color
    return _info(_create_or_reuse(name, props))


@op("material.set", args=(A("name", "string", "材质名称"),
                          A("color", "color", "新颜色，不改就写 null", nullable=True)),
    opts=_PROPS_NO_COLOR, returns="dict", doc="修改已有材质")
def material_set(name, color=None, **props):
    mat = _bl.bpy().data.materials.get(name)
    if mat is None:
        raise OpError("no_material", name=name)
    if color is not None:
        props["color"] = color
    changed = _set_props(mat, props)
    return _info(mat) | {"changed": changed}


@op("material.assign",
    args=(A("objects", "objects", "物体，一个或一批"),
          A("material", "string", "材质名称")),
    opts=(O("faces", "block", None, "只给这些面编号上材质；一批物体时可以逐个给"),
          O("selected", "bool", False, "只给当前选中的面上材质")),
    returns="any", doc="把已有材质指定给物体",
    examples=('指定材质 柱子 "红陶"',
              '指定材质 (找物体 "柱_*") "红陶"'))
def material_assign(objects, material, faces=None, selected=False):
    """一个材质、一批物体：材质先查一次（R8），再逐物体上。"""
    mat = _bl.bpy().data.materials.get(material)
    if mat is None:
        raise OpError("no_material", name=material)
    obs = _bl.resolve_objects(objects)
    n = len(obs)
    rows = [_bl.per_object(faces, n, i) for i in range(n)]

    def one(ob, row):
        _assign(ob, mat, row, selected)
        return dict(_bl.obj_info(ob), material=mat.name)

    return _bl.shaped(objects, [one(ob, row) for ob, row in zip(obs, rows)])


@op("material.list", args=(), opts=(), returns="block", doc="列出文件里的全部材质")
def material_list():
    return [_info(m) for m in _bl.bpy().data.materials]


@op("material.remove", args=(A("name", "string", "材质名称"),), opts=(),
    returns="dict", doc="删除一个材质")
def material_remove(name):
    b = _bl.bpy()
    mat = b.data.materials.get(name)
    if mat is None:
        raise OpError("no_material", name=name)
    b.data.materials.remove(mat)
    return {"removed": name}

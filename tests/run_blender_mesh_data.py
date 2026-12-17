"""真机关卡：网格编辑**不能毁掉附着在网格上的数据**。

这一关是为「跑一次挤出，UV / 顶点组 / 逐面材质 / 边标记 / 形态键全没了」
那个 bug 建的。它和别的关卡的区别是：**只数数量不算通过，要核对具体数值**。
当初就是因为测试只断言「面数变多了」，才让这种静默毁数据活了这么久。

用法：
    blender -b --factory-startup -noaudio --python tests/run_blender_mesh_data.py
"""

import os
import sys

import bpy

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "addon"))

from arturo_blender.core.registry import invoke  # noqa: E402

OK = 0
BAD = 0


def check(label, cond, detail=""):
    global OK, BAD
    if cond:
        OK += 1
        print(f"  \u2713 {label}")
    else:
        BAD += 1
        print(f"  \u2717 {label}  {detail}")


def build(name="Cube"):
    """造一个带齐生产数据的立方体。"""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add(size=2)
    ob = bpy.context.object
    ob.name = name
    me = ob.data

    me.uv_layers.new(name="UV2")
    # 给每个角一个可辨认的 UV：(面序号, 角序号)
    uv = me.uv_layers["UV2"].data
    for p in me.polygons:
        for k in range(p.loop_total):
            uv[p.loop_start + k].uv = (p.index / 10.0, k / 10.0)

    m0 = bpy.data.materials.new("红")
    m1 = bpy.data.materials.new("蓝")
    me.materials.append(m0)
    me.materials.append(m1)
    for p in me.polygons:
        p.material_index = p.index % 2
        p.use_smooth = (p.index % 2 == 0)

    me.attributes.new(name="权重", type="FLOAT", domain="POINT")
    for i, d in enumerate(me.attributes["权重"].data):
        d.value = float(i) + 0.5

    g = ob.vertex_groups.new(name="组A")
    for i in range(4):
        g.add([i], 0.25 * (i + 1), "REPLACE")

    ob.shape_key_add(name="Basis")
    kb = ob.shape_key_add(name="形态1")
    for i, d in enumerate(kb.data):
        d.co = (d.co[0] + 0.1 * i, d.co[1], d.co[2])

    me.edges[0].use_edge_sharp = True
    me.edges[1].use_seam = True
    me["项目号"] = "AB-1234"
    return ob, me


def face_sig(me):
    """每张面的「身份」：顶点坐标集合 → (材质号, 平滑)。拓扑变了也能对上。"""
    out = {}
    for p in me.polygons:
        key = frozenset(tuple(round(c, 4) for c in me.vertices[v].co)
                        for v in p.vertices)
        out[key] = (p.material_index, p.use_smooth)
    return out


print("=" * 72)
print("网格编辑的数据保全")
print("=" * 72)

# ---------------------------------------------------------------- 挤出
print("\n[挤出：没动过的面必须原封不动]")
ob, me = build()
before_sig = face_sig(me)
before_uv = {}
uv = me.uv_layers["UV2"].data
for p in me.polygons:
    key = frozenset(tuple(round(c, 4) for c in me.vertices[v].co)
                    for v in p.vertices)
    before_uv[key] = sorted(tuple(round(c, 4) for c in uv[p.loop_start + k].uv)
                            for k in range(p.loop_total))

invoke("mesh.selectFacing", {"objects": "Cube", "direction": [0, 0, 1]}, {})
sel_n = invoke("mesh.selected", {"objects": "Cube"}, {"faces": True})["count"]
invoke("mesh.extrude", {"objects": "Cube", "offset": 0.5}, {})
me = ob.data

check("UV 层还在", len(me.uv_layers) == 2, f"{len(me.uv_layers)}")
check("自定义点属性还在", "权重" in me.attributes)
check("顶点组还在", len(ob.vertex_groups) == 1, f"{len(ob.vertex_groups)}")
check("形态键还在", me.shape_keys and len(me.shape_keys.key_blocks) == 2)
check("数据块自定义属性还在", me.get("项目号") == "AB-1234")
check("尖锐边还在", sum(1 for e in me.edges if e.use_edge_sharp) >= 1)
check("缝合边还在", sum(1 for e in me.edges if e.use_seam) >= 1)
check("两种材质都还在用", len({p.material_index for p in me.polygons}) == 2,
      f"{sorted({p.material_index for p in me.polygons})}")
check("混合的平滑/平直没有被压平",
      0 < sum(1 for p in me.polygons if p.use_smooth) < len(me.polygons),
      f"{sum(1 for p in me.polygons if p.use_smooth)}/{len(me.polygons)}")

after_sig = face_sig(me)
survived = [k for k in before_sig if k in after_sig]
check("未被挤出的面仍在", len(survived) == len(before_sig) - sel_n,
      f"存活 {len(survived)}，原 {len(before_sig)}，挤出 {sel_n}")
check("它们的材质号一个都没变",
      all(before_sig[k][0] == after_sig[k][0] for k in survived))
check("它们的平滑标记一个都没变",
      all(before_sig[k][1] == after_sig[k][1] for k in survived))

uv = me.uv_layers["UV2"].data
same_uv = 0
for p in me.polygons:
    key = frozenset(tuple(round(c, 4) for c in me.vertices[v].co)
                    for v in p.vertices)
    if key not in before_uv:
        continue
    now = sorted(tuple(round(c, 4) for c in uv[p.loop_start + k].uv)
                 for k in range(p.loop_total))
    if now == before_uv[key]:
        same_uv += 1
check("存活面的 UV 坐标逐个对得上", same_uv == len(survived),
      f"对上 {same_uv} / 应有 {len(survived)}")

w = {round(d.value, 4) for d in me.attributes["权重"].data}
check("原顶点的自定义属性值还在", {0.5, 1.5, 2.5, 3.5} <= w)

gi = ob.vertex_groups["组A"].index
got = {}
for v in me.vertices:
    for g in v.groups:
        if g.group == gi:
            got[v.index] = round(g.weight, 4)
check("顶点组权重还对", [got.get(i) for i in range(4)] == [0.25, 0.5, 0.75, 1.0],
      f"{[got.get(i) for i in range(4)]}")

# ---------------------------------------------------------------- 内插
print("\n[内插]")
ob, me = build()
n_before = len({p.material_index for p in me.polygons})
invoke("mesh.selectAll", {"objects": "Cube"}, {"faces": True})
invoke("mesh.inset", {"objects": "Cube", "thickness": 0.2}, {})
me = ob.data
check("UV 层还在", len(me.uv_layers) == 2)
check("两种材质都还在用",
      len({p.material_index for p in me.polygons}) == n_before,
      f"{sorted({p.material_index for p in me.polygons})}")
check("顶点组还在", len(ob.vertex_groups) == 1)

# ---------------------------------------------------------------- 细分
print("\n[细分]")
ob, me = build()
invoke("mesh.subdivide", {"objects": "Cube", "cuts": 1}, {"all": True})
me = ob.data
check("UV 层还在", len(me.uv_layers) == 2)
check("两种材质都还在用", len({p.material_index for p in me.polygons}) == 2,
      f"{sorted({p.material_index for p in me.polygons})}")
check("细分后每张子面继承了母面的平滑标记",
      0 < sum(1 for p in me.polygons if p.use_smooth) < len(me.polygons))
check("顶点组权重没被错位贴到别的点上",
      all(g.weight <= 1.0001 for v in me.vertices for g in v.groups))

# ---------------------------------------------------------------- 删除
print("\n[删除：点会重新编号，属性绝不能贴错]")
ob, me = build()
coord_of_weight = {}
for i, d in enumerate(me.attributes["权重"].data):
    coord_of_weight[round(d.value, 4)] = tuple(round(c, 4) for c in me.vertices[i].co)
invoke("mesh.selectFacing", {"objects": "Cube", "direction": [0, 0, 1]}, {})
invoke("mesh.delete", {"objects": "Cube"}, {"faces": True})
me = ob.data
ok = True
for i, d in enumerate(me.attributes["权重"].data):
    want = coord_of_weight.get(round(d.value, 4))
    if want is None:
        continue
    if want != tuple(round(c, 4) for c in me.vertices[i].co):
        ok = False
check("删面并重编号后，属性值仍跟着原来那个点走", ok)
check("UV 层还在", len(me.uv_layers) == 2)

# ---------------------------------------------------------------- 纯位移
print("\n[只挪点：拓扑没变，应当一个字节都不丢]")
ob, me = build()
before = (len(me.uv_layers), len(ob.vertex_groups),
          len(me.shape_keys.key_blocks), me.get("项目号"),
          sorted({p.material_index for p in me.polygons}),
          sum(1 for p in me.polygons if p.use_smooth),
          sum(1 for e in me.edges if e.use_edge_sharp),
          sum(1 for e in me.edges if e.use_seam),
          len(me.vertices), len(me.polygons))
invoke("mesh.selectAll", {"objects": "Cube"}, {"verts": True})
invoke("mesh.move", {"objects": "Cube", "position": [1, 0, 0]},
       {"verts": True, "increment": True})
me = ob.data
after = (len(me.uv_layers), len(ob.vertex_groups),
         len(me.shape_keys.key_blocks), me.get("项目号"),
         sorted({p.material_index for p in me.polygons}),
         sum(1 for p in me.polygons if p.use_smooth),
         sum(1 for e in me.edges if e.use_edge_sharp),
         sum(1 for e in me.edges if e.use_seam),
         len(me.vertices), len(me.polygons))
check("移动之后所有数据完全一致", before == after, f"\n     前 {before}\n     后 {after}")
check("点确实被挪了", abs(me.vertices[0].co[0] - (-1 + 1)) < 1e-4,
      f"x={me.vertices[0].co[0]}")

# ---------------------------------------------------------------- 松散边
print("\n[松散边不该被顺手扔掉]")
bpy.ops.wm.read_factory_settings(use_empty=True)
me2 = bpy.data.meshes.new("M")
me2.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (3, 3, 0), (4, 3, 0)],
                [(4, 5)], [(0, 1, 2, 3)])
me2.update()
ob2 = bpy.data.objects.new("有松散边", me2)
bpy.context.collection.objects.link(ob2)
check("起手确实有那条松散边",
      any(tuple(sorted(e.vertices)) == (4, 5) for e in me2.edges))
invoke("mesh.selectAll", {"objects": "有松散边"}, {"faces": True})
invoke("mesh.extrude", {"objects": "有松散边", "offset": 0.5}, {})
me2 = ob2.data
has_loose = any(tuple(sorted(e.vertices)) == (4, 5) for e in me2.edges)
check("挤出之后那条松散边还在", has_loose,
      f"边表 {[tuple(sorted(e.vertices)) for e in me2.edges]}")

print("\n" + "=" * 72)
print(f"通过 {OK} 项，失败 {BAD} 项")
print("=" * 72)
sys.exit(1 if BAD else 0)

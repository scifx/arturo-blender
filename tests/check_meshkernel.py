#!/usr/bin/env python3
"""网格内核的纯几何单测 —— 不需要 Blender，也不需要替身 bpy。

`core/meshkernel.py` 是一堆纯函数：进去 (点, 面)，出来 (点, 面)。
这一层的 bug 到了 Blender 里只会表现成「形状怪怪的」，很难定位，
所以在这里用能手算的例子钉死：**立方体被 z=0 切开应该是 12 点 10 面**，
切完每条边仍然恰好被 2 个面用（闭合没破）。

用法::

    python3 tests/check_meshkernel.py
"""

from __future__ import annotations

import os
import sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "addon"))

from arturo_blender.core import meshkernel as mk  # noqa: E402

OK: list[str] = []
BAD: list[str] = []


def check(label: str, cond: bool, detail: str = "") -> None:
    (OK if cond else BAD).append(label)
    mark = "  ✓" if cond else "  ✗"
    print(f"{mark} {label}" + (f"  —— {detail}" if detail and not cond else ""))


def closed(faces) -> list:
    """返回「用了不止 2 次或只用 1 次」的边 —— 空表示网格是闭合的。"""
    cnt = Counter(tuple(sorted((f[i], f[(i + 1) % len(f)])))
                  for f in faces for i in range(len(f)))
    return [e for e, n in cnt.items() if n != 2]


def main() -> int:  # noqa: PLR0915
    print("=" * 72)
    print("网格内核 · 纯几何")
    print("=" * 72)

    # --------------------------------------------------------- edge ring
    print("\n[环切 edge ring]")
    grid_faces = [(0, 1, 4, 3), (1, 2, 5, 4),
                  (3, 4, 7, 6), (4, 5, 8, 7)]
    grid_edges = mk.derive_edges(grid_faces)
    seed = grid_edges.index((0, 3))
    ring = mk.edge_ring(grid_edges, grid_faces, seed)
    ring_keys = {grid_edges[i] for i in ring}
    check("2×2 四边面网格：种子边沿对边走满 3 条", len(ring) == 3,
          str(ring_keys))
    check("边环结果按边编号稳定排序", ring == sorted(ring))

    cv, _ce, cf = mk.cube(2.0)
    cube_edges = mk.derive_edges(cf)
    vertical = next(i for i, e in enumerate(cube_edges)
                    if abs(cv[e[0]][0] - cv[e[1]][0]) < 1e-9
                    and abs(cv[e[0]][1] - cv[e[1]][1]) < 1e-9
                    and abs(cv[e[0]][2] - cv[e[1]][2]) > 1e-9)
    cube_ring = mk.edge_ring(cube_edges, cf, vertical)
    check("立方体侧面的竖种子边绕四张侧面闭合一圈", len(cube_ring) == 4,
          str(len(cube_ring)))
    try:
        mk.edge_ring([(0, 1), (1, 2), (0, 2)], [(0, 1, 2)], 0)
        triangle_rejected = False
    except ValueError:
        triangle_rejected = True
    check("只有三角面的种子边拒绝冒充环切", triangle_rejected)

    # ---------------------------------------------------------- bisect
    print("\n[切割 bisect]")
    v, _e, f = mk.cube(2.0)
    v2, f2, n = mk.bisect([list(x) for x in v], list(f), [0, 0, 0], [0, 0, 1])
    check("水平切立方体：4 个侧面被切", n == 4, f"n={n}")
    # 8 个角 + 4 条竖边各生 1 个交点。相邻侧面共用竖边上的点，
    # 所以是 12 不是 16 —— crossing() 按边缓存就是为了这个。
    check("点 8 → 12（4 条竖边各 1 个交点，相邻面共用）",
          len(v2) == 12, str(len(v2)))
    check("面 6 → 10（4 个侧面各切成 2，上下不动）", len(f2) == 10, str(len(f2)))
    check("交点都落在切平面上", all(abs(p[2]) < 1e-9 for p in v2[8:]))
    check("切完仍然闭合", not closed(f2), str(closed(f2)))
    check("上下各 5 个面",
          sum(1 for fc in f2 if all(v2[i][2] >= -1e-9 for i in fc)) == 5)

    v3, f3, n3 = mk.bisect([list(x) for x in v], list(f), [0, 0, 0], [1, 1, 1])
    check("斜着切也成立", n3 > 0 and len(f3) > 6, f"n={n3} 面={len(f3)}")
    check("斜切后仍然闭合", not closed(f3), str(closed(f3)))

    v4, f4, n4 = mk.bisect([list(x) for x in v], list(f), [0, 0, 99], [0, 0, 1])
    check("平面没碰到网格就什么都不做",
          n4 == 0 and len(v4) == 8 and len(f4) == 6)

    v5, f5, n5 = mk.bisect([list(x) for x in v], list(f), [0, 0, 0], [0, 0, 0])
    check("法线给了零向量就原样返回", n5 == 0 and len(f5) == 6)

    prov: dict = {}
    mk.bisect([list(x) for x in v], list(f), [0, 0, 0], [0, 0, 1], prov=prov)
    check("prov 的面来源数和新面数一致", len(prov["faces"]) == 10)
    check("prov 里新点标成 -1", prov["verts"][8:] == [-1] * 4)

    # ------------------------------------------------------ join / split
    print("\n[合并 join / 连通岛 mesh_elements]")
    av, _ae, af = mk.cube(1.0)
    bv, _be, bf = mk.cube(1.0)
    bv = [[p[0] + 5, p[1], p[2]] for p in bv]
    jv, jf = mk.join_meshes([(av, af), (bv, bf)])
    check("点 8+8=16", len(jv) == 16)
    check("面 6+6=12", len(jf) == 12)
    check("第二块的面下标整体平移过了", min(min(x) for x in jf[6:]) >= 8)
    check("合完两块都还是闭合的", not closed(jf), str(closed(jf)))

    # 「分离元素」已经改成走 Blender 原生 separate，内核里不再自带拆分的循环；
    # 这里验的是选择层真正在用的那份连通块计算，合并后必须还是两座岛。
    isl = mk.mesh_elements(jv, [], jf)
    check("拆回 2 座岛", len(isl) == 2, str(len(isl)))
    check("每座 8 个点", all(len(p["verts"]) == 8 for p in isl), str(isl))
    check("第二座在 x=5 那边",
          abs(sum(jv[i][0] for i in isl[1]["verts"]) / 8 - 5) < 1e-6)
    check("连通的网格拆不开（还是 1 座）",
          len(mk.mesh_elements(av, [], af)) == 1)

    # ---------------------------------------------------------- smooth
    print("\n[网格平滑 smooth]")
    sv, _se, sf = mk.uv_sphere(1.0, 12, 8)
    sv = [list(p) for p in sv]
    sv[0] = [q * 3 for q in sv[0]]            # 戳出一根刺
    before = max(mk.length(p) for p in sv)
    moved = mk.smooth_verts(sv, sf, None, 3, 0.5)
    after = max(mk.length(p) for p in sv)
    check("把刺磨平了", after < before * 0.8, f"{before:.3f} → {after:.3f}")
    check("点数一个没变", len(sv) == len(mk.uv_sphere(1.0, 12, 8)[0]))
    check("报告挪了多少个点", moved == len(sv))

    sv2 = [list(p) for p in mk.uv_sphere(1.0, 12, 8)[0]]
    sv2[0] = [q * 3 for q in sv2[0]]
    mk.smooth_verts(sv2, sf, [5, 6, 7], 3, 0.5)
    check("选区外的点一动不动", abs(mk.length(sv2[0]) - 3.0) < 1e-9,
          f"{mk.length(sv2[0]):.4f}")
    sv3 = [list(p) for p in mk.uv_sphere(1.0, 12, 8)[0]]
    mk.smooth_verts(sv3, sf, None, 1, 0.0)
    check("强度 0 就是不动",
          all(abs(mk.length(a) - mk.length(b)) < 1e-12
              for a, b in zip(sv3, mk.uv_sphere(1.0, 12, 8)[0])))

    # ----------------------------------------------------- unsubdivide
    print("\n[反细分 unsubdivide]")
    gv, _ge, gf = mk.grid(4.0, 8, 8)
    avg = mk.average_edge_length(gv, gf)
    check("平均边长算得出来", avg > 0, str(avg))
    uv, uf, removed = mk.unsubdivide([list(p) for p in gv], list(gf), avg * 2)
    check("点变少", len(uv) < len(gv), f"{len(gv)} → {len(uv)}")
    check("面变少", len(uf) < len(gf), f"{len(gf)} → {len(uf)}")
    check("removed 和点数对得上", removed == len(gv) - len(uv))
    check("没留下退化面", all(len(set(x)) >= 3 for x in uf))
    check("格子极小就什么都不并",
          mk.unsubdivide([list(p) for p in gv], list(gf), 1e-7)[2] == 0)
    # 格子给到比模型还大：分格用的是 floor(x/cell)，坐标有正有负就会落在
    # 0 和 -1 两格上，所以塌到 4 个点 1 个面而不是彻底消失。这是分格的
    # 边界效应，不是 bug —— 钉住它，免得以后「优化」成静默吃掉整个网格。
    bigv, bigf, _ = mk.unsubdivide([list(p) for p in gv], list(gf), 1e6)
    check("格子比模型还大就塌到个位数", len(bigv) <= 8 and len(bigf) <= 2,
          f"{len(bigv)} 点 {len(bigf)} 面")

    # ------------------------------------------- 断开 / 边界 / 封口
    print("\n[断开 rip / 边界 / 封口]")
    rv, _re, rf = mk.cube(2.0)
    redges = mk.derive_edges(rf)

    # 面层级：一块面从立方体上断开 —— 点 +4、面不变、两座岛
    nv, ne, nf, changed, split, islands = mk.rip(rv, redges, rf, "faces", [0])
    check("断开一个面：面数不变（只是不再共享点）", len(nf) == 6, str(len(nf)))
    check("断开一个面：多出 4 个坐标重合的点", split == 4 and len(nv) == 12,
          f"split={split} 点={len(nv)}")
    check("断开一个面：分成了 2 座岛", islands == 2, str(islands))
    check("断开一个面：断下来的是选中的那张", changed == [0], str(changed))
    check("断开处两侧坐标完全重合",
          all(any(mk.length(mk.sub(nv[a], nv[b])) < 1e-12 for b in range(12))
              for a in range(8, 12)))
    check("断开后原来那圈共享边各贴一个面（立方体开了个口）",
          len(mk.boundary_edges(ne, nf)) == 8, str(len(mk.boundary_edges(ne, nf))))

    # 边层级：选中同一个面的 4 条边，结果必须和面层级一致
    face0 = rf[0]
    keys = {tuple(sorted((face0[i], face0[(i + 1) % len(face0)]))) for i in range(4)}
    eidx = [i for i, e in enumerate(redges) if tuple(sorted(e)) in keys]
    ev, ee, ef, echanged, esplit, eislands = mk.rip(rv, redges, rf, "edges", eidx)
    check("断开 4 条边 ≡ 断开那个面（点数、岛数、断下来的面都一样）",
          esplit == split and eislands == islands and echanged == changed,
          f"{esplit}/{eislands}/{echanged}")

    # 点层级：掰开一个角 —— 三张面各拿一个点，但不散成几块
    vv, _ve, vf, vchanged, vsplit, vislands = mk.rip(rv, redges, rf, "verts", [0])
    check("断开一个顶点：拆成 3 份（2 个副本）", vsplit == 2 and len(vv) == 10,
          f"split={vsplit} 点={len(vv)}")
    check("断开一个顶点：面仍然连着（还是 1 座岛）", vislands == 1, str(vislands))
    check("断开一个顶点：动到 2 张面", len(vchanged) == 2, str(vchanged))

    # 全选 / 不选：都没有可切的边界，必须原样返回
    allv, alle, allf, allchanged, allsplit, _ = mk.rip(
        rv, redges, rf, "faces", list(range(len(rf))))
    check("全选断开 = 什么都不发生",
          allsplit == 0 and allchanged == [] and allf == [tuple(f) for f in rf])
    nonev, _nonee, nonef, nonechanged, nonesplit, noneislands = mk.rip(
        rv, redges, rf, "faces", [])
    check("没选东西断开 = 什么都不发生",
          nonesplit == 0 and nonechanged == [] and noneislands == 1)
    check("断开不改坐标（原样还回来是同一批点）",
          all(mk.length(mk.sub(a, b)) < 1e-12 for a, b in zip(allv, rv)))

    # 边界边：立方体本身没有边界，切开一片之后才有
    check("完好的立方体没有边界边", mk.boundary_edges(redges, rf) == [])
    check("断开处恰好两圈边界（洞一圈 + 断下来的那面一圈）",
          len(mk.boundary_loops(ne, nf)) == 2, str(len(mk.boundary_loops(ne, nf))))

    # 封口：洞补上，断下来的那面不重复补
    cf2, added = mk.fill_holes(nv, ne, nf)
    check("封口补 1 张面（只补真正的洞）", added == [6], str(added))
    check("补完立方体那半仍然闭合：只剩断下来那块面的 4 条边界",
          len(mk.boundary_edges(mk.derive_edges(cf2), cf2)) == 4,
          str(len(mk.boundary_edges(mk.derive_edges(cf2), cf2))))
    # 补出来的面必须和它补掉的那张面同向（法线朝外，不是朝里）
    check("补出来的面和被它补掉的那张面同向",
          mk.dot(mk.face_normal(nv, cf2[6]), mk.face_normal(rv, rf[0])) > 0.99,
          str(mk.face_normal(nv, cf2[6])))
    check("再封一次什么都不补（洞已经补完了）",
          mk.fill_holes(nv, ne, cf2)[1] == [])
    check("最大边数挡住大洞",
          mk.fill_holes(nv, ne, nf, max_sides=3)[1] == [])
    loops = mk.boundary_loops(ne, nf)
    def loop_keys(loop):
        return {tuple(sorted((int(loop[i]), int(loop[(i + 1) % len(loop)]))))
                for i in range(len(loop))}
    check("只限选区：空选区什么都不补",
          mk.fill_holes(nv, ne, nf, only_edges=set())[1] == [])
    check("只限选区：整片边界都选中就补那 1 张",
          len(mk.fill_holes(nv, ne, nf,
                            only_edges=set().union(*[loop_keys(l) for l in loops]))[1]) == 1)
    one_loop = loop_keys(loops[0])
    check("只限选区：漏掉一圈里的一条边就不补",
          mk.fill_holes(nv, ne, nf, only_edges=one_loop - {sorted(one_loop)[0]})[1] == [])

    print("\n" + "=" * 72)
    print(f"通过 {len(OK)} 项，失败 {len(BAD)} 项")
    for b in BAD:
        print(f"  ✗ {b}")
    print("=" * 72)
    return 1 if BAD else 0


if __name__ == "__main__":
    sys.exit(main())

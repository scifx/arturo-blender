"""可移植网格内核：点 / 边 / 面
================================

纯 Python 的小几何内核，输入输出都是朴素列表
（``verts: [[x,y,z]...]``、``edges: [(a,b)...]``、``faces: [(i,j,k...)...]``），
再由 ops 层写回 ``mesh.from_pydata``。

为什么不直接用 bmesh：
* 行为确定、可离线单元测试（没有 Blender 也能跑完整流水线）；
* 语义对 Arturo 侧可解释（"选中的面沿法线挤出 0.5"）；
* 需要 bmesh 的高级算子时，ops 层可以按对象切换到 bmesh（扩展点）。
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence

Vec = tuple[float, float, float]


# ------------------------------------------------------------------ 向量
def add(a: Sequence[float], b: Sequence[float]) -> Vec:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def sub(a: Sequence[float], b: Sequence[float]) -> Vec:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def mul(a: Sequence[float], s: float) -> Vec:
    return (a[0] * s, a[1] * s, a[2] * s)


def cross(a: Sequence[float], b: Sequence[float]) -> Vec:
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def dot(a: Sequence[float], b: Sequence[float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def length(a: Sequence[float]) -> float:
    return math.sqrt(dot(a, a))


def normalize(a: Sequence[float]) -> Vec:
    n = length(a)
    return (0.0, 0.0, 1.0) if n < 1e-12 else (a[0] / n, a[1] / n, a[2] / n)


def centroid(points: Iterable[Sequence[float]]) -> Vec:
    pts = list(points)
    if not pts:
        return (0.0, 0.0, 0.0)
    k = 1.0 / len(pts)
    return (sum(p[0] for p in pts) * k,
            sum(p[1] for p in pts) * k,
            sum(p[2] for p in pts) * k)


def face_normal(verts: Sequence[Sequence[float]], face: Sequence[int]) -> Vec:
    """牛顿法线（适用于任意多边形）"""
    n = [0.0, 0.0, 0.0]
    m = len(face)
    for i in range(m):
        a = verts[face[i]]
        b = verts[face[(i + 1) % m]]
        n[0] += (a[1] - b[1]) * (a[2] + b[2])
        n[1] += (a[2] - b[2]) * (a[0] + b[0])
        n[2] += (a[0] - b[0]) * (a[1] + b[1])
    return normalize(n)


def face_area(verts: Sequence[Sequence[float]], face: Sequence[int]) -> float:
    n = [0.0, 0.0, 0.0]
    m = len(face)
    for i in range(m):
        a, b = verts[face[i]], verts[face[(i + 1) % m]]
        c = cross(a, b)
        n = [n[0] + c[0], n[1] + c[1], n[2] + c[2]]
    return length(n) * 0.5


def vertex_normals(verts: Sequence[Sequence[float]],
                   faces: Sequence[Sequence[int]]) -> list:
    """每个顶点的法线 = 相邻面法线按**面积**加权求和。

    面积加权是 Blender 自己的做法：大面对朝向的影响本来就该更大，
    不加权的话一圈小碎面会把法线拽偏。孤立点（不属于任何面）给 +Z，
    跟 `normalize` 对零向量的兜底保持一致。
    """
    acc = [[0.0, 0.0, 0.0] for _ in verts]
    for f in faces:
        if len(f) < 3:
            continue
        n = face_normal(verts, f)
        w = face_area(verts, f)
        for vi in f:
            acc[vi][0] += n[0] * w
            acc[vi][1] += n[1] * w
            acc[vi][2] += n[2] * w
    return [list(normalize(a)) for a in acc]


def edge_center(verts: Sequence[Sequence[float]], edge: Sequence[int]) -> Vec:
    a, b = verts[edge[0]], verts[edge[1]]
    return ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5, (a[2] + b[2]) * 0.5)


def edge_length(verts: Sequence[Sequence[float]], edge: Sequence[int]) -> float:
    return length(sub(verts[edge[1]], verts[edge[0]]))


def rotate_point(p: Sequence[float], pivot: Sequence[float],
                 axis: Sequence[float], angle_deg: float) -> Vec:
    """罗德里格旋转"""
    k = normalize(axis)
    th = math.radians(angle_deg)
    v = sub(p, pivot)
    c, s = math.cos(th), math.sin(th)
    r = add(add(mul(v, c), mul(cross(k, v), s)), mul(k, dot(k, v) * (1 - c)))
    return add(r, pivot)


def rotate_euler_point(p: Sequence[float], pivot: Sequence[float],
                       rotation: Sequence[float]) -> Vec:
    """按 XYZ 顺序用角度制欧拉角旋转一个点。"""
    out = tuple(float(c) for c in p)
    for axis, angle in zip(((1, 0, 0), (0, 1, 0), (0, 0, 1)), rotation):
        if abs(float(angle)) > 1e-12:
            out = rotate_point(out, pivot, axis, float(angle))
    return out


# ------------------------------------------------------------------ 图元
def cube(size: float = 2.0) -> tuple[list, list, list]:
    h = size / 2.0
    verts = [(-h, -h, -h), (h, -h, -h), (h, h, -h), (-h, h, -h),
             (-h, -h, h), (h, -h, h), (h, h, h), (-h, h, h)]
    faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
             (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    return [list(v) for v in verts], [], faces


def plane(size: float = 2.0) -> tuple[list, list, list]:
    h = size / 2.0
    return ([[-h, -h, 0], [h, -h, 0], [h, h, 0], [-h, h, 0]], [], [(0, 1, 2, 3)])


def grid(size: float = 2.0, x_div: int = 2, y_div: int = 2) -> tuple[list, list, list]:
    x_div, y_div = max(1, int(x_div)), max(1, int(y_div))
    h = size / 2.0
    verts, faces = [], []
    for j in range(y_div + 1):
        for i in range(x_div + 1):
            verts.append([-h + size * i / x_div, -h + size * j / y_div, 0.0])
    w = x_div + 1
    for j in range(y_div):
        for i in range(x_div):
            a = j * w + i
            faces.append((a, a + 1, a + w + 1, a + w))
    return verts, [], faces


def circle(radius: float = 1.0, segments: int = 32, fill: bool = True):
    segments = max(3, int(segments))
    verts = [[radius * math.cos(2 * math.pi * i / segments),
              radius * math.sin(2 * math.pi * i / segments), 0.0]
             for i in range(segments)]
    if fill:
        return verts, [], [tuple(range(segments))]
    edges = [(i, (i + 1) % segments) for i in range(segments)]
    return verts, edges, []


def cylinder(radius: float = 1.0, depth: float = 2.0, segments: int = 32):
    segments = max(3, int(segments))
    h = depth / 2.0
    verts = []
    for z in (-h, h):
        for i in range(segments):
            a = 2 * math.pi * i / segments
            verts.append([radius * math.cos(a), radius * math.sin(a), z])
    faces = [tuple(range(segments - 1, -1, -1)),
             tuple(range(segments, 2 * segments))]
    for i in range(segments):
        j = (i + 1) % segments
        faces.append((i, j, j + segments, i + segments))
    return verts, [], faces


def cone(radius: float = 1.0, depth: float = 2.0, segments: int = 32):
    segments = max(3, int(segments))
    h = depth / 2.0
    verts = [[radius * math.cos(2 * math.pi * i / segments),
              radius * math.sin(2 * math.pi * i / segments), -h]
             for i in range(segments)]
    verts.append([0.0, 0.0, h])
    tip = segments
    faces = [tuple(range(segments - 1, -1, -1))]
    for i in range(segments):
        faces.append((i, (i + 1) % segments, tip))
    return verts, [], faces


def uv_sphere(radius: float = 1.0, segments: int = 32, rings: int = 16):
    segments, rings = max(3, int(segments)), max(2, int(rings))
    verts = [[0.0, 0.0, radius]]
    for r in range(1, rings):
        phi = math.pi * r / rings
        for s in range(segments):
            th = 2 * math.pi * s / segments
            verts.append([radius * math.sin(phi) * math.cos(th),
                          radius * math.sin(phi) * math.sin(th),
                          radius * math.cos(phi)])
    verts.append([0.0, 0.0, -radius])
    bottom = len(verts) - 1
    faces = []
    for s in range(segments):
        faces.append((0, 1 + s, 1 + (s + 1) % segments))
    for r in range(rings - 2):
        base = 1 + r * segments
        nxt = base + segments
        for s in range(segments):
            s2 = (s + 1) % segments
            faces.append((base + s, nxt + s, nxt + s2, base + s2))
    last = 1 + (rings - 2) * segments
    for s in range(segments):
        faces.append((bottom, last + (s + 1) % segments, last + s))
    return verts, [], faces


def torus(major: float = 1.0, minor: float = 0.25,
          major_seg: int = 32, minor_seg: int = 12):
    major_seg, minor_seg = max(3, int(major_seg)), max(3, int(minor_seg))
    verts = []
    for i in range(major_seg):
        u = 2 * math.pi * i / major_seg
        cu, su = math.cos(u), math.sin(u)
        for j in range(minor_seg):
            v = 2 * math.pi * j / minor_seg
            r = major + minor * math.cos(v)
            verts.append([r * cu, r * su, minor * math.sin(v)])
    faces = []
    for i in range(major_seg):
        i2 = (i + 1) % major_seg
        for j in range(minor_seg):
            j2 = (j + 1) % minor_seg
            faces.append((i * minor_seg + j, i2 * minor_seg + j,
                          i2 * minor_seg + j2, i * minor_seg + j2))
    return verts, [], faces


PRIMITIVES = {
    "cube": cube, "plane": plane, "grid": grid, "circle": circle,
    "cylinder": cylinder, "cone": cone, "uvsphere": uv_sphere, "torus": torus,
}


# ------------------------------------------------------------------ 编辑
def _prov_identity(prov: dict | None, nverts: int, nfaces: int) -> None:
    """没动过的情况：点和面都原样对应自己。"""
    if prov is not None:
        prov["verts"] = list(range(nverts))
        prov["faces"] = list(range(nfaces))


def derive_edges(faces: Sequence[Sequence[int]]) -> list[tuple[int, int]]:
    seen: set[tuple[int, int]] = set()
    for f in faces:
        m = len(f)
        for i in range(m):
            a, b = f[i], f[(i + 1) % m]
            seen.add((a, b) if a < b else (b, a))
    return sorted(seen)


def edge_ring(edges: Sequence[Sequence[int]], faces: Sequence[Sequence[int]],
              seed: int) -> list[int]:
    """从一条种子边沿四边面拓扑找出整条边环。

    每遇到四边面，就跨到与当前边不相交的对边继续走；边界和非四边面处
    自然终止。只做拓扑遍历，不切平面——真正插入环线由 Blender 的
    ``bmesh.ops.subdivide_edgering`` 完成。
    """
    if not 0 <= int(seed) < len(edges):
        raise ValueError(f"种子边编号越界：{seed}（共 {len(edges)} 条边）")

    def key(a: int, b: int) -> tuple[int, int]:
        return (a, b) if a < b else (b, a)

    edge_index = {key(int(e[0]), int(e[1])): i for i, e in enumerate(edges)}
    edge_faces: list[list[int]] = [[] for _ in edges]
    for fi, face in enumerate(faces):
        for j, a in enumerate(face):
            k = edge_index.get(key(int(a), int(face[(j + 1) % len(face)])))
            if k is not None:
                edge_faces[k].append(fi)

    ring: set[int] = set()
    pending = [int(seed)]
    crossed_quad = False
    while pending:
        ei = pending.pop()
        if ei in ring:
            continue
        linked = edge_faces[ei]
        if len(linked) > 2:
            raise ValueError(f"边 {ei} 非流形：连着 {len(linked)} 个面")
        ring.add(ei)
        ends = set(int(v) for v in edges[ei])
        for fi in linked:
            face = faces[fi]
            if len(face) != 4:
                continue
            opposite = [int(v) for v in face if int(v) not in ends]
            if len(opposite) != 2:
                raise ValueError(f"面 {fi} 不是有效四边面")
            oi = edge_index.get(key(opposite[0], opposite[1]))
            if oi is None:
                raise ValueError(f"面 {fi} 的对边不在网格边表中")
            crossed_quad = True
            if oi not in ring:
                pending.append(oi)

    if not crossed_quad:
        raise ValueError("种子边没有相邻四边面，无法沿边环走")
    return sorted(ring)


def transform_verts(verts: list[list[float]], indices: Iterable[int],
                    translate=(0, 0, 0), scale=(1, 1, 1),
                    rotate_axis=None, rotate_angle=0.0, pivot=None) -> int:
    idx = list(indices)
    if not idx:
        return 0
    piv = tuple(pivot) if pivot is not None else centroid([verts[i] for i in idx])
    for i in idx:
        p = verts[i]
        if scale != (1, 1, 1):
            p = [piv[k] + (p[k] - piv[k]) * scale[k] for k in range(3)]
        if rotate_axis is not None and abs(rotate_angle) > 1e-9:
            p = list(rotate_point(p, piv, rotate_axis, rotate_angle))
        p = [p[0] + translate[0], p[1] + translate[1], p[2] + translate[2]]
        verts[i] = p
    return len(idx)


def extrude_faces(verts: list[list[float]], faces: list[tuple],
                  sel: Iterable[int], offset: float = 1.0,
                  direction: Sequence[float] | None = None,
                  prov: dict | None = None):
    """区域挤出：选中面整体沿法线（或给定方向）挤出，只在区域边界生成侧壁。"""
    selected = sorted(set(int(i) for i in sel))
    if any(i < 0 or i >= len(faces) for i in selected):
        raise IndexError("face index out of range")
    if not selected:
        _prov_identity(prov, len(verts), len(faces))
        return verts, faces, []
    region = [faces[i] for i in selected]
    n_before = len(verts)

    vnorm: dict[int, list[float]] = {}
    for f in region:
        n = direction if direction is not None else face_normal(verts, f)
        for vi in f:
            acc = vnorm.setdefault(vi, [0.0, 0.0, 0.0])
            acc[0] += n[0]; acc[1] += n[1]; acc[2] += n[2]

    newmap: dict[int, int] = {}
    for vi, acc in vnorm.items():
        d = normalize(acc)
        newmap[vi] = len(verts)
        verts.append([verts[vi][0] + d[0] * offset,
                      verts[vi][1] + d[1] * offset,
                      verts[vi][2] + d[2] * offset])

    edge_use: dict[tuple[int, int], int] = {}
    for f in region:
        m = len(f)
        for i in range(m):
            a, b = f[i], f[(i + 1) % m]
            key = (a, b) if a < b else (b, a)
            edge_use[key] = edge_use.get(key, 0) + 1

    dropped = set(selected)          # 先建好集合：放进推导式里会 O(n²)
    kept_idx = [i for i in range(len(faces)) if i not in dropped]
    kept = [faces[i] for i in kept_idx]
    caps = [tuple(newmap[v] for v in f) for f in region]
    walls, wall_src = [], []
    for fi, f in zip(selected, region):
        m = len(f)
        for i in range(m):
            a, b = f[i], f[(i + 1) % m]
            key = (a, b) if a < b else (b, a)
            if edge_use[key] == 1:  # 区域边界
                walls.append((a, b, newmap[b], newmap[a]))
                wall_src.append(fi)   # 侧壁继承它贴着的那张面

    new_faces = kept + caps + walls
    cap_idx = list(range(len(kept), len(kept) + len(caps)))
    if prov is not None:
        # 原顶点索引不变，新挤出的点认它的原型
        vsrc = list(range(n_before))
        for vi, ni in sorted(newmap.items(), key=lambda kv: kv[1]):
            vsrc.append(vi)
        prov["verts"] = vsrc
        prov["faces"] = kept_idx + selected + wall_src
    return verts, new_faces, cap_idx


def _adjacent_faces_by_edge(edges: Sequence[Sequence[int]],
                            faces: Sequence[Sequence[int]]) -> list[list[int]]:
    """面索引邻接表，按边表顺序返回。"""
    edge_index = {}
    for i, edge in enumerate(edges):
        key = tuple(sorted((int(edge[0]), int(edge[1]))))
        edge_index.setdefault(key, i)
    linked: list[list[int]] = [[] for _ in edges]
    for fi, face in enumerate(faces):
        if len(face) < 2:
            continue
        for j, a in enumerate(face):
            b = face[(j + 1) % len(face)]
            ei = edge_index.get(tuple(sorted((int(a), int(b)))))
            if ei is not None:
                linked[ei].append(fi)
    return linked


def extrude_verts(verts: list[list[float]], edges: list[tuple],
                  faces: list[tuple], sel: Iterable[int], offset: float = 1.0,
                  direction: Sequence[float] | None = None,
                  prov: dict | None = None):
    """逐点挤出：复制选中点，沿邻面平均法线连出新边。"""
    selected = sorted(set(int(i) for i in sel))
    if any(i < 0 or i >= len(verts) for i in selected):
        raise IndexError("vertex index out of range")
    if not selected:
        _prov_identity(prov, len(verts), len(faces))
        return verts, edges, faces, []

    old_nverts = len(verts)
    normals = vertex_normals(verts, faces) if direction is None else None
    forced_direction = normalize(direction) if direction is not None else None
    dup: dict[int, int] = {}
    for vi in selected:
        vi = int(vi)
        d = forced_direction if forced_direction is not None else normals[vi]
        dup[vi] = len(verts)
        verts.append([verts[vi][k] + d[k] * float(offset) for k in range(3)])

    edge_keys = {tuple(sorted((int(e[0]), int(e[1])))) for e in edges}
    out_edges = [tuple(int(v) for v in e) for e in edges]
    for vi, ni in dup.items():
        key = tuple(sorted((vi, ni)))
        if key not in edge_keys:
            out_edges.append((vi, ni))
            edge_keys.add(key)
    for edge in edges:
        a, b = int(edge[0]), int(edge[1])
        if a in dup and b in dup:
            pair = (dup[a], dup[b])
            key = tuple(sorted(pair))
            if key not in edge_keys:
                out_edges.append(pair)
                edge_keys.add(key)

    if prov is not None:
        prov["verts"] = list(range(old_nverts)) + selected
        prov["faces"] = list(range(len(faces)))
    return verts, out_edges, list(faces), sorted(dup.values())


def extrude_edges(verts: list[list[float]], edges: list[tuple],
                  faces: list[tuple], sel: Iterable[int], offset: float = 1.0,
                  direction: Sequence[float] | None = None,
                  prov: dict | None = None):
    """逐边挤出：复制选中边的端点，生成顶边和连接四边面。"""
    selected = sorted(set(int(i) for i in sel))
    if not edges:
        edges = derive_edges(faces)
    if any(i < 0 or i >= len(edges) for i in selected):
        raise IndexError("edge index out of range")
    if not selected:
        _prov_identity(prov, len(verts), len(faces))
        return verts, edges, faces, []

    old_nverts, old_nfaces = len(verts), len(faces)
    adjacent = _adjacent_faces_by_edge(edges, faces)
    edge_normals: dict[int, Vec] = {}
    for ei in selected:
        if direction is not None:
            edge_normals[ei] = normalize(direction)
            continue
        normals = [face_normal(verts, faces[fi]) for fi in adjacent[ei]]
        edge_normals[ei] = normalize(centroid(normals)) if normals else (0.0, 0.0, 1.0)

    normal_sum: dict[int, list[float]] = {}
    for ei in selected:
        for vi in edges[ei]:
            acc = normal_sum.setdefault(int(vi), [0.0, 0.0, 0.0])
            n = edge_normals[ei]
            for axis in range(3):
                acc[axis] += n[axis]
    dup: dict[int, int] = {}
    for vi in sorted(normal_sum):
        n = normalize(normal_sum[vi])
        dup[vi] = len(verts)
        verts.append([verts[vi][k] + n[k] * float(offset) for k in range(3)])

    out_edges = [tuple(int(v) for v in e) for e in edges]
    top_keys = []
    for ei in selected:
        a, b = (int(v) for v in edges[ei])
        top = (dup[a], dup[b])
        top_keys.append(tuple(sorted(top)))
        out_edges.append(top)
    for vi, ni in dup.items():
        out_edges.append((vi, ni))

    new_faces = list(faces)
    wall_src: list[int] = []
    for ei in selected:
        a, b = (int(v) for v in edges[ei])
        new_faces.append((a, b, dup[b], dup[a]))
        wall_src.append(adjacent[ei][0] if adjacent[ei] else -1)

    if prov is not None:
        prov["verts"] = list(range(old_nverts)) + sorted(dup)
        prov["faces"] = list(range(old_nfaces)) + wall_src
    return verts, out_edges, new_faces, top_keys


def inset_faces(verts: list[list[float]], faces: list[tuple],
                sel: Iterable[int], thickness: float = 0.2,
                prov: dict | None = None):
    """逐面内插：生成内环面 + 一圈边框面。返回新的内环面索引。"""
    selected = sorted(set(int(i) for i in sel))
    if not selected:
        _prov_identity(prov, len(verts), len(faces))
        return verts, faces, []
    selset = set(selected)
    n_before = len(verts)
    vsrc = list(range(n_before))
    kept_idx = [i for i in range(len(faces)) if i not in selset]
    kept = [faces[i] for i in kept_idx]
    inner_faces, rim_faces, rim_src = [], [], []
    for fi in selected:
        f = faces[fi]
        c = centroid([verts[v] for v in f])
        ring = []
        for v in f:
            p = verts[v]
            d = sub(c, p)
            ln = length(d)
            t = 0.0 if ln < 1e-9 else min(thickness / ln, 0.95)
            ring.append(len(verts))
            vsrc.append(v)          # 内环点认它收缩自哪个原顶点
            verts.append([p[0] + d[0] * t, p[1] + d[1] * t, p[2] + d[2] * t])
        inner_faces.append(tuple(ring))
        m = len(f)
        for i in range(m):
            rim_faces.append((f[i], f[(i + 1) % m], ring[(i + 1) % m], ring[i]))
            rim_src.append(fi)
    new_faces = kept + inner_faces + rim_faces
    inner_idx = list(range(len(kept), len(kept) + len(inner_faces)))
    if prov is not None:
        prov["verts"] = vsrc
        prov["faces"] = kept_idx + selected + rim_src
    return verts, new_faces, inner_idx


def subdivide_faces(verts: list[list[float]], faces: list[tuple],
                    sel: Iterable[int], cuts: int = 1,
                    prov: dict | None = None):
    """线性细分：每个 n 边形 → n 个四边形（共享边中点，不裂开）。"""
    selected = set(int(i) for i in sel)
    if not selected:
        _prov_identity(prov, len(verts), len(faces))
        return verts, faces, []
    cuts = max(1, min(int(cuts), 4))
    n_before = len(verts)
    cur_faces = list(faces)
    cur_sel = selected
    cur_src = list(range(len(faces)))     # 每张面追溯到最初的哪一张
    for _ in range(cuts):
        mid_cache: dict[tuple[int, int], int] = {}

        def midpoint(a: int, b: int) -> int:
            key = (a, b) if a < b else (b, a)
            if key not in mid_cache:
                pa, pb = verts[a], verts[b]
                mid_cache[key] = len(verts)
                verts.append([(pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2,
                              (pa[2] + pb[2]) / 2])
            return mid_cache[key]

        out_faces, out_sel, out_src = [], set(), []
        for i, f in enumerate(cur_faces):
            if i not in cur_sel:
                out_faces.append(f)
                out_src.append(cur_src[i])
                continue
            c = centroid([verts[v] for v in f])
            ci = len(verts)
            verts.append(list(c))
            m = len(f)
            for k in range(m):
                a, b, prev = f[k], f[(k + 1) % m], f[(k - 1) % m]
                out_sel.add(len(out_faces))
                out_faces.append((a, midpoint(a, b), ci, midpoint(prev, a)))
                out_src.append(cur_src[i])
        cur_faces, cur_sel, cur_src = out_faces, out_sel, out_src
    if prov is not None:
        # 细分出来的新点是边中点 / 面心，没有单一来源，一律记 -1
        prov["verts"] = list(range(n_before)) + [-1] * (len(verts) - n_before)
        prov["faces"] = cur_src
    return verts, cur_faces, sorted(cur_sel)


def delete_faces(verts: list[list[float]], faces: list[tuple],
                 sel: Iterable[int], keep_verts: bool = False,
                 prov: dict | None = None):
    selset = set(int(i) for i in sel)
    kept_idx = [i for i in range(len(faces)) if i not in selset]
    kept = [faces[i] for i in kept_idx]
    if keep_verts:
        if prov is not None:
            prov["verts"] = list(range(len(verts)))
            prov["faces"] = kept_idx
        return verts, kept
    out = compact(verts, kept, prov=prov)
    if prov is not None:
        prov["faces"] = kept_idx
    return out


def delete_verts(verts: list[list[float]], faces: list[tuple], sel: Iterable[int],
                 prov: dict | None = None):
    dead = set(int(i) for i in sel)
    kept_idx = [i for i, f in enumerate(faces) if not (set(f) & dead)]
    kept = [faces[i] for i in kept_idx]
    out = compact(verts, kept, keep=set(range(len(verts))) - dead, prov=prov)
    if prov is not None:
        prov["faces"] = kept_idx
    return out


def delete_mesh_components(verts: list[list[float]], edges: Sequence[Sequence[int]],
                           faces: Sequence[Sequence[int]], kind: str,
                           sel: Iterable[int], keep_verts: bool = False,
                           element_verts: Sequence[Sequence[int]] | None = None,
                           prov: dict | None = None):
    """Delete selected mesh elements while preserving valid loose edges.

    ``kind`` is one of ``verts``, ``edges``, ``faces`` or ``elements``. Edge
    deletion removes adjacent faces (Blender's edge-delete behavior); face
    deletion keeps only the remaining face surface unless ``keep_verts`` is set.
    ``element_verts`` supplies vertex sets for connected-island selection.
    """
    nverts, nfaces = len(verts), len(faces)
    edge_rows = [tuple(int(v) for v in e) for e in edges]
    face_rows = [tuple(int(v) for v in f) for f in faces]
    selected = sorted(set(int(i) for i in sel))
    if kind not in {"verts", "edges", "faces", "elements"}:
        raise ValueError(f"unsupported mesh delete kind: {kind}")

    dead_verts: set[int] = set()
    dead_edges: set[tuple[int, int]] = set()
    dead_faces: set[int] = set()
    if kind == "verts":
        if any(not 0 <= vi < nverts for vi in selected):
            raise IndexError("vertex index out of range")
        dead_verts = set(selected)
        for ei, edge in enumerate(edge_rows):
            if set(edge) & dead_verts:
                dead_edges.add(tuple(sorted(edge)))
        dead_faces = {fi for fi, face in enumerate(face_rows)
                      if set(face) & dead_verts}
    elif kind == "edges":
        for ei in selected:
            if not 0 <= ei < len(edge_rows):
                raise IndexError(f"edge index out of range: {ei}")
            dead_edges.add(tuple(sorted(edge_rows[ei])))
        dead_faces = {
            fi for fi, face in enumerate(face_rows)
            if any(tuple(sorted((face[j], face[(j + 1) % len(face)]))) in dead_edges
                   for j in range(len(face)))
        }
    elif kind == "faces":
        dead_faces = set(selected)
        if any(not 0 <= fi < nfaces for fi in dead_faces):
            raise IndexError("face index out of range")
    else:
        elements = list(element_verts or ())
        for ei in selected:
            if not 0 <= ei < len(elements):
                raise IndexError(f"element index out of range: {ei}")
            dead_verts.update(int(v) for v in elements[ei])
        dead_edges = {tuple(sorted(edge)) for edge in edge_rows
                      if set(edge) & dead_verts}
        dead_faces = {fi for fi, face in enumerate(face_rows)
                      if set(face) & dead_verts}

    kept_faces_idx = [i for i in range(nfaces) if i not in dead_faces]
    kept_faces = [face_rows[i] for i in kept_faces_idx]

    if kind == "faces":
        if keep_verts:
            kept_edges = edge_rows
            keep = set(range(nverts))
        else:
            # Mirror the existing default: deleting faces also removes loose
            # vertices/edges not used by a surviving face.
            kept_edges = derive_edges(kept_faces)
            keep = {v for face in kept_faces for v in face}
    else:
        kept_edges = [edge for edge in edge_rows
                      if tuple(sorted(edge)) not in dead_edges]
        if keep_verts:
            keep = set(range(nverts)) - dead_verts
        else:
            keep = ({v for face in kept_faces for v in face}
                    | {v for edge in kept_edges for v in edge})

    order = sorted(v for v in keep if 0 <= v < nverts)
    remap = {old: new for new, old in enumerate(order)}
    out_verts = [list(verts[i]) for i in order]
    out_edges = [(remap[a], remap[b]) for a, b in kept_edges
                 if a in remap and b in remap and a != b]
    # from_pydata cannot accept a face with fewer than three distinct vertices;
    # all current cases remove whole faces, but guard against malformed input.
    out_faces = [tuple(remap[v] for v in face) for face in kept_faces
                 if len(face) >= 3 and all(v in remap for v in face)]
    if prov is not None:
        prov["verts"] = order
        prov["faces"] = kept_faces_idx
    return out_verts, out_edges, out_faces


def compact(verts: list[list[float]], faces: list[tuple], keep: set[int] | None = None,
            prov: dict | None = None):
    """去掉没有被任何面引用的点（或只保留 keep 里的点），并重编号。"""
    used: set[int] = set()
    for f in faces:
        used.update(f)
    if keep is not None:
        used &= keep
    order = sorted(used)
    remap = {old: new for new, old in enumerate(order)}
    if prov is not None:
        # 点被重编号了！不记下来的话，按下标贴回去的数据会**全部错位**
        prov["verts"] = order
        prov["faces"] = list(range(len(faces)))
    return [verts[i] for i in order], [tuple(remap[v] for v in f) for f in faces]


def merge_by_distance(verts: list[list[float]], faces: list[tuple],
                      distance: float = 0.0001):
    """按距离合并重复点（网格化哈希）。"""
    cell = max(distance, 1e-9)
    buckets: dict[tuple[int, int, int], list[int]] = {}
    remap: dict[int, int] = {}
    out_verts: list[list[float]] = []
    for i, v in enumerate(verts):
        key = (int(round(v[0] / cell)), int(round(v[1] / cell)), int(round(v[2] / cell)))
        found = None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for j in buckets.get((key[0] + dx, key[1] + dy, key[2] + dz), []):
                        if length(sub(v, out_verts[j])) <= distance:
                            found = j
                            break
                    if found is not None:
                        break
                if found is not None:
                    break
            if found is not None:
                break
        if found is None:
            found = len(out_verts)
            out_verts.append(list(v))
            buckets.setdefault(key, []).append(found)
        remap[i] = found
    out_faces = []
    for f in faces:
        nf = []
        for v in f:
            w = remap[v]
            if not nf or nf[-1] != w:
                nf.append(w)
        if len(nf) >= 3 and nf[0] != nf[-1]:
            out_faces.append(tuple(nf))
        elif len(nf) > 3:
            out_faces.append(tuple(nf[:-1]))
    removed = len(verts) - len(out_verts)
    return out_verts, out_faces, removed


def smooth_verts(verts: list[list[float]], faces: list[tuple],
                 sel: Iterable[int] | None = None, iterations: int = 1,
                 factor: float = 0.5) -> int:
    """拉普拉斯平滑：每个点往邻居的平均位置挪一点。

    `factor` 是挪多少（0 不动、1 直接挪到邻居中心），`iterations` 是来回几遍。
    只动 `sel` 里的点，但**邻居可以是任何点** —— 不然选区边界会被扯出台阶。
    """
    if not verts or iterations < 1:
        return 0
    nbr: dict[int, set[int]] = {}
    for f in faces:
        m = len(f)
        for i in range(m):
            a, b = f[i], f[(i + 1) % m]
            nbr.setdefault(a, set()).add(b)
            nbr.setdefault(b, set()).add(a)
    moving = sorted(set(int(i) for i in sel)) if sel is not None \
        else list(range(len(verts)))
    t = max(0.0, min(1.0, float(factor)))
    for _ in range(int(iterations)):
        snapshot = [list(v) for v in verts]
        for i in moving:
            ns = nbr.get(i)
            if not ns:
                continue
            c = centroid([snapshot[j] for j in ns])
            verts[i] = [snapshot[i][k] + (c[k] - snapshot[i][k]) * t
                        for k in range(3)]
    return len(moving)


def join_meshes(parts: Sequence[tuple[Sequence[Sequence[float]],
                                      Sequence[Sequence[int]]]]):
    """把几份 (点, 面) 接成一份。点表首尾相接，面的下标跟着平移。

    不做焊接 —— 挨着的两块中间会留下两层重合的点。要焊就接着调
    `merge_by_distance`，那是另一件事，拆开才说得清。
    """
    out_verts: list[list[float]] = []
    out_faces: list[tuple] = []
    for pv, pf in parts:
        base = len(out_verts)
        out_verts.extend([float(c) for c in v] for v in pv)
        out_faces.extend(tuple(base + int(i) for i in f) for f in pf)
    return out_verts, out_faces


def split_islands(verts: Sequence[Sequence[float]], faces: Sequence[Sequence[int]]):
    """按连通关系把网格拆成一座座岛，每座自带紧凑的点表。

    回的是 `[(点, 面), ...]`，按「最小面下标」排序 —— 这样同一个网格
    拆出来的顺序每次都一样，脚本里拿编号取第几块才靠得住。
    """
    by_vert: dict[int, list[int]] = {}
    for fi, f in enumerate(faces):
        for v in f:
            by_vert.setdefault(v, []).append(fi)
    seen: set[int] = set()
    groups: list[set[int]] = []
    for start in range(len(faces)):
        if start in seen:
            continue
        grp = {start}
        seen.add(start)
        stack = [start]
        while stack:
            fi = stack.pop()
            for v in faces[fi]:
                for nb in by_vert.get(v, ()):
                    if nb not in seen:
                        seen.add(nb)
                        grp.add(nb)
                        stack.append(nb)
        groups.append(grp)

    out = []
    for grp in sorted(groups, key=min):
        used = sorted({v for fi in grp for v in faces[fi]})
        remap = {old: new for new, old in enumerate(used)}
        out.append(([list(verts[i]) for i in used],
                    [tuple(remap[v] for v in faces[fi]) for fi in sorted(grp)]))
    return out


def bisect(verts: list[list[float]], faces: list[tuple],
           point: Sequence[float], normal: Sequence[float],
           prov: dict | None = None):
    """用一个平面把网格切开：跨过平面的面被切成两半，接缝上生成新点。

    只切不删 —— 两边都留着，边界上多出一圈共用的点。这一圈点正是
    「环切」要的东西，也是之后想拿掉半边时的干净切口。

    `point` 是平面上任意一点，`normal` 是平面法线。
    """
    # 注意：normalize() 对零向量的既有约定是兜底成 +Z，所以得看**原始**输入。
    # 零法线定不出平面，这里按「什么都不做」处理，不替用户猜一个方向。
    if length(normal) < 1e-12:
        _prov_identity(prov, len(verts), len(faces))
        return verts, faces, 0
    n = normalize(normal)
    eps = 1e-7
    d = [dot(sub(v, point), n) for v in verts]

    out_verts = [list(v) for v in verts]
    cut: dict[tuple[int, int], int] = {}

    def crossing(a: int, b: int) -> int:
        """a-b 这条边与平面的交点，同一条边只生成一次。"""
        key = (a, b) if a < b else (b, a)
        if key in cut:
            return cut[key]
        da, db = d[key[0]], d[key[1]]
        t = 0.5 if abs(da - db) < 1e-12 else da / (da - db)
        t = max(0.0, min(1.0, t))
        pa, pb = verts[key[0]], verts[key[1]]
        cut[key] = len(out_verts)
        out_verts.append([pa[k] + (pb[k] - pa[k]) * t for k in range(3)])
        return cut[key]

    out_faces: list[tuple] = []
    src: list[int] = []
    n_cut = 0
    for fi, f in enumerate(faces):
        ds = [d[v] for v in f]
        if all(x >= -eps for x in ds) or all(x <= eps for x in ds):
            out_faces.append(tuple(f))      # 整个面在一侧，原样留着
            src.append(fi)
            continue
        above: list[int] = []
        below: list[int] = []
        m = len(f)
        for i in range(m):
            a, b = f[i], f[(i + 1) % m]
            da, db = d[a], d[b]
            if da >= -eps:
                above.append(a)
            if da <= eps:
                below.append(a)
            if (da > eps and db < -eps) or (da < -eps and db > eps):
                c = crossing(a, b)
                above.append(c)
                below.append(c)
        n_cut += 1
        for piece in (above, below):
            # 去掉连在一起的重复点，免得切出退化面
            clean: list[int] = []
            for v in piece:
                if not clean or clean[-1] != v:
                    clean.append(v)
            if len(clean) > 1 and clean[0] == clean[-1]:
                clean.pop()
            if len(clean) >= 3:
                out_faces.append(tuple(clean))
                src.append(fi)

    if prov is not None:
        prov["verts"] = list(range(len(verts))) + [-1] * (len(out_verts) - len(verts))
        prov["faces"] = src
    return out_verts, out_faces, n_cut


def unsubdivide(verts: list[list[float]], faces: list[tuple], cell: float,
                prov: dict | None = None):
    """顶点聚类减面：把空间切成边长 `cell` 的格子，一格里的点并成一个。

    不是 Blender 那个「反细分」的逐级还原 —— 那个只对规规矩矩的四边形网格
    成立。这个对任何网格都能用：格子越大越糙，形状大体还在。
    退化成一条线或一个点的面会被丢掉。
    """
    c = max(float(cell), 1e-9)
    groups: dict[tuple[int, int, int], list[int]] = {}
    for i, v in enumerate(verts):
        key = (int(math.floor(v[0] / c)), int(math.floor(v[1] / c)),
               int(math.floor(v[2] / c)))
        groups.setdefault(key, []).append(i)

    remap: dict[int, int] = {}
    out_verts: list[list[float]] = []
    src_verts: list[int] = []
    for key in sorted(groups):
        members = groups[key]
        out_verts.append(list(centroid([verts[i] for i in members])))
        src_verts.append(members[0])
        for i in members:
            remap[i] = len(out_verts) - 1

    out_faces: list[tuple] = []
    src_faces: list[int] = []
    seen: set[tuple] = set()
    for fi, f in enumerate(faces):
        nf: list[int] = []
        for v in f:
            w = remap[v]
            if not nf or nf[-1] != w:
                nf.append(w)
        if len(nf) > 1 and nf[0] == nf[-1]:
            nf.pop()
        if len(nf) < 3:
            continue                      # 整个面塌进一格，没了
        key = tuple(sorted(nf))
        if key in seen:
            continue                      # 两个面塌成同一个，留一个
        seen.add(key)
        out_faces.append(tuple(nf))
        src_faces.append(fi)

    if prov is not None:
        prov["verts"] = src_verts
        prov["faces"] = src_faces
    return out_verts, out_faces, len(verts) - len(out_verts)


def average_edge_length(verts: Sequence[Sequence[float]],
                        faces: Sequence[Sequence[int]]) -> float:
    """平均边长 —— 给「反细分几次」这种相对尺度当基准。"""
    edges = derive_edges(faces)
    if not edges:
        return 0.0
    return sum(edge_length(verts, e) for e in edges) / len(edges)


# ------------------------------------------------------------------ 选择
def select_by_box(verts: Sequence[Sequence[float]], lo: Sequence[float],
                  hi: Sequence[float]) -> list[int]:
    return [i for i, v in enumerate(verts)
            if all(lo[k] - 1e-9 <= v[k] <= hi[k] + 1e-9 for k in range(3))]


def select_faces_by_normal(verts: Sequence[Sequence[float]],
                           faces: Sequence[Sequence[int]],
                           direction: Sequence[float],
                           tolerance_deg: float = 45.0) -> list[int]:
    d = normalize(direction)
    cos_t = math.cos(math.radians(max(0.0, min(180.0, tolerance_deg))))
    return [i for i, f in enumerate(faces) if dot(face_normal(verts, f), d) >= cos_t]


def mesh_elements(verts: Sequence[Sequence[float]],
                  edges: Sequence[Sequence[int]],
                  faces: Sequence[Sequence[int]]) -> list[dict[str, list[int]]]:
    """Return connected mesh islands, including loose edges and isolated verts.

    Explicit edge indices retain their input indices. If a caller omits an edge
    that is implied by a polygon loop, that edge is added after the explicit
    edges (the same convention used by ``from_pydata``). Results are ordered by
    the smallest vertex index, so component indices are deterministic.
    """
    nverts = len(verts)
    edge_rows: list[tuple[int, int]] = []
    edge_refs: list[int] = []
    seen_edges: dict[tuple[int, int], int] = {}

    def add_edge(edge, ref: int) -> None:
        if len(edge) < 2:
            return
        a, b = int(edge[0]), int(edge[1])
        if not (0 <= a < nverts and 0 <= b < nverts):
            return
        key = (a, b) if a < b else (b, a)
        if key in seen_edges:
            return
        seen_edges[key] = len(edge_rows)
        edge_rows.append(key)
        edge_refs.append(ref)

    for ei, edge in enumerate(edges):
        add_edge(edge, ei)
    for ei, edge in enumerate(derive_edges(faces), start=len(edges)):
        add_edge(edge, ei)

    adjacency: list[set[int]] = [set() for _ in range(nverts)]
    for a, b in edge_rows:
        adjacency[a].add(b)
        adjacency[b].add(a)

    groups: list[list[int]] = []
    component_of: dict[int, int] = {}
    for start in range(nverts):
        if start in component_of:
            continue
        index = len(groups)
        component_of[start] = index
        group = [start]
        stack = [start]
        while stack:
            vertex = stack.pop()
            for neighbor in sorted(adjacency[vertex]):
                if neighbor not in component_of:
                    component_of[neighbor] = index
                    group.append(neighbor)
                    stack.append(neighbor)
        groups.append(sorted(group))

    edge_groups: list[list[int]] = [[] for _ in groups]
    for key, ref in zip(edge_rows, edge_refs):
        comp = component_of.get(key[0])
        if comp is not None:
            edge_groups[comp].append(ref)

    face_groups: list[list[int]] = [[] for _ in groups]
    for fi, face in enumerate(faces):
        if not face:
            continue
        first = int(face[0])
        comp = component_of.get(first)
        if comp is not None and all(component_of.get(int(v)) == comp for v in face):
            face_groups[comp].append(fi)

    return [{"verts": group,
             "edges": sorted(edge_groups[i]),
             "faces": face_groups[i]}
            for i, group in enumerate(groups)]


def bbox(verts: Sequence[Sequence[float]]):
    if not verts:
        return [0, 0, 0], [0, 0, 0]
    lo = [min(v[k] for v in verts) for k in range(3)]
    hi = [max(v[k] for v in verts) for k in range(3)]
    return lo, hi

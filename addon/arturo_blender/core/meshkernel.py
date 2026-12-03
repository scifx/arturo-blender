"""可移植网格内核：点 / 线 / 面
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


def rotate_point(p: Sequence[float], pivot: Sequence[float],
                 axis: Sequence[float], angle_deg: float) -> Vec:
    """罗德里格旋转"""
    k = normalize(axis)
    th = math.radians(angle_deg)
    v = sub(p, pivot)
    c, s = math.cos(th), math.sin(th)
    r = add(add(mul(v, c), mul(cross(k, v), s)), mul(k, dot(k, v) * (1 - c)))
    return add(r, pivot)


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


def bbox(verts: Sequence[Sequence[float]]):
    if not verts:
        return [0, 0, 0], [0, 0, 0]
    lo = [min(v[k] for v in verts) for k in range(3)]
    hi = [max(v[k] for v in verts) for k in range(3)]
    return lo, hi

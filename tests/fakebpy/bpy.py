"""离线测试用的替身 bpy —— 只实现插件真正用到的那一小块 API。

它同时是一份**文档**：下面出现的每个属性/方法，就是本插件对 Blender 的
全部依赖面。真机上跑的是真 bpy，这里跑的是它，ops 代码一行都不用改。
"""

from __future__ import annotations

import os


# --------------------------------------------------------------- 基础容器
class IDCollection:
    def __init__(self, factory):
        self._factory = factory
        self._items: list = []

    def new(self, name, *a, **kw):
        item = self._factory(self._unique(name), *a, **kw)
        self._items.append(item)
        return item

    def _unique(self, name):
        names = {i.name for i in self._items}
        if name not in names:
            return name
        i = 1
        while f"{name}.{i:03d}" in names:
            i += 1
        return f"{name}.{i:03d}"

    def get(self, name, default=None):
        for i in self._items:
            if i.name == name:
                return i
        return default

    def remove(self, item, do_unlink=False):
        if item in self._items:
            self._items.remove(item)
        for coll in list(getattr(item, "users_collection", []) or []):
            try:
                coll.objects.unlink(item)
            except Exception:  # noqa: BLE001
                pass

    def __iter__(self):
        return iter(list(self._items))

    def __len__(self):
        return len(self._items)

    def __getitem__(self, k):
        if isinstance(k, int):
            return self._items[k]
        got = self.get(k)
        if got is None:
            raise KeyError(k)
        return got


class _El:
    # 真机的顶点是有 normal 的（只读，由 Blender 算）。替身少这个字段的话，
    # 凡是读顶点法线的代码在离线关会炸，而真机好好的 —— 假红灯。
    __slots__ = ("co", "select", "index", "normal")

    def __init__(self, co, index=0):
        self.co = list(co)
        self.select = False
        self.index = index
        self.normal = (0.0, 0.0, 1.0)


class _Edge:
    __slots__ = ("vertices", "select", "index")

    def __init__(self, v, index=0):
        self.vertices = tuple(v)
        self.select = False
        self.index = index


class _Poly:
    __slots__ = ("vertices", "select", "use_smooth", "material_index", "index")

    def __init__(self, v, index=0):
        self.vertices = tuple(v)
        self.select = False
        self.use_smooth = False
        self.material_index = 0
        self.index = index


class _AttrDatum:
    __slots__ = ("value",)

    def __init__(self, value=0.0):
        self.value = value


class _Attribute:
    def __init__(self, name, type, domain, count):  # noqa: A002
        self.name, self.data_type, self.domain = name, type, domain
        self.data = [_AttrDatum() for _ in range(count)]


class _Attributes(dict):
    """真机 5.3 的 mesh.attributes：按名字存一层层属性数据。

    倒角要「只倒某几条边」就得往 bevel_weight_edge 这一层里刷权重，
    替身没有这一层的话，局部倒角在离线关根本走不到。
    """

    _owner = None

    def get(self, name, default=None):
        return dict.get(self, name, default)

    def new(self, name, type, domain):  # noqa: A002
        n = len(self._owner.edges) if domain == "EDGE" else len(self._owner.vertices)
        at = _Attribute(name, type, domain, n)
        self[name] = at
        return at


class Mesh:
    def __init__(self, name):
        self.name = name
        self.vertices: list[_El] = []
        self.edges: list[_Edge] = []
        self.polygons: list[_Poly] = []
        self.materials: list = []
        self.users = 0
        self.attributes = _Attributes()
        self.attributes._owner = self

    def normals_split_custom_set_from_vertices(self, normals):
        for v, n in zip(self.vertices, normals):
            v.normal = tuple(n)

    def from_pydata(self, verts, edges, faces):
        self.vertices = [_El(v, i) for i, v in enumerate(verts)]
        self.edges = [_Edge(e, i) for i, e in enumerate(edges)]
        self.polygons = [_Poly(f, i) for i, f in enumerate(faces)]

    def clear_geometry(self):
        self.vertices, self.edges, self.polygons = [], [], []

    def update(self, calc_edges=False):
        if calc_edges and self.polygons:
            seen = set()
            for p in self.polygons:
                n = len(p.vertices)
                for i in range(n):
                    a, b = p.vertices[i], p.vertices[(i + 1) % n]
                    seen.add((a, b) if a < b else (b, a))
            self.edges = [_Edge(e, i) for i, e in enumerate(sorted(seen))]

    def copy(self):
        m = data.meshes.new(self.name + ".copy")
        m.from_pydata([v.co for v in self.vertices],
                      [e.vertices for e in self.edges],
                      [p.vertices for p in self.polygons])
        m.materials = list(self.materials)
        return m


class Modifier:
    def __init__(self, name, type):  # noqa: A002
        self.name = name
        self.type = type
        self.show_viewport = True
        for k, v in DEFAULT_MOD_PROPS.get(type, {}).items():
            setattr(self, k, v)


DEFAULT_MOD_PROPS = {
    "SUBSURF": {"levels": 1, "render_levels": 2, "use_limit_surface": True},
    "SOLIDIFY": {"thickness": 0.01, "offset": -1.0},
    "ARRAY": {"count": 2, "relative_offset_displace": [1.0, 0.0, 0.0]},
    "MIRROR": {"use_axis": [True, False, False], "use_clip": False,
               "mirror_object": None},
    # 字段照真机 5.3 抄。替身比真货少字段 = 真机能跑的脚本在这里假红，
    # 替身比真货宽松 = 真机会炸的脚本在这里假绿。两头都得贴着真机。
    "BEVEL": {"width": 0.1, "segments": 1, "limit_method": "ANGLE",
              "angle_limit": 0.523599, "affect": "EDGES"},
    "DECIMATE": {"ratio": 1.0},
    "WELD": {"merge_threshold": 0.001},
    "SCREW": {"angle": 6.283185, "steps": 16},
    "TRIANGULATE": {},
    "WIREFRAME": {"thickness": 0.02},
    "DISPLACE": {"strength": 1.0},
    "SMOOTH": {"factor": 0.5, "iterations": 1},
    "REMESH": {"voxel_size": 0.1},
    "BOOLEAN": {"operation": "DIFFERENCE", "object": None},
    "SHRINKWRAP": {"target": None, "offset": 0.0},
}


class ModifierStack(list):
    def new(self, name, type):  # noqa: A002
        m = Modifier(name, type)
        self.append(m)
        return m

    def get(self, name, default=None):
        for m in self:
            if m.name == name:
                return m
        return default


class _KP:
    def __init__(self, co):
        self.co = list(co)
        self.interpolation = "BEZIER"


class _FCurve:
    def __init__(self, path, index):
        self.data_path = path
        self.array_index = index
        self.keyframe_points: list[_KP] = []


class _FCurves(list):
    def new(self, path, index=0):
        fc = _FCurve(path, index)
        self.append(fc)
        return fc

    def remove(self, fc):
        if fc in self:
            list.remove(self, fc)


class _Action:
    def __init__(self, name):
        self.name = name
        self.fcurves = _FCurves()


class _AnimData:
    def __init__(self):
        self.action = _Action("Action")


class Constraint:
    def __init__(self, type, name=None):  # noqa: A002
        self.type = type
        self.name = name or type.title().replace("_", " ")
        self.target = None
        self.influence = 1.0
        self.mute = False


class ConstraintStack(list):
    def new(self, type):  # noqa: A002
        base = type.title().replace("_", " ")
        name, n = base, 1
        while any(c.name == name for c in self):
            n += 1
            name = f"{base}.{n:03d}"
        c = Constraint(type, name)
        self.append(c)
        return c

    def get(self, name, default=None):
        for c in self:
            if c.name == name:
                return c
        return default

    def remove(self, c):
        if c in self:
            super().remove(c)

    def clear(self):
        del self[:]


class RigidBody:
    """替身 bpy.types.RigidBodyObject。真 bpy 里它只能由 ops 创建。"""

    def __init__(self):
        self.type = "ACTIVE"
        self.mass = 1.0
        self.collision_shape = "CONVEX_HULL"
        self.friction = 0.5
        self.restitution = 0.0
        self.use_margin = False
        self.collision_margin = 0.04
        self.kinematic = False
        self.enabled = True


class RigidBodyConstraint:
    def __init__(self):
        self.type = "FIXED"
        self.object1 = None
        self.object2 = None
        self.enabled = True
        self.use_breaking = False
        self.breaking_threshold = 10.0
        # 真 Blender 这个属性默认就是 True —— 替身必须跟着，
        # 否则「只能开不能关」那类 bug 在离线测试里永远看不出来。
        self.disable_collisions = True


class _FakeMatrix:
    """只够用的 matrix_world 替身：把父子链上的位移加起来。

    真 Blender 里刚体解算的结果只体现在 matrix_world 上，替身必须也有这个
    入口，否则 obj_info 在离线测试里会走进 None 分支，和真机行为分叉。
    """

    def __init__(self, ob):
        xyz = [0.0, 0.0, 0.0]
        cur = ob
        seen = set()
        while cur is not None and id(cur) not in seen:
            seen.add(id(cur))
            for i in range(3):
                xyz[i] += float(cur.location[i])
            cur = getattr(cur, "parent", None)
        self.translation = xyz
        self._euler = list(getattr(ob, "rotation_euler", (0.0, 0.0, 0.0)))

    def to_quaternion(self):
        """只给出「方向」，不含缩放 —— 真机上 to_quaternion() 就是这个语义。

        「沿自身坐标轴平移」靠它换算方向。替身要是把它做成单位四元数，
        局部坐标系在离线关就永远等于世界坐标系，测了等于没测。
        """
        from mathutils import Quaternion

        return Quaternion(self._euler)


class Object:
    def __init__(self, name, data=None):
        self.name = name
        self.data = data
        self.location = [0.0, 0.0, 0.0]
        self.rotation_euler = [0.0, 0.0, 0.0]
        self.scale = [1.0, 1.0, 1.0]
        self.parent = None
        self.modifiers = ModifierStack()
        self.users_collection: list = []
        self.animation_data = None
        self.hide_viewport = False
        self.hide_render = False
        self.hide_select = False
        self._selected = False
        self.constraints = ConstraintStack()

    @property
    def matrix_world(self):
        return _FakeMatrix(self)
        self.rigid_body = None
        self.rigid_body_constraint = None
        if isinstance(data, Mesh):
            data.users += 1

    @property
    def type(self):
        if isinstance(self.data, Mesh):
            return "MESH"
        if isinstance(self.data, Camera):
            return "CAMERA"
        if isinstance(self.data, Light):
            return "LIGHT"
        return "EMPTY"

    def select_set(self, value):
        self._selected = bool(value)

    def select_get(self):
        return self._selected

    def hide_get(self):
        return self.hide_viewport

    def hide_set(self, value):
        self.hide_viewport = bool(value)

    def keyframe_insert(self, data_path, frame=1, index=-1):
        if self.animation_data is None:
            self.animation_data = _AnimData()
        value = getattr(self, data_path, 0.0)
        action = self.animation_data.action
        values = value if isinstance(value, (list, tuple)) else [value]
        for i, v in enumerate(values):
            fc = None
            for c in action.fcurves:
                if c.data_path == data_path and c.array_index == i:
                    fc = c
                    break
            if fc is None:
                fc = action.fcurves.new(data_path, i)
            fc.keyframe_points = [kp for kp in fc.keyframe_points if kp.co[0] != frame]
            fc.keyframe_points.append(_KP((float(frame), float(v))))
            fc.keyframe_points.sort(key=lambda kp: kp.co[0])
        return True

    def animation_data_clear(self):
        self.animation_data = None


class Camera:
    def __init__(self, name):
        self.name = name
        self.lens = 50.0


class Light:
    def __init__(self, name, type="POINT"):  # noqa: A002
        self.name = name
        self.type = type
        self.energy = 1000.0
        self.color = (1.0, 1.0, 1.0)
        self.size = 0.1


class _Socket:
    def __init__(self, value):
        self.default_value = value


class _Node:
    def __init__(self, name, type, inputs):  # noqa: A002
        self.name = name
        self.type = type
        self.inputs = dict(inputs)


class _NodeTree:
    def __init__(self, nodes):
        self.nodes = nodes


class _Nodes(list):
    def get(self, name, default=None):
        for n in self:
            if n.name == name:
                return n
        return default

    def __getitem__(self, k):
        if isinstance(k, int):
            return list.__getitem__(self, k)
        got = self.get(k)
        if got is None:
            raise KeyError(k)
        return got


def _principled():
    return _Node("Principled BSDF", "BSDF_PRINCIPLED", {
        "Base Color": _Socket([0.8, 0.8, 0.8, 1.0]),
        "Metallic": _Socket(0.0),
        "Roughness": _Socket(0.5),
        "IOR": _Socket(1.45),
        "Alpha": _Socket(1.0),
        "Emission Color": _Socket([0.0, 0.0, 0.0, 1.0]),
        "Emission Strength": _Socket(0.0),
    })


class Material:
    def __init__(self, name):
        self.name = name
        self.diffuse_color = [0.8, 0.8, 0.8, 1.0]
        self.metallic = 0.0
        self.roughness = 0.5
        self._use_nodes = False
        self.node_tree = None

    @property
    def use_nodes(self):
        return self._use_nodes

    @use_nodes.setter
    def use_nodes(self, value):
        self._use_nodes = bool(value)
        if value and self.node_tree is None:
            nodes = _Nodes([_principled()])
            self.node_tree = _NodeTree(nodes)


class World:
    def __init__(self, name):
        self.name = name
        self.color = (0.05, 0.05, 0.05)
        self._use_nodes = False
        self.node_tree = None

    @property
    def use_nodes(self):
        return self._use_nodes

    @use_nodes.setter
    def use_nodes(self, value):
        self._use_nodes = bool(value)
        if value and self.node_tree is None:
            bg = _Node("Background", "BACKGROUND",
                       {"Color": _Socket([0.05, 0.05, 0.05, 1.0]),
                        "Strength": _Socket(1.0)})
            self.node_tree = _NodeTree(_Nodes([bg]))


class _ObjectsOf:
    def __init__(self, owner):
        self.owner = owner
        self._items: list[Object] = []

    def link(self, ob):
        if ob not in self._items:
            self._items.append(ob)
            ob.users_collection.append(self.owner)

    def unlink(self, ob):
        if ob in self._items:
            self._items.remove(ob)
        if self.owner in ob.users_collection:
            ob.users_collection.remove(self.owner)

    def get(self, name, default=None):
        for o in self._items:
            if o.name == name:
                return o
        return default

    def __iter__(self):
        return iter(list(self._items))

    def __len__(self):
        return len(self._items)


class Collection:
    def __init__(self, name):
        self.name = name
        self.objects = _ObjectsOf(self)
        self.children = _Children()


class _Children(list):
    def link(self, coll):
        if coll not in self:
            self.append(coll)


class _ImageSettings:
    def __init__(self):
        self.file_format = "PNG"


class _Render:
    def __init__(self):
        self.engine = "BLENDER_EEVEE_NEXT"
        self.resolution_x = 1920
        self.resolution_y = 1080
        self.resolution_percentage = 100
        self.fps = 24
        # 真 Blender 有这一项：23.976fps 存成 fps=24 / fps_base=1.001。
        # 替身缺了它，就测不出「忘记除 fps_base」这类错。
        self.fps_base = 1.0
        self.filepath = os.path.join(os.path.expanduser("~"), "render")
        self.image_settings = _ImageSettings()
        self.film_transparent = False


class _Markers(list):
    def new(self, name, frame=1):
        m = type("Marker", (), {"name": name, "frame": frame})()
        self.append(m)
        return m

    def get(self, name, default=None):
        for m in self:
            if m.name == name:
                return m
        return default


class _Cycles:
    samples = 64
    device = "CPU"


class _Eevee:
    taa_render_samples = 64


class _Cursor:
    def __init__(self):
        self.location = [0.0, 0.0, 0.0]


class Scene:
    def __init__(self, name="Scene"):
        self.name = name
        self.frame_current = 1
        self.frame_start = 1
        self.frame_end = 250
        self.render = _Render()
        self.cursor = _Cursor()
        self.collection = Collection("Scene Collection")
        self.camera = None
        self.world = None
        self.timeline_markers = _Markers()
        self.cycles = _Cycles()
        self.eevee = _Eevee()
        # 真 bpy 里这个初始就是 None，只能靠 bpy.ops.rigidbody.* 建出来。
        # 替身必须照抄这个语义，否则「刚体没有数据 API」在替身上就测不出来。
        self.rigidbody_world = None

    @property
    def objects(self):
        seen, out = set(), []
        stack = [self.collection]
        while stack:
            coll = stack.pop()
            for ob in coll.objects:
                if ob.name not in seen:
                    seen.add(ob.name)
                    out.append(ob)
            stack.extend(coll.children)
        return out

    def frame_set(self, frame):
        self.frame_current = int(frame)
        for cb in app.handlers.frame_change_pre:
            cb(self)
        for cb in app.handlers.frame_change_post:
            cb(self)


# --------------------------------------------------------------- 顶层模块
class _Data:
    def __init__(self):
        self.meshes = IDCollection(Mesh)
        self.objects = IDCollection(Object)
        self.materials = IDCollection(Material)
        self.collections = IDCollection(Collection)
        self.cameras = IDCollection(Camera)
        self.lights = IDCollection(Light)
        self.worlds = IDCollection(World)
        self.filepath = ""


class _ViewLayerObjects:
    active = None


class _ViewLayer:
    objects = _ViewLayerObjects()

    @staticmethod
    def update():
        """真机上这句是「把依赖图算一遍，刷新 matrix_world」。

        替身的 matrix_world 每次访问都现算，本来就不会过期，所以这里
        什么也不用做 —— 但必须**存在**，否则真机上正确的代码在离线关会炸。
        """
        return None


class _Context:
    def __init__(self, scene):
        self.scene = scene
        self.view_layer = _ViewLayer()
        self.preferences = type("P", (), {"addons": {}})()

    @property
    def collection(self):
        return self.scene.collection

    def copy(self):
        return {}

    def temp_override(self, **kw):
        context = self

        class _Ctx:
            def __enter__(self_inner):
                self_inner.old_active = context.view_layer.objects.active
                active = kw.get("active_object", kw.get("object"))
                if active is not None:
                    context.view_layer.objects.active = active
                return None

            def __exit__(self_inner, *a):
                context.view_layer.objects.active = self_inner.old_active
                return False

        return _Ctx()


def persistent(fn):
    """替身版 bpy.app.handlers.persistent：打个标记，供 load_file() 筛选。"""
    fn._bpy_persistent = True
    return fn


class _Handlers:
    NAMES = ("frame_change_pre", "frame_change_post", "depsgraph_update_post",
             "render_init", "render_pre", "render_post", "render_complete",
             "render_cancel", "load_post", "save_post", "undo_post", "redo_post")

    #: 真 bpy 把这个装饰器挂在 bpy.app.handlers 上
    persistent = staticmethod(persistent)

    def __init__(self):
        for name in self.NAMES:
            setattr(self, name, [])

    def _drop_non_persistent(self):
        """模拟 Blender 加载文件时的行为：没标 @persistent 的回调全部清掉。"""
        for name in self.NAMES:
            kept = [cb for cb in getattr(self, name)
                    if getattr(cb, "_bpy_persistent", False)]
            setattr(self, name, kept)


class _Timers:
    def __init__(self):
        self.registered = []

    def register(self, fn, first_interval=0.0, persistent=False):
        self.registered.append(fn)

    def is_registered(self, fn):
        return fn in self.registered

    def unregister(self, fn):
        if fn not in self.registered:
            raise ValueError("timer is not registered")
        self.registered.remove(fn)


class _App:
    version = (4, 2, 0)
    handlers = _Handlers()
    timers = _Timers()


class _RenderOps:
    @staticmethod
    def render(write_still=False, animation=False):
        sc = context.scene
        for cb in app.handlers.render_init:
            cb(sc)
        frames = [sc.frame_current]
        if animation:
            frames = list(range(sc.frame_start, sc.frame_end + 1))
        written = []
        for f in frames:
            sc.frame_current = f
            path = sc.render.filepath
            if animation or os.path.isdir(path) or path.endswith(("/", "\\")):
                path = os.path.join(path, f"{f:04d}.png")
            os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(b"\x89PNG\r\n\x1a\nFAKE-RENDER")
            written.append(path)
        for cb in app.handlers.render_complete:
            cb(sc)
        return {"FINISHED"}


class _RigidBodyWorld:
    def __init__(self, collection, constraints):
        self.collection = collection
        self.constraints = constraints
        self.time_scale = 1.0
        self.substeps_per_frame = 10
        self.solver_iterations = 10
        self.enabled = True


class _RigidBodyOps:
    """替身刚体 ops。真 bpy 同样只能走 ops —— 没有数据 API 可以直接建。"""

    @staticmethod
    def _world():
        sc = scene
        if sc.rigidbody_world is None:
            coll = data.collections.new("RigidBodyWorld")
            cons = data.collections.new("RigidBodyConstraints")
            sc.rigidbody_world = _RigidBodyWorld(coll, cons)
        return sc.rigidbody_world

    @staticmethod
    def object_add(type="ACTIVE"):  # noqa: A002
        ob = context.view_layer.objects.active
        if ob is None:
            raise RuntimeError("rigidbody.object_add: 没有活动物体")
        w = _RigidBodyOps._world()
        ob.rigid_body = RigidBody()
        ob.rigid_body.type = type
        if ob not in list(w.collection.objects):
            w.collection.objects.link(ob)
        return {"FINISHED"}

    @staticmethod
    def object_remove():
        ob = context.view_layer.objects.active
        if ob is None or ob.rigid_body is None:
            return {"CANCELLED"}
        w = scene.rigidbody_world
        if w is not None:
            try:
                w.collection.objects.unlink(ob)
            except Exception:  # noqa: BLE001
                pass
        ob.rigid_body = None
        return {"FINISHED"}

    @staticmethod
    def constraint_add(type="FIXED"):  # noqa: A002
        ob = context.view_layer.objects.active
        if ob is None:
            raise RuntimeError("rigidbody.constraint_add: 没有活动物体")
        w = _RigidBodyOps._world()
        ob.rigid_body_constraint = RigidBodyConstraint()
        ob.rigid_body_constraint.type = type
        if ob not in list(w.constraints.objects):
            w.constraints.objects.link(ob)
        return {"FINISHED"}


class _ObjectOps:
    @staticmethod
    def modifier_apply(modifier=""):
        ob = context.view_layer.objects.active
        if ob is None:
            raise RuntimeError("modifier_apply: 没有活动物体")
        mod = ob.modifiers.get(modifier)
        if mod is None:
            raise RuntimeError(f"modifier_apply: 找不到修改器 {modifier}")
        ob.modifiers.remove(mod)
        return {"FINISHED"}

    @staticmethod
    def select_all(action="SELECT"):
        for ob in data.objects:
            if action == "DESELECT":
                ob.select_set(False)
            elif action == "SELECT":
                ob.select_set(True)
            elif action == "INVERT":
                ob.select_set(not ob.select_get())
        return {"FINISHED"}

    @staticmethod
    def origin_set(type="ORIGIN_GEOMETRY", center="MEDIAN"):  # noqa: A002
        """把原点挪到几何中心：原点加上网格重心，顶点再减掉同样的量。

        替身要算对这一步，否则「挪原点」在离线关看不出任何变化，
        等于这个词没被测到。
        """
        for ob in data.objects:
            if not ob.select_get():
                continue
            me = getattr(ob, "data", None)
            if me is None or not getattr(me, "vertices", None):
                continue
            if type == "ORIGIN_CURSOR":
                cur = context.scene.cursor.location
                d = [cur[i] - ob.location[i] for i in range(3)]
            else:
                n = len(me.vertices)
                d = [sum(v.co[i] for v in me.vertices) / n for i in range(3)]
            for v in me.vertices:
                v.co = [v.co[i] - d[i] for i in range(3)]
            ob.location = [ob.location[i] + d[i] for i in range(3)]
        return {"FINISHED"}

    @staticmethod
    def modifier_move_to_index(modifier="", index=0):
        return {"FINISHED"}


class _EdOps:
    @staticmethod
    def undo_push(message=""):
        return {"FINISHED"}


class _Ops:
    render = _RenderOps()
    object = _ObjectOps()
    ed = _EdOps()
    rigidbody = _RigidBodyOps()


class _Path:
    @staticmethod
    def abspath(p):
        return os.path.abspath(os.path.expanduser(str(p).replace("//", "")))


class _Utils:
    @staticmethod
    def register_class(cls):
        return None

    @staticmethod
    def unregister_class(cls):
        return None


data = _Data()
scene = Scene()
context = _Context(scene)
app = _App()
ops = _Ops()
path = _Path()
utils = _Utils()
types = type("types", (), {"Scene": Scene, "Panel": object, "Operator": object,
                           "AddonPreferences": object})
props = None


def reset():
    """清空场景，便于测试之间互不影响。"""
    global data, scene, context
    data = _Data()
    scene = Scene()
    context = _Context(scene)
    app.handlers.__init__()


def load_file():
    """模拟「打开一个 .blend」：换掉场景数据，并丢掉非 persistent 的 handler。

    真 Blender 就是这么干的 —— 没标 @persistent 的回调在加载后全部消失。
    """
    global data, scene, context
    data = _Data()
    scene = Scene()
    context = _Context(scene)
    app.handlers._drop_non_persistent()

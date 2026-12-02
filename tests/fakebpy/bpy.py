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
    __slots__ = ("co", "select", "index")

    def __init__(self, co, index=0):
        self.co = list(co)
        self.select = False
        self.index = index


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


class Mesh:
    def __init__(self, name):
        self.name = name
        self.vertices: list[_El] = []
        self.edges: list[_Edge] = []
        self.polygons: list[_Poly] = []
        self.materials: list = []
        self.users = 0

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
    "MIRROR": {"use_axis": [True, False, False], "use_clip": False},
    "BEVEL": {"width": 0.1, "segments": 1},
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
        self._selected = False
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


class Scene:
    def __init__(self, name="Scene"):
        self.name = name
        self.frame_current = 1
        self.frame_start = 1
        self.frame_end = 250
        self.render = _Render()
        self.collection = Collection("Scene Collection")
        self.camera = None
        self.world = None
        self.timeline_markers = _Markers()
        self.cycles = _Cycles()
        self.eevee = _Eevee()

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
        class _Ctx:
            def __enter__(self_inner):
                return None

            def __exit__(self_inner, *a):
                return False

        return _Ctx()


class _Handlers:
    def __init__(self):
        for name in ("frame_change_pre", "frame_change_post", "depsgraph_update_post",
                     "render_init", "render_pre", "render_post", "render_complete",
                     "render_cancel", "load_post", "save_post", "undo_post", "redo_post"):
            setattr(self, name, [])


class _Timers:
    def __init__(self):
        self.registered = []

    def register(self, fn, first_interval=0.0, persistent=False):
        self.registered.append(fn)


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


class _ObjectOps:
    @staticmethod
    def modifier_apply(modifier=""):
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

"""渲染流程：引擎、分辨率、输出、相机、灯光、出图。"""

from __future__ import annotations

import math
import os

from ..core.registry import A, O, OpError, op
from . import _bl

# 同一个引擎在不同 Blender 里叫法不同：4.2–4.5 是 BLENDER_EEVEE_NEXT，
# 5.0 起又改回 BLENDER_EEVEE。按顺序试，谁能设上算谁的。
ENGINES = {
    "eevee": ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"),
    "eevee_next": ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"),
    "eevee_legacy": ("BLENDER_EEVEE",),
    "cycles": ("CYCLES",),
    "workbench": ("BLENDER_WORKBENCH",),
}

# Blender 5.3 ImageFormatSettings.file_format identifiers. RNA enums vary by
# Blender version/build, so the active installation remains authoritative.
IMAGE_FORMATS = (
    "AVIF", "JPEG", "OPEN_EXR", "PNG", "WEBP", "BMP", "CINEON", "DPX",
    "IRIS", "JPEG2000", "HDR", "TARGA", "TARGA_RAW", "TIFF",
    "OPEN_EXR_MULTILAYER", "FFMPEG",
)
LIGHT_TYPE_IDS = ("POINT", "SUN", "SPOT", "AREA")
LIGHT_TYPES = {"点光": "POINT", "日光": "SUN", "太阳": "SUN", "聚光": "SPOT",
               "面光": "AREA", "区域光": "AREA",
               "point": "POINT", "sun": "SUN", "spot": "SPOT", "area": "AREA"}


def _set_engine(sc, engine: str) -> str:
    key = str(engine).strip().lower()
    candidates = ENGINES.get(key) or (str(engine).upper(),)
    last = None
    for name in candidates:
        try:
            sc.render.engine = name
            return name
        except Exception as exc:  # noqa: BLE001
            last = exc
    raise OpError("blender_error",
                  detail=f"engine '{engine}'：这个 Blender 版本不认识 "
                         f"{' / '.join(candidates)}（{last}）")


@op("render.engine", args=(A("engine", "string",
                                "内置别名：eevee / eevee_next / eevee_legacy / cycles / workbench；"
                                "也可写当前 Blender 已注册的引擎 ID（可用引擎因安装而异）"),
                           A("samples", "int", "采样数：越大越干净也越慢")),
    opts=(O("device", "string", None, "Cycles 设备：CPU 或 GPU",
            choices=("CPU", "GPU")),),
    returns="dict", doc="选渲染引擎，并定采样数",
    examples=('渲染引擎 "eevee" 32',))
def render_engine(engine, samples=None, device=None):
    sc = _bl.scene()
    name = _set_engine(sc, engine)
    if samples is not None:
        if hasattr(sc, "cycles") and name == "CYCLES":
            sc.cycles.samples = int(samples)
        elif hasattr(sc, "eevee"):
            for attr in ("taa_render_samples", "taa_samples"):
                if hasattr(sc.eevee, attr):
                    setattr(sc.eevee, attr, int(samples))
                    break
    if device is not None and hasattr(sc, "cycles"):
        sc.cycles.device = str(device).upper()
    return {"engine": sc.render.engine, "samples": samples, "device": device}


@op("render.resolution", args=(A("width", "int", "宽（像素）"), A("height", "int", "高（像素）")),
    opts=(O("percentage", "int", None, "按百分比缩放，做草稿时调小"),),
    returns="dict", doc="设定出图尺寸",
    examples=("分辨率 1920 1080", "分辨率.百分比:50 1920 1080"))
def render_resolution(width, height=None, percentage=None):
    r = _bl.scene().render
    r.resolution_x = int(width)
    if height is not None:
        r.resolution_y = int(height)
    if percentage is not None:
        r.resolution_percentage = int(percentage)
    return {"width": int(r.resolution_x), "height": int(r.resolution_y),
            "percentage": int(getattr(r, "resolution_percentage", 100))}


@op("render.output", args=(A("path", "string", "输出路径（文件或目录）"),),
    opts=(O("format", "string", None,
            "当前 Blender ImageFormatSettings.file_format 的枚举标识符；版本可能不同",
            choices=IMAGE_FORMATS),
          O("transparent", "bool", None, "透明背景")),
    returns="dict", doc="设置渲染输出路径与格式")
def render_output(path, format=None, transparent=None):  # noqa: A002
    r = _bl.scene().render
    r.filepath = os.path.expanduser(str(path))
    if format is not None:
        r.image_settings.file_format = str(format).upper()
    if transparent is not None:
        try:
            r.film_transparent = bool(transparent)
        except Exception:  # noqa: BLE001
            pass
    return {"path": r.filepath,
            "format": getattr(r.image_settings, "file_format", "")}


@op("render.camera", args=(A("location", "vec3", "相机放在哪 [x y z]"),
                           A("target", "vec3", "镜头看向哪 [x y z]")),
    opts=(O("rotation", "vec3", None, "直接给旋转（角度制），给了就不看 target"),
          O("lens", "number", None, "焦距 mm"),
          O("name", "string", None, "相机名称"),
          O("active", "bool", True, "设为场景活动相机")),
    returns="dict", doc="架相机：放在哪、看向哪",
    examples=("设置相机 [7 -7 4] [0 0 1.5]",))
def render_camera(location, target=None, rotation=None, lens=None,
                  name=None, active=True):
    b = _bl.bpy()
    sc = _bl.scene()
    cam_name = name or "Camera"
    ob = b.data.objects.get(cam_name)
    if ob is None or getattr(ob, "type", "") != "CAMERA":
        cam = b.data.cameras.new(cam_name)
        ob = b.data.objects.new(cam_name, cam)
        _bl.target_collection().objects.link(ob)
    ob.location = tuple(location)
    if rotation is not None:
        ob.rotation_euler = tuple(math.radians(a) for a in rotation)
    elif target is not None:
        ob.rotation_euler = _look_at(tuple(location), tuple(target))
    if lens is not None and hasattr(ob.data, "lens"):
        ob.data.lens = float(lens)
    if active:
        sc.camera = ob
    return {"name": ob.name, "location": [round(float(c), 6) for c in ob.location],
            "rotation": [round(math.degrees(a), 3) for a in ob.rotation_euler],
            "lens": float(getattr(ob.data, "lens", 50.0))}


def _look_at(eye, target):
    from mathutils import Vector

    dx, dy, dz = (target[0] - eye[0], target[1] - eye[1], target[2] - eye[2])
    direction = Vector((dx, dy, dz))
    if direction.length <= 1e-12:
        return (0.0, 0.0, 0.0)
    # Blender 相机沿本地 -Z 看、+Y 朝上；直接用旧 Euler 方位角公式会
    # 在部分象限把相机转向目标的反方向。真机优先用 Blender 的 track 四元数。
    try:
        return tuple(direction.to_track_quat("-Z", "Y").to_euler())
    except AttributeError:  # 离线 mathutils 替身没有 to_track_quat
        horizontal = math.hypot(dx, dy)
        rx = math.atan2(horizontal, -dz)
        rz = math.atan2(dy, dx) - math.pi / 2 if horizontal else 0.0
        return (rx, 0.0, rz)


@op("render.light",
    args=(A("type", "string",
            "灯型 ID：POINT/SUN/SPOT/AREA；中文别名：点光/日光/太阳/聚光/面光/区域光，"
            "英文别名：point/sun/spot/area",
            choices=LIGHT_TYPE_IDS),
          A("location", "any", "放在哪 [x y z]；给一批位置就布一排灯"),
          A("energy", "number", "亮度（瓦）")),
    opts=(O("color", "color", None, "灯光颜色"),
          O("size", "number", None, "面光源尺寸 / 光斑大小"),
          O("name", "string", None, "灯光名称（一批时用 ### 模板，如 灯_###）")),
    returns="any", doc="布一盏灯；给一批位置就布一排（.名称 支持 ### 模板）",
    examples=('添加灯光 "面光" [4 -4 6] 900',
              '添加灯光.名称: "灯_###" "点光" [[0 0 3] [2 0 3]] 200'))
def render_light(type, location=None, energy=None, color=None, size=None, name=None):  # noqa: A002
    raw = str(type).strip()
    kind = LIGHT_TYPES.get(raw.lower(), LIGHT_TYPES.get(raw, raw.upper()))  # noqa: A001
    b = _bl.bpy()
    ltype = str(kind).upper()

    spots = [None] if location is None else _bl.vec3_rows(
        location, op_id="render.light", param="location")
    total = len(spots)

    def one(spot, label):
        ob = b.data.objects.get(label)
        if ob is None or getattr(ob, "type", "") != "LIGHT":
            data = b.data.lights.new(label, type=ltype)
            ob = b.data.objects.new(label, data)
            _bl.target_collection().objects.link(ob)
        else:
            try:
                ob.data.type = ltype
            except Exception:  # noqa: BLE001
                pass
        if spot is not None:
            ob.location = tuple(spot)
        if energy is not None:
            ob.data.energy = float(energy)
        if color is not None:
            ob.data.color = tuple(color[:3])
        if size is not None and hasattr(ob.data, "size"):
            ob.data.size = float(size)
        return {"name": ob.name, "type": ltype,
                "location": [round(float(c), 6) for c in ob.location],
                "energy": float(getattr(ob.data, "energy", 0.0))}

    out = []
    for i, spot in enumerate(spots):
        if spot is not None and (not isinstance(spot, (list, tuple)) or len(spot) != 3):
            raise OpError("bad_type", op="render.light", param="location",
                          expect="三维坐标 [x y z]", got=str(spot))
        if name and "###" in name:
            label = name.replace("###", f"{i + 1:03d}")
        elif name and total > 1:
            label = f"{name}_{i + 1:02d}"
        else:
            label = name or ltype.title()
        out.append(one(spot, label))
    return out[0] if len(out) == 1 else out


@op("render.world", args=(A("color", "color", "背景色"),
                          A("strength", "number", "环境光强度")),
    opts=(O("transparent", "bool", None, "透明背景（出 PNG 抠图用）"),),
    returns="dict", doc="设定世界背景色与环境光",
    examples=("世界背景 [0.03 0.04 0.06] 0.6",))
def render_world(color, strength=None, transparent=None):
    b = _bl.bpy()
    sc = _bl.scene()
    world = sc.world
    if world is None:
        world = b.data.worlds.new("World")
        sc.world = world
    try:
        world.use_nodes = True
        bg = world.node_tree.nodes["Background"]
        bg.inputs["Color"].default_value = color
        if strength is not None:
            bg.inputs["Strength"].default_value = float(strength)
    except Exception:  # noqa: BLE001
        if hasattr(world, "color"):
            world.color = tuple(color[:3])
    # 这个选项以前只是声明了、收了参，函数体里压根没用过。
    if transparent is not None:
        try:
            _bl.scene().render.film_transparent = bool(transparent)
        except Exception:  # noqa: BLE001
            pass
    return {"world": world.name, "color": list(color), "strength": strength,
            "transparent": bool(getattr(sc.render, "film_transparent", False))}


@op("render.still", args=(A("path", "string", "输出文件路径，可为 null 用当前设置", nullable=True),),
    opts=(O("write", "bool", True, "渲染后立即写盘"),),
    returns="dict", doc="渲染当前帧（出静帧）")
def render_still(path=None, write=True):
    b = _bl.bpy()
    sc = _bl.scene()
    if path:
        sc.render.filepath = os.path.expanduser(str(path))
    try:
        b.ops.render.render(write_still=bool(write))
    except Exception as exc:  # noqa: BLE001
        raise OpError("blender_error", detail=f"render: {exc}") from exc
    return {"path": sc.render.filepath, "frame": int(sc.frame_current)}


@op("render.animation", args=(A("path", "string", "输出目录，写 null 用当前设置", nullable=True),),
    opts=(O("start", "int", None, "从第几帧"), O("end", "int", None, "到第几帧")),
    returns="dict", doc="渲染整段动画")
def render_animation(path=None, start=None, end=None):
    b = _bl.bpy()
    sc = _bl.scene()
    if path:
        sc.render.filepath = os.path.expanduser(str(path))
    if start is not None:
        sc.frame_start = int(start)
    if end is not None:
        sc.frame_end = int(end)
    try:
        b.ops.render.render(animation=True)
    except Exception as exc:  # noqa: BLE001
        raise OpError("blender_error", detail=f"render animation: {exc}") from exc
    return {"path": sc.render.filepath, "start": int(sc.frame_start),
            "end": int(sc.frame_end)}

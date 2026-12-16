#!/usr/bin/env python3
"""Execute every public zh-Hans vocabulary example in a real Blender runtime.

The example strings are loaded from the generated zh-Hans JSON (the artifact
users receive), not re-created from registry examples. Each runs in a fresh
small, representative fixture scene through the embedded Arturo interpreter
and Blender main-thread dispatcher.

    blender -b --factory-startup --python tests/run_vocab_examples.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

import bpy

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "addon"))

from arturo_blender.core.dispatch import DISPATCHER  # noqa: E402
from arturo_blender.core.embedded import EmbeddedRun  # noqa: E402
from arturo_blender.core.events import BUS  # noqa: E402
from arturo_blender.core.service import SERVICE  # noqa: E402
from arturo_blender.ops import _bl  # noqa: E402,F401


_ORIGINAL_INVOKE = EmbeddedRun._invoke


def _record_invoke(self, op_id, params, opts):
    """Let the audit prove each operation's *own* example called that op."""
    calls = getattr(self, "_vocab_example_op_ids", None)
    if calls is None:
        calls = []
        self._vocab_example_op_ids = calls
    calls.append(op_id)
    result = _ORIGINAL_INVOKE(self, op_id, params, opts)
    results = getattr(self, "_vocab_example_results", None)
    if results is None:
        results = []
        self._vocab_example_results = results
    results.append((op_id, result))
    return result


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def key_value(obj, path: str, frame: int):
    for curve in _bl.action_fcurves(obj):
        if curve.data_path == path:
            for point in curve.keyframe_points:
                if abs(float(point.co[0]) - frame) < 1e-4:
                    return float(point.co[1])
    return None


def load_pack() -> dict:
    path = ROOT / "addon" / "arturo_blender" / "vocab" / "zh-Hans.json"
    return json.loads(path.read_text(encoding="utf-8"))


def cube_mesh(name: str):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(
        [(-1, -1, -1), (-1, -1, 1), (-1, 1, -1), (-1, 1, 1),
         (1, -1, -1), (1, -1, 1), (1, 1, -1), (1, 1, 1)],
        [],
        [(0, 2, 6, 4), (1, 5, 7, 3), (0, 1, 3, 2),
         (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6)],
    )
    mesh.update()
    return mesh


def make_fixture() -> None:
    """Seed named objects/materials needed by short, copyable word examples."""
    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = 1
    scene.frame_set(1)
    scene.render.resolution_x = 16
    scene.render.resolution_y = 16
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = "/tmp/arturo-public-animation-"
    try:
        scene.render.engine = "BLENDER_EEVEE"
    except Exception:  # pragma: no cover - engine identifiers vary by Blender
        pass

    cube_names = (
        "柱子", "板", "墙", "窗洞", "碎块", "碎块_2", "球", "风车",
        "轮子", "车身", "目标", "岩石", "高模", "火箭", "杯子", "椅子",
        "碎石", "碎了的石头", "灯", "零件_甲", "零件_乙", "shard_1",
        "ground_1", "翼_测试", "辅助_测试", "焦点",
    )
    cube_template = cube_mesh("AuditCubeTemplate")
    objects = {}
    for index, name in enumerate(cube_names):
        mesh = cube_template.copy()
        mesh.name = name + "Mesh"
        obj = bpy.data.objects.new(name, mesh)
        scene.collection.objects.link(obj)
        obj.location = (float(index * 3), 0.0, 0.0)
        objects[name] = obj

    # These two are the local-neighbour fixture for the rigid-body examples.
    objects["碎块"].location = (0.0, 0.0, 1.0)
    objects["碎块_2"].location = (0.1, 0.0, 1.0)

    # An 8-sided cylinder gives the documented axial edge index 12 used by 环切.
    bpy.ops.mesh.primitive_cylinder_add(vertices=8, radius=1.0, depth=2.0,
                                        location=(60.0, 0.0, 1.0))
    body = bpy.context.object
    body.name = "机身"

    # A camera and light make the two tiny render examples genuinely executable.
    cam_data = bpy.data.cameras.new("摄像机")
    camera = bpy.data.objects.new("摄像机", cam_data)
    scene.collection.objects.link(camera)
    camera.location = (6.0, -6.0, 5.0)
    camera.rotation_euler = (0.9, 0.0, 0.8)
    scene.camera = camera
    light_data = bpy.data.lights.new("AuditArea", type="AREA")
    light = bpy.data.objects.new("AuditArea", light_data)
    scene.collection.objects.link(light)
    light.location = (4.0, -4.0, 6.0)

    # Collection query/link examples.
    building = bpy.data.collections.new("建筑")
    scene.collection.children.link(building)
    building.objects.link(objects["柱子"])
    building.objects.link(objects["板"])

    # Modifier examples need a stable named stack with at least two entries.
    pillar = objects["柱子"]
    bevel = pillar.modifiers.new(name="Bevel", type="BEVEL")
    bevel.width = 0.02
    subsurf = pillar.modifiers.new(name="Subsurf", type="SUBSURF")
    subsurf.levels = 1
    pillar.modifiers.new(name="Solidify", type="SOLIDIFY")

    # Materials used by assignment/edit/delete examples.
    for name in ("红陶", "测试材质", "待删除材质"):
        bpy.data.materials.new(name=name)

    # Animation curves are pre-seeded so query/interpolation/clear examples
    # exercise non-empty data; the key examples also work on a clean object.
    for frame, z in ((1, 0.0), (24, 1.0)):
        pillar.location.z = z
        pillar.keyframe_insert(data_path="location", frame=frame)
    bpy.context.view_layer.update()

    # Rigid-body world plus two active pieces for set/enable/world/pair examples.
    for name in ("碎块", "碎块_2"):
        obj = objects[name]
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.rigidbody.object_add()

    # Export/import helpers are confined to the system temp directory.
    os.environ["ARTURO_BLENDER_OUT"] = tempfile.gettempdir()


def reset_fixture() -> None:
    BUS.clear()
    _bl._SELECTION.clear()
    _bl._LAST_KIND.clear()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    make_fixture()


def prepare_public_example(label: str) -> None:
    """Seed topology or Edit Mode selections required by public examples."""
    if label in {"mesh.selectRing", "mesh.selectLoop"}:
        # Both examples use the same horizontal edge seed so their native
        # Blender operators can be compared: edge ring spreads across adjacent
        # rows, while edge loop follows the seed direction along its row.
        body = bpy.data.objects["机身"]
        verts = [(-2 + x, -2 + y, 0.0) for y in range(5) for x in range(5)]
        faces = []
        for y in range(4):
            for x in range(4):
                a = y * 5 + x
                faces.append((a, a + 1, a + 6, a + 5))
        grid = bpy.data.meshes.new("VocabularyLoopGrid")
        grid.from_pydata(verts, [], faces)
        grid.update()
        body.data = grid
        return
    if label not in {"object.selected", "mesh.extrude"}:
        return
    import bmesh  # noqa: PLC0415

    active = bpy.context.object
    if active is not None and active.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.object.select_all(action="DESELECT")
    ob = bpy.data.objects["板"]
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    # 有意留一个旧缓存编号，确保读取和后续管道都使用当前 BMesh 选区。
    _bl.set_selection(ob.name, "faces", [5])
    bpy.context.tool_settings.mesh_select_mode = (False, False, True)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="DESELECT")

    bm = bmesh.from_edit_mesh(ob.data)
    bm.faces.ensure_lookup_table()
    bm.faces.index_update()
    for face in bm.faces:
        face.select_set(face.index in {1, 4})
    bmesh.update_edit_mesh(ob.data, loop_triangles=False, destructive=False)


def cleanup_public_example(label: str) -> None:
    if label not in {"object.selected", "mesh.extrude"}:
        return
    ob = bpy.data.objects.get("板")
    if ob is not None and ob.mode != "OBJECT":
        bpy.context.view_layer.objects.active = ob
        bpy.ops.object.mode_set(mode="OBJECT")


# 单条示例的超时只是「卡死」的兜底，不是性能断言。渲染那条（渲染静帧）在没有
# 显卡的机器上要等 EEVEE 第一次编译着色器，软件渲染（llvmpipe）会花到一分钟，
# 45 秒会把「慢」误判成「挂」。给足时间，真挂了照样会被抓住。
EXAMPLE_TIMEOUT_SECONDS = 180.0


def run_source(source: str, name: str, timeout: float = EXAMPLE_TIMEOUT_SECONDS):
    run = SERVICE.run_source(source, locale="zh-Hans", name=name)
    started = time.monotonic()
    while run.running and time.monotonic() - started < timeout:
        if DISPATCHER.pump() == 0:
            time.sleep(0.003)
    DISPATCHER.pump()
    if run.running:
        run.stop()
        DISPATCHER.pump()
        return (None, list(run.lines), time.monotonic() - started,
                list(getattr(run, "_vocab_example_op_ids", [])),
                list(getattr(run, "_vocab_example_results", [])))
    rc = run.wait(1)
    return (rc, list(run.lines), time.monotonic() - started,
            list(getattr(run, "_vocab_example_op_ids", [])),
            list(getattr(run, "_vocab_example_results", [])))


def main() -> int:
    os.chdir(ROOT)
    pack = load_pack()
    hidden = set(pack.get("hidden") or ())
    public = [(op_id, entry) for op_id, entry in pack.get("ops", {}).items()
              if op_id not in hidden and not entry.get("hidden")]
    runtime = pack.get("runtimeDocs") or {}
    checks: list[tuple[str, str]] = []

    for op_id, entry in public:
        examples = entry.get("example") or []
        examples = [examples] if isinstance(examples, str) else list(examples)
        check(len(examples) == 1, f"{op_id} must have exactly one example, got {len(examples)}")
        checks.append((op_id, examples[0]))
    for key, spec in runtime.items():
        examples = list(spec.get("examples") or [])
        check(len(examples) == 1, f"runtime.{key} must have exactly one example, got {len(examples)}")
        checks.append((f"runtime.{key}", examples[0]))
    check(len(public) == 138 and len(runtime) == 4 and len(checks) == 142,
          f"expected 138 ops + 4 runtime words = 142 examples; got {len(public)} + {len(runtime)} = {len(checks)}")

    # Instrument the interpreter's operation dispatch for the duration of this
    # audit. A zero exit code is insufficient: Arturo can successfully parse a
    # malformed example as a no-op, and another valid word could otherwise make
    # a typo in the example look like a pass.
    EmbeddedRun._invoke = _record_invoke
    SERVICE.start(locale="zh-Hans")
    failures: list[tuple[str, int | None, str, list[str]]] = []
    try:
        total = len(checks)
        for index, (label, example) in enumerate(checks, 1):
            reset_fixture()
            prepare_public_example(label)
            mode_after = None
            try:
                rc, lines, elapsed, called, results = run_source(
                    example, f"public-example-{label}.art")
                target = bpy.data.objects.get("板")
                mode_after = getattr(target, "mode", None) if target else None
            finally:
                cleanup_public_example(label)
            is_runtime = label.startswith("runtime.")
            no_op = any("脚本跑完了，但一个操作也没执行" in line for line in lines)
            missing_target = not is_runtime and label not in called
            no_runtime_activity = is_runtime and not called and not any(
                line and not line.startswith("---") for line in lines)
            postcondition_error = None
            if label == "mesh.move" and rc == 0:
                # This example runs a default incremental component move, then
                # `.位置` absolute positioning. Check the real world-space
                # vertex coordinates so a silently ignored/mis-mapped option
                # cannot pass merely because the operation was invoked.
                obj = bpy.data.objects.get("板")
                if obj is None:
                    postcondition_error = "mesh.move example lost its 板 fixture"
                else:
                    bpy.context.view_layer.update()
                    for index, expected in ((0, (0.0, 0.0, 1.0)),
                                            (1, (1.0, 0.0, 1.0))):
                        actual = obj.matrix_world @ obj.data.vertices[index].co
                        if any(abs(float(actual[axis]) - expected[axis]) > 1e-5
                               for axis in range(3)):
                            postcondition_error = (
                                f".位置 did not set vertex {index} to {expected}; "
                                f"got {tuple(actual)}")
                            break
            elif label == "object.selected" and rc == 0:
                selected = next((value for op_id, value in results
                                 if op_id == "object.selected"), None)
                if (not isinstance(selected, dict)
                        or selected.get("count") != 2
                        or selected.get("indices") != [1, 4]):
                    postcondition_error = (
                        "live Edit Mode selection should be [1, 4], got "
                        f"{selected!r}")
            elif label == "mesh.extrude" and rc == 0:
                selected = next((value for op_id, value in results
                                 if op_id == "object.selected"), None)
                extruded = next((value for op_id, value in results
                                 if op_id == "mesh.extrude"), None)
                obj = bpy.data.objects.get("板")
                face_count = len(obj.data.polygons) if obj is not None else 0
                if (not isinstance(selected, dict)
                        or selected.get("indices") != [1, 4]
                        or not isinstance(extruded, dict)
                        or extruded.get("extruded") != 2
                        or extruded.get("addedFaces", 0) <= 0
                        or face_count <= 6):
                    postcondition_error = (
                        "expected the live faces [1, 4] to extrude; "
                        f"selection={selected!r}, result={extruded!r}, "
                        f"mesh faces={face_count}")
                elif mode_after != "EDIT":
                    postcondition_error = (
                        f"extrusion should restore Edit Mode, got {mode_after!r}")
            elif label in {"mesh.selectRing", "mesh.selectLoop"} and rc == 0:
                ob = bpy.data.objects.get("机身")
                selected = next((value for op_id, value in results
                                 if op_id == label and isinstance(value, dict)
                                 and value.get("kind") == "edges"), None)
                expected = ([4, 6, 17, 26, 35]
                            if label == "mesh.selectRing" else [3, 6, 9, 12])
                actual = (_bl.get_selection(ob, "edges", False)
                          if ob is not None else [])
                if (ob is None
                        or ob.mode != "OBJECT"
                        or not isinstance(selected, dict)
                        or selected.get("kind") != "edges"
                        or selected.get("count") != len(expected)
                        or actual != expected):
                    postcondition_error = (
                        "parallel ring and edge loop must follow distinct native paths; "
                        f"{label} result={selected!r}, selected={actual}, "
                        f"expected={expected}, mode={getattr(ob, 'mode', None)!r}")
            elif label == "modifier.bevel" and rc == 0:
                bevel_results = [value for op_id, value in results
                                 if op_id == "modifier.bevel"]
                named_results = {value.get("name"): value for value in bevel_results
                                 if isinstance(value, dict) and value.get("name")}

                uniform_obj = bpy.data.objects.get("Cube")
                uniform_mod = (uniform_obj.modifiers.get("Bevel")
                               if uniform_obj is not None else None)
                edge_layer = (uniform_obj.data.attributes.get("bevel_weight_edge")
                              if uniform_obj is not None else None)
                edge_weighted = ([i for i, item in enumerate(edge_layer.data)
                                  if float(item.value) > 0.5]
                                 if edge_layer is not None else [])

                edge_array_obj = bpy.data.objects.get("逐边倒角")
                edge_array_result = named_results.get("逐边倒角")
                per_edge = (edge_array_result.get("bevels", [])
                            if isinstance(edge_array_result, dict) else [])
                expected_edges = [(8, 0.1, 1), (9, 0.2, 2),
                                  (10, 0.3, 3), (11, 0.4, 4)]
                actual_edges = [
                    (item.get("edge"), round(float(item.get("width", -1)), 6),
                     item.get("segments")) for item in per_edge
                ]

                point_scalar_obj = bpy.data.objects.get("点倒角示例")
                point_scalar_mod = (point_scalar_obj.modifiers.get("Bevel")
                                     if point_scalar_obj is not None else None)
                point_layer = (point_scalar_obj.data.attributes.get("bevel_weight_vert")
                                if point_scalar_obj is not None else None)
                point_weighted = ([i for i, item in enumerate(point_layer.data)
                                    if float(item.value) > 0.5]
                                   if point_layer is not None else [])

                point_array_obj = bpy.data.objects.get("逐点倒角")
                point_array_result = named_results.get("逐点倒角")
                per_point = (point_array_result.get("bevels", [])
                              if isinstance(point_array_result, dict) else [])
                actual_points = [
                    (item.get("point"), round(float(item.get("width", -1)), 6),
                     item.get("segments")) for item in per_point
                ]

                face_scalar_obj = bpy.data.objects.get("面倒角示例")
                face_scalar_mod = (face_scalar_obj.modifiers.get("Bevel")
                                   if face_scalar_obj is not None else None)
                face_layer = (face_scalar_obj.data.attributes.get("bevel_weight_edge")
                              if face_scalar_obj is not None else None)
                face_weighted = ([i for i, item in enumerate(face_layer.data)
                                  if float(item.value) > 0.5]
                                 if face_layer is not None else [])

                face_array_obj = bpy.data.objects.get("逐面倒角")
                face_array_result = named_results.get("逐面倒角")
                per_face = (face_array_result.get("bevels", [])
                            if isinstance(face_array_result, dict) else [])
                actual_faces = [
                    (item.get("face"), round(float(item.get("width", -1)), 6),
                     item.get("segments")) for item in per_face
                ]

                if (len(bevel_results) != 6
                        or named_results.get("Cube") is None
                        or uniform_mod is None
                        or uniform_mod.limit_method != "WEIGHT"
                        or abs(float(uniform_mod.width) - 0.5) > 1e-6
                        or int(uniform_mod.segments) != 3
                        or edge_weighted != [8, 9, 10, 11]
                        or edge_array_obj is None
                        or not isinstance(edge_array_result, dict)
                        or edge_array_result.get("modifier") is not None
                        or edge_array_result.get("applied") is not True
                        or actual_edges != expected_edges
                        or len(edge_array_obj.data.polygons) <= 6
                        or len(edge_array_obj.modifiers) != 0
                        or edge_array_obj.data.attributes.get(
                            "__arturo_bevel_source_edge") is not None
                        or point_scalar_obj is None
                        or point_scalar_mod is None
                        or point_scalar_mod.limit_method != "WEIGHT"
                        or point_scalar_mod.affect != "VERTICES"
                        or point_scalar_mod.vertex_weight != "bevel_weight_vert"
                        or point_weighted != [0, 1]
                        or not isinstance(named_results.get("点倒角示例"), dict)
                        or point_array_obj is None
                        or not isinstance(point_array_result, dict)
                        or point_array_result.get("applied") is not True
                        or point_array_result.get("selectionKind") != "verts"
                        or actual_points != [(0, 0.05, 1), (1, 0.1, 2), (2, 0.15, 3)]
                        or len(point_array_obj.data.polygons) <= 6
                        or len(point_array_obj.modifiers) != 0
                        or point_array_obj.data.attributes.get(
                            "__arturo_bevel_source_point") is not None
                        or face_scalar_obj is None
                        or face_scalar_mod is None
                        or face_scalar_mod.limit_method != "WEIGHT"
                        or face_scalar_mod.affect != "EDGES"
                        or face_scalar_mod.edge_weight != "bevel_weight_edge"
                        or len(face_weighted) != 8
                        or not isinstance(named_results.get("面倒角示例"), dict)
                        or face_array_obj is None
                        or not isinstance(face_array_result, dict)
                        or face_array_result.get("applied") is not True
                        or face_array_result.get("selectionKind") != "faces"
                        or actual_faces != [(0, 0.05, 1), (1, 0.1, 2)]
                        or any(len(item.get("edges", [])) != 4 for item in per_face)
                        or len(face_array_obj.data.polygons) <= 6
                        or len(face_array_obj.modifiers) != 0
                        or face_array_obj.data.attributes.get(
                            "__arturo_bevel_source_edge") is not None):
                    postcondition_error = (
                        "expected scalar and array bevels for current point/edge/face "
                        "selections; "
                        f"results={bevel_results!r}, edge_weights={edge_weighted}, "
                        f"point_weights={point_weighted}, face_weights={face_weighted}, "
                        f"points={actual_points}, faces={actual_faces}")
            elif label == "anim.keyVisibility" and rc == 0:
                keyed = [value for op_id, value in results
                         if op_id == "anim.keyVisibility"]
                obj = bpy.data.objects.get("灯")
                frame = 12
                if (len(keyed) != 2
                        or not isinstance(keyed[0], dict)
                        or keyed[0].get("visible") is not True
                        or keyed[0].get("frame") != frame
                        or keyed[0].get("keyed") != ["hide_viewport", "hide_render"]
                        or not isinstance(keyed[1], dict)
                        or keyed[1].get("visible") is not False
                        or keyed[1].get("frame") != frame
                        or keyed[1].get("keyed") != ["hide_render"]
                        or bpy.context.scene.frame_current != 1
                        or obj is None or obj.hide_viewport or not obj.hide_render
                        or key_value(obj, "hide_viewport", frame) != 0.0
                        or key_value(obj, "hide_render", frame) != 1.0):
                    postcondition_error = (
                        "expected Arturo true and the Chinese string \"关\" to key "
                        "viewport/render visibility at frame 12 without changing the current frame; "
                        f"results={keyed!r}, current_frame={bpy.context.scene.frame_current}, "
                        f"hide_viewport={getattr(obj, 'hide_viewport', None)!r}, "
                        f"hide_render={getattr(obj, 'hide_render', None)!r}")
            if (rc != 0 or no_op or missing_target or no_runtime_activity
                    or postcondition_error):
                if rc != 0:
                    reason = f"execution returned rc={rc}"
                elif no_op:
                    reason = "parsed as a no-op (nothing executed or printed)"
                elif missing_target:
                    reason = f"example never invoked its own operation; called={called}"
                elif no_runtime_activity:
                    reason = "runtime example produced no observable activity"
                else:
                    reason = postcondition_error
                failures.append((label, rc, reason, lines))
                print(f"  ✗ {index:03d}/{total:03d} {label}: {reason} ({elapsed:.2f}s)",
                      flush=True)
            else:
                print(f"  ✓ {index:03d}/{total:03d} {label} ({elapsed:.2f}s)", flush=True)

    finally:
        SERVICE.stop()
        BUS.clear()
        EmbeddedRun._invoke = _ORIGINAL_INVOKE

    for path in ("/tmp/arturo-public-example.obj", "/tmp/预览.png"):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
    for path in Path("/tmp").glob("arturo-public-animation-*"):
        try:
            path.unlink()
        except OSError:
            pass

    print("=" * 72)
    passed = len(checks) - len(failures)
    print(f"通过 {passed}/{len(checks)} 项 zh-Hans 词汇示例执行测试")
    if failures:
        print(f"FAILED: {len(failures)}")
        for label, rc, reason, lines in failures:
            print(f"\n✗ {label} (rc={rc}): {reason}")
            for line in lines[-10:]:
                print("    " + line)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

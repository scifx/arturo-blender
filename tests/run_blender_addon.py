#!/usr/bin/env python3
"""真机装插件测试：把插件**当成插件**装进 Blender，而不是当成 Python 包导入。

前面两个测试都是 ``import arturo_blender`` 直接用；可真实用户是从偏好设置里
装、勾选、点按钮。这条路要过的关完全不同：``bl_info``、``register()``、
属性注册、面板类、Operator 的 ``poll``/``execute``、菜单项、键位、
以及卸载得干净。

用法::

    blender -b --factory-startup --python tests/run_blender_addon.py
"""

from __future__ import annotations

import gc
import os
import shutil
import sys
import tempfile

import bpy
import addon_utils  # Blender 自带

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "addon", "arturo_blender")

MARKER = "MARKER-7F3A"
PASS, FAIL = [], []


def check(label: str, cond: bool, detail: str = "") -> bool:
    (PASS if cond else FAIL).append(f"{label}{(' — ' + detail) if detail and not cond else ''}")
    print(f"{'  ✓' if cond else '  ✗'} {label}"
          f"{(' — ' + detail) if detail and not cond else ''}", flush=True)
    return cond


def main() -> int:
    print("=" * 72)
    print(f"插件安装测试 · Blender {bpy.app.version_string}")
    print("=" * 72)

    # ---- 1. 按真实用户的方式安装：拷进用户脚本目录 -----------------------
    tmp = tempfile.mkdtemp(prefix="arturo-addon-")
    addons_dir = os.path.join(tmp, "addons")
    os.makedirs(addons_dir, exist_ok=True)
    shutil.copytree(SRC, os.path.join(addons_dir, "arturo_blender"))
    bpy.utils.refresh_script_paths()
    sys.path.insert(0, addons_dir)

    # ---- 2. 启用 -------------------------------------------------------
    try:
        addon_utils.modules(refresh=True)
        bpy.ops.preferences.addon_enable(module="arturo_blender")
        enabled = "arturo_blender" in bpy.context.preferences.addons
    except Exception as exc:  # noqa: BLE001
        enabled = False
        check("启用插件", False, f"{type(exc).__name__}: {exc}")
    else:
        check("启用插件", enabled)
    if not enabled:
        return 1

    mod = sys.modules.get("arturo_blender")
    check("bl_info 可读", isinstance(getattr(mod, "bl_info", None), dict))

    # ---- 3. 注册产物 ---------------------------------------------------
    check("面板类已注册", hasattr(bpy.types, "ARTURO_PT_panel"))
    check("运行操作符是模态的（输出才进得了信息面板）",
          callable(getattr(bpy.types.ARTURO_OT_run, "modal", None))
          and callable(getattr(bpy.types.ARTURO_OT_run, "invoke", None)))
    check("面板挂在文本编辑器上（不占 3D 视图）",
          getattr(bpy.types.ARTURO_PT_panel, "bl_space_type", "") == "TEXT_EDITOR",
          getattr(bpy.types.ARTURO_PT_panel, "bl_space_type", "?"))
    for opid in ("start", "stop", "run", "stop_script", "regen", "check",
                 "copy_import", "new_text"):
        check(f"操作符 arturo.{opid} 可用", hasattr(bpy.ops.arturo, opid))

    # 菜单项
    for menu in ("TEXT_MT_text", "TEXT_MT_context_menu"):
        funcs = getattr(getattr(bpy.types, menu), "_dyn_ui_initialize", lambda: [])()
        check(f"{menu} 里加了运行入口",
              any(getattr(f, "__name__", "") == "_menu_entry" for f in funcs))

    # 键位
    kc = bpy.context.window_manager.keyconfigs.addon
    kms = [kmi for km, kmi in getattr(mod, "_KEYMAPS", [])]
    check("注册了快捷键", len(kms) == 1, str(kms))
    if kms:
        kmi = kms[0]
        check("快捷键是 Ctrl+Alt+P（Alt+P 是 Blender 跑 Python 的，不抢）",
              (kmi.type, kmi.ctrl, kmi.alt, kmi.shift) == ("P", True, True, False),
              f"{kmi.type} ctrl={kmi.ctrl} alt={kmi.alt} shift={kmi.shift}")
        check("快捷键绑的是 arturo.run", kmi.idname == "arturo.run", kmi.idname)

    check("没有再往 Scene 上挂文件选择属性",
          not hasattr(bpy.types.Scene, "arturo_script"))

    # ---- 4. 词汇语言下拉：不能是乱码 ------------------------------------
    prefs = bpy.context.preferences.addons["arturo_blender"].preferences
    check("首选项可读写", prefs is not None and hasattr(prefs, "locale"))
    check("首选项里已经没有方案 A 的残留项",
          not any(hasattr(prefs, k) for k in ("backend", "arturo_path", "port",
                                              "verbose_rpc")),
          str([k for k in ("backend", "arturo_path", "port", "verbose_rpc")
               if hasattr(prefs, k)]))

    items = mod._locale_items(prefs, bpy.context)
    labels = {i[0]: i[1] for i in items}
    check("下拉框列出了三种语言", len(items) == 3, str(sorted(labels)))
    check("中文标签没乱码", labels.get("zh-Hans", "").startswith("简体中文"),
          repr(labels.get("zh-Hans")))
    # 这才是乱码的根因：回调返回的字符串必须由 Python 端持有引用，
    # 否则 Blender 读到的是已经被回收的内存。
    first = mod._locale_items(prefs, bpy.context)
    gc.collect()
    second = mod._locale_items(prefs, bpy.context)
    check("条目被模块持有（动态 enum 的硬性要求）",
          first is mod._LOCALE_ITEMS and second is mod._LOCALE_ITEMS)

    # ---- 4b. 首选项面板：该灰的才灰 --------------------------------------
    # 真出过的 bug：端口和 locale 被塞进同一个 row，然后 row.enabled 一关，
    # 结果**词汇语言也跟着灰掉**了。端口那个控件现在已经没有了，
    # 但「别把不相干的控件塞进同一个 enabled 层」这条教训要钉住。
    # 这里把 layout 换成一个记录器，把 draw() 真正画出来的东西抓下来。
    class _Rec:
        """假 layout：记录每个控件画在哪、那一层是不是 enabled。"""

        def __init__(self, log, enabled=True):
            self._log, self._enabled = log, enabled

        @property
        def enabled(self):
            return self._enabled

        @enabled.setter
        def enabled(self, value):          # row.enabled = False 会连累整层
            self._enabled = bool(value)

        def _child(self):
            kid = _Rec(self._log, self._enabled)
            self._kids.append(kid)
            return kid

        _kids: list = []

        def row(self, *a, **k):
            kid = _Rec(self._log, self._enabled)
            self._log.setdefault("_layers", []).append(kid)
            return kid

        column = box = split = row

        def prop(self, _owner, name, **k):
            # 画完之后父层可能再改 enabled，所以记下控件所属的那一层
            self._log.setdefault("props", []).append((name, self))

        def label(self, **k):
            pass

        def operator(self, *a, **k):
            return self

        def separator(self, **k):
            pass

    log: dict = {}
    root = _Rec(log)
    mod.ArturoPreferences.draw(
        type("P", (), {"layout": root, **{k: getattr(prefs, k) for k in
                       ("locale", "vocab_dir", "autostart", "verbose")}})(),
        bpy.context)
    drawn = {name: layer for name, layer in log.get("props", [])}
    check("词汇语言画出来了", "locale" in drawn, str(sorted(drawn)))
    check("词汇语言是可点的（曾经被 row.enabled 连累灰掉过）",
          "locale" in drawn and drawn["locale"].enabled)
    for name in ("vocab_dir", "autostart", "verbose"):
        check(f"{name} 画出来了且可点",
              name in drawn and drawn[name].enabled, str(sorted(drawn)))
    check("首选项面板里不再出现后端/端口/路径",
          not ({"backend", "port", "arturo_path"} & set(drawn)),
          str(sorted(drawn)))
    gc.collect()
    check("GC 之后标签依然正确",
          mod._LOCALE_ITEMS[[i[0] for i in mod._LOCALE_ITEMS].index("zh-Hans")][1]
          .startswith("简体中文"))
    # RNA 的 enum_items 对「回调式」动态枚举本来就是空的，只能从 Blender 侧
    # 用赋值来验：三个 id 都收，非法 id 被拒 —— 说明 Blender 确实读到了条目表。
    roundtrip = []
    for loc in ("zh-Hans", "en", "pt-BR"):
        prefs.locale = loc
        roundtrip.append(prefs.locale == loc)
    check("Blender 侧认得全部三个语言 id", all(roundtrip), str(roundtrip))
    try:
        prefs.locale = "没有这个语言"
        rejected = False
    except TypeError:
        rejected = True
    check("非法语言 id 会被拒绝", rejected)
    prefs.locale = "zh-Hans"

    # ---- 5. 真的点一遍按钮 ----------------------------------------------
    from arturo_blender.core.service import SERVICE  # noqa: E402

    r = bpy.ops.arturo.start()
    check("「启动解释器」按钮能跑", r == {"FINISHED"}, str(r))
    check("解释器确实就绪", SERVICE.running, SERVICE.describe())

    r = bpy.ops.arturo.new_text()
    check("「新建脚本」按钮能跑", r == {"FINISHED"}, str(r))
    check("新建的就是个干净的 .art 文本块（不再有 import 行）",
          any(t.name.endswith(".art") and "import" not in t.as_string()
              for t in bpy.data.texts))
    gone = [n for n in ("regen", "check", "copy_import")
            if n in dir(bpy.ops.arturo)]
    check("方案 A 专属的算子（重生成词汇库/检查 arturo/复制 import）都已移除",
          not gone, f"还在的: {gone}")

    # ---- 6. 运行当前文本块，输出进信息面板 --------------------------------
    for t in list(bpy.data.texts):
        bpy.data.texts.remove(t)
    text = bpy.data.texts.new("测试.art")
    text.write(f'print "{MARKER}"\n'
               '创建立方体 2 [0 0 1]\n')

    check("无界面时也能找到脚本（后台自动化）",
          mod.current_text(bpy.context) is text)

    seen: list[tuple[str, str]] = []
    SERVICE.add_sink(lambda tag, msg: seen.append((tag, msg)))
    r = bpy.ops.arturo.run()
    check("「运行」按钮能跑", r == {"FINISHED"}, str(r))
    check("脚本退出码为 0",
          SERVICE.current is not None and SERVICE.current.returncode == 0,
          str(SERVICE.current.returncode if SERVICE.current else None))
    check("脚本真的改了场景", bpy.data.objects.get("Cube") is not None)
    check("脚本输出经由日志旁路送出（信息面板就是这么拿到的）",
          any(tag == "script" and MARKER in msg for tag, msg in seen),
          str(seen[-3:]))
    check("跑的是编辑器里的当前内容，不是磁盘文件",
          any("测试.art" in msg for tag, msg in seen if tag == "run"),
          str([m for t_, m in seen if t_ == "run"]))

    r = bpy.ops.arturo.stop()
    check("「停止解释器」按钮能跑", r == {"FINISHED"}, str(r))
    check("解释器已停", not SERVICE.running)

    # ---- 7. 卸载要干净 --------------------------------------------------
    try:
        bpy.ops.preferences.addon_disable(module="arturo_blender")
        off = "arturo_blender" not in bpy.context.preferences.addons
    except Exception as exc:  # noqa: BLE001
        off = False
        check("停用插件", False, f"{type(exc).__name__}: {exc}")
    else:
        check("停用插件", off)
    check("面板类已注销", not hasattr(bpy.types, "ARTURO_PT_panel"))
    check("键位已撤掉", not getattr(mod, "_KEYMAPS", []))
    for menu in ("TEXT_MT_text", "TEXT_MT_context_menu"):
        funcs = getattr(getattr(bpy.types, menu), "_dyn_ui_initialize", lambda: [])()
        check(f"{menu} 里的入口已移除",
              not any(getattr(f, "__name__", "") == "_menu_entry" for f in funcs))
    check("停用插件后解释器也停了", not SERVICE.running)

    shutil.rmtree(tmp, ignore_errors=True)
    print("=" * 72)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    for f in FAIL:
        print(f"  ✗ {f}")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())

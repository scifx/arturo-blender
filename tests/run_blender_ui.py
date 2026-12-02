#!/usr/bin/env python3
"""真·界面测试：开着窗口跑，验证"输出进信息面板"这件事本身。

后台模式（``blender -b``）走的是阻塞分支，**定时器那条 UI 路径一行都没跑到**。
这个测试把 Blender 真的开起来（无显示器时用 Xvfb），摆好「文本编辑器 + 信息」
两块区域，点一次运行，然后**把信息面板里的内容复制出来逐条核对**——
也就是用户眼睛看到的那份东西。

因为要让事件循环转起来，整个测试写成由 ``bpy.app.timers`` 驱动的状态机，
最后自己退出。

用法::

    xvfb-run -a blender --factory-startup --python tests/run_blender_ui.py
"""

from __future__ import annotations

import os
import sys
import shutil
import tempfile

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "addon", "arturo_blender")
RESULT = os.path.join(ROOT, ".testout-ui.txt")

MARK_A = "UI-MARK-ALPHA"
MARK_B = "UI-MARK-BETA"

PASS, FAIL = [], []
LINES: list[str] = []


def check(label: str, cond: bool, detail: str = "") -> None:
    (PASS if cond else FAIL).append(label)
    line = f"{'  ✓' if cond else '  ✗'} {label}{(' — ' + detail) if detail and not cond else ''}"
    LINES.append(line)
    print(line, flush=True)


def finish() -> None:
    LINES.append("=" * 72)
    LINES.append(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    for f in FAIL:
        LINES.append(f"  ✗ {f}")
    with open(RESULT, "w", encoding="utf-8") as fh:
        fh.write("\n".join(LINES) + "\n")
    print("\n".join(LINES[-4:]), flush=True)
    bpy.ops.wm.quit_blender()


# ------------------------------------------------------------------ 布局
def split_areas():
    """把默认窗口切成：左边文本编辑器，右边信息面板。"""
    screen = bpy.context.window.screen
    areas = sorted(screen.areas, key=lambda a: -a.width * a.height)
    big = areas[0]
    with bpy.context.temp_override(area=big):
        bpy.ops.screen.area_split(direction="VERTICAL", factor=0.5)
    screen = bpy.context.window.screen
    areas = sorted(screen.areas, key=lambda a: -a.width * a.height)
    areas[0].type = "TEXT_EDITOR"
    areas[1].type = "INFO"
    return areas[0], areas[1]


def area_of(kind):
    for area in bpy.context.window.screen.areas:
        if area.type == kind:
            return area
    return None


def info_entries() -> list:
    """信息面板里一条一条的报告（用它自己的选中+复制操作符逐条取）。"""
    area = area_of("INFO")
    region = next((r for r in area.regions if r.type == "WINDOW"), None)
    out = []
    with bpy.context.temp_override(area=area, region=region,
                                   space_data=area.spaces.active):
        for i in range(500):
            bpy.context.window_manager.clipboard = ""
            try:
                # 注意：下标超出范围时 Blender 不报错，而是钉在最后一条上，
                # 所以靠「这一条和上一条一模一样」来收尾。
                bpy.ops.info.select_pick(report_index=i)
                bpy.ops.info.report_copy()
            except Exception:  # noqa: BLE001
                break
            chunk = bpy.context.window_manager.clipboard.rstrip("\n")
            if not chunk or (out and chunk == out[-1]):
                break
            out.append(chunk)
    return out


def info_text() -> str:
    """把信息面板里的内容原样取出来 —— 用它自己的「复制」操作符。"""
    area = area_of("INFO")
    region = next((r for r in area.regions if r.type == "WINDOW"), None)
    with bpy.context.temp_override(area=area, region=region,
                                   space_data=area.spaces.active):
        bpy.ops.info.select_all(action="SELECT")
        bpy.ops.info.report_copy()
    return bpy.context.window_manager.clipboard


# ------------------------------------------------------------------ 状态机
class Flow:
    def __init__(self):
        self.step = 0
        self.ticks = 0
        self.text_area = None
        self.info_area = None

    def __call__(self):
        self.ticks += 1
        try:
            return getattr(self, f"step_{self.step}")()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"第 {self.step} 步没抛异常", False, f"{type(exc).__name__}: {exc}")
            finish()
            return None

    # -- 安装插件、摆好界面 ------------------------------------------
    def step_0(self):
        tmp = tempfile.mkdtemp(prefix="arturo-ui-")
        addons = os.path.join(tmp, "addons")
        os.makedirs(addons)
        shutil.copytree(SRC, os.path.join(addons, "arturo_blender"))
        sys.path.insert(0, addons)
        bpy.utils.refresh_script_paths()
        import addon_utils
        addon_utils.modules(refresh=True)
        bpy.ops.preferences.addon_enable(module="arturo_blender")
        check("带界面时插件能启用", "arturo_blender" in bpy.context.preferences.addons)

        p = bpy.context.preferences.addons["arturo_blender"].preferences
        p.locale = "zh-Hans"

        self.text_area, self.info_area = split_areas()
        check("摆好了文本编辑器 + 信息面板",
              area_of("TEXT_EDITOR") is not None and area_of("INFO") is not None)

        # 侧栏面板真的能画出来（画错会抛异常）
        space = area_of("TEXT_EDITOR").spaces.active
        space.show_region_ui = True
        check("文本编辑器侧栏已打开", space.show_region_ui)

        text = bpy.data.texts.new("界面测试.art")
        text.write(f'print "{MARK_A}"\n'
                   '创建立方体 2 [0 0 1]\n'
                   f'记录日志 "{MARK_B}"\n'
                   "info '创建立方体\n")   # 几十行的一整段，必须进同一条报告
        space.text = text
        self.step = 1
        return 0.3

    # -- 点运行 -------------------------------------------------------
    def step_1(self):
        area = area_of("TEXT_EDITOR")
        region = next((r for r in area.regions if r.type == "WINDOW"), None)
        with bpy.context.temp_override(area=area, region=region,
                                       space_data=area.spaces.active):
            check("运行按钮的 poll 通过（当前文本就是脚本源）",
                  bpy.ops.arturo.run.poll())
            res = bpy.ops.arturo.run("INVOKE_DEFAULT")
        check("运行走模态、不阻塞界面", res == {"RUNNING_MODAL"}, str(res))
        self.step = 2
        return 0.4

    # -- 等脚本跑完 ---------------------------------------------------
    def step_2(self):
        from arturo_blender.core.service import SERVICE
        if SERVICE.current is not None and SERVICE.current.running and self.ticks < 200:
            return 0.2
        self.step = 3
        return 1.0          # 留一轮给模态 operator 收尾

    # -- 核对信息面板 -------------------------------------------------
    def step_3(self):
        import arturo_blender as mod
        from arturo_blender.core.service import SERVICE

        check("脚本跑完了", SERVICE.current is not None
              and not SERVICE.current.running)
        check("退出码为 0", SERVICE.current.returncode == 0,
              str(SERVICE.current.returncode))
        check("脚本改了场景", bpy.data.objects.get("Cube") is not None)

        content = info_text()
        with open(os.path.join(ROOT, ".testout-info.txt"), "w", encoding="utf-8") as fh:
            fh.write(content)

        check("信息面板收到了脚本的 print 输出", MARK_A in content,
              repr(content[-300:]))
        check("信息面板收到了 记录日志 的内容", MARK_B in content,
              repr(content[-300:]))
        check("信息面板里有脚本名和结束提示",
              "界面测试.art" in content and "退出码 0" in content)
        check("每一次 RPC 调用没有灌进信息面板（默认不啰嗦）",
              "POST /rpc" not in content and "mesh.cube {" not in content)
        check("没有重复的结束行",
              content.count("退出码 0") == 1, repr(content))

        # —— 成段输出：一整段 info 表格必须是**一条**报告，不是几十条 ——
        entries = info_entries()
        with open(os.path.join(ROOT, ".testout-entries.txt"), "w",
                  encoding="utf-8") as fh:
            for i, e in enumerate(entries):
                fh.write(f"───── 第 {i} 条（{len(e.splitlines())} 行）─────\n{e}\n")

        box = [e for e in entries if "usage" in e and "returns" in e]
        check("info 表格整段进了同一条报告", len(box) == 1,
              f"命中 {len(box)} 条；共 {len(entries)} 条")
        if box:
            n_lines = len(box[0].splitlines())
            check("那一条确实是多行的（不是被截断成第一行）", n_lines >= 10,
                  f"{n_lines} 行")
            check("表格的头和尾都在同一条里",
                  "创建立方体" in box[0] and ":dictionary" in box[0])
        total_lines = sum(len(e.splitlines()) for e in entries)
        check("条数远少于行数（没有一行一条）",
              len(entries) <= 8 and total_lines >= 15,
              f"{len(entries)} 条 / {total_lines} 行")
        check("脚本名、输出、结束各自独立成条", len(entries) >= 3,
              f"{len(entries)} 条")

        # 面板真的能画（画崩了这里会抛）
        area_of("TEXT_EDITOR").tag_redraw()
        check("3D 视图里没有再塞 Arturo 面板",
              not any(getattr(c, "bl_space_type", "") == "VIEW_3D"
                      for c in mod.CLASSES))
        finish()
        return None


bpy.app.timers.register(Flow(), first_interval=1.0)

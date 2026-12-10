# SPDX-License-Identifier: GPL-3.0-or-later
"""arturo-blender —— 用 Arturo 编排 Blender

把 Blender 常用的 Python 接口（建模、点 / 边 / 面编辑、修改器、材质、动画、渲染、
事件触发）开放成**标准 Arturo 的词**，让专业人员用自己的母语编排工作流程，
而不必先学 Python。

架构（三层，互不污染）：

    .art 脚本  ──>  内置 pyart 解释器  ──主线程调度──>  bpy
                    （随插件分发）         dispatch.py      Blender

解释器在工作线程上跑，碰 bpy 的时候才回主线程 —— 所以长脚本不会卡住界面，
停止按钮随时有效。插件不需要外部可执行文件，也不开任何网络端口。

插件不发明语法：Arturo 还是那个 Arturo，只是多了一本「Blender 词汇表」。

界面遵循 Blender 自己的习惯：脚本在**文本编辑器**里写、在那里运行
（`Ctrl+Alt+P`，与 Python 的 `Alt+P` 并排），输出进**信息面板**，
不自造控制台、不占 3D 视图。
"""

bl_info = {
    "name": "Arturo for Blender (Arturo 工作流编排)",
    "author": "arturo-blender",
    "version": (0, 4, 13),
    # CI 实测的最低版本就是 4.5 LTS；别声明没验过的下限。
    "blender": (4, 5, 0),
    "location": "文本编辑器 > 文本 ▸ 运行 Arturo 脚本 (Ctrl+Alt+P)；侧栏(N) > Arturo",
    "description": "用标准 Arturo 脚本编排建模 / 点 / 边 / 面 / 修改器 / 材质 / 动画 / 渲染 / 事件",
    "category": "Development",
    "doc_url": "https://github.com/scifx/arturo-blender",
    "tracker_url": "https://github.com/scifx/arturo-blender/issues",
}

import collections  # noqa: E402
import time  # noqa: E402

try:
    import bpy  # type: ignore
    from bpy.props import BoolProperty, EnumProperty, StringProperty  # type: ignore
    from bpy.types import AddonPreferences, Operator, Panel  # type: ignore
except Exception:  # noqa: BLE001 —— 离线测试时没有 bpy
    bpy = None  # type: ignore
    AddonPreferences = Operator = Panel = object  # type: ignore

from .core import vocab  # noqa: E402
from .core.dispatch import DISPATCHER  # noqa: E402
from .core.service import SERVICE  # noqa: E402
from . import ops as _ops  # noqa: F401,E402  —— 导入即注册全部操作


# --------------------------------------------------------------- 词汇语言下拉
# ⚠ Blender 的动态 EnumProperty 有个有名的坑：回调返回的字符串必须由 Python 端
# 继续持有引用，否则会被垃圾回收，下拉框里显示的就是已释放内存的乱码
# （中文尤其明显：「简体中文」会变成 "Ðë 6" 这种）。
# 所以这里把条目存进模块级变量，并且返回的就是同一批对象。
_LOCALE_ITEMS: list = []


def _locale_items(self=None, context=None):
    items = []
    for loc in vocab.available():
        pack = vocab.load(loc)
        name = pack.get("name", loc)
        items.append((loc, f"{name}  ({loc})", f"使用{name}词汇包"))
    if not items:
        items = [("en", "English  (en)", "English vocabulary")]
    _LOCALE_ITEMS.clear()
    _LOCALE_ITEMS.extend(items)
    return _LOCALE_ITEMS


# ----------------------------------------------------------------- 首选项
class ArturoPreferences(AddonPreferences):
    bl_idname = __name__

    locale: EnumProperty(name="词汇语言", items=_locale_items) if bpy else None
    vocab_dir: StringProperty(
        name="自定义词汇包目录", subtype="DIR_PATH", default="",
        description="放 <语言>.json 的目录，可覆盖内置词汇包",
    ) if bpy else None
    autostart: BoolProperty(name="启动 Blender 时自动准备解释器",
                            default=False) if bpy else None
    verbose: BoolProperty(
        name="把每一次操作调用也写进信息面板", default=False,
        description="排查问题时打开；平时脚本的输出和报错就够了",
    ) if bpy else None

    def draw(self, context):
        from .core import embedded as _emb

        col = self.layout.column()
        box = col.box()
        ok = _emb.available()
        box.label(text=f"内置解释器：{_emb.describe(self.locale or '')}",
                  icon="CHECKMARK" if ok else "ERROR")
        if not ok:
            box.label(text="vendor/pyart 缺失或损坏，请重新安装插件。",
                      icon="ERROR")
        else:
            box.label(text="脚本在 Blender 进程内运行；长脚本可随时按「停止」中断。",
                      icon="INFO")

        col.separator()
        col.prop(self, "locale")
        col.prop(self, "vocab_dir")
        col.prop(self, "autostart")
        col.prop(self, "verbose")

        col.separator()
        box = col.box()
        row = box.row()
        if SERVICE.running:
            row.label(text="解释器已就绪", icon="PLAY")
            row.operator("arturo.stop", icon="CANCEL", text="停止")
        else:
            row.label(text="解释器未启动", icon="PAUSE")
            row.operator("arturo.start", icon="PLAY", text="启动")
        box.label(text="在文本编辑器里写 .art，按 Ctrl+Alt+P 运行；输出见信息面板。",
                  icon="INFO")


def prefs():
    if bpy is None:
        return None
    addon = bpy.context.preferences.addons.get(__name__)
    return addon.preferences if addon else None


def _ensure_running(p) -> None:
    if SERVICE.running and SERVICE.locale != p.locale:
        SERVICE.stop()          # 换了词汇语言就重开，词要重新注册
    if not SERVICE.running:
        SERVICE.start(locale=p.locale, extra_vocab_dir=p.vocab_dir)


def current_text(context):
    """当前正在编辑的文本块：脚本源就是你眼前这段，不用另外挑文件。"""
    space = getattr(context, "space_data", None)
    if space is not None and getattr(space, "type", "") == "TEXT_EDITOR":
        return space.text
    screen = getattr(context, "screen", None)
    for area in getattr(screen, "areas", []) or []:
        if area.type == "TEXT_EDITOR":
            text = area.spaces.active.text
            if text is not None:
                return text
    # 一个文本编辑器都没有（典型是 blender -b 跑一个 .blend）：退回文件里唯一的
    # .art 文本块，这样 `blender -b 场景.blend --python-expr "bpy.ops.arturo.run()"`
    # 也能用。有歧义（多个 .art）就不猜。
    arts = [t for t in bpy.data.texts if t.name.endswith(".art")] if bpy else []
    return arts[0] if len(arts) == 1 else None


# ----------------------------------------------------------------- 操作符
class ARTURO_OT_start(Operator):
    bl_idname = "arturo.start"
    bl_label = "启动解释器"
    bl_description = "准备内置 Arturo 解释器，把当前词汇语言的操作词注册进去"

    def execute(self, context):
        p = prefs()
        SERVICE.start(locale=p.locale, extra_vocab_dir=p.vocab_dir)
        self.report({"INFO"}, f"解释器已就绪：{SERVICE.describe()}")
        return {"FINISHED"}


class ARTURO_OT_stop(Operator):
    bl_idname = "arturo.stop"
    bl_label = "停止解释器"

    def execute(self, context):
        SERVICE.stop()
        self.report({"INFO"}, "解释器已停止")
        return {"FINISHED"}


# 逐次调用的日志太碎，默认不往信息面板里灌（首选项里可以打开）
_NOISY_TAGS = {"op"}


def _redraw_text_editors():
    for window in getattr(bpy.context.window_manager, "windows", []):
        for area in window.screen.areas:
            if area.type == "TEXT_EDITOR":
                area.tag_redraw()


class ARTURO_OT_run(Operator):
    """运行文本编辑器里当前这段 Arturo 脚本。

    不自造控制台：脚本的每一行 print、每一条报错，都用 ``report`` 送进
    Blender 自己的**信息面板**（和跑 Python 脚本一个去处），同时照旧打到系统控制台。

    为什么是模态 operator：Blender 只把「用户亲手触发的 operator」的 report
    并进全局报告列表（信息面板读的就是它）——从 Python 定时器里调 operator，
    report 会被标记成 RPT_OP_HOLD 而永远进不去。所以这个 operator 必须自己
    活到脚本结束，一边跑一边 report：状态栏实时显示最新一行，
    全部内容在结束时进信息面板。
    """

    bl_idname = "arturo.run"
    bl_label = "运行 Arturo 脚本"
    bl_description = "运行当前文本块；输出写进信息面板"

    _timer = None
    _run = None
    _queue = None
    _verbose = False
    _buf: list = []
    _buf_tag = ""
    _buf_level = "INFO"
    _buf_chars = 0

    @classmethod
    def poll(cls, context):
        return current_text(context) is not None

    # ------------------------------------------------------------ 内部
    def _sink(self, tag, message):
        """日志旁路。可能被读 stdout 的工作线程调用，所以只做入队。"""
        if tag in _NOISY_TAGS and not self._verbose:
            return
        self._queue.append((tag, "ERROR" if tag == "error" else "INFO", message))

    # ------------------------------------------------- 成段输出，不是一行一条
    # 脚本一次 print 出来的东西（典型是 `info '创建立方体` 那个表格）在 stdout 上
    # 是几十行，但它是**一段**。一行发一条报告的话，信息面板里几十个 ⓘ，
    # 既占地方又没法整段复制/删除。
    # 这里按「同一个 tag 的连续输出」攒一攒：一轮没有新内容了（或者攒够了）
    # 就合成一条多行报告发出去。信息面板对多行报告的显示就是一条、一个图标。
    _MAX_LINES = 400
    _MAX_CHARS = 8000

    def _emit(self) -> None:
        if not self._buf:
            return
        self.report({self._buf_level}, "\n".join(self._buf))
        self._buf = []
        self._buf_chars = 0

    def _drain(self) -> int:
        """把队列里的东西倒进缓冲区，返回这一轮倒了几条。"""
        n = 0
        while self._queue:
            tag, level, message = self._queue.popleft()
            n += 1
            # 换了来源或级别，就先把上一段结掉
            if self._buf and (tag != self._buf_tag or level != self._buf_level):
                self._emit()
            # 结束那一行自成一条，方便一眼看到
            if tag == "script" and message.startswith("--- 脚本结束"):
                self._emit()
                self.report({level}, message)
                self._buf_tag, self._buf_level = tag, level
                continue
            self._buf_tag, self._buf_level = tag, level
            self._buf.append(message)
            self._buf_chars += len(message) + 1
            if len(self._buf) >= self._MAX_LINES or self._buf_chars >= self._MAX_CHARS:
                self._emit()
        return n

    def _flush(self, force: bool = False) -> None:
        got = self._drain()
        # 这一轮没有新内容 = 上一段说完了，可以发了
        if force or got == 0:
            self._emit()

    def _begin(self, context):
        p = prefs()
        text = current_text(context)
        if text is None:
            self.report({"ERROR"}, "文本编辑器里没有打开的文本块")
            return None
        try:
            _ensure_running(p)
        except Exception as exc:  # noqa: BLE001
            self.report({"ERROR"}, f"解释器启动失败：{exc}")
            return None
        self._verbose = bool(getattr(p, "verbose", False))
        self._queue = collections.deque()
        self._buf: list[str] = []
        self._buf_tag = ""
        self._buf_level = "INFO"
        self._buf_chars = 0
        name = text.name if text.name.endswith(".art") else f"{text.name}.art"
        SERVICE.add_sink(self._sink)
        try:
            # 跑的永远是**编辑器里当前的内容**（和 Blender 跑 Python 一样），
            # 不是磁盘上那个可能还没保存的文件。
            self._run = SERVICE.run_source(text.as_string(), locale=p.locale,
                                           name=name, verbose=self._verbose)
        except Exception as exc:  # noqa: BLE001
            SERVICE.remove_sink(self._sink)
            self.report({"ERROR"}, str(exc))
            return None
        return name

    def _end(self):
        SERVICE.remove_sink(self._sink)
        self._flush(force=True)
        rc = self._run.returncode if self._run is not None else -1
        if rc != 0:      # 正常结束时解释器已经报过一行了，不重复刷屏
            self.report({"ERROR"}, f"Arturo 脚本失败，退出码 {rc}")
        self._run = None
        _redraw_text_editors()
        return rc

    # ------------------------------------------------- 有界面：模态不卡 UI
    def invoke(self, context, event):
        name = self._begin(context)
        if name is None:
            return {"CANCELLED"}
        wm = context.window_manager
        self._timer = wm.event_timer_add(0.1, window=context.window)
        wm.modal_handler_add(self)
        _redraw_text_editors()
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        self._flush()
        if self._run is not None and not self._run.running:
            context.window_manager.event_timer_remove(self._timer)
            self._timer = None
            self._end()
            return {"FINISHED"}
        return {"PASS_THROUGH"}

    def cancel(self, context):
        if self._timer is not None:
            context.window_manager.event_timer_remove(self._timer)
            self._timer = None
        if self._run is not None:
            self._run.stop()
            self._end()

    # ------------------------------------------------- 无界面：阻塞着跑完
    def execute(self, context):
        """后台模式没有事件循环，这里顺便把主线程泵起来，于是
        `blender -b 场景.blend --python-expr "bpy.ops.arturo.run()"` 也能用。"""
        if self._begin(context) is None:
            return {"CANCELLED"}
        t0 = time.time()
        while self._run.running and (time.time() - t0) < 600:
            if DISPATCHER.pump() == 0:
                time.sleep(0.003)
        DISPATCHER.pump()
        self._run.wait(10)
        return {"FINISHED"} if self._end() == 0 else {"CANCELLED"}


class ARTURO_OT_stop_script(Operator):
    bl_idname = "arturo.stop_script"
    bl_label = "中止脚本"

    @classmethod
    def poll(cls, context):
        return SERVICE.current is not None and SERVICE.current.running

    def execute(self, context):
        if SERVICE.current is not None:
            SERVICE.current.stop()
        self.report({"INFO"}, "脚本已中止")
        return {"FINISHED"}


class ARTURO_OT_new_text(Operator):
    bl_idname = "arturo.new_text"
    bl_label = "新建 Arturo 脚本"
    bl_description = "新建一个 .art 文本块，直接就能写"

    def execute(self, context):
        text = bpy.data.texts.new("脚本.art")
        text.write("")
        space = getattr(context, "space_data", None)
        if space is not None and getattr(space, "type", "") == "TEXT_EDITOR":
            space.text = text
        self.report({"INFO"}, f"已新建 {text.name}")
        return {"FINISHED"}


# ----------------------------------------------------------------- 面板
class ARTURO_PT_panel(Panel):
    """侧栏面板挂在**文本编辑器**上：写脚本的地方才是跑脚本的地方，
    3D 视图留给模型。"""

    bl_label = "Arturo"
    bl_idname = "ARTURO_PT_panel"
    bl_space_type = "TEXT_EDITOR"
    bl_region_type = "UI"
    bl_category = "Arturo"

    def draw(self, context):
        layout = self.layout
        col = layout.column()

        row = col.row(align=True)
        if SERVICE.running:
            row.label(text="解释器已就绪", icon="SCRIPT")
            row.operator("arturo.stop", icon="CANCEL", text="")
        else:
            row.label(text="解释器未启动", icon="SCRIPT")
            row.operator("arturo.start", icon="PLAY", text="")

        col.separator()
        text = current_text(context)
        run = col.row(align=True)
        run.scale_y = 1.4
        run.operator("arturo.run", icon="PLAY",
                     text=f"运行 {text.name}" if text else "运行")
        if SERVICE.current is not None and SERVICE.current.running:
            run.operator("arturo.stop_script", icon="SNAP_FACE", text="")
        col.label(text="快捷键 Ctrl+Alt+P ·  输出见信息面板", icon="INFO")

        col.separator()
        col.operator("arturo.new_text", icon="FILE_NEW")


# ----------------------------------------------------------------- 菜单 / 键位
def _menu_entry(self, context):
    self.layout.operator("arturo.run", icon="PLAY")


CLASSES = (ArturoPreferences, ARTURO_OT_start, ARTURO_OT_stop, ARTURO_OT_run,
           ARTURO_OT_stop_script, ARTURO_OT_new_text, ARTURO_PT_panel)

_KEYMAPS: list = []
_MENUS = ("TEXT_MT_text", "TEXT_MT_context_menu")


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)

    for name in _MENUS:
        menu = getattr(bpy.types, name, None)
        if menu is not None:
            menu.append(_menu_entry)

    # Ctrl+Alt+P：和 Blender 跑 Python 的 Alt+P 并排，好记且不冲突
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc is not None:
        km = kc.keymaps.new(name="Text", space_type="TEXT_EDITOR")
        kmi = km.keymap_items.new("arturo.run", "P", "PRESS", ctrl=True, alt=True)
        _KEYMAPS.append((km, kmi))

    p = prefs()
    if p and p.autostart:
        SERVICE.start(locale=p.locale, extra_vocab_dir=p.vocab_dir)


def unregister():
    SERVICE.stop()

    for km, kmi in _KEYMAPS:
        try:
            km.keymap_items.remove(kmi)
        except Exception:  # noqa: BLE001
            pass
    _KEYMAPS.clear()

    for name in _MENUS:
        menu = getattr(bpy.types, name, None)
        if menu is not None:
            try:
                menu.remove(_menu_entry)
            except Exception:  # noqa: BLE001
                pass

    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)

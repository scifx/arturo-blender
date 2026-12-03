# -*- coding: utf-8 -*-
"""手写的中文词汇表。每一行都是一个人决定的：词怎么叫、哪几个参数必须写出来。"""
import json, sys

PARAM_WORDS = {
    "object": "物体", "name": "名称", "location": "位置", "offset": "位移",
    "rotation": "旋转", "scale": "缩放", "factor": "倍数", "size": "大小",
    "radius": "半径", "depth": "高度", "major": "主半径", "minor": "管半径",
    "segments": "分段", "rings": "环段", "cuts": "次数", "index": "编号",
    "indices": "编号表", "position": "坐标", "min": "下角", "max": "上角",
    "direction": "方向", "tolerance": "容差", "thickness": "厚度",
    "distance": "距离", "kind": "元素", "all": "整个网格", "keepVerts": "保留孤点",
    "keepSelection": "保留选区", "pivot": "中心", "axis": "轴", "angle": "角度",
    "type": "类型", "settings": "参数", "levels": "级别", "count": "数量",
    "width": "宽度", "color": "颜色", "roughness": "粗糙度", "metallic": "金属度",
    "alpha": "不透明度", "ior": "折射率", "emission": "自发光", "emissionStrength": "自发光强度",
    "material": "材质", "faces": "面表", "selected": "选中面", "verts": "点表",
    "edges": "边表", "frame": "帧", "start": "起始帧", "end": "结束帧", "fps": "帧率",
    "path": "路径", "value": "值", "label": "步骤名", "level": "等级",
    "engine": "引擎", "samples": "采样", "device": "设备", "height": "高度",
    "percentage": "百分比", "format": "格式", "transparent": "透明背景",
    "target": "目标", "lens": "焦距", "active": "设为活动", "energy": "亮度",
    "strength": "强度", "message": "内容", "locale": "语言", "domain": "领域",
    "interval": "间隔", "data": "数据", "mode": "方式", "move": "移出原集合",
    "placeholder": "占位",
    "linked": "关联复制", "keepTransform": "保持变换", "parent": "父级",
    "child": "子物体", "collection": "集合", "relative": "相对", "inside": "朝内",
    "fill": "填充", "x": "横向分段", "y": "纵向分段", "smooth": "平滑",
    "invert": "反选", "none": "全不选", "write": "写盘", "options": "选项",
    # —— 批量/关系层 ——
    "objects": "物体集", "pattern": "名字", "recursive": "递归",
    "viewport": "视图", "render": "渲染", "select": "选取",
    "new": "新建", "start": "起始编号", "influence": "影响",
    "pairs": "对表", "radius": "半径", "max": "最大", "min": "最小",
    "passive": "被动", "mass": "质量", "shape": "形状", "friction": "摩擦",
    "bounce": "弹性", "margin": "边距", "breaking": "断裂",
    "disableCollisions": "免碰撞", "speed": "倍速", "substeps": "子步数",
    "iterations": "迭代", "cutter": "切割物体", "solver": "求解器",
    "apply": "立即应用", "hide": "隐藏切割物体",
}

# op id : (词, 一句话说明, 例子…)   —— 参数名默认用上面的表，个别需要改的写在 OVERRIDE
OPS = {
 "sys.ping":        ("检查连接", "看看桥接通不通，顺便报 Blender 版本"),
 "sys.ops":         ("操作清单", "列出全部可用的操作"),
 "sys.vocab":       ("词汇表", "列出当前语言的全部词"),
 "sys.log":         ("记录日志", "往 Blender 的 Arturo 面板打一行日志", '记录日志 "开始建模"'),
 "sys.undoPush":    ("撤销点", "打一个撤销点，之后可以一键回退", '撤销点 "生成柱廊"'),

 "scene.info":      ("场景信息", "当前场景的总体情况：帧范围、引擎、分辨率、物体数"),
 "scene.objects":   ("列出物体", "列出场景里的物体"),

 # ---- 物体集：一切批量的入口 ----
 "object.selected":  ("选中的", "此刻在视图里被选中的那些物体", "选中的 | 隐藏"),
 "object.find":      ("找物体", "按名字通配找出一批物体", '找物体 "shard*"',
                      '找物体 "*" .类型: "MESH"'),
 "collection.objects": ("集合内", "列出某个集合里的物体", '集合内 "建筑" .递归'),
 "object.hide":      ("隐藏", "藏起来。不写属性就只藏视图", "隐藏 柱子",
                      '找物体 "辅助*" | 隐藏 .渲染 .选取'),
 "object.show":      ("显示", "放出来。不写属性就只管视图", "显示 柱子"),

 # ---- 约束 ----
 "constraint.add":   ("加约束", "给物体加一条约束（29 种类型通用）",
                      '加约束 柱子 "TRACK_TO" .目标: 摄像机'),
 "constraint.list":  ("列约束", "列出物体身上的约束"),
 "constraint.clear": ("清约束", "清掉物体身上的约束", '清约束 柱子 .类型: "TRACK_TO"'),
 "object.pairNearby": ("就近配对", "把挨得近的物体两两配对，只查不改",
                       "就近配对 碎块 0.35"),

 # ---- 刚体 ----
 "rigidbody.set":    ("设刚体", "给物体装上刚体", "设刚体 碎块 .质量: 2.0",
                      '找物体 "ground*" | 设刚体 .被动 .形状: "网格"'),
 "rigidbody.clear":  ("去刚体", "卸掉刚体"),
 "rigidbody.constrain": ("刚体约束", "按对表建刚体约束",
                         "就近配对 碎块 0.35 | 刚体约束 .断裂: 20.0"),
 "rigidbody.world":  ("刚体世界", "读取/调整刚体世界的设置", "刚体世界 .子步数: 20"),

 # ---- 网格选择 ----
 "mesh.selectByArea": ("按面积选面", "挑出大于/小于某个面积的那些面",
                       "按面积选面 板 .最大: 0.01"),
 "mesh.selectLinked": ("选相连", "把当前选区扩散到连通的整座岛"),

 # ---- 布尔 ----
 "modifier.boolean": ("布尔", "布尔运算，省掉那个参数字典", "布尔 墙 窗洞",
                      '找物体 "墙*" | 布尔 窗洞 .方式: "交集"'),
 "object.get":      ("查看物体", "读取一个物体的位置、材质、修改器等信息"),
 "object.delete":   ("删除物体", "删掉一个物体"),
 "object.rename":   ("改名", "给物体改个名字", '改名 柱子 "主柱"'),
 "object.moveTo":   ("移到", "把物体放到某个坐标", "移到 柱子 [0 0 2]"),
 "object.move":     ("平移", "在当前位置上挪一段", "平移 柱子 [0 0 0.5]"),
 "object.rotate":   ("旋转", "旋转物体（角度制）", "旋转 柱子 [0 0 30]"),
 "object.scale":    ("缩放", "缩放物体", "缩放 柱子 [1 1 2]"),
 "object.duplicate":("复制物体", "复制一个物体并放到新位置", "复制物体 柱子 [3 3 1]"),
 "object.parent":   ("设置父子", "把一个物体挂到另一个物体下面"),
 "object.select":   ("选中物体", "在大纲/视图里选中物体"),
 "collection.create":("创建集合", "新建一个集合（图层/分组）"),
 "collection.link": ("移入集合", "把物体放进某个集合"),

 "mesh.cube":      ("创建立方体", "创建一个立方体", "创建立方体 2 [0 0 1]"),
 "mesh.plane":     ("创建平面", "创建一个平面", "创建平面 20 [0 0 0]"),
 "mesh.grid":      ("创建栅格", "创建一张切好格子的面（地形、布料常用）", "创建栅格 4 4 [0 0 0]"),
 "mesh.circle":    ("创建圆", "创建一个圆面"),
 "mesh.cylinder":  ("创建圆柱", "创建一个圆柱", "创建圆柱 0.35 3 [0 0 1.5]"),
 "mesh.cone":      ("创建圆锥", "创建一个圆锥"),
 "mesh.sphere":    ("创建球体", "创建一个球", "创建球体 0.8 [0 0 1]"),
 "mesh.torus":     ("创建圆环", "创建一个圆环（甜甜圈）"),
 "mesh.fromData":  ("按数据建网格", "直接用点和面的坐标数据建网格"),
 "mesh.data":      ("读取网格", "读回网格的点 / 边 / 面原始数据"),
 "mesh.stats":     ("网格统计", "点线面数量、包围盒、总面积", "统计: 网格统计 柱子"),
 "mesh.smooth":    ("平滑", "改成平滑着色", "创建球体 1 [0 0 0] | 平滑"),
 "mesh.flat":      ("平直", "改成平直着色"),
 "mesh.recalcNormals":("重算法线", "按几何中心把面朝向翻正"),

 "mesh.selectAll":    ("全选", "选中全部", "全选 板"),
 "mesh.selectNone":   ("全不选", "取消选择"),
 "mesh.selectInvert": ("反选", "反转当前选择"),
 "mesh.selectFacing": ("选朝向面", "选出朝着某个方向的面，比如朝上的面",
                       "选朝向面 板 [0 0 1]", "选朝向面.容差:20 板 [1 0 0]"),
 "mesh.selectBoxVerts":("框选点", "用一个长方体框住要选的点", "框选点 板 [-2 -2 0] [0 0 2]"),
 "mesh.selectBoxFaces":("框选面", "用一个长方体框住要选的面"),
 "mesh.selectIndices":("按编号选", "直接按编号选，比如 [0 3 7]"),
 "mesh.selected":     ("当前选区", "看看现在选中了哪些"),
 "mesh.move":         ("移动选区", "把选中的部分挪一段", "移动选区 板 [0 0 0.6]"),
 "mesh.scale":        ("缩放选区", "缩放选中的部分"),
 "mesh.rotate":       ("旋转选区", "旋转选中的部分"),
 "mesh.extrude":      ("挤出", "把选中的面拉出厚度/高度", "挤出 板 0.8"),
 "mesh.inset":        ("内插", "在选中的面里面再套一圈小面", "内插 板 0.12"),
 "mesh.subdivide":    ("细分", "把选中的面切得更细", "细分 板 1"),
 "mesh.delete":       ("删除选区", "删掉选中的面或点"),
 "mesh.merge":        ("合并顶点", "把距离很近的点并成一个"),
 "mesh.addVertex":    ("添加顶点", "加一个点，返回它的编号"),
 "mesh.addEdge":      ("添加边", "在两个点之间连一条边"),
 "mesh.addFace":      ("添加面", "用若干个点围出一个面"),
 "mesh.setVertex":    ("设置顶点", "移动某一个点", "设置顶点 板 0 [0 0 0.25]"),
 "mesh.vertex":       ("读取顶点", "读某个点的坐标"),
 "mesh.face":         ("读取面", "读某个面的顶点、法线、中心、面积"),

 "modifier.add":      ("加修改器", "加一个修改器（通用入口，常用的几种有专门的词）",
                       '加修改器 柱子 "bevel" #[width: 0.02 segments: 3]'),
 "modifier.subsurf":  ("细分曲面", "让模型变圆滑", "细分曲面 柱子 2"),
 "modifier.solidify": ("加厚", "给面片做出厚度（墙、壳）", "加厚 墙 0.06"),
 "modifier.bevel":    ("倒角", "把硬边磨圆", "倒角 柱子 0.02 3"),
 "modifier.array":    ("阵列", "复制成一排", "阵列 柱子 5 [2 0 0]"),
 "modifier.mirror":   ("镜像", "沿某个轴对称复制", '镜像 左手 "x"'),
 "modifier.set":      ("设置修改器", "改已有修改器的参数"),
 "modifier.list":     ("列出修改器", "看看物体上有哪些修改器"),
 "modifier.remove":   ("删除修改器", "删掉一个修改器"),
 "modifier.apply":    ("应用修改器", "把修改器效果烘进网格"),
 "modifier.move":     ("移动修改器", "调整修改器在栈里的顺序"),

 "material.paint":    ("上色", "建个材质直接涂上去，一步到位",
                       '上色 柱子 "#C0392B"', "上色.粗糙度:0.2.选中面 柱子 [0.95 0.78 0.26]"),
 "material.create":   ("创建材质", "新建一个材质（同名就复用）", '创建材质 "红陶" "#C0392B"'),
 "material.set":      ("设置材质", "改已有材质"),
 "material.assign":   ("指定材质", "把已有材质指给物体", '指定材质 柱子 "红陶"'),
 "material.list":     ("列出材质", "列出文件里的全部材质"),
 "material.remove":   ("删除材质", "删掉一个材质"),

 "anim.range":        ("帧范围", "这段动画从第几帧到第几帧", "帧范围 1 48"),
 "anim.frame":        ("跳到帧", "把时间线跳到某一帧", "跳到帧 12"),
 "anim.keyLocation":  ("关键帧位置", "记一个位置关键帧", "关键帧位置 球 12 [0 0 4]"),
 "anim.keyRotation":  ("关键帧旋转", "记一个旋转关键帧（角度制）", "关键帧旋转 风车 24 [0 0 360]"),
 "anim.keyScale":     ("关键帧缩放", "记一个缩放关键帧"),
 "anim.key":          ("关键帧", "给任意一个 Blender 属性打关键帧（高级）"),
 "anim.keys":         ("列出关键帧", "看看这个物体有哪些动画曲线"),
 "anim.clear":        ("清除动画", "清掉物体身上的动画"),
 "anim.marker":       ("添加标记", "在时间线上插一个标记", '添加标记 "落地" 24'),
 "anim.interpolation":("插值方式", "统一改关键帧之间的过渡方式", '插值方式 球 "LINEAR"'),

 "render.engine":     ("渲染引擎", "选引擎、定采样", '渲染引擎 "eevee" 32'),
 "render.resolution": ("分辨率", "出图尺寸", "分辨率 1920 1080"),
 "render.output":     ("输出到", "出图存到哪", '输出到 "/tmp/预览.png"'),
 "render.camera":     ("设置相机", "相机放在哪、看向哪", "设置相机 [7 -7 4] [0 0 1.5]"),
 "render.light":      ("添加灯光", "布一盏灯", '添加灯光 "面光" [4 -4 6] 900'),
 "render.world":      ("世界背景", "背景色和环境光", "世界背景 [0.03 0.04 0.06] 0.6"),
 "render.still":      ("渲染静帧", "渲染当前这一帧并写盘", '渲染静帧 "/tmp/预览.png"'),
 "render.animation":  ("渲染动画", "渲染整段动画"),

 "event.list":  ("事件列表", "有哪些事件可以监听，现在挂了哪些"),
 "event.clear": ("清除事件", "卸载全部事件监听"),
 "event.on":    ("注册事件", "（内部）"),
 "event.off":   ("注销事件", "（内部）"),
 "event.emit":  ("触发", "（内部）"),
}

OVERRIDE = {
 "mesh.grid":        {"segments": "分段", "x": "横向分段", "y": "纵向分段"},
 "mesh.subdivide":   {"cuts": "次数"},
 "render.resolution":{"width": "宽", "height": "高"},
 "modifier.bevel":   {"width": "宽度", "segments": "段数"},
 "modifier.array":   {"count": "数量", "offset": "间距"},
 "modifier.subsurf": {"levels": "级别"},
 "sys.log":          {"level": "等级"},
 "object.parent":    {"child": "子物体", "parent": "父物体"},
 "mesh.extrude":     {"offset": "距离"},
 "mesh.rotate":      {"angle": "角度"},
 "anim.interpolation":{"type": "方式"},
 "render.light":     {"type": "灯型", "energy": "亮度"},
 "render.engine":    {"engine": "引擎", "samples": "采样"},
 "material.paint":   {"color": "颜色"},
 "mesh.fromData":    {"verts": "点表", "faces": "面表"},
}

FIELDS = {
 "name": "名称", "type": "类型", "location": "位置", "rotation": "旋转", "scale": "缩放",
 "worldLocation": "世界位置",
 "parent": "父物体", "mesh": "网格", "materials": "材质表", "modifiers": "修改器表",
 "verts": "点", "edges": "边", "faces": "面", "area": "面积", "min": "最小角",
 "max": "最大角", "size": "尺寸", "count": "数量", "kind": "元素", "indices": "编号表",
 "index": "编号", "selected": "已选", "moved": "移动数", "scaled": "缩放数",
 "rotated": "旋转数", "extruded": "挤出面数", "added": "新增面", "inset": "内插面数",
 "removed": "合并掉", "flipped": "翻转数", "object": "物体", "material": "材质",
 "modifier": "修改器", "changed": "已改", "slot": "槽位", "color": "颜色",
 "roughness": "粗糙度", "metallic": "金属度", "frame": "帧", "keyed": "已记录",
 "start": "起始帧", "end": "结束帧", "fps": "帧率", "path": "路径", "frames": "帧序列",
 "curves": "曲线数", "cleared": "已清除", "engine": "引擎", "samples": "采样",
 "width": "宽", "height": "高", "percentage": "百分比", "format": "格式",
 "camera": "相机", "light": "灯光", "energy": "亮度", "strength": "环境光",
 "world": "世界", "written": "已写盘", "event": "事件", "installed": "已挂载",
 "available": "可监听", "custom": "自定义", "dispatched": "已派发", "seq": "序号",
 "time": "时间", "data": "数据", "ok": "成功", "version": "版本", "ops": "操作数",
 "objects": "物体数", "blender": "Blender", "smooth": "平滑", "level": "等级",
 "message": "内容", "label": "步骤名", "locale": "语言", "words": "词数",
 "normal": "法线", "center": "中心", "position": "坐标", "deleted": "已删除",
 "linked": "关联复制", "collection": "集合", "children": "子物体表", "active": "活动",
 # —— 批量 / 约束 / 刚体 ——
 "previous": "原名", "constraint": "约束名", "constraints": "约束数",
 "target": "目标", "influence": "影响", "rigidBody": "刚体",
 "mass": "质量", "shape": "形状", "a": "甲", "b": "乙",
 "speed": "倍速", "substeps": "子步数", "iterations": "迭代",
 "cutter": "切割物体", "mode": "方式",
}

ERRORS = {
 "no_object": "找不到物体：{name}",
 "no_material": "找不到材质：{name}",
 "no_modifier": "物体 {name} 上没有这个修改器：{param}",
 "no_mesh": "{name} 不是网格物体",
 "missing_param": "「{op}」还缺一个参数：{param}",
 "bad_type": "「{op}」的参数 {param} 需要 {expect}，但收到 {got}",
 "unknown_option": "「{op}」没有 {param} 这个选项。可用的有：{known}",
 "unknown_op": "没有这个操作：{op}",
 "unknown_event": "没有这个事件：{name}",
 "bad_index": "编号 {index} 超出范围（共 {count} 个）",
 "empty_selection": "当前没有选中任何{param}，先用「全选」或「选朝向面」挑一些出来",
 "blender_error": "Blender 报错：{detail}",
 "timeout": "等待超时（{seconds} 秒）",
 "no_bpy": "这个操作要在 Blender 里才能跑",
}

EVENTS = {
 "frame": "帧变化", "frame.pre": "帧变化前", "depsgraph": "场景更新",
 "render.init": "渲染开始", "render.pre": "渲染前", "render.post": "渲染后",
 "render.complete": "渲染完成", "render.cancel": "渲染取消",
 "file.load": "文件载入", "file.save": "文件保存", "undo": "撤销", "redo": "重做",
 "timer": "定时", "custom": "自定义",
}

pack = {
 "locale": "zh-Hans", "name": "简体中文",
 "hidden": ["event.on", "event.off", "event.emit"],
 "runtime": {"on": "当", "off": "取消监听", "emit": "发出事件", "listen": "监听",
             "event_arg": "事件", "name_arg": "名称", "handler_arg": "处理",
             "seconds_arg": "秒数", "data_arg": "数据", "options_arg": "选项",
             "interval_opt": "间隔"},
 "events": EVENTS, "fields": FIELDS, "errors": ERRORS,
 "paramWords": PARAM_WORDS, "paramDocs": {},
 "ops": {},
}
for oid, row in OPS.items():
    entry = {"word": row[0], "doc": row[1]}
    if len(row) > 2:
        entry["example"] = list(row[2:])
    if oid in OVERRIDE:
        entry["params"] = OVERRIDE[oid]
    pack["ops"][oid] = entry

with open(sys.argv[1], "w", encoding="utf-8") as _fh:
    json.dump(pack, _fh, ensure_ascii=False, indent=2)
    _fh.write("\n")          # 文件以换行结尾
print("zh-Hans:", len(pack["ops"]), "words")

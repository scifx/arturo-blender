# 参与开发

## 准备环境

```bash
bash tests/provision.sh          # 下载 Blender + 装界面测试要的 Xvfb/GL 库
```

它会在最后打印需要导出的环境变量。**不需要装 arturo** —— 解释器随插件分发。
细节（下载源、系统库、各参数为什么必须有、Blender 为什么会消失）见
[`docs/真机环境-如何准备.md`](docs/真机环境-如何准备.md)。

```bash
export BLENDER_BIN=~/.cache/bl/blender-5.3.0-linux-x64/blender
export BLENDER_BIN2=~/.cache/bl/blender-4.5.9-linux-x64/blender   # 可选，LTS 对照
```

## 跑测试

```bash
bash tests/gate.sh               # 全部关卡（提交前至少跑这个）
```

单独跑某一关：

```bash
python3 tests/run_offline.py                 # 替身 bpy，不需要 Blender
python3 tests/run_embedded.py                # 运行时行为，同样不需要 Blender
python3 tools/check_vocab.py                 # 词表体检
$BLENDER_BIN -b --factory-startup --python tests/run_blender.py
$BLENDER_BIN -b --factory-startup --python tests/run_blender_ops.py
$BLENDER_BIN -b --factory-startup --python tests/run_embedded.py
$BLENDER_BIN -b --factory-startup --python tests/run_blender_addon.py
xvfb-run -a -s "-screen 0 1600x1000x24" \
  $BLENDER_BIN --factory-startup -noaudio --python tests/run_blender_ui.py
```

## 几条硬规矩

这些是项目的立身之本，改动前请先读懂为什么：

1. **只用标准 Arturo。** 不发明语法、不做预处理、不改写源码。任何 `.art`
   都必须能被官方 `arturo` 二进制原样解析（UTF-8 标识符除外，见 README 第 9 节）。
2. **`core/registry.py` 是唯一真相来源。** 一个 op 登记一次，词层注册、参数校验、
   自省三处共用。不要在别处另写一份参数表。
3. **`vendor/pyart/` 不许手改。** 它与上游逐字节一致，`tools/sync_pyart.sh` 跑完
   应当是干净树。有 bug 就修上游、提 PR，然后同步回来 —— 0.3.x 那个管道属性 bug
   就是这么走完的（见 `docs/pyart-上游bug/`）。
4. **必填参数走位置参数，常用参数也尽量走位置参数。** 可选属性 `.xxx:` 要省着用 ——
   这个 API 是给非程序员看的，心智负担比灵活性重要。
5. **面向用户的输出一律走 `SERVICE.log`**，不要直接 `print`，否则进不了信息面板。
6. **离线测试绿了不等于没 bug。** `tests/fakebpy/bpy.py` 只是替身，
   0.2.0 的三个 bug 就是这么漏过去的。**改完必须在真 Blender 上跑一遍。**

## 加一个新操作

1. 在 `addon/arturo_blender/ops/*.py` 里用 `@op(...)` 登记
2. 在 `addon/arturo_blender/vocab/*.json` 里给每种语言起名字
3. `python3 tools/check_vocab.py` 确认 0 问题
4. 在 `tests/run_blender_ops.py` 里加一次调用 —— 该文件有硬门禁
   （`set(REGISTRY) - CALLED` 必须为空），漏了会直接红

`@op` 的注释块紧贴 `def`，中间**不要**插语句。

## 提交信息

中文英文都行，说清楚「改了什么 + 为什么」。修了 bug 的话，在 `CHANGELOG.md`
的 `[未发布]` 段落里加一行。

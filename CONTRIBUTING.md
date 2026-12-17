# 参与开发

## 准备环境

```bash
bash tests/provision.sh          # 下载 Blender + 装界面测试要的 Xvfb/GL 库
```

它会在最后打印需要导出的环境变量。**不需要装 arturo** —— 解释器随插件分发。
细节（下载源、系统库、各参数为什么必须有、Blender 为什么会消失）见
[`docs/真机环境-如何准备.md`](docs/真机环境-如何准备.md)。

首选 [`scifx/blender_bin`](https://github.com/scifx/blender_bin)（自带运行库与 Xvfb/Mesa）：

```bash
git clone https://github.com/scifx/blender_bin.git ~/blender_bin
(cd ~/blender_bin && ./setup.sh --gui-smoke)
eval "$(tests/blender_bin.sh --env)"              # 仓库自带的适配器
```

能直连 `download.blender.org` 时也可以 `bash tests/provision.sh`，
然后 `export BLENDER_BIN=~/.cache/bl/blender-5.3.0-linux-x64/blender`。
只支持 Blender 5.3。

## 跑测试

```bash
bash tests/gate.sh               # 全部关卡（提交前至少跑这个）
```

单独跑某一关：

```bash
python3 tests/check_meshkernel.py             # 纯几何，不需要 Blender
python3 tests/check_arturo_dialect.py         # 方言自查，纯文本
$BLENDER_BIN -b --factory-startup --python-exit-code 3 --python tests/run_blender.py
$BLENDER_BIN -b --factory-startup --python-exit-code 3 --python tests/run_blender_ops.py
$BLENDER_BIN -b --factory-startup --python-exit-code 3 --python tests/run_embedded.py
$BLENDER_BIN -b --factory-startup --python-exit-code 3 --python tests/run_blender_addon.py
xvfb-run -a -s "-screen 0 1600x1000x24" \
  $BLENDER_BIN --factory-startup -noaudio --python tests/run_blender_ui.py
# 要 import 注册表的工具，同样塞进真 Blender；-- 之后的参数会被原样交还给脚本
$BLENDER_BIN -b --factory-startup --python-exit-code 3 \
  --python tests/in_blender.py -- tools/check_vocab.py
```

`--python-exit-code 3` 不是装饰：没有它，脚本抛异常时 Blender 照样退出 0。

## 几条硬规矩

这些是项目的立身之本，改动前请先读懂为什么：

1. **只用标准 Arturo。** 不发明语法、不做预处理、不改写源码。任何 `.art`
   都必须能被官方 `arturo` 二进制原样解析（UTF-8 标识符除外，见 README 第 9 节）。
2. **`core/registry.py` 是唯一真相来源。** 一个 op 登记一次，词层注册、参数校验、
   自省三处共用。不要在别处另写一份参数表。
3. **`vendor/pyart/` 不许手改。** 它与上游逐字节一致，`tools/sync_pyart.sh` 跑完
   应当是干净树。有 bug 就修上游、提 PR，然后同步回来 —— 0.3.x 那个管道属性 bug
   就是这么走完的（见 `docs/pyart-上游bug/`）。
4. **位置参数只留给「不写就没法干活」的必需项；可选项走 `.属性:`。**
   不要为了看起来灵活把参数全塞进字典。审词细则见 `tools/authoring/README.md`。
5. **面向用户的输出一律走 `SERVICE.log`**，不要直接 `print`，否则进不了信息面板。
6. **只有真机算验收。** 仓库里没有替身 bpy 了（0.2.0 的三个 bug 就是替身全绿、
   真机才炸的）。`pip install bpy`（PyPI 上 5.0.1）只够写代码时给个提示，
   版本也不是项目宿主的 5.3。**改完必须 `bash tests/gate.sh`，且它必须真的跑了真机。**
7. **节点流是第一语义，示例一律按流写。** 主线优先用 `|` 把真实返回值接到下一词；
   只有分支、复用或读回检查时才起变量名。能用现成造型词和对象数组完成的，不让初学者
   手写网格索引或循环。示例负责让人照着做、看到结果，深层断言交给 `tests/`；
   验证型长例（如 15/16）要标明它是进阶对账，不冒充入门范例。
   **新词的验收标准之一是「能接进流」**：单独跑通不算过，得在一条长链里不落变量地走完
   （范式见 14 号，断开 / 选择边界 / 封口 的实物见 21 号与 README §3）。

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

# 随插件分发的第三方代码

## pyart

| | |
|---|---|
| 来源 | https://github.com/scifx/pyart |
| 分支 | `arena/89fc1122-pyart` |
| 提交 | `df239fec83b07168a6e1295ad547f35a46633297`（2026-12-02） |
| 许可 | MIT（与本项目的 GPL-3.0-or-later 单向兼容） |
| 内容 | 只取了 `arturo/` 包本身；上游的 `tests/`、`benchmarks/`、`docs/`、`tools/` 没有随带 |
| 改动 | **无。与上游该提交逐字节一致** |

pyart 是 Arturo 语言的纯 Python 实现。插件用它在 Blender 自己的 Python 里直接
跑 `.art` 脚本 —— 这是**唯一**的运行方式，用户不需要另外准备 arturo 可执行文件。

> **关于那个补丁。** 0.3.x 期间我们在这里带过一个本地补丁
> （`0001-pipe-attribute-label.patch`：管道 + 具名属性时属性值会丢）。
> 该补丁已被上游原样采纳（`4526cb9`），上游还自带了 6 条回归用例，
> 所以 `patches/` 目录连同「每次同步后要重打补丁」这条规矩一起**取消了**。
> 现在 `sync_pyart.sh` 跑完应当是一棵干净的树 —— **如果出现 diff，
> 说明有人手改了 vendor 目录，那是要修的问题，不是预期**。
> 提交经过见 `docs/pyart-上游bug/`。

更新方法：

```bash
bash tools/sync_pyart.sh                    # 默认拉上面那个分支
PYART_REF=main bash tools/sync_pyart.sh     # 或指定别的 ref
```

同步脚本会把提交号写回本文件，所以**不要手改上面那张表**。

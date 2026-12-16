# 语法一致性语料

这里的每个 `.art` 都是一个**最小复现**：同一份源码分别交给

- **原生 Arturo**（`$ARTURO_BIN`，见 `docs/arturo-语法差异报告.md`）
- **随插件分发的 pyart**（`addon/arturo_blender/vendor/pyart`）

跑一遍，比对 stdout 与退出状态。两边不一致的，就是「pyart 与 Arturo 主分支
的差异」——要么是我们的用户会踩到的坑，要么是 pyart 需要修的 bug。

```bash
ARTURO_BIN=/path/to/arturo python3 tools/audit_pyart_parity.py
ARTURO_BIN=/path/to/arturo python3 tools/audit_pyart_parity.py --verbose
python3 tools/audit_pyart_parity.py --write-expected   # 更新 tests/arturo/parity.expected
```

没有原生二进制时，工具退化成「pyart 对基准文件」，照样能在门禁里跑。

**加用例的规矩**：一个文件只说一件事，第一行写清楚要问什么；能正常返回的
用例不要写 `try` 兜住，让它自己报错 —— 错误行为本身就是被观测的对象。

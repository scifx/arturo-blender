# 词表的"源文件"

`vocab/*.json` 是给程序读的，这三个脚本才是给人改的 —— 词叫什么、哪几个参数必须写出来、
一句话怎么解释、例子长什么样，都在这里一行一行定下来。

```bash
python3 tools/authoring/zh.py addon/arturo_blender/vocab/zh-Hans.json   # 95 词
python3 tools/authoring/en.py addon/arturo_blender/vocab/en.json        # 95 词
python3 tools/authoring/pt.py addon/arturo_blender/vocab/pt-BR.json     #  9 词（故意只翻一部分）
```

三个脚本都是**幂等**的：直接跑一遍，产出和仓库里的 JSON 完全一致。
改完务必过一遍体检和测试：

```bash
python3 tools/check_vocab.py
python3 tests/run_offline.py
```

## 改词时的三条规矩

1. **别和 Arturo 内置词撞名。** `check_vocab.py` 会拿**随包解释器自己的符号表**
   （622 个内置词 + 常量）对一遍 —— 英文包里 `inspect` / `rename` / `rotate`
   就是这么被迫改成 `objectInfo` / `renameObject` / `rotateObject` 的。
2. **位置参数 = 不写就没法干活的东西。** 顺序由 `core/registry.py` 的 `@op` 决定，
   词表只改名字，不改顺序；要调整顺序就去改注册表。
3. **`header` 可省。** 它只是词表文件自己的说明性抬头，不影响运行。

没翻的 op 会自动退回规范英文 id（`pt-BR` 就是用来演示这件事的），所以词表可以慢慢长。

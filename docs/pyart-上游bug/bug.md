# pyart bug：管道 + 带标签的属性，属性值会被当成位置参数

> 这份报告是给「拿去修 pyart 的人（或 AI）」看的，**自带复现脚本和补丁**，
> 不需要读 arturo-blender 这个项目的任何代码。
>
> | | |
> |---|---|
> | 仓库 | `https://github.com/scifx/pyart.git` |
> | 分支 | `arena/89fc1122-pyart` |
> | 提交 | `ddcbb3316acb3c7a64d968cf5745c25c3f83d5cc` |
> | 文件 | `arturo/ast.py` · `Parser._add_attribute()` · 约 222 行 |
> | 对照实现 | 官方 Arturo `0.10.1-dev+43 (amd64/linux)` |
> | 严重程度 | 中高 —— 静默算错，不报错、不抛异常 |
> | 补丁 | 同目录 [`0001-pipe-attribute-label.patch`](0001-pipe-attribute-label.patch)（`git apply` 可直接用，已验证） |

---

## 1. 一句话

属性写成 `.attr:value` 的形式时，**如果这个调用是管道（`|`）的下游**，
那个 `value` 不会绑到属性上，而是被当成**位置参数**吃掉；属性本身保持未设置。
真正该传进去的位置参数则被挤掉。

同样的代码不走管道就是对的 —— 所以这是**纯粹由管道触发**的分支问题。

## 2. 复现

同目录的 [`repro.art`](repro.art)：

```arturo
f: function [a b][
    print ["  b =" b "| .x =" attr 'x "| .y =" attr 'y]
]

print "1. 无管道，单属性"
f.x:99 "A" [1 2 3]

print "2. 有管道，单属性"
"A" | f.x:99 [1 2 3]

print "3. 有管道，链式属性"
"A" | f.x:99.y:7 [1 2 3]
```

跑法：

```bash
arturo repro.art                                   # 官方，标准答案
python3 -c "import sys;sys.path.insert(0,'.');\
from arturo import Interpreter;Interpreter().exec(open('repro.art').read())"
```

### 实际输出对照

| 用例 | 官方 Arturo 0.10.1-dev+43 | pyart `ddcbb33` |
|---|---|---|
| 1 · 无管道 | `b = [1 2 3] \| .x = 99 \| .y = null` | `b = [1 2 3] \| .x = 99 \| .y = null` ✅ |
| 2 · 管道 + 单属性 | `b = [1 2 3] \| .x = 99 \| .y = null` | **`b = 99 \| .x = null \| .y = null`** ❌ |
| 3 · 管道 + 链式属性 | `b = [1 2 3] \| .x = 99 \| .y = 7` | **`b = 99 \| .x = null \| .y = null`** ❌ |

用 `library.register(...)` 注册的原生词也一样中招，见
[`repro_registered.py`](repro_registered.py)：

```bash
python3 repro_registered.py <pyart 目录>
# 未修复: paint: b=1.0 | .m=null | .r=None
# 已修复: paint: b=[0.95 0.78 0.26] | .m=1.0 | .r=0.18
```

> **这个 bug 最难受的地方是它不报错。** 脚本正常跑完、退出码 0，
> 只是算出来的东西是错的。我们是在一个「给立方体上金属色」的脚本里
> 发现颜色参数变成了 `1.0`（本该是 `.金属度` 的值）才注意到的。

## 3. 根因

`arturo/ast.py`，`_add_attribute()` 的末尾：

```python
def _add_attribute(self, target, name, is_label):
    ...
    if not is_label:
        node.add_child(self._constant(V.TRUE))
    if self.pipe_parent is not None:
        self.pipe_parent.add_child_front(node)
        return self.pipe_parent          # ← 问题在这一行
    target.add_child(node)
    if is_label:
        return self._roll(target)        # ← 非管道路径是这么处理的
    ...
```

两条路径对 `is_label` 的态度不一致：

- **非管道路径**知道「`.attr:` 后面还跟着一个值」，所以返回
  `self._roll(target)`，让后续的值被收进 attribute 节点。
- **管道路径**无视 `is_label`，直接把 `pipe_parent` 还回去。
  于是那个本该进属性的值没人接，顺位变成了调用的下一个位置参数。

链式属性（`.x:99.y:7`）会连续走这个分支，所以错得更彻底。

## 4. 修复

```python
    if self.pipe_parent is not None:
        self.pipe_parent.add_child_front(node)
        return node if is_label else self.pipe_parent
```

`is_label` 为真时返回 attribute 节点本身（和非管道路径的意图一致，
让它去接下一个值）；为假时维持原行为。

完整补丁见 [`0001-pipe-attribute-label.patch`](0001-pipe-attribute-label.patch)，
带注释，`git am` / `git apply` 都能用。

## 5. 验证（已做，可复现）

在 `ddcbb33` 的干净克隆上：

```bash
git clone --depth 1 -b arena/89fc1122-pyart https://github.com/scifx/pyart.git
cd pyart && git apply /path/to/0001-pipe-attribute-label.patch
python3 tests/test_language.py          # → 105/105 language checks passed
```

| 项目 | 结果 |
|---|---|
| `git apply --check` | 干净应用，无冲突 |
| pyart 自带 `tests/test_language.py` | **105/105 通过**（与打补丁前一致，无回归） |
| `repro.art` 三个用例 vs 官方二进制 | **逐字节一致** |
| 注册式原生词用例 | 修复后与官方语义一致 |
| 我们项目的 6 个真实脚本 × 两个后端差分 | 15/15 逐行一致 |

## 6. 给接手的人：几个可以顺手确认的点

补丁本身很小，但 `_add_attribute` 这个函数被好几条路径共用，建议再扫一眼：

1. **`is_label=False` 的管道场景**（`"A" | f.flag [1 2 3]`，布尔开关式属性）——
   这条路径行为未变，但值得补个用例钉住。
2. **属性后面没有值**就换行/结束的情况，例如 `"A" | f.x:` ——
   官方会报解析错误，确认 pyart 不会静默吞掉或崩在 `_roll`。
3. **管道套管道** `a | f.x:1 | g.y:2`，以及管道 + 属性 + 中缀运算混写。
4. 上游 `tests/test_language.py` 里目前**没有**覆盖「管道 + 带值属性」这个组合
   —— 这就是它能活到现在的原因。**建议把本报告第 2 节的三个用例补进去**，
   形式和该文件里现有的用例保持一致即可。

## 7. 一点背景（可跳过）

我们把 pyart 作为内嵌解释器打包进一个 Blender 插件，
同时保留了「调用官方 arturo 二进制」的另一条通路，
两条通路跑同一份脚本、逐行比对输出 —— 这个 bug 就是被这个差分测试抓出来的。

对上游没有任何依赖诉求：**补丁已经在我们这边落地并随包分发**
（归档在 `addon/arturo_blender/vendor/patches/`），
提交这份报告只是希望它能回到上游，省得下一个人再踩一遍。

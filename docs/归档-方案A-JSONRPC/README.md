# 归档 · 方案 A（JSON-RPC + 官方 arturo 二进制）

> **这些代码已经不在插件里了。** 本目录只是存档，供以后查阅。
> 插件自 **0.4.0** 起只有一个后端：内置 pyart 解释器。
>
> 归档日期：2026-11-30 · 归档前的最后状态：全部关卡 331 项断言全绿

---

## 1. 这是什么

方案 A 是本项目最早的架构：**Arturo 脚本跑在独立进程里**，
通过 HTTP/JSON-RPC 回调 Blender。

```
Blender 进程 ┬ 插件：HTTP 服务（server.py）+ 主线程调度 + 95 个 op
             │
             └ 子进程：官方 arturo 二进制
                         ↓  import 生成的 bridge 库（codegen.py 产出）
                       每个中文词 = 一个函数 → HTTP POST → 绕回插件
```

它工作得很好，一路支撑到 0.3.1。后来做了方案 B（把解释器嵌进插件进程），
两者并存了一段时间，**用差分测试互相对账**；现在方案 B 验证充分，方案 A 退役。

## 2. 为什么退役

| | 方案 A | 方案 B（现行） |
|---|---|---|
| 用户要准备什么 | 自己装 `arturo` 可执行文件、填路径、配端口 | **什么都不用**，解释器随插件分发 |
| 每次调用开销 | 1.0–1.4 ms（HTTP 往返） | µs 级（直接函数调用） |
| 中文词怎么来 | `codegen.py` 生成一个 `.art` 库，脚本 `import` 它 | 直接注册成原生词，无需 import |
| 代码量 | `server.py` + `runner.py` + `codegen.py` + `bridge.art` ≈ 650 行 | `artwords.py` + `embedded.py` ≈ 480 行 |

决定性的一条是**第一行**：这个项目的目标用户是不写代码的人，
「先去装个解释器再回来填路径」这一步劝退太多。

## 3. 存了些什么

| 文件 | 原位置 | 作用 |
|---|---|---|
| `core/server.py` | `addon/arturo_blender/core/` | HTTP/JSON-RPC 服务端，带 token 鉴权与长轮询事件通道 |
| `core/runner.py` | 同上 | 起 arturo 子进程、喂环境变量、收 stdout、超时与中止 |
| `core/codegen.py` | 同上 | 按词表生成 `.art` 桥接库（每个词一个函数，内部发 HTTP） |
| `lib/bridge.art` | `addon/arturo_blender/lib/` | 手写的底层原语（`_bb*`），生成的库建立在它上面 |
| `core/service-双后端版.py` | `addon/arturo_blender/core/service.py` | 两个后端并存时期的调度中枢，`backend=` 二选一 |
| `__init__-双后端版.py` | `addon/arturo_blender/__init__.py` | 带「运行方式」下拉、arturo 路径、端口的那版 UI |
| `tests/run_differential.py` | `tests/` | **双后端差分门禁**：同一份脚本两边跑，规整化后逐行比对 |
| `tests/check_vocab-含解析校验版.py` | `tools/check_vocab.py` | 含 `check_parse()`：用真 arturo 二进制解析生成的库 |

## 4. 差分门禁 —— 它的历史功绩

`tests/run_differential.py` 是方案 B 能放心上线的原因：
同一份示例脚本，一边走内置 pyart、一边走官方 arturo 二进制，
抹掉路径/时间戳/内存地址后**逐行比对**。

它抓到过一个真的 pyart 解析器 bug（管道 + 带标签属性，属性值被当成位置参数），
那个 bug 已经修好并**合进 pyart 上游**（`4526cb9`），
报告和复现脚本留在 [`../pyart-上游bug/`](../pyart-上游bug/)。

方案 A 下线后这个门禁也随之停用 —— 没有第二个实现可对账了。
**如果将来要再引入一个后端（比如官方 arturo 的 WASM 版），
这个脚本是现成的模板，直接改后端名就能用。**

## 5. 想把它接回来？

这些文件和当时的 `core/` 其余部分是自洽的，但**不能直接拷回去就跑** ——
现行的 `service.py`、`__init__.py` 已经按单后端重写了。要复活的话：

1. 把 `core/server.py`、`core/runner.py`、`core/codegen.py` 拷回 `addon/arturo_blender/core/`；
2. 把 `lib/bridge.art` 拷回 `addon/arturo_blender/lib/`；
3. 用 `core/service-双后端版.py` 和 `__init__-双后端版.py` 覆盖现行的同名文件
   —— 注意它们是 0.3.x 时代的，之后 UI 和首选项又改过，需要人工合并；
4. 示例脚本要加回第一行 `import (get env "ARTURO_BLENDER_LIB")!`
   （方案 A 的脚本必须 import 生成的库才认识中文词）。

> **底层内核一行都没动过。** `core/registry.py` 的 95 个 op、`ops/*`、
> `core/meshkernel.py`、`core/vocab.py`、`vocab/*.json` 与传输方式无关，
> 两个方案当年就是共用它们的 —— 这也是当初分层的意义。

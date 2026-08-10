# Round 1 提交前 review 留痕

编队：默认档（`review-orchestrator` ×1 + `code-reviewer` ×3，角度 ①②③）。
未升重档：本轮改动无并发 / 状态机 / 跨进程容错特征，主体是一个纯解析类 + 配置 + 文档。

## 第 1 轮

角度③（项目规范合规）clean。角度①②各自独立发现同一根因，合并为 1 条。

| # | 内容 | 置信 | 处置 |
| - | - | - | - |
| ①②-1 | `_Node.referenced_weights()` 对 `widgets_values` 无条件全量扫描，不检查对应 input 的 `link`，与同文件 `widget()` 及模块 docstring 声明的「driven widget 是死值」约定不一致 | 75 → **实证后升至确证** | **已修** |

### 为什么置信 75 仍然修

75 低于 80 的置信闸，本可直接丢弃。但这条牵涉到本轮的一个实际决定（清理工作流内层死值），且**可用探针定分**，故先验证再定夺。

**探针**：在真实 ComfyUI 里把 `video_minimax_h3_t2v` 模板 subgraph **内层** `CLIPLoader.widgets_values[0]` 改成纯属虚构的 `ghost_encoder_does_not_exist.safetensors`，外层提升值保持合法，然后加载 → `graphToPrompt` → POST `/prompt`。

| 观测点 | 结果 |
| - | - |
| API 里实际生效的 `clip_name` | 外层活值（nvfp4），非死值 |
| 后端校验 | **200，任务正常入队**，`node_errors: {}` |

**结论：内层死值完全无害**——不进 API、不被后端校验、不阻止执行。据它报「权重不存在」确属假阳性，finding 成立。

**附带推翻了一个自己的推测**：清理三份工作流时，我给内层死值的清理理由是「nvfp4 删掉后 UI 会对它报文件不存在」。探针证明**不会**。清理本身无害（内外层一致更干净），但当时给的理由是错的。

### 修法

1. 抽出 `_Node._iter_widgets()`，把「`widgets_values` ↔ 带 widget 的 input 按序对应」这条 UI 约定收敛到一处；`widget()` 与 `referenced_weights()` 改为复用它（此前两处各实现一遍索引推进）。
2. `referenced_weights()` 跳过 driven widget；`inputs` 缺失或为空时退回全量扫（无从判断 link，宁可多查不可漏查）。
3. `properties.models` 仍全量检查——它是 ComfyUI 的缺失模型提示元数据，不受 link 影响。

**TDD 正序**：先写 `test_driven_weight_widget_is_not_a_reference`，在未修实现下确认为红（`AssertionError: Left contains one more item: Issue(...)`），再改实现转绿。配套补 `test_undriven_weight_widget_is_still_checked`（防止修过头把存在性校验整个关掉）与 `test_node_without_inputs_array_falls_back_to_full_scan`。

同轮修掉 2 个 lint：`SIM102`（嵌套 if 合并）、`I001`（import 排序）。

## 第 2 轮（复审）

**clean。** 两个 reviewer 用不同方法独立确认：

- **真实数据核验**：`minimax_h3_t2v.json` 中 subgraph 外层实例节点的权重 widget（`unet_name` / `clip_name` / `vae_name` / `vae_name_1`）`link` 均为 `null`，未被误判为 driven、仍会被检查；内层节点的权重 widget 均带非空 `link`（221 / 223 / 224 / 227），原 bug 场景已正确跳过。
- **变异测试证非假绿**：把 `referenced_weights()` 分别还原成「无条件全量扫描」与「fallback 返回空集」两种错误行为，两个新测试均应声失败——证明它们确实在守护对应逻辑，而非碰巧为绿。

其余核对：`_iter_widgets()` 重构未改变 `widget()` 语义（index 仅对带 widget 的 input 推进、未命中仍返回 `(None, False)`、`widgets_values` 短于 widget 数时有越界保护）；`widget_values` 为空、spec 缺 `link` 键等边界均安全。

**一条未达阈值的观察（不构成 finding，已顺手处理）**：`referenced_weights()` 用 `self._raw.get("inputs")` 的真值判断，使 `inputs: []` 也落入全量扫描分支，与 docstring 字面表述略有出入。后果只是让「宁可多查」更保守、不会漏查。已把 docstring 措辞对齐为「`inputs` 缺失或为空时」。

## 收敛结论

三要素并闸全过：

| 闸 | 结果 |
| - | - |
| A · 运行验证 | `pytest` **90 passed**；`ruff check` All checks passed |
| B · 无高置信 correctness finding | 第 2 轮 clean |
| C · 已定前提未被重复质疑 | 无 |

**review clean ✅ 放行提交。无未收敛遗留。**

---

# 追加轮 · 参考视频（`ref_videos`）接线

## 第 1 轮

**clean，首轮通过。** 默认档编队（1 orchestrator + 3 个角度 reviewer），独立 context。

改动面是「一份工作流配置 + 三份文档」，所以本轮 review 的重点不是代码逻辑，而是
**文档里的事实性断言能不能对上源码与实测**——这类改动最容易沉淀的错误是「写得像真的」。
委派时明确要求逐条核：

| 核什么 | 结论 |
| - | - |
| §9 引用的 6 处源码行号 | 与 `nodes_minimax_h3.py` / `nodes_video.py` 实际内容逐字吻合 |
| 两条新连线的类型与落点 | VIDEO→VIDEO / IMAGE→IMAGE / AUDIO→AUDIO 全匹配，精确落在 `ref_video_0` / `ref_video_audio_0`，**没有误接到 autogrow 新长出的空槽** |
| autogrow 引起的下游 slot index 后移 | `width`/`height`/`length`/`prompt` 由 9/10/11/12 → 11/12/13/14，diff 中已同步，无遗漏 |
| duration 2.33 → 帧数 | 表达式算出 56，`56 % 17 == 5`，不触发截断循环 |
| token 算术 | `video_latent_t(n)=((n-5)//17)*5+2` 代入 56→17→9,792、48→12→6,912、124→37→21,312，与文档/README/SUMMARY 引用的数字互相印证 |
| `adapt_canvas` 回退分支 | 源像素小于 nominal canvas → 回退成源尺寸对齐 32 = 1024×576，「零损耗不放大」成立 |
| 诚实度 | 音轨仅频谱比对、风格稀释仅单例观察，均已如实措辞，未夸大为已验证 |

无任何 finding 达到置信阈值（< 80 一律丢弃）。

## 收敛结论

| 闸 | 结果 |
| - | - |
| A · 运行验证 | `pytest` **90 passed**；`WorkflowValidator` 四条工作流全 clean；**且这条链路刚在 ComfyUI 里端到端真跑通一次**（204.9 s，未 OOM，产物正常） |
| B · 无高置信 correctness finding | 第 1 轮 clean |
| C · 已定前提未被重复质疑 | 无 |

**review clean ✅ 放行提交。无未收敛遗留。**

> `ruff check` All checks passed。`ruff format --check` 另报三处 markdown 内嵌代码块，
> 其中两处（`docs/0-*/MODELS-AND-PIPELINE.md:207`、本目录 `SUMMARY.md:75`）是既有文档的老账；
> 第三处（`UI操作记录.md:432`）是本轮**逐字引用的上游源码**，重排就不再是原样引用，故不动。
> 本次未改任何 `.py`。

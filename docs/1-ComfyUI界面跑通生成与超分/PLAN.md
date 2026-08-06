# 实现计划：在 ComfyUI 界面里跑通 H3 的生成与超分链路

## 背景

第 0 轮把 H3 在 4090 上跑通了，但走的是 `scripts/t2v.py` → `ComfyClient` → `/prompt` API 的脚本路径。代价是**整个图形界面等于没碰过**，同时只验证了 T2V 一种模式、分辨率停在 864×480、超分完全未涉及。

本轮主目标**是熟悉 ComfyUI 的使用本身**，不是再产出一个脚本。判据：在浏览器里加载工作流、改参数、点运行、拿到产物，全程不碰命令行（起服务除外）。三条链路：T2V、I2V、超分到**标准 1920×1080**，外加第 0 轮遗留的 nvfp4 实测。

分辨率目标经用户澄清后锁死为**精确 1920×1080**（第 0 轮的 864×480 是宽高比 1.8 的非标档，见决策 3）。

## 已实证的外部事实

按全局宪法「外部行为断言先实证」，写计划前把下列断言全部跑过一遍，结论直接决定了后面的设计。复现命令见附录。

| #   | 断言                                                       | 实测结论                                                                                                                                                                                                                                                                                                                                           |
| --- | ---------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1   | ComfyUI 有 H3 本地模板吗                                   | **有 3 个**：`video_minimax_h3_t2v` / `_i2v` / `_r2v`。注意 `video_` 前缀是本地推理，`api_` 前缀是调云 API，别拿错                                                                                                                                                                                                                                 |
| 2   | UI 的模板浏览器在当前版本能用吗                            | **能**。templates 包已改为多 bundle 分发，`comfyui_workflow_templates` 退化成 meta-package、`get_templates_path()` 直接 raise；但装的 0.11.27 > 0.3.0，server 走 `template_asset_handler()` 新路径。三个目标模板 `get_asset_path()` 均返回真实 json                                                                                                |
| 3   | H3 自己有超分能力吗                                        | **没有**。`nodes_minimax_h3.py` 只有 4 个节点（EmptyLatentAV / ImageToVideo / ReferenceToVideo / SigmaShift），H3-Regenerate-2K 未被 ComfyUI 支持 → 超分只能走别的模型                                                                                                                                                                             |
| 4   | 超分走什么                                                 | **SeedVR2，v0.30.0 原生内置**（`comfy_extras/nodes_seedvr.py`）。模板 `utility_seedvr2_3b_int8_upscale_video` 齐备，其依赖的 SeedVR2Preprocess / Conditioning / PostProcessing / TemporalChunk / TemporalMerge 与辅助节点（ResizeImageMaskNode / ComfySwitchNode / Video Slice / VAEEncodeTiled / GetVideoComponents）**全部内置，零 custom node** |
| 5   | T2V 和 I2V 是两条独立链路吗                                | **不是**。二者共用同一个 subgraph `Image to Video (MiniMax H3)`（id `4c314f31-…`），I2V 只是外层多接了 LoadImage + ImageScaleToTotalPixels + GetImageSize 到 `first_frame`。这条认知直接让阶段 C 的成本几乎为零                                                                                                                                    |
| 6   | 权重在 ModelScope 有吗                                     | **有**。`Comfy-Org/seedvr2`：`seedvr2_3b_int8_convrot` 3.46 GB + `seedvr2_ema_vae_fp16` 0.50 GB；`Comfy-Org/MiniMax-H3`：`qwen3vl_32b_minimax_h3_nvfp4_awq` **15.69 GB**（第 0 轮 SUMMARY 记的 14.61 GB 不准）。合计约 19.7 GB，磁盘余 114 GB                                                                                                      |
| 7   | `extra_model_paths.yaml` 多个顶层段的同名 key 会互相覆盖吗 | **不会，是追加**。`add_model_folder_path()` 走 `paths.append()`，同名 key 合并进同一搜索列表 → 可以安全新增 `seedvr2:` 段，不动现有 `minimax_h3:` 段                                                                                                                                                                                               |
| 8   | 超分输出尺寸能精确指定吗                                   | **能**。`ResizeImageMaskNode` 除默认的 `scale by multiplier` 外还支持 `scale dimensions`（精确 width×height + `crop` 选 `disabled` 拉伸 / `center` 裁剪），见 `comfy_extras/nodes_post_processing.py:449`。**1920×1080 可以直接填死，不必靠倍率凑**                                                                                                |
| 9   | H3 能直接生成 1080 高度吗                                  | **不能**。`_empty_av_latent` 按 `height // 16` 建 latent、UI 侧 `CANVAS_MULTIPLE = 32`；1080 / 16 = 67.5，连 16 的倍数都不是。**这条决定了超分是拿到 1080P 的唯一途径**                                                                                                                                                                            |
| 10  | 哪些源档能精确超分到 1920×1080 而不裁剪                    | 解「精确 16:9 且宽高均为 32 倍数」→ W = 256k、H = 144k 且 144k % 32 == 0（k 取偶数）→ 只有 **512×288 / 1024×576 / 1536×864** 三档。第 0 轮的 864×480 不在其中（比例 1.8 ≠ 1.7778）                                                                                                                                                                 |

补充：SeedVR2 是 one-step 修复（KSampler `steps=1, denoise=1`），内部 `div_pad` 到 16 的倍数、再由 PostProcessing 裁回，所以 1080 这种非 16 倍数的目标高度它自己能吸收；并自带 `SeedVR2TemporalChunk/Merge` 分段机制，官方说明建议长视频用 trim 分段避免 OOM。

## 设计决策

### 1. worktree 里没有 ComfyUI —— 软链主 checkout

`third_party/ComfyUI` 是 gitignored，`git worktree add` 只 checkout tracked 文件，所以 worktree 里**它不存在**；而 `scripts/run_comfyui.sh` 用 `REPO_ROOT` 相对定位 venv，在 worktree 里直接跑会报「找不到 ComfyUI 的 venv」。

应对：worktree 内建软链 `third_party/ComfyUI` → 主 checkout 同名目录。已核实 `third_party/.gitignore` 是 `*` + `!.gitignore`，`*` 匹配软链，不会以 untracked 冒进 `git status`（带尾斜杠的模式才有那个坑）。

权重不用额外处理：`configs/extra_model_paths.yaml` 里是**绝对路径**，worktree 内照样指到主 checkout 的 `models/`。

### 2. 新权重的落位

SeedVR2 不属于 H3，不塞进 `models/MiniMax-H3/`：

```
models/SeedVR2/{diffusion_models,vae}/     # 新增，配 seedvr2: 段（事实 7 保证不冲突）
models/MiniMax-H3/text_encoders/           # nvfp4 属于 H3，放这里
```

### 3. 分辨率：目标锁死 1920×1080，源档改用 1024×576

需求是**标准 1080P（精确 1920×1080）**。把约束链算清楚后，第 0 轮的 864×480 必须弃用：

- **H3 生不出 1080 高度**（事实 9）。所以超分不是锦上添花，是拿到 1080P 的唯一途径。
- **864×480 是个非标档**。标准 16:9 的 480P 是 854×480，但 854 不是 32 的倍数，第 0 轮向上取到 864 = 32×27，宽高比变成 1.8（16:9 是 1.7778）。它 ×2.25 落在 1944×1080，要裁 24 px 才到 1920。
- **精确 16:9 且宽高均为 32 倍数的档位只有三个**（事实 10）：512×288、**1024×576**、1536×864。

选 **1024×576**：标准 16:9，×1.875 精确落在 1920×1080，**零裁剪**。512×288 源太小、超分吃亏；1536×864 像素是第 0 轮的 3.2 倍，必 OOM。

代价要讲清楚：1024×576 = 589,824 像素，比 864×480 的 414,720 **多 42%**，而第 0 轮那档显存峰值已到 23.7 / 24 GB（96.6%）。**这把 nvfp4 从「顺带验证」顶成了关键路径** —— 它省的 11.45 GB 很可能正是 1024×576 跑得动与否的分界。两件事本来独立，算完数字才发现是耦合的。

降级链（**四档都精确输出 1920×1080**，只是代价递增）：

| 档        | 源               | 到 1920×1080                   | 代价               |
| --------- | ---------------- | ------------------------------ | ------------------ |
| 1（主）   | 1024×576 + nvfp4 | ×1.875                         | 无，零裁剪         |
| 2         | 1024×576 + int8  | ×1.875                         | 显存紧张，可能 OOM |
| 3         | 512×288 + 任一   | ×3.75                          | 源太小，超分细节差 |
| 4（兜底） | 864×480 + int8   | scale dimensions + crop=center | 裁掉 1.2% 画面宽度 |

**超分侧统一用 `scale dimensions` 直接填 1920×1080，而不是 multiplier** —— 这样无论源落在哪一档，输出都精确是 1920×1080，不依赖倍率算对；档 4 再把 `crop` 设成 `center` 吸收比例差。

### 4. nvfp4 实测的做法

官方模板默认就是 nvfp4，所以「原样用模板」自然撞上它；而按决策 3，它还是 1024×576 能否跑通的关键。同 seed / 同参数 / 同 prompt 跑一次 int8、一次 nvfp4，三种可能都记录：能跑且省 11.45 GB / 能跑但画质崩 / 直接报错。**结论要附证据**（报错原文或显存数字），把第 0 轮那个从未验证的判断钉死。

顺序上**先测 nvfp4 再定生成档位** —— 它的结果决定走降级链哪一档。

**与项目级指令的冲突（须显式处理）**：本仓 `CLAUDE.md` 现有一条硬规则 ——

> **4090 是 Ada 架构，不支持 nvfp4**（那是 Blackwell / 50 系特性）。选权重时走 **fp8 / int8**，`*_nvfp4_*` 一律不用。

本轮的实测直接违反这条。之所以照做，是因为该规则的依据本身就是第 0 轮的**未验证推断**（第 0 轮 SUMMARY 局限性一节自陈「该判断未经实测证实」），而官方 H3 模板默认就用 nvfp4 —— 一条把官方默认配置全盘否掉的规则，不该建立在推断上。用户本轮已明确要求实测。

**因此 E3 必须回写 `CLAUDE.md`**，无论结论朝哪边：

- 若 nvfp4 能跑 → 删除 / 改写该条，注明实测证据与显存收益
- 若跑不了 → 保留结论，但把措辞从推断升级为「已实测，报错为 ⋯」，并附复现命令

不允许出现「实测完了但 `CLAUDE.md` 还挂着旧推断」的状态。

### 5. 关于测试

本轮主体是 UI 操作与配置，没有自有业务逻辑。但第 0 轮 SUMMARY 的「可沉淀项 2」正好警告过这种乐观判断（上轮同样断言「没有可测逻辑」，结果冒出 `align_length` / `align_size`，事后补了 36 项单测）。

所以本轮**主动认领一处该 TDD 的逻辑**：`configs/workflows/` 下工作流 json 的静态校验。契约清晰、纯函数、边界明确，正是该先写测试的那类。

关键用例（先写、必须全红，再最小实现转绿）：

| 类别 | 用例                                                | 期望                 |
| ---- | --------------------------------------------------- | -------------------- |
| 正常 | 本轮导出的三份工作流                                | 全部通过             |
| 异常 | `length` 写成 100（100 % 17 = 15 ≠ 5）              | 报错并指出该节点     |
| 边界 | `length` = 5 / 22 / 124（均满足 17k+5）             | 通过                 |
| 异常 | `CLIPLoader` 的 type 写成 `qwen_image`              | 报错                 |
| 异常 | 引用 `models/` 下不存在的权重文件名                 | 报错并给出缺失文件名 |
| 边界 | 关键节点藏在 subgraph 里（事实 5，H3 模板正是如此） | 能穿透取到，不漏检   |

另外若实现中再冒出任何「输入 X → 输出 Y」的逻辑，同样按 TDD 处理。

## 执行步骤

### 阶段 A · 环境准备

1. worktree 内软链 `third_party/ComfyUI`
2. 从 ModelScope 拉 3 个权重（约 19.7 GB，`.cn` 走国内直连）
3. `configs/extra_model_paths.yaml` 新增 `seedvr2:` 段
4. 起 ComfyUI，在 UI 的节点下拉框里确认三类权重都枚举得到 —— **这是第一个 UI 操作点，也是 A 阶段的验收**

### 阶段 B · T2V（UI）

- **B1** UI 模板浏览器加载 `video_minimax_h3_t2v`，记录它在哪个分类下、长什么样、subgraph 怎么展开
- **B2** 记录**必须改的参数**（模板默认 nvfp4，第 0 轮只下了 int8）
- **B3** **先跑 nvfp4 定档**（决策 4）：1024×576 各跑一次 nvfp4 / int8，记录能否跑通、耗时、显存峰值 → 据此在降级链上定档
- **B4** 用定下的档位跑出正式 T2V 产物
- **B5** 从 UI 导出 → `configs/workflows/minimax_h3_t2v.json`（覆盖第 0 轮那份）

### 阶段 C · I2V（UI）

- **C1** 准备首帧图（从 B 的产物抽一帧，或用现成图），尺寸对齐 B 定下的档位
- **C2** 加载 `video_minimax_h3_i2v` 接图跑通 —— 事实 5 说明它与 B 共用 subgraph，重点看外层那三个节点怎么把图喂进 `first_frame`
- **C3** 导出 → `configs/workflows/minimax_h3_i2v.json`

### 阶段 D · 超分到 1920×1080（UI）

- **D1** 加载 `utility_seedvr2_3b_int8_upscale_video`
- **D2** 喂 B/C 的产物，把 subgraph 里 `ResizeImageMaskNode` 的 `resize_type` 从默认的 `scale by multiplier` **改成 `scale dimensions`，填 1920×1080**（决策 3）
- **D3** 跑通，**用 `ffprobe` 确认输出确实是 1920×1080**，不靠肉眼
- **D4** OOM 就按官方建议开 `trim_video` 分段（模板自带该开关 + `SeedVR2TemporalChunk`）
- **D5** 导出 → `configs/workflows/seedvr2_upscale_1080p.json`

### 阶段 E · 收口

- **E1** 工作流静态校验：**先写测试后写实现**（决策 5）
- **E2** `docs/1-…/UI操作记录.md` —— 本轮主产物：模板从哪来、哪些参数必须改、每条链路的操作步骤、踩的坑
- **E3** 更新 `README.md`（新增超分链路与 UI 用法）、`docs/DEVTREE.md`，以及**按决策 4 回写 `CLAUDE.md` 的 nvfp4 条款**

## 主要风险

| 风险                                                                | 应对                                                                       |
| ------------------------------------------------------------------- | -------------------------------------------------------------------------- |
| **1024×576 生成 OOM**（比第 0 轮基线多 42% 像素，而基线已占 96.6%） | 走决策 3 的四档降级链，每档都能精确出 1920×1080；如实记录实际卡在哪档      |
| nvfp4 在 Ada 上跑不了                                               | 本身就是有效结论（钉死第 0 轮的悬案），记录报错原文；按降级链退档 2 继续   |
| 1920×1080 超分 OOM                                                  | `trim_video` 分段 + `SeedVR2TemporalChunk`；再不行缩短片长，并记录本机上限 |
| UI 导出的 json 含本机绝对路径或临时状态                             | 阶段 E 的静态校验正是为此设的                                              |

## 验证方式

- **A**：UI 节点下拉框能枚举出 H3 三件套 + SeedVR2 两件 + nvfp4
- **B**：浏览器里点出带 32 kHz 立体声的视频；nvfp4 与 int8 的对照数据成表
- **C**：产物首帧与输入图一致
- **D**：`ffprobe` 报出的分辨率**精确等于 1920×1080** —— 本轮硬验收，不接受 1944×1080 之类的近似
- **E**：`uv run pytest` 全绿；校验器对决策 5 表里的异常用例必须报错
- 三条链路的耗时与显存峰值成表进 SUMMARY，与第 0 轮 864×480 基线可比（须注明像素数差异，否则不可比）

## 附录：事实表的复现命令

```bash
COMFY=third_party/ComfyUI

# 事实 1：H3 本地模板（video_ 前缀）
ls "$COMFY"/.venv/lib/python3.12/site-packages/comfyui_workflow_templates_json/templates | grep -i minimax

# 事实 2：模板浏览器在当前版本可用
"$COMFY"/.venv/bin/python -c "
from app.frontend_management import FrontendManager
from comfyui_workflow_templates_core import get_asset_path
print(FrontendManager.get_installed_templates_version(), bool(FrontendManager.template_asset_handler()))
print(get_asset_path('video_minimax_h3_t2v','video_minimax_h3_t2v.json'))"

# 事实 3 / 9：H3 节点清单与 latent 除数
grep -n "class .*io.ComfyNode\|// 16\|CANVAS_MULTIPLE = " "$COMFY"/comfy_extras/nodes_minimax_h3.py

# 事实 4：SeedVR2 内置
ls "$COMFY"/comfy_extras/nodes_seedvr.py && grep -n "node_id=\"SeedVR2" "$COMFY"/comfy_extras/nodes_seedvr.py

# 事实 6：ModelScope 权重清单
curl -s "https://www.modelscope.cn/api/v1/models/Comfy-Org/seedvr2/repo/files?Revision=master&Root=diffusion_models"

# 事实 7：extra_model_paths 是追加语义
grep -n "def add_model_folder_path" -A 16 "$COMFY"/folder_paths.py

# 事实 8：ResizeImageMaskNode 支持 scale dimensions
grep -n "SCALE_DIMENSIONS\|class ResizeType" -A 10 "$COMFY"/comfy_extras/nodes_post_processing.py | head -20
```

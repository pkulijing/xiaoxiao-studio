# 第 2 轮 · 生图工作流（文生图 + 图生图）

## Context

项目前两轮全部围绕 MiniMax H3 一个视频模型：第 0 轮跑通权重，第 1 轮在 ComfyUI 界面里跑通
T2V / I2V / R2V + SeedVR2 超分，定档 1024×576 → 精确 1920×1080。

**I2V 链路通了，但「那张输入图从哪来」一直是空的。** 第 1 轮验证 I2V 用的首帧是从 T2V 产物里抽的，
等于绕一圈回到 T2V 的画质水平，没有引入新的画质来源。本轮补上上游：把生图这一段做出来，
并端到端接进已有的 H3 I2V。

---

## 一、调研结论：市面上怎么做（本轮交付物之一）

### 1.1 为什么是「先生图，再从图生视频」

学术上的代表是 MicroCinema（arXiv 2311.18829）的 divide-and-conquer 分解，abstract 原文：

> "MicroCinema introduces a Divide-and-Conquer strategy which divides the text-to-video into a
> two-stage process: text-to-image generation and image&text-to-video generation."

两条理由：一是直接复用已经很强的文生图模型产出「photorealistic and highly detailed images」；
二是有参考图作条件后，视频模型「can allocate less focus to fine-grained appearance details,
prioritizing the efficient learning of motion dynamics」——**画质交给图像模型，运动交给视频模型。**

> 取材说明：arxiv.org 本机取不到（WebFetch 报 "Unable to verify if domain arxiv.org is safe to
> fetch"），上述引文取自 huggingface.co/papers/2311.18829 的 abstract 全文，非凭记忆复述。

本地化的两条额外理由：**迭代成本差一个数量级**（第 1 轮实测 H3 生 2.33 s 视频要 56.5 s，生一张图秒级，
构图 / 光线 / 风格这类一眼可判的事在生图阶段试错划算得多）；**H3 的 I2V / R2V 已就绪**，缺的只是上游。

### 1.2 证据来源：不用二手博客

搜索返回的多是 SEO 博客。真正的硬数据在本机——ComfyUI v0.30.0 自带的模板索引
`comfyui_workflow_templates_json/templates/index.json`，**493 条模板**，每条带
`usage` / `date` / `openSource` / `size` / `vram` 字段。

**先证伪了两个字段，否则会照着错数据做设计：**

| 字段    | 实证                                                                                                                                                   | 结论                                                                                                                                                                    |
| ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `vram`  | 493 条里 **482 条等于 `size`**；且拿第 1 轮实测双向证伪——H3 T2V 标 56.9 GB 实测峰值 25.2 GB（高标低走），SeedVR2 3B 标 4.0 GB 实测 13.7 GB（低标高走） | **是下载体积，不是显存预测。不能用它判断能不能跑。**                                                                                                                    |
| `usage` | H3 三条模板全部恰好 `80000`，整数且完全相同                                                                                                            | 存在人工置顶。其余条目取值零散，看起来是真实计数，但**语义包内无 schema 文档**（已在 `comfyui_workflow_templates*` 各包内找过 README / schema，均无），只当相对热度参考 |

### 1.3 开源本地梯队（按 `usage`）

**文生图**：Z-Image-Turbo **14626** ≫ Krea2-Turbo 5916 > FLUX.2 1140 > Anima 1111 > Z-Image 447。
第一名领先第二名 2.5 倍，是个很干净的信号。

**图生图 / 编辑**：FLUX.2 1140（兼做）> Bernini-R 620 > FireRed 545 > Boogu 488 >
Qwen-Image-Edit 家族累计 685（2509 的 328 + 2511 的 222 + 初代 135）。比文生图分散得多，没有统治级选手。

**闭源 API 侧作对照**：Seedream 5.0 Pro edit 5333 / Grok image edit 4699 / nano-banana 2 edit 1860。
**编辑类在商用侧比文生图更热**——这印证了用户「文生图+图生图」的判断：图生图不是附属品，是独立的半壁江山。

### 1.4 一个印证本项目路线的发现

模板库里有 **15 条带 `Int8` 标签**的模板，权重清一色是 `*_int8_convrot`——与本项目 H3 用的**同一种格式**。
第 1 轮查明的 `linear_input_act` INT8 算子融合（`comfy/ops.py`，只对 `TensorWiseINT8Layout` 生效）
对这些模型同样生效。ComfyUI 在系统性推 int8，本项目的 int8 硬规则站在主线上，不是本地土办法。

---

## 二、选型与下载清单（已确认）

**文生图 Z-Image-Turbo int8 + 图生图 Qwen-Image-Edit-2511 int8** —— 两边都取市场主流。
Z-Image 是阿里通义实验室的 6B S3-DiT（Scalable Single-Stream DiT），Turbo 为蒸馏版，8 NFE
（据 docs.comfy.org 官方教程原文）。Z-Image 家族**没有编辑模型**，所以图生图必须另选家族。

全部走 ModelScope（已逐仓 API 实查文件存在与体积）：

| 用途         | 文件                                                          | ModelScope 仓                             | 落盘目录           | 体积     |
| ------------ | ------------------------------------------------------------- | ----------------------------------------- | ------------------ | -------- |
| T2I 主干     | `z_image_turbo_int8_convrot.safetensors`                      | `Comfy-Org/z_image_turbo`                 | `diffusion_models` | 6.20 GB  |
| T2I 文本编码 | `qwen_3_4b_fp8_mixed.safetensors`                             | 同上                                      | `text_encoders`    | 5.63 GB  |
| T2I VAE      | `ae.safetensors`                                              | 同上                                      | `vae`              | 0.34 GB  |
| I2I 主干     | `qwen_image_edit_2511_int8_convrot.safetensors`               | `Comfy-Org/Qwen-Image-Edit_ComfyUI`       | `diffusion_models` | 20.50 GB |
| I2I 文本编码 | `qwen_2.5_vl_7b_fp8_scaled.safetensors`                       | `Comfy-Org/Qwen-Image_ComfyUI`            | `text_encoders`    | 9.38 GB  |
| I2I VAE      | `qwen_image_vae.safetensors`                                  | 同上                                      | `vae`              | 0.25 GB  |
| I2I 加速     | `Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors` | `lightx2v/Qwen-Image-Edit-2511-Lightning` | `loras`            | 0.85 GB  |

**合计 43.15 GB。** 先执行第 1 轮遗留的清理（删 `minimax_h3_fl2va_pruned_fp8_scaled` 20.96 GB
与 `qwen3vl_32b_minimax_h3_nvfp4_awq` 15.69 GB，释放 36.65 GB），磁盘 118 → 约 155 → 用掉 43 → 剩约 112 GB。

> TE 来源说明：模板给的 HF 链接指向 `Comfy-Org/HunyuanVideo_1.5_repackaged`，但同名文件在
> `Comfy-Org/Qwen-Image_ComfyUI` 与该仓的 ModelScope 镜像里体积一致（均 9.3847 GB），取后者（Qwen 的规范仓）。

### ⚠ 需要你在批准计划时一并确认：文本编码器与 int8 硬规则冲突

项目 `CLAUDE.md` 写死「本机统一走 int8，`*_nvfp4_*` 与 `*_fp8_scaled` 都不用」。但：

- **Qwen-Image-Edit 根本没有 int8 文本编码器。** ModelScope 上只有三份：bf16 16.58 GB /
  **fp8_scaled 9.38 GB** / nvfp4 6.11 GB。官方 int8 模板指定的就是 fp8_scaled。
- Z-Image 的 TE 同样没有 int8，只有 bf16 8.04 / **fp8_mixed 5.63** / fp4_mixed 3.48。

**我的判断是照官方模板走（fp8_scaled + fp8_mixed），理由**：那条规则的实证依据（第 1 轮查明的
int8 比 fp8 快 40%）来自 `linear_input_act` 融合，而该融合在**扩散主干的 MLP** 里
（`comfy/ldm/minimax/model.py:192`），文本编码器不走这条路径，收益不转移。规则的适用对象是主干权重，
本轮两个主干都是 `int8_convrot`，规则的实质被满足了。

**严格合规的替代**是 TE 都取 bf16（+7.2 和 +2.4 GB，且加重 offload 压力）。若你要这条，说一声即可换。
落地时会把这个例外写进 `CLAUDE.md` 说明，不留隐性偏离。

---

## 三、实施步骤

### 步骤 0 · 落 docs 与清理

- 把本计划落到 `docs/2-生图工作流调研与跑通/PLAN.md`（`PROMPT.md` 已写好）。
- 执行第 1 轮遗留清理，删两份非 int8 权重。

### 步骤 1 · 权重下载与接线

- 用 ModelScope 下载上表 7 个文件到 `models/Z-Image/` 与 `models/Qwen-Image-Edit/`（沿用「一个模型家族一个顶层段」的既有约定）。
- `configs/extra_model_paths.yaml` 加两段，新增 `loras:` 键（现有三段都没有）。

**⚠ 第 1 轮踩过的坑，本轮必然再遇：** ComfyUI 是长驻服务，按脚本位置反推 `REPO_ROOT` 读配置。
本轮在 worktree 里改 `extra_model_paths.yaml`，**必须从 worktree 内重启 ComfyUI**，否则它读的是主
checkout 那份旧配置，表现为「权重明明在磁盘上、下拉框却看不见」，提交时报 `value_not_in_list`。
起服务前用 `ps -o args=` 确认进程实际吃的配置路径。

### 步骤 2 · 校验器改造（TDD，先红后绿）

现有 `src/minimax/workflow_validator.py:136` 的 `validate()` 对**每一个** `CLIPLoader` 都断言
`type == "minimax"`（常量 `_REQUIRED_CLIP_TYPE`，第 27 行）。而本轮两个新工作流的实测值是：

| 工作流                    | CLIPLoader type | KSampler                          |
| ------------------------- | --------------- | --------------------------------- |
| Z-Image-Turbo int8        | `lumina2`       | 8 步, cfg 1, res_multistep/simple |
| Qwen-Image-Edit-2511 int8 | `qwen_image`    | 40 步, cfg 3, euler/simple        |

**照现状跑，两个新工作流都会被误报成错误。** 同理 `length % 17 == 5` 是 H3 专属约束，图像工作流没有 length。

改造方向：把「模型家族 → 约束集」显式化——按图里出现的加载器节点判定家族（H3 / Z-Image /
Qwen-Image-Edit），各家族套各自的 CLIP type 与尺寸约束，家族无关的「权重是否存在」保持全局。

顺带修第 1 轮 TODO 4b：`_Node.widget()` 缺降级路径，对未经 UI 序列化的原始模板 json（无 `inputs` 数组）
会把 `CLIPLoader.type` 误读成 `None`；`referenced_weights()` 已有降级全扫，两者不一致。本轮要导入原始模板，必然撞上。

**TDD 流程**：先补失败测试（新家族的 CLIP type 不该报错、H3 的仍要报错、原始模板格式下 `widget()` 能读出值），
再改实现。现有 25 项单测须全绿。

### 步骤 3 · 跑通文生图

模板 `image_z_image_turbo_int8`。默认 `EmptySD3LatentImage` 是 1024×1024，
**本轮改成 1024×576** —— 第 1 轮定的 16:9 安全档，能精确 ×1.875 放大到 1920×1080，直接喂 I2V 不用裁。
记录耗时与显存峰值。

### 步骤 4 · 跑通图生图

模板 `image_qwen_image_edit_2511_int8`，输入用步骤 3 的产物 + 一句编辑指令。

**待实测的疑点**：模板里 Lightning **4-step** LoRA（strength 1）与 KSampler **steps=40** 并存，
看着矛盾（模板附注另给「Qwen 40 / Comfy 20」的参考表）。不预设结论，4 步与 40 步各跑一次对比耗时与画质。

### 步骤 5 · 端到端串链

`文生图 → 图生图 → H3 I2V → SeedVR2 超分 1080P`，全程 1024×576 → 1920×1080。

**第 1 轮翻车过的失败模式必须防**：I2V 缺 `first_frame` 会**安静退化成 T2V**——不报错、正常跑完、
产物看起来正常，第 1 轮靠首帧 SSIM 从 0.94 掉到 0.28 才发现。本轮沿用同一判据：
**用首帧 SSIM 硬验证图确实喂进去了**，不靠肉眼。

### 步骤 6 · 产出文档

- `configs/workflows/` 新增两份工作流 json。
- `docs/2-…/生图选型调研.md`：第一节的完整调研（含上面的证伪过程与数据表）。
- `docs/2-…/UI操作记录.md`：沿用第 1 轮体例，面向操作。

---

## 四、验证

| 项     | 判据                                                                            |
| ------ | ------------------------------------------------------------------------------- |
| 单测   | `uv run pytest` 全绿；新增家族用例先红后绿；现有 25 项不回归                    |
| 校验器 | 对三份 H3 工作流 + 两份新工作流跑 `validate_file()`，**零 issue**（当前会误报） |
| 文生图 | 产出 1024×576 png，记录耗时 / 显存峰值                                          |
| 图生图 | 编辑指令生效且主体保持；4 步 vs 40 步对比数据                                   |
| 串链   | I2V 产物**首帧与输入图 SSIM ≥ 0.9**（第 1 轮基线 0.94；0.28 = 静默退化）        |
| 超分   | 输出精确 1920×1080                                                              |

## 五、风险

1. **显存**：Qwen-Image-Edit 主干 20.5 GB，与 H3 transformer（19.5 GB）同量级，第 1 轮那档实测峰值
   97.8% 未 OOM，预期可跑但**没有余量**。真 OOM 就按既有降级链 `--normalvram` → `--lowvram`，并留痕。
2. **`usage` 语义无文档**（已找过，无 schema）。梯队排序当相对参考，不作定论。
3. **本轮不碰**：训练 / LoRA 微调、2K 重生成、H3 侧遗留的 `ref_audios` 与时长上限。

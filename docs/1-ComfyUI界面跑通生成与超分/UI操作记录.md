# ComfyUI 界面操作记录

本文是本轮的主产物：**怎么在图形界面里把三条链路点出来**。按操作顺序组织，每条都标注「为什么必须这么设」——多数坑不是 UI 难用，而是参数之间有隐藏的整除约束。

> 进度标记：✅ 已验证 · ⏳ 待在 UI 中执行

---

## 0. 起服务

```bash
cd <本轮 worktree>
bash scripts/run_comfyui.sh          # 显存不够时逐级降档：--normalvram → --lowvram
```

浏览器打开 <http://127.0.0.1:8188>。

**建议在你自己的终端里起**，别让它跟着 Claude Code 会话走——会话重启会连带杀掉后台进程。

### ✅ 权重接入已就位

`configs/extra_model_paths.yaml` 里两个顶层段并存，启动日志应能看到 5 行 `Adding extra search path`：

```
diffusion_models  → models/MiniMax-H3/diffusion_models
text_encoders     → models/MiniMax-H3/text_encoders
vae               → models/MiniMax-H3/vae
diffusion_models  → models/SeedVR2/diffusion_models      # 与上面同名键，不冲突
vae               → models/SeedVR2/vae
```

同名键不会互相覆盖：`load_extra_path_config()` 逐键调 `add_model_folder_path()`，后者内部是 `paths.append()`，两段的路径合并进同一张搜索表。已在启动日志中确认。

### ✅ 下拉框里应该看到这些

| 节点         | 可选项                                                                                                                              |
| ------------ | ----------------------------------------------------------------------------------------------------------------------------------- |
| `UNETLoader` | `minimax_h3_fl2va_pruned_int8_convrot` / `..._fp8_scaled` / `minimax_h3_ref2va_pruned_int8_convrot` / **`seedvr2_3b_int8_convrot`** |
| `CLIPLoader` | `qwen3vl_32b_minimax_h3_int8_convrot` / **`qwen3vl_32b_minimax_h3_nvfp4_awq`**                                                      |
| `VAELoader`  | `minimax_h3_video_vae_fp16` / `minimax_h3_audio_vae_fp32` / **`seedvr2_ema_vae_fp16`**                                              |

---

## 1. 模板从哪来

顶部菜单 **Workflow → Browse Templates**。本轮要用三个：

| 模板 id                                 | 用途     | 备注 |
| --------------------------------------- | -------- | ---- |
| `video_minimax_h3_t2v`                  | 文生视频 |      |
| `video_minimax_h3_i2v`                  | 图生视频 |      |
| `utility_seedvr2_3b_int8_upscale_video` | 视频超分 |      |

**认准 `video_` / `utility_` 前缀。** 同名还有一批 `api_minimax_h3_*`，那些是调 MiniMax 云端 API 的（要 key、要联网、按量计费），不是本地推理。

模板包在这个版本已改成多 bundle 分发（`comfyui_workflow_templates` 退化成了 meta-package，老的 `get_templates_path()` 直接 raise）。装的是 0.11.27 > 0.3.0，服务端走 `template_asset_handler()` 新路径，模板浏览器正常可用。

---

## 2. 分辨率：绕不开的整除约束

这是本轮最大的坑，**三条链路都受它影响**，所以单列一节。

### 为什么不能直接生成 1080P

H3 建 latent 时按 `height // 16` 算，UI 侧步长 `CANVAS_MULTIPLE = 32`。而 **1080 / 16 = 67.5**，连 16 的倍数都不是。

> **H3 根本生不出 1080 高度。超分不是锦上添花，是拿到 1080P 的唯一途径。**

### 源分辨率只有三个档能精确放大到 1920×1080

要求「精确 16:9 且宽高都是 32 的倍数」，解 W = 256k、H = 144k 且 144k % 32 == 0（k 取偶数）：

| 档           | 像素        | ×倍率 → 1920×1080 | 评价                    |
| ------------ | ----------- | ----------------- | ----------------------- |
| 512×288      | 147,456     | ×3.75             | 源太小，超分吃亏        |
| **1024×576** | **589,824** | **×1.875**        | **本轮主档**            |
| 1536×864     | 1,327,104   | ×1.25             | 是基线的 3.2 倍，必 OOM |

**上一轮用的 864×480 不在此列**：标准 16:9 的 480P 是 854×480，但 854 不是 32 的倍数，上轮向上取到了 864 = 32×27，宽高比因此是 1.8 而非 1.7778。它 ×2.25 落在 1944×1080，得裁 24 px 才到 1920。

### `ResolutionSelector` 怎么填出 1024×576

模板里分辨率不是直接填的，而是 `ResolutionSelector` 按「宽高比 + 百万像素」**反算**出来的：

```
scale  = sqrt(megapixels × 1024² / (w_ratio × h_ratio))
width  = round(w_ratio × scale / multiple) × multiple
height = round(h_ratio × scale / multiple) × multiple
```

要 1024×576，填：

| 参数           | 值                  |
| -------------- | ------------------- |
| `aspect_ratio` | `16:9 (Widescreen)` |
| `megapixels`   | **`0.5625`**        |
| `multiple`     | `32`                |

验算：0.5625 × 1024² = 589,824 → scale = √(589824/144) = 64 → width = round(16×64/32)×32 = **1024**，height = round(9×64/32)×32 = **576**。

⚠️ **`megapixels` 在 UI 里根本敲不进 0.5625** —— widget 的 `options.round = 0.1` 会在提交时把它吸附成 `0.6`，算出 1056×608，**而且不报错**。步进档位上的 0.5 给出 960×544，同样不是能精确放大的档。

所以只有两条路：**加载已导出的工作流**（反序列化不走那个 round，值原样恢复），或**绕开 `ResolutionSelector`、把 width / height 直接填到 H3 节点上**（INT widget，step 32，1024 / 576 精确可填）。详见 §8。

（可接受区间其实是 megapixels ∈ [0.545, 0.580)，0.55 / 0.56 也行——但这两个同样敲不进去，`round: 0.1` 一视同仁。0.5625 最好记，正好是 589,824 px。）

---

## 3. ✅ T2V 文生视频

加载 `video_minimax_h3_t2v`。它的主体是一个折叠的 subgraph **`Image to Video (MiniMax H3)`**（双击展开）——T2V 和 I2V 用的是同一个 subgraph，区别只在于 I2V 外层多接了一个 `LoadImage` 到 `first_frame`。

> **不用展开 subgraph 也能改关键参数。** 它把内部的 `prompt` / `width` / `height` / duration（显示为 `value_1`）/ `noise_seed` / `unet_name` / `clip_name` / 两个 `vae_name` 都**提升到了外层**，点一下 subgraph 节点就能改全套。
>
> 副作用：提升后**真值存在外层**，内层节点的 `widgets_values` 还留着模板原值不同步。所以直接 grep 导出的 json 会看到「已经改过的参数怎么还是旧值」——那是死值，执行时以外层为准（`graphToPrompt` 可验证）。

### 要改的参数

| 位置                                | 参数        | 改成               | 为什么                     |
| ----------------------------------- | ----------- | ------------------ | -------------------------- |
| 外层 `ResolutionSelector`           | 见 §2       | 16:9 / 0.5625 / 32 | 拿到 1024×576              |
| subgraph 内 `CLIPLoader`            | `clip_name` | 见下               | 模板默认 nvfp4             |
| subgraph 内 `MiniMaxH3ImageToVideo` | `prompt`    | 你的提示词         |                            |
| 外层 `PrimitiveFloat (duration)`    | 秒数        | 默认 2             | 帧数由表达式自动对齐，见下 |

### ✅ nvfp4 悬案已了结：Ada 能跑

模板默认 `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors`（15.69 GB）。上一轮判断「4090 是 Ada 架构不支持 nvfp4」改用了 int8（27.14 GB），**但那个判断从未实测**——而它的出处（多份公开资料都写着 "NVFP4 requires an NVIDIA Blackwell GPU / RTX 50-series"）与实测直接冲突。

**实测结论：nvfp4 在 RTX 4090（Ada）上跑得通，画面完全正常。**

同 seed / 同 prompt / 同 transformer，1024×576 / 2 s / 20 steps：

|          | nvfp4                    | int8              |
| -------- | ------------------------ | ----------------- |
| 总耗时   | 57.4 s                   | 56.5 s            |
| 显存峰值 | 23783 MiB (96.8%)        | 24024 MiB (97.8%) |
| 产物     | 1024×576 + 32 kHz 立体声 | 同左              |
| 画质     | 正常，无崩坏             | 正常              |

两者画面内容差异明显（SSIM 0.41 / PSNR 12.3），但那是**换 text encoder 就换了 conditioning**，等效于换 seed，不是精度崩坏——两张都是符合 prompt 的高质量画面。

推测（**未实测验证**）：nvfp4 权重在非 Blackwell 上走反量化路径，读取时解回 bf16 计算，能跑但拿不到原生 fp4 tensor core 加速。这与「速度几乎相同」吻合——真有原生加速应该明显更快。

**选型结论见 §6：本机仍用 int8。**

### 帧数不用自己算

`length` 不是手填的，由 `ComfyMathExpression` 从 duration 算出：

```
max(5, round(a * 24)) + (5 - (max(5, round(a * 24)) % 17)) % 17
```

这个表达式保证结果满足 **`length % 17 == 5`**——H3 的隐藏约束，填不满足的值不会被拒绝，会在采样阶段炸在张量形状上。所以**别去手动改 `length` 的 widget**，改 duration 就行。

---

## 4. ✅ I2V 图生视频

加载 `video_minimax_h3_i2v`。与 T2V 共用同一个 subgraph，外层的实际差异只有一条连线：

```
LoadImage → subgraph.first_frame
```

输入图要先放进 `third_party/ComfyUI/input/`，`LoadImage` 下拉框才看得到。

⚠️ 模板里还有 `ImageScaleToTotalPixels` 和 `GetImageSize` 两个节点，但它们**是孤立的**（前者无输入、后者输出不接出去），不参与实际计算。别被它们误导以为要先缩放图片。

首帧图会被拉伸到画布尺寸（`first_frame` 走 `crop="disabled"` 的直接 resize，不保持比例），所以**输入图最好本身就是 16:9**，否则会变形。本轮用的是 T2V 产物的第 0 帧，天然 1024×576。

### 实测

| 项             | 值                       |
| -------------- | ------------------------ |
| 耗时           | 56.5 s（int8）           |
| 输出           | 1024×576 + 32 kHz 立体声 |
| **首帧一致性** | 与输入图 **SSIM 0.94**   |

SSIM 达不到 1.0 是因为首帧经过了 VAE 编解码往返再加 h264 压缩，不是约束没生效。nvfp4 版跑出来是 0.9403、int8 版 0.9402，两者一致——说明首帧约束由 keyframe latent 强驱动，与 text encoder 精度无关。

---

## 5. ✅ 超分到 1920×1080

加载 `utility_seedvr2_3b_int8_upscale_video`。SeedVR2 是 one-step 视频修复模型（`KSampler` 的 `steps=1`、`denoise=1`），ComfyUI v0.30.0 原生内置，**零 custom node**。

输入视频要先放进 `third_party/ComfyUI/input/`，`LoadVideo` 才能在下拉框里选到。

### 改分辨率：两条等价的路

subgraph 默认 `scale by multiplier` = 2（对 1024×576 会给出 2048×1152，不是 1080P）。两种改法都能精确落在 1920×1080：

| 做法                | 怎么设                                                                            | 适用                                                                                                               |
| ------------------- | --------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------ |
| **A. 填死目标尺寸** | 内层 `ResizeImageMaskNode` 的 `resize_type` 换成 `scale dimensions`，填 1920×1080 | **手动操作 UI 时推荐**。源换成任何档都不用重算；源不是精确 16:9 时把 `crop` 设 `center` 吸收比例差                 |
| **B. 改倍率**       | 外层已提升的 `resize_type.multiplier_1` 改成 **1.875**                            | 脚本驱动时用。源固定 1024×576 时精确：`scale_by` 走 `round()`，1024×1.875 = 1920.0、576×1.875 = 1080.0，无取整误差 |

本轮实测走的是 B。**A 在脚本里改不动**：`resize_type` 是 DynamicCombo，切换会动态重建 widget 列表（multiplier → width/height/crop），用 JS 直接改值并调 `onWidgetChanged` 会抛 `Cannot read properties of undefined (reading 'options')`。手点 UI 没有这个问题，前端自己会处理好。

### 实测

| 项       | 值                                     |
| -------- | -------------------------------------- |
| 输出     | **1920×1080** ✓ `ffprobe` 确认，非近似 |
| 音频     | aac 32 kHz 立体声，完整保留            |
| 耗时     | 83.9 s（56 帧 / 2.33 s）               |
| 显存峰值 | **13077 MiB（53%）**                   |

显存只吃到一半——SeedVR2 3B 比 H3 33B 小得多，而且 one-step。**没有触发 OOM，`trim_video` 分段没用上。** 模板自带那个开关 + `SeedVR2TemporalChunk`，更长的片子需要时再开。

---

## 5.4 踩坑：服务必须从改过配置的那份 checkout 起

本轮加的 `seedvr2:` 段落在**当前 worktree** 的 `configs/extra_model_paths.yaml`。但如果 ComfyUI 是从**主 checkout** 起的（`cd ~/Developer/minimax && bash scripts/run_comfyui.sh`），它读的是主 checkout 那份——里面没有这一段，于是：

```
unet_name: 'seedvr2_3b_int8_convrot.safetensors' not in
  ['minimax_h3_fl2va_pruned_fp8_scaled.safetensors', ...]
```

权重明明在磁盘上，节点下拉框却看不见，提交时报 `value_not_in_list`。

`run_comfyui.sh` 是按脚本自身位置反推 `REPO_ROOT` 的，所以**它从哪个 checkout 跑，就吃哪份配置**。排查方法：

```bash
ps -o args= -p $(pgrep -f 'ComfyUI/main.py' | head -1)   # 看 --extra-model-paths-config 指向谁
grep -o "Adding extra search path.*" <启动日志>            # 应有 5 行，含两行 SeedVR2
```

> 只要还在 worktree 里开发，**ComfyUI 就得从 worktree 里起**。

（`pkill -f "ComfyUI/main.py"` 有个附带的坑：这个模式会匹配到执行它的那条 shell 命令自身，把自己也杀掉。改用 `pgrep` 拿 PID 再 `kill`，或换个不自我匹配的模式。）

## 5.5 踩坑：跑之前先确认「现在图上是哪个工作流」

本轮实际踩到的一次：保存工作流之后，画布上的活动工作流**被切回了另一个**，而当时没察觉，于是「改个参数再跑一次」跑的其实是另一条链路——产物没有输入图约束，首帧自然对不上，差点误判成模型精度问题。

现象是保存动作之后活动图发生了切换（根因未深究，也可能是多工作流标签页的切换行为）。教训与根因无关：

> **每次点 Run 之前，先扫一眼画布上的工作流名和关键节点还在不在。**

尤其是 I2V 这种「少一个连线也能正常跑完、只是结果不对」的链路——缺了 `first_frame` 不会报错，它会安静地退化成 T2V。**不报错的错误最贵。**

用界面时的对应习惯：看标题栏的工作流名，确认 `LoadImage` 还连在 `first_frame` 上。

## 6. 本机定档：int8，不再用 fp8 / nvfp4

**结论：这台机器（RTX 4090 24 GB）此后只走 int8 路线。**

nvfp4 实测能跑（见 §3 的对照数据），这推翻了「Ada 不支持 nvfp4」的旧判断，但它在这张卡上换不来任何实际收益：

- 速度一样（57.4 vs 56.5 s，差 1.6%，噪声范围内）
- 画质无肉眼差异（见 §3 对比图）
- 显存峰值只差 241 MiB，**这个数字不足以支撑选型**，原因见下
- 外部资料显示 int8 在快速运镜下伪影更少、形状更稳；本轮 2 秒低运动片段测不出这个差异，但没有理由为了持平的性能去换一个运动画质可能更差的选项

### 为什么两者显存峰值几乎一样

两份 text encoder 体积差 11.45 GB，峰值却只差 241 MiB（23783 vs 24024 MiB）。原因是 **H3 分阶段执行**，峰值取的是各阶段的最大值，而不是所有权重之和：

| 阶段         | nvfp4               | int8                                                       |
| ------------ | ------------------- | ---------------------------------------------------------- |
| text encoder | 15.69 GB，能全驻留  | 27.14 GB > 24 GB，**必然分块 / offload**，也就到不了 27 GB |
| transformer  | 19.5 GB（两者相同） | 同左                                                       |

于是两条路径的峰值**都由 transformer 阶段决定**，text encoder 那一段的差异被 offload 机制吃掉了——int8 付的是数据搬运的时间代价，而在 57 秒的总时长里这点开销看不出来。

⚠️ 顺带修正一个想当然的解释：这**不是**「ComfyUI 有多少显存就占多少当缓存」。反例就在本轮——SeedVR2 超分峰值只有 13077 MiB（53%），离 24 GB 上限远得很。ComfyUI 是按需分配的，H3 只是恰好需要那么多。

### ⚠️ 后续 TODO：删掉非 int8 权重

| 待删                                                                         | 体积     |
| ---------------------------------------------------------------------------- | -------- |
| `MiniMax-H3/diffusion_models/minimax_h3_fl2va_pruned_fp8_scaled.safetensors` | 20.96 GB |
| `MiniMax-H3/text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors`      | 15.69 GB |

**合计释放 36.65 GB。**

✅ 本仓 `configs/workflows/` 下三份工作流**已全部 int8 化**，删权重不会影响它们。

但**从模板浏览器新拉的模板默认仍是 nvfp4**，每次都要手动改回 int8——这是删掉权重之后的长期摩擦点。

清理 json 时要注意 nvfp4 藏在**三个地方**，只改下拉框（`widgets_values`）会漏掉后两处：

| 位置                                      | 影响                                                               |
| ----------------------------------------- | ------------------------------------------------------------------ |
| `widgets_values`（外层提升值 + 内层死值） | 外层是真值；内层不影响执行，但权重删掉后 UI 会对它报「文件不存在」 |
| `properties.models[].name` / `.url`       | ComfyUI 据此提示「缺失模型、是否下载」，不改会误报                 |
| `MarkdownNote` 的说明文字                 | 只误导人，不影响执行                                               |

保留：`fl2va_int8` / `ref2va_int8` / `qwen3vl_int8` / 两个 H3 VAE / SeedVR2 两件（本身就是 int8 版）。

## 7. 链路总览

| 链路 | 工作流                                         | 时长          | 耗时    | 显存峰值          | 产物                     |
| ---- | ---------------------------------------------- | ------------- | ------- | ----------------- | ------------------------ |
| T2V  | `configs/workflows/minimax_h3_t2v.json`        | 2.33 s（56）  | 56.5 s  | 24024 MiB (97.8%) | 1024×576 + 32 kHz 立体声 |
| I2V  | `configs/workflows/minimax_h3_i2v.json`        | 2.33 s（56）  | 56.5 s  | 同量级            | 同上，首帧 SSIM 0.94     |
| 超分 | `configs/workflows/seedvr2_upscale_1080p.json` | 2.33 s        | 83.9 s  | 13077 MiB (53%)   | **1920×1080** + 音轨保留 |
| R2V  | `configs/workflows/minimax_h3_r2v.json`        | 5.17 s（124） | 213.7 s | 23204 MiB (94.5%) | 1024×576 + 32 kHz 立体声 |

全部 1024×576 / 20 steps / int8。**R2V 那行的时长是 5.17 s，与前三行不可直接比**——见 §8。

串成完整流程：**T2V → 抽首帧 → I2V → SeedVR2 超分 → 1920×1080**。全程未使用 `--lowvram` 等降级参数，未触发 OOM。

## 8. ✅ R2V 参考生视频（第 1 轮之后追加）

第 1 轮的「后续 TODO」里列的「跑 R2V」，权重（`ref2va_int8`，20 GB）第 0 轮就下好了，一直没用上。

### 它和前两条链路不一样：没有 subgraph

T2V / I2V 把核心逻辑封在 subgraph `4c314f31-…` 里，只把 9 个 widget 提升到外层；**R2V 模板是完全平铺的**，`UNETLoader` / `CLIPLoader` / 两个 `VAELoader` / `BasicGuider` / `SamplerCustomAdvanced` / `BasicScheduler` 全部摊在画布上，分 5 个 group。

**想看清 H3 的采样链怎么接的，看这条比看前两条清楚**——前两条一直被 subgraph 挡着。

### 参考项怎么进模型

`MiniMaxH3ReferenceToVideo` 的参考输入是 **Autogrow** 类型，填一个长一个：`ref_images`（≤9）、`ref_videos`（≤3）、`ref_video_audios`（≤3）、`ref_audios`（≤3）。

tokenizer 会**自动**在 prompt 前按固定顺序插标签（先全部图片、再全部视频、最后独立音频），每类各自从 1 数起。你只在正文里**引用**它们：

| socket                   | prompt 里写      |
| ------------------------ | ---------------- |
| `ref_images.ref_image_0` | `<Picture 1>`    |
| `ref_images.ref_image_1` | `<Picture 2>`    |
| `ref_videos.ref_video_0` | `<Video 1>`      |
| `ref_audios.ref_audio_0` | `<Audio 1>`      |

⚠️ **socket 名是 0-based，标签是 1-based**，差一位，很容易指错。

### 模板有三处开箱即坏

跑之前必须改，否则要么报错要么跑出错的东西：

| 位置                           | 模板默认                                       | 问题                                                            |
| ------------------------------ | ---------------------------------------------- | --------------------------------------------------------------- |
| `CLIPLoader.clip_name`         | `qwen3vl_32b_minimax_h3_nvfp4_awq`             | 本机定档 int8（§6）                                             |
| 两个 `LoadImage`               | `red_superboy_on_city_roof` / `mecha_dragon_…` | **这两张图不随模板包分发**，`value_not_in_list` 直接失败        |
| `PrimitiveStringMultiline`     | 正文写着 `and <Audio 1> exactly as it is`      | 但 `ref_audios.ref_audio_0` **根本没接线** —— 悬空引用，得删或补 |

第三条是模板自身的不一致，不是我们改坏的：tokenizer 只为**实际连上**的输入发标签，所以那句话指向一个不存在的东西。

### 踩坑：`megapixels` 手输 0.5625 会被吞成 0.6

§2 说「megapixels 必须手输 0.5625」。这轮发现**这句话在 UI 里其实做不到**：

```
widget.options = { min: 0.1, max: 16, round: 0.1, step2: 0.1, precision: 1 }
```

`round: 0.1` 是在 **widget 的 callback 里生效**的。UI 的输入框提交走的就是 callback，所以敲 `0.5625` 回车 → 变 `0.6` → 算出 **1056×608**，链子断掉，而且**不报错**。

两条能用的路：

1. **加载已导出的工作流**（`configs/workflows/*.json` 三条都存着 0.5625）。反序列化不走 callback，值原样恢复——已实测。
2. 绕开 `ResolutionSelector`，把 `width` / `height` 直接填到 H3 节点上（INT widget，step 32，1024 / 576 都是精确可填的）。

我们导出的四条工作流都走路线 1。**§2 的「手动输入」措辞据此修正。**

### 实测

参考：`<Picture 1>` = T2V 产物的首帧（雪地红狐，主体），`<Picture 2>` = ComfyUI 自带的 `example.png`（儿童涂鸦，风格）。故意让两张图角色不同，好判断哪个参考起了作用。

| 项       | 值                                                    |
| -------- | ----------------------------------------------------- |
| 分辨率   | 1024×576                                              |
| 时长     | 5.17 s（124 帧）                                      |
| 采样     | `res_multistep` / `simple` / 20 steps / seed 424242424242（fixed） |
| 耗时     | **213.7 s**（其中采样 3:09，9.19 s/it）               |
| 显存峰值 | **23204 MiB / 24564（94.5%）**，未 OOM                |
| 产物     | 1024×576 + 32 kHz 立体声                              |

![R2V 结果：狐狸身份来自 Picture 1，蜡笔画风来自 Picture 2](assets/r2v_fox_crayon.webp)

**两个参考都落地了**：狐狸保留了参考图的白胸口、黑腿、白尾尖；蓝天绿坡的平涂与蜡笔笔触来自涂鸦。狐狸本身画得比涂鸦精细——即「主体身份取自 P1，风格取自 P2」，正是想要的分工。

### 参考项的 token 成本（决定会不会 OOM）

参考 token **每个采样步都参与全序列 attention**（节点 tooltip 原话：`Reference tokens ride through every sampling step`），所以它直接吃显存和时间。在 1024×576 下换算：

| 参考项                                    | token 数   |
| ----------------------------------------- | ---------- |
| 参考图，`ref_image_size=match`（任意原图） | **576**    |
| 参考图，`max`，1920×1080 原图             | 2,040      |
| 参考图，`max`，4K 原图                    | **7,296**  |
| 2 s 参考视频                              | 6,912      |
| 5 s 参考视频                              | **18,432** |
| 15 s 参考视频                             | 58,752     |
| _对照：5.17 s 的生成目标本身_             | _21,312_   |

**参考图基本免费**（`match` 下恒为 576，因为它按生成的像素面积等比缩放），**参考视频很贵**——5 秒的一段就让序列翻倍。

> 表里的时长口径是「秒 × 24 = 帧数」，但代价真正取决于**对齐后的帧数**：`video_latent_t(n) = ((n-5)//17)*5 + 2`，再 × 576。48 帧（2.00 s）落在 latent_t=12 → 6,912；56 帧（2.33 s）落在 latent_t=17 → **9,792**。跨档时按帧数算，别按秒插值。
>
> 本节只验证了 2 张参考图，**参考视频见 §9**（已跑通）。

### 顺带：时长上限比第 1 轮估的高

第 1 轮 SUMMARY 说「只跑了 2.33 秒，加长很可能 OOM」。从 ComfyUI 日志里看到有 **8 秒 / 512×1152 和 8 秒 / 672×896** 的成功记录（16.3 s/it，约 360 s），像素数与 1024×576 同量级（约 59 万）。

所以**同量级像素下 8 秒是跑得动的**，「加长很可能 OOM」这个判断偏保守。真正的上限仍未测到。

### 校验器的一个缺口

`WorkflowValidator` 校验刚生成的 r2v 时误报 `CLIPLoader.type 是 None`——实际是 `'minimax'`。

原因：它靠节点的 `inputs` 数组（每项带 `widget` 键）来定位命名 widget，而**未经 UI 序列化的原始模板 json 没有 `inputs` 数组**，于是读不到。`referenced_weights()` 对这种情况有降级全扫，`widget()` 没有——两者不一致。

本轮的绕法是让 ComfyUI 自己序列化一遍再存（也顺带真验证了文件能被加载），存完校验四条全 clean。**但校验器这个缺口没修**，见后续 TODO。

---

## 9. ✅ 参考视频（`ref_videos`）——模板为什么接不上，以及怎么接

§8 留下的唯一空白。触发点是一句提问：「R2V 工作流似乎没办法 load video 作为参考视频。」
答案是**两层原因叠在一起**，第一层是我们没接，第二层是就算你去接也接不上。

### 第一层：模板里根本没有视频加载节点

`configs/workflows/minimax_h3_r2v.json` 此前只接了两个 `LoadImage` → `ref_image_0/1`，
`ref_video_0` 是个空的 Autogrow 占位口。官方模板同样如此。

### 第二层（真正卡人的）：`ref_video_*` 的类型是 IMAGE，不是 VIDEO

`comfy_extras/nodes_minimax_h3.py:184-187`：

```python
(
    io.Autogrow.Input(
        "ref_videos",
        optional=True,
        template=io.Autogrow.TemplatePrefix(
            input=io.Image.Input("ref_video", tooltip="Reference video frames at 24 fps (2-15s)"),
            prefix="ref_video_",
            min=0,
            max=3,
        ),
    ),
)
```

它要的是**帧序列（IMAGE batch）**，而 `LoadVideo`（`comfy_extras/nodes_video.py:220`）输出的是
`VIDEO` 对象。两个类型不通，**前端不给你连这根线**——看起来就像「没有办法 load video」。

中间必须垫一个 `GetVideoComponents`（`nodes_video.py:194`），它把 VIDEO 拆成
`images` / `audio` / `fps` / `bit_depth`：

```
LoadVideo ──VIDEO──▶ GetVideoComponents ──images(IMAGE)──▶ ref_videos.ref_video_0
                                         └─audio(AUDIO)──▶ ref_video_audios.ref_video_audio_0
```

`ref_video_audio_N` 是**按序号配对**的（`nodes_minimax_h3.py:239`），接上就等于告诉模型
「这段音轨属于这段视频」。不接也能跑，只是丢掉声音那一路参考。

### 踩坑：Autogrow 的槽位序号会当场漂移

`ref_video_0` 一接上，节点**立刻长出 `ref_video_1`**，把它后面所有槽位整体后移一位。
所以「先把两个目标序号都算好、再依次连」这种写法必然错位：第二根线会接到新长出来的
`ref_video_1`（IMAGE）上。

而这根错线**不会报错**——AUDIO 接 IMAGE 被类型检查安静地拒掉，图上什么都没有，
`graphToPrompt` 里也就少了一个键。本轮就是这么中的，靠回读 `h3.inputs` 才发现。

> **每接一根，重新 `findIndex` 一次。** 别缓存 Autogrow 节点的槽位序号。

### 踩坑：duration 的 widget 也带 `round: 0.1`

跟 §2 的 `megapixels` 是同一个坑：

```
Float (Duration).options = { round: 0.1, step: 1, precision: 1 }
```

要 2.33 s（56 帧）只能走反序列化或脚本写值，UI 输入框敲进去会被吸附成 2.3 → 55 帧 → 对齐后 56 帧
（这次凑巧同解，但别指望）。

### 参考视频的硬约束（`nodes_minimax_h3.py:235-253`）

| 约束 | 细节 |
| --- | --- |
| 帧数上限 | 先截到**生成的帧数**（`frames[:frame_count]`），比生成长的部分直接丢 |
| 帧数格点 | 再往下削到 `n % 17 == 5`；**少于 5 帧抛 `ValueError`** |
| 帧率 | 代码按 **24 fps** 解释帧序列，核心没有重采样节点。源视频不是 24 fps 就会变速，得先 ffmpeg 转 |
| 画布 | 走 `adapt_canvas`（768 短边 / 768×1344 面积上限）；但源像素更少时回退成「按源尺寸对齐 32」，**不放大** |

所以 1024×576 / 24 fps / 56 帧的素材是**零损耗**的：不缩放、不截断、不补帧。本轮直接用
第 1 轮 I2V 的产物 `h3_i2v_1024x576.mp4`（雪地红狐，小跑→停下→转头看镜头，带 32 kHz 立体声）。

> 该文件在 `third_party/ComfyUI/input/` 下（gitignore），要复现先跑一遍 I2V 工作流。
> 这和两个 `LoadImage` 的处境一样：输入素材是本地产物，不随仓库分发。

### 实测

| 项 | 值 |
| --- | --- |
| 参考 | `<Picture 1>` T2V 首帧（主体）· `<Picture 2>` `example.png`（蜡笔画风）· `<Audio 1>`+`<Video 1>` I2V 产物 |
| 分辨率 / 时长 | 1024×576 / 2.33 s（56 帧） |
| 采样 | `res_multistep` / `simple` / 20 steps / seed 424242424242 / `ref_image_size=match` |
| 耗时 | **204.9 s**（采样 2:51，**8.59 s/it**） |
| 显存峰值 | **23023 MiB / 24564（93.7%）**，未 OOM |
| 产物 | 1024×576 + 32 kHz 立体声，56 帧 |

**prompt 里刻意没写动作**，只写了一句 `Follow <Video 1> exactly for the fox's motion and for the
camera: same path, same timing, same framing.`——这样输出里若出现具体动作，只可能来自参考视频。

![上排参考视频、下排生成结果，同一时间点取帧](assets/r2v_video_motion_match.webp)

动作弧被完整复刻：**小跑（0.00 s）→ 停住（0.75 s）→ 转头看镜头（1.50 s）→ 保持（2.29 s）**，
而这四拍在 prompt 正文里一个字都没有。量化对照（灰度帧间差能量曲线）：

| | 0.0–0.8 s | 0.8–1.6 s | 1.6–2.3 s | 相关系数 |
| --- | --- | --- | --- | --- |
| 参考视频 | 0.754 | 0.310 | 0.112 | — |
| 生成结果 | 0.635 | 0.232 | 0.098 | **r = 0.947** |

音轨也落地了：输出 mean −24.3 dB（参考 −25.6 dB），三频段 −25.0 / −33.4 / −47.9 dB
（参考 −27.0 / −32.3 / −45.6 dB）——同为低频主导的宽带环境声，高频没有多出乐音。
**但「是不是真的是风声 + 乌鸦叫」没有实际听过，只验证到「频谱形状一致、没跑成音乐」这一层。**

### 意外发现：加了参考视频，画风参考被压过去了

§8 用两张图时整只狐狸变成了蜡笔画。这次**只有背景平涂了**（纯蓝天、纯白地、蜡笔式毛边），
狐狸本身仍是写实渲染。三个参考同时在场时 `<Picture 2>` 的风格权重明显被稀释——
参考项之间会互相竞争，不是各管一块。想让风格压住，可能得减少参考项或在 prompt 里加重措辞。

### token 账：一段参考视频 ≈ 等长的一段生成

按 §8 的公式（1024×576，每 latent 帧 576 token）算这次的实际负载：

| 项 | latent_t | token |
| --- | --- | --- |
| 生成目标 56 帧 | 17 | 9,792 |
| 参考视频 56 帧 | 17 | **9,792** |
| 2 张参考图 | — | 1,152 |
| 合计 | | **20,736** |
| _对照：§8 那次（5.17 s 生成 + 2 图，无参考视频）_ | | _22,464_ |

实测印证了这本账：**8.59 s/it vs §8 的 9.19 s/it，峰值 23023 vs 23204 MiB**——两次负载相近，
序列略短的这次略快略省。

> **结论：参考视频的代价约等于「多生成同样长度的一段视频」。** 24 GB 上，
> 1024×576 想同时要 5 s 生成 + 5 s 参考，按这个比例要 ~40k token，大概率过不去。

### 顺带：ComfyUI 的日志有 HTTP 口

服务是在用户自己的终端里起的，会话拿不到 stdout。但 `GET /internal/logs/raw` 会返回
完整的服务端日志（含 `s/it`、`Prompt executed in N seconds`、各模型的 staged 显存）。
**要采样速度和显存分解，走这个口，不必去翻终端。**

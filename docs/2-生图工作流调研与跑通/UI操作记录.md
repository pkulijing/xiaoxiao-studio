# 生图链路的 UI 操作记录

面向操作：在 ComfyUI 界面里把**文生图**与**图生图**跑起来，并接进已有的 H3 视频链路。
选型依据见 [`生图选型调研.md`](生图选型调研.md)，本文只管怎么做、以及哪里会摔。

---

## 0. 权重与配置

### 0.1 下载

```bash
bash scripts/download_image_models.sh
```

七个文件、43.15 GB，全部走 ModelScope。脚本只做 modelscope CLI 不管的两件编排：
仓库到落盘目录的映射，以及把仓内 `split_files/` 前缀拍平成 ComfyUI 的目录约定。

**它是可重跑的**：拍平之后文件已不在仓内路径上，modelscope 会判定「不存在」并整份重下，
所以脚本先按拍平后的落点自己过滤一遍，只把真正缺的交给它。第一版没做这件事，
重跑时白下了 6.2 GB 并在 `split_files/` 里留了一份同名副本。

落盘布局（`models/` 在主 checkout，与 worktree 无关）：

```
models/
├── Z-Image/          diffusion_models/ text_encoders/ vae/
└── Qwen-Image-Edit/  diffusion_models/ text_encoders/ vae/ loras/
```

### 0.2 接给 ComfyUI

`configs/extra_model_paths.yaml` 加两段。**`qwen_image_edit` 段比前面几段多一个 `loras:` 键**
（Lightning 4 步 LoRA 要放这儿），这是本仓第一次用到 loras 目录。

### 0.3 ⚠ 从哪棵树起服务

每轮在独立 worktree 开发，而 `third_party/` 与 `models/` 都在 gitignore 里——**worktree 里它们是空的**。
`scripts/_paths.sh` 因此做了分野：

| | 取哪棵树 | 为什么 |
| --- | --- | --- |
| ComfyUI 应用、权重 | 主 checkout | 体积巨大且与轮次无关，按 worktree 复制毫无道理 |
| `extra_model_paths.yaml` | **当前树** | 在哪棵树改的配置就得在哪棵树生效 |

配置若也取主 checkout，就会出现「在 worktree 里加了权重段，ComfyUI 却读主树旧配置」——
现象是**权重明明在磁盘上、下拉框里却没有**，提交时报 `value_not_in_list`。

起服务后头三行会打印实际读的路径，**扫一眼再往下做**：

```
>> ComfyUI  : /home/jing/Developer/minimax/third_party/ComfyUI
>> 权重配置 : /home/jing/Developer/minimax/.claude/worktrees/round2-.../configs/extra_model_paths.yaml
>> 权重目录 : /home/jing/Developer/minimax/models
```

---

## 1. 贯穿全文的一条纪律：改完必须复核实际提交的内容

官方模板把关键节点收在 **subgraph** 里，而 subgraph 有一个「**提升 widget**」机制：
实例节点上被提升的 widget 值，**覆盖**内层同名 widget。于是——

**改内层节点不生效，而界面上看不出任何异常。**

本轮实测撞了两次：

| 改了什么 | 界面表现 | `graphToPrompt()` 里的真实值 |
| --- | --- | --- |
| 内层 `EmptySD3LatentImage` 的 height 改成 576 | 值确实变了 | 仍是 **1024** |
| 内层 `MiniMaxH3ImageToVideo` 的 prompt 换掉 | 值确实变了 | 仍是**原来那段** |

**判据：以 `app.graphToPrompt().output` 为准，那才是真正提交给后端的东西。**
两个可靠做法：

1. **改 subgraph 实例节点的提升 widget**（它的 `type` 是 subgraph 定义的 uuid）；
2. **在 `loadGraphData` 之前直接改模板 json**，然后复核。本轮统一用这条，最确定。

复核要落到具体字段，别只看「有没有报错」——这类失败的全部特征就是不报错。

---

## 2. ✅ 文生图：Z-Image-Turbo int8

### 2.1 加载与改参

模板 `image_z_image_turbo_int8`（模板浏览器：Image → Z-Image-Turbo Int8）。
模板 json 也可直接取：`GET /templates/image_z_image_turbo_int8.json`。

要改三处：

| 节点 | 改成 | 说明 |
| --- | --- | --- |
| `EmptySD3LatentImage` | `1024 × 576` | 模板默认 1024×1024。改成本仓贯穿全链路的档，产物可直接喂 I2V |
| `CLIPTextEncode` | 你的 prompt | 模板自带一段黑白时尚人像 |
| `SaveImage` | 文件名前缀 | 便于回捞 |

**不用动的**（Turbo 的蒸馏配置，动了反而变差）：KSampler **8 步 / cfg 1 /
`res_multistep` / `simple`**，以及 `ModelSamplingAuraFlow` 的 shift 3。

### 2.2 ⚠ CLIPLoader 的 type 是 `lumina2`

Z-Image 在 ComfyUI 里**没有独立的模型分支**，走的是 Lumina2
（`comfy/supported_models.py` 里 `class ZImage(Lumina2)`）。所以：

```
CLIPLoader: clip_name = qwen_3_4b_fp8_mixed.safetensors
            type      = lumina2      ← 不是 z_image
```

填错不报错，只会走错文本编码分支得到无意义的 conditioning。模板自带的值是对的，
**但凡手动改过 CLIPLoader 就要回头确认这一项**。

### 2.3 实测

| 项 | 值 |
| --- | --- |
| 首次执行（含加载权重） | **5.08 s** |
| 权重已在显存时 | **1.05 s** |
| 采样 | 8 步，约 9.4 it/s |
| 显存峰值 | **12827 MiB / 24564（52.2%）** |
| 产物 | 1024×576 PNG |

![文生图产物](assets/01-文生图-z-image-turbo-1024x576.webp)

**这个速度是「先生图再生视频」那条论据的实测值**：同一台机器上，H3 生一段 2.33 s 视频要
56.5 s，而生一张图 1～5 s，**差约 11 倍**。构图、光线、主体、风格这些一眼可判的东西
在生图阶段试错，比每次等一分钟出视频划算得多。

显存也宽裕得多——52.2% vs H3 的 97.8%，意味着生图阶段几乎不会 OOM。

导出为 `configs/workflows/z_image_t2i.json`。

---

## 3. ✅ 图生图：Qwen-Image-Edit-2511 int8

「图生图」是个大伞，底下至少三件不同的事——**局部编辑**（改衣服颜色）、**姿态 / 主体迁移**
（A 的长相做出 B 的动作）、**风格参考**（照着一张梵高画改）。ComfyUI 自己的标签体系就把它们
分开列：`Image Edit`(69) / `ControlNet`(13) / `Style Reference`(9) / `Inpainting`(6) /
`Style Transfer`(3) / `Character Reference`(2)。

Qwen-Image-Edit 覆盖前两件。官方模型卡（2509）原文：

> "**Multi-image Editing Support**: ... It supports various combinations such as "person + person,"
> "person + product," and "person + scene." Optimal performance is currently achieved with
> **1 to 3 input images**."
> "**Native Support for ControlNet**: Including depth maps, edge maps, keypoint maps, and more."

第三件（拿一张图当风格参考）它能靠 prompt 近似，但那是 `Style Reference` 类模型的主场，本仓未涉及。

### 3.1 模板与那个总开关

模板 `image_qwen_image_edit_2511_int8`（单图）与 `image_qwen_image_edit_2511`（**双图**，
但默认权重是 fp8mixed，要手动换成 `qwen_image_edit_2511_int8_convrot`）。

图里有个 `PrimitiveBoolean` **同时驱动三处**，别单独改其中一处：

| 开关 | 模型 | 步数 | cfg |
| --- | --- | ---: | ---: |
| `false`（默认） | 不挂 LoRA | 40 | 4 |
| `true` | 挂 Lightning 4-step LoRA | 4 | 1 |

模板里 KSampler 上写着的 `40` 是被开关驱动的死值，LoRA 也确实加载了却未必接进模型链——
**看起来像「4 步 LoRA 配 40 步」的矛盾，其实是个默认走高质量的开关。**

`CLIPLoader` 的 `type` 是 **`qwen_image`**。

### 3.2 ⚠ FluxKontextImageScale 会悄悄改掉分辨率

模板在 `LoadImage` 之后接了 `FluxKontextImageScale`，它把输入图缩到 Kontext 偏好档，
而**两个文本编码器的 `image1` 与 `VAEEncode.pixels` 全都吃它的输出**，所以产物尺寸也跟着变：

| | 输出尺寸 | 宽高比 | 耗时 |
| --- | --- | ---: | ---: |
| 原样（有该节点） | 1392×752 | 1.851 | 72.8 s |
| **把它 bypass** | **1024×576** | **1.778** | **46.9 s** |

左边是没旁路时的产物，1024×576 进去、1392×752 出来，**宽高比也从 16:9 变了**：

| 未旁路（1392×752） | 旁路后（1024×576） |
| --- | --- |
| ![未旁路](assets/03-图生图-换季-KontextScale未旁路-1392x752.webp) | ![旁路后](assets/04-图生图-换季-旁路后-1024x576.webp) |

尺寸不一致直接喂 I2V 会被拉伸。
解法是 ComfyUI 原生的**旁路**（选中节点 Ctrl+B，工作流 json 里是 `"mode": 4`）——
旁路的节点把输入原样透传给输出。旁路后不但尺寸对了，还因为像素少 44% 而**快了 36%**，
画质无肉眼可见损失。

### 3.3 单图 + 一句指令

输入是文生图那张雪地狐狸，指令要求换季并明确「狐狸保持不变」，产物见上一节右侧那张。

雪→落叶、松林→金色白桦，狐狸的姿态、皮毛与呼出的白气都保住了。

**要有个预期：它是「高保真重生成」，不是像素级局部编辑。** 主体身份保得住，
但构图会有位移——上图与输入相比，狐狸的位置和取景都动了一点。要严格保持未改区域，
得走 Inpainting 那条路，不是这个模型。

### 3.4 多图参考：姿态迁移

用双图模板，`image1` 给主体图、`image2` 给参考图。先用 Z-Image 生一张姿态参考（9 s）：

| 参考图（姿态来源） | 结果 |
| --- | --- |
| ![姿态参考](assets/05-姿态参考图.webp) | ![姿态迁移](assets/06-多图参考-姿态迁移结果.webp) |

**姿态取自第二张，背景与画面取自第一张。** 指令里要把两张图的角色说清楚
（「第一张是……，第二张是……，让第一张里的狐狸摆出第二张的姿势，保持第一张的背景」），
只说「照着做」模型分不清该保留谁。

耗时 108.1 s，显存峰值 23625 MiB（96.2%）——比单图的 46.9 s 翻倍多，
多一张参考图就多一份要过 attention 的序列。

---

## 4. ✅ 串链：文生图 → 图生图 → H3 I2V → SeedVR2 超分

### 4.1 接线

1. 把文生图产物复制进 `third_party/ComfyUI/input/`；
2. 打开 `configs/workflows/minimax_h3_i2v.json`，`LoadImage` 选它；
3. 改 **subgraph 实例节点**上被提升的 prompt（见 §1），描述**运动**而非画面——
   画面已经由那张图定死了，这里要说的是「怎么动」。

**尺寸不用管**：`MiniMaxH3ImageToVideo` 的 width/height 由 `ResolutionSelector`
驱动（16:9 + megapixels **0.5625** + multiple 32 → 1024×576），节点上那对 `1344/768`
是被链路驱动的死值。length 同理，由 `ComfyMathExpression` 从秒数算出 17k+5 的格点（2 s → 56 帧）。

提交前复核这几项：

```
LoadImage.image            = 你的图
MiniMaxH3ImageToVideo.first_frame = ["<LoadImage 的 id>", 0]   ← 最要紧的一条
ResolutionSelector         = 16:9 / 0.5625 / 32
```

### 4.2 ⚠ 首帧连线断了不会报错

`first_frame` 一旦掉线，I2V 会**安静地退化成 T2V**：不报错、正常跑完、产物看起来也正常。
更麻烦的是两条路用同一段 prompt，产物本来就该长得像，**肉眼分不清**。

所以本仓把这条判据做成了带测试的模块 `src/minimax/first_frame_check.py`：

```bash
uv run python -c "
from pathlib import Path
from minimax.first_frame_check import FirstFrameCheck
c = FirstFrameCheck()
s = c.check_video('输入图.png', '产物.mp4', '本次比对的工作目录')
print(s, c.is_honored(s))
"
```

它抽出视频首帧、与输入图算 SSIM（用 scikit-image 的标准实现，不自造公式），阈值 0.9。
首帧落点按视频的绝对路径派生，同一个工作目录里连着比多段视频不会互相覆盖。

**本次实测：**

| 比较对象 | SSIM | 判定 |
| --- | ---: | --- |
| 输入图 vs 产物首帧 | **0.9489** | ✅ 通过 |
| **同 prompt、另一 seed 的另一张图** vs 同一首帧 | **0.4900** | ❌ 不通过（符合预期） |

第二行是对照组，说明这个判据**能区分「真接上了」和「只是因为 prompt 相同而长得像」**——
0.49 与 0.95 之间隔着很宽的余量。达不到 1.0 是因为首帧过了一次 VAE 编解码往返再加视频压缩。

### 4.3 超分

`configs/workflows/seedvr2_upscale_1080p.json`，`LoadVideo` 选上一步的产物即可。
倍率 1.875 已配好：1024×576 × 1.875 = **1920×1080**，零裁剪。

### 4.4 全链路实测

全部 1024×576，int8，RTX 4090：

| 环节 | 耗时 | 显存峰值 | 产物 |
| --- | ---: | ---: | --- |
| 文生图 Z-Image-Turbo（8 步） | **5.08 s** 冷启 / **1.05 s** 热 | 12827 MiB (52.2%) | 1024×576 PNG |
| 图生图 Qwen-Image-Edit（40 步，单图） | 46.9 s | — | 1024×576 PNG |
| 图生图（40 步，双图参考） | 108.1 s | 23625 MiB (96.2%) | 1024×576 PNG |
| H3 I2V | 68.9 s | 23565 MiB (95.9%) | 1024×576，56 帧 @24fps，AAC 32 kHz 立体声 |
| SeedVR2 超分 | 84.1 s | 13077 MiB (53%) | **1920×1080**，56 帧，音轨保留 |

两条链路都端到端跑通并用 SSIM 验证过首帧：

| 链路 | 首帧 SSIM | 总耗时 |
| --- | ---: | ---: |
| 文生图 → I2V → 超分 | 0.9489 | 约 158 s |
| 文生图 → 图生图 → I2V → 超分 | 0.9149 | 约 205 s |

四段那条 SSIM 略低是意料之中：编辑那一步本身就重画了整幅图，首帧要对的是**编辑后**那张，
两者仍在 0.9 以上，说明首帧约束照常生效。

全程未使用 `--lowvram` 等降级参数，未触发 OOM。**显存最紧的是视频与双图编辑那两段（96%），
文生图只用到一半。**

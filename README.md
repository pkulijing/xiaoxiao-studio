# MiniMax H3 Playground

MiniMax H3 全模态视频生成模型的本地推理实验场：在单卡 RTX 4090 上跑通 H3，试各种输入模式，攒 prompt 与生成样例。

链路已从「纯视频模型」扩到**先生图、再从图生视频**——画面质量交给图像模型，运动质量交给视频模型。
生图是秒级，构图 / 光线 / 风格这类一眼可判的东西在这一步试错，比每次等一分钟出视频划算得多。

纯语音实验已加入同一个手机网站的「语音」页：Ming 3.0 / Breeze TTS 2 负责文字生成声音、音色设计及参考音克隆，MeanVC2 负责保留原录音表演的声音转换。通过 ComfyUI 队列执行，结果可播放、对照、下载和复用；参考音支持手机录音文件上传、MP3/MP4 选段及自动识别文字。模型环境与权重准备、注册及使用方法见 [语音使用说明](docs/17-开源语音生成与换声/使用说明.md)，版本、显存与实际样本见 [实测报告](docs/17-开源语音生成与换声/实测报告.md)。Breeze 的权重及自托管输出限研究/非商业用途。 整段录音换声支持最长 10 分钟、200 MiB 的源文件，内部自动分窗处理；目标参考仍推荐 5–30 秒，源与参考上限分开校验。长录音实测与限制见[长音频换声报告](docs/18-长音频整段换声/实测报告.md)。

## 人物图片语音对口型

独立入口使用 **SoulX-FlashHead Pro**：上传一张单人人像和一段现成语音，输出保留原语音的人像说话视频，无需提示词。图片居中裁剪为 512×512，可生成自然表情和轻微头动。

首次准备与启动：

```bash
bash scripts/prepare_lip_sync.sh
bash scripts/run_lip_sync.sh
```

本机打开 `http://127.0.0.1:8190`。与原网站和 ComfyUI 独立，语音最长 60 秒，建议先试 5–10 秒正脸素材。3.9 秒语音连续生成约 11 秒，重新启动约 46–50 秒，首次编译更慢；空闲一分钟自动退出，也可手动释放模型。操作与样片见[对口型使用说明](docs/19-人物图片语音对口型/使用说明.md)、[三方案对照报告](docs/19-人物图片语音对口型/对照报告.md)。

## 目录结构

```
minimax/
├── configs/          # ComfyUI 权重路径配置、工作流 json
├── docs/             # 开发文档（按轮次分目录）+ DEVTREE.md
├── models/           # 模型权重，不入 git
├── scripts/          # 启动脚本
├── src/minimax/      # 本项目自己的代码
├── tests/
└── third_party/      # ComfyUI 等外部应用，不入 git
```

## 本机存储布局

本机模型权重及 pip/npm 等下载缓存位于 2 TB 数据盘，已有 Hugging Face、ModelScope 缓存也在该盘。GPU Python 环境、uv 展开缓存和 Docker 数据位于挂载到 `/srv/ai-storage` 的 1 TB ext4 盘。项目 `models/`、ComfyUI 和各运行环境通过 bind mount 保留原路径。

迁移与旧副本清理已完成；实际目录、挂载与维护入口见[分盘迁移操作说明](docs/8-模型与容器存储迁移/操作说明.md)，空间回收及验收结果见[迁移总结](docs/8-模型与容器存储迁移/SUMMARY.md)。

## 快速开始

先起 ComfyUI（它是生成的后端，两种用法都依赖它）：

```bash
bash scripts/run_comfyui.sh
```

**命令行生成**（可复现，适合脚本化）：

```bash
uv run python scripts/t2v.py "A cat wearing tiny glasses plays a grand piano, warm amber lighting"
uv run python scripts/t2v.py "..." --seconds 5 --width 1344 --height 768 --seed 42
```

**人像一致性生图**（一张人像照片 + 一句指令 → 这个人做那件事，照片放 ComfyUI 的 `input/` 下）：

```bash
uv run python scripts/portrait.py liudehua.jpg "在厨房里颠勺，火焰升起"
uv run python scripts/portrait.py liudehua.jpg "走在纽约街头" --count 4 --aspect 2:3
```

单张约 5 s。`--count` 一次出多张（各用不同 seed），全身构图偶尔会有腿部比例失真，
多出几张挑一张最省事。要大动作幅度时加 `--no-guard` 关掉比例约束词。

**图形界面**：浏览器打开 `http://127.0.0.1:8188`，加载 `configs/workflows/` 下的工作流：

| 工作流 | 链路 |
| - | - |
| `minimax_h3_t2v.json` | 文生视频（带原生音轨） |
| `minimax_h3_i2v.json` | 图生视频（首帧图 + prompt） |
| `moss_h3_t2i_i2v.json` | MOSS 首图 → 最近32倍数自动缩放 → H3 带音轨视频，两组提示词与 seed 独立；[使用说明](docs/7-MOSS生图串联H3视频/使用说明.md) |
| `minimax_h3_r2v.json` | 参考生视频（≤9 张参考图 / ≤3 段参考视频 + prompt）。已接好 `LoadVideo → GetVideoComponents → ref_video_0`——参考视频口收的是 IMAGE 帧序列不是 VIDEO，中间那层拆包节点省不掉 |
| `seedvr2_upscale_1080p.json` | 视频超分 → 精确 1920×1080 |
| `z_image_t2i.json` | 文生图（Z-Image-Turbo int8，1024×576，1～5 s 一张） |
| `qwen_image_edit_i2i.json` | 图生图（Qwen-Image-Edit-2511 int8，一张图 + 一句指令，默认 Lightning 4 步） |
| `qwen_image_edit_multiref.json` | 图生图·多图参考（主体图 + 参考图，可做姿态 / 主体迁移） |
| `reactor_face_swap.json` | ReActor 换脸：图一提供身体动作，图二提供面部身份，保留图一发型 |
| `qwen_bfs_head_swap.json` | Qwen + BFS 换头：图一提供身体场景，图二提供整个头部和头发 |

本机 MOSS 串联入口为侧栏 **MOSS-H3-生图转视频-自动对齐**。原始首图独立保存，送入H3前宽、高分别取最近32倍数，平手向上；720×1280会自动缩放成736×1280，不裁切。旧标签页保留旧连线，需要从侧栏打开新版。默认1024×576、56帧/24fps（约2.33秒）；只改视频描述或视频seed可在缓存仍有效时复用首图。

单图编辑主节点的 `enable_turbo_mode` 默认开启，联动使用 Lightning LoRA、4 步与 CFG 1.0。
关闭后使用无 Lightning 的 40 步与 CFG 3.0。更新后请从侧栏 `minimax/qwen_image_edit_i2i.json`
重新打开工作流；已打开的旧标签页保留原参数，不会自动变成快速模式。

`configs/workflows/portrait_*_api.json` 是人像生图三个画幅档（3:4 / 2:3 / 16:9→1024×576）的工作流，
但它们是 **API 格式**而非界面导出的 UI 格式，能否直接拖进界面未验证——界面外用 `scripts/portrait.py`。

两条串法：
**T2V → 抽首帧 → I2V → 超分**（纯视频），或
**文生图 →（可选）图生图 → I2V → 超分**（先定画面再让它动，推荐）。

串链后**用首帧一致性验一下**，别靠肉眼——I2V 丢了 `first_frame` 会安静退化成 T2V，
不报错、正常跑完、产物看起来也正常：

```bash
uv run python -c "
from minimax.first_frame_check import FirstFrameCheck
c = FirstFrameCheck()
s = c.check_video('输入图.png', '产物.mp4', '工作目录')
print(s, c.is_honored(s))
"
```

实测：真接上了 ≈ 0.95；同 prompt 换个 seed 的另一张图 ≈ 0.49。阈值 0.9。

逐步操作指南与踩过的坑：视频侧见
[`docs/1-…/UI操作记录.md`](docs/1-ComfyUI界面跑通生成与超分/UI操作记录.md)，
生图侧见 [`docs/2-…/UI操作记录.md`](docs/2-生图工作流调研与跑通/UI操作记录.md)，
选型依据见 [`docs/2-…/生图选型调研.md`](docs/2-生图工作流调研与跑通/生图选型调研.md)。

显存不够时逐级降档：`bash scripts/run_comfyui.sh --normalvram` → `--lowvram`（参数原样透传给 ComfyUI）。

首次使用需先安装 ComfyUI 并下载 H3 权重，见 `docs/0-跑通首个视频生成/`；
生图那两个模型（43 GB）用 `bash scripts/download_image_models.sh` 拉，可重复执行、已有的会跳过。

## 手机简洁网页

在项目根目录，先用一个终端启动 ComfyUI（已经运行时不用重复启动）：

```bash
bash scripts/run_comfyui.sh
```

再开一个终端启动手机网页，两个终端都保持运行：

```bash
bash scripts/run_mobile.sh
```

本机打开 `http://127.0.0.1:8189/`，可使用 **MOSS 生图**、**千问双图换头**、**图片编辑**、**图生视频**和**视频换头**，
支持手机上传、图片及视频下载、图片结果复用、任务恢复和删除电脑副本。
图片编辑默认 Qwen-Image-Edit-2511 + Lightning 4 步；图生视频使用 MiniMax H3 INT8，
长度可选 **2～8 秒，默认 5 秒**，带原生音轨，可在网页播放。
新增能力的操作与边界见[图片编辑与图生视频说明](docs/10-网站图生图与图生视频/使用说明.md)。

**视频换头**：上传或选择一段 **2～8 秒、最大 20 MiB 的 MP4**，选择参考人像即可开始，无需填写外貌文字，也不额外生成文字。高级设置中的外貌补充为可选。使用 H3 Ref2VA + Head Swap、8 步，不叠加 TaoMate；保留原音轨，无声视频也可处理。原片会归一到 24 fps、长边不超过 1024，必要时补边；成片裁回对应原片时长。支持播放、下载和继续复用视频，通常需要数分钟。详见[视频换头使用说明](docs/16-视频换头免填文字/使用说明.md)。

历史任务每页 12 条，定时只更新进行中任务；“资产库”集中管理上传图片及生成图片、视频，每页 24 项。换头底图、身份参考、图片编辑和视频首图都可从历史图片中选择，选择时直接引用原文件和原 ID，不创建副本、不重新缩放或编码；手动重复上传仍会生成独立文件。操作与清理范围见[历史分页与资产库说明](docs/11-历史分页与统一资产库/使用说明.md)。

历史作业支持单条和当前页多选删除，包括重启后状态未知的记录。删除作业会清理其输出图片、视频及空目录，保留上传输入、参考图，其他作业引用的原图受保护；单独删除输出保留作业、Prompt 和参数。运行中作业先移除，结束或确认失联后自动清理，不取消生成。资产库可批量删除上传图与生成图，正在被活动或未知作业使用的图片会受到保护。详见[作业与图片删除说明](docs/12-作业与资产批量删除/使用说明.md)。
上传照片会按原比例缩到最长边 1024，并移除照片元信息。
初始访问口令在 `.env.local`，登录后可在页底改成好记的口令，设备记住 30 天。
本机访问 `http://localhost:8189/`；本机现有配置同时支持手机经 Tailscale 访问
`http://100.70.15.109:8189/`。监听地址与允许的主机名在 `.env.local` 配置，程序不会修改网络设置。
完整启动、连接与清理范围见[手机网页使用说明](docs/9-手机远程生图与换脸/使用说明.md)。
使用网站时，网页与 ComfyUI 均需保持运行；后台部署应使用独立进程，
手动使用上述命令启动时，需要保持对应终端打开。

## MOSS 生图对照

MOSS 的自然语言生图 API 模板为 `configs/moss_benchmark/A-seed42-api.json`，
Layout 模板与 Z-Image 对照模板也在同目录。运行入口与参数见
[对照使用说明](configs/moss_benchmark/README.md)，完整样本、画质验收和耗时见
[第 6 轮对照报告](docs/6-MOSS本地指令遵循对照/对照报告.md)。
这些是 API 模板；ComfyUI 图形界面的 MOSS 首图与 H3 视频入口见上方工作流表。

## 换脸与换头

首次使用这两个入口，先在项目目录准备模型，再安装节点：

```bash
uv run python scripts/prepare_swap_models.py
bash scripts/prepare_swap_nodes.sh
```

准备完成后重启 ComfyUI，从侧栏 `minimax/` 打开对应工作流，在两个「加载图片」节点中分别上传底图和参考脸。
模型准备会校验文件大小和 SHA-256，已有正确文件会跳过，损坏文件会报错而不覆盖。
节点脚本固定 ReActor 版本，依赖只进入 ComfyUI 的独立 venv，并约束已有包版本。
已有 ReActor 版本不同或目录内存在修改时，脚本会停止，交由用户处理。

**ReActor 换脸**不需要提示词，默认只处理两张图中索引为 `0` 的人脸。多人图可在换脸节点中更改
`input_faces_index` / `source_faces_index`。默认关闭人脸修复，保留面部身份，较小的人脸细节会较弱。
插件在未检测到人脸或索引越界时可能返回原图，运行后应检查面部是否发生变化，不能只看任务成功状态。

**Qwen + BFS 换头**预填了对应 V5 的 `head_swap` 提示词。它会采用参考图的头发和头型，
并可能重绘背景细节；需要保留图一发型时用 ReActor。BFS 控制身份迁移，Lightning 控制步数，
作用不同。默认使用 Lightning 4 步 / CFG 1，关闭快速开关可用常规 20 步 / CFG 2.5，shift 均为 1。
768×1024 合成人像样例实测：ReActor 首次约 3.38 秒、后续约 0.54 秒；BFS 快速档约 9–10 秒，
常规档热跑约 57.55 秒。不同输入会影响效果与耗时，完整对照见 `docs/5-换脸与换头双工作流/实测验证.md`。
切换模型后需要重新加载，实测从 ReActor 切回 BFS 快速档首次约 23.17 秒。
同一输入和提示词连续换 seed 出图时，编码结果可复用，另测得 5.93 秒；采样本身仍实际执行。
输入图片顺序固定为「身体在前、参考头部在后」。生成尺寸取底图原尺寸，建议先使用约 768×1024，
大图请先缩小，以控制显存和耗时。

BFS 权重在本仓 `models/Qwen-Image-Edit/loras/`；ReActor 使用插件原生的
`third_party/ComfyUI/models/` 子目录。资源清单与已验证的依赖版本分别在
`configs/swap_models.json`、`configs/reactor-requirements.txt`，均不包含模型权重。

## 实测参考

1024×576 / 20 steps，int8 权重，RTX 4090：

| 链路 | 时长 | 耗时 | 显存峰值 | 产物 |
| - | - | - | - | - |
| T2V | 2.33 s（56 帧） | 56.5 s | 24024 MiB (97.8%) | 1024×576 + 32 kHz 立体声 |
| I2V | 2.33 s（56 帧） | 56.5 s | 同量级 | 同上，首帧与输入图 SSIM 0.94 |
| SeedVR2 超分 | 2.33 s | 83.9 s | 13077 MiB (53%) | **1920×1080**，音轨保留 |
| R2V（2 张参考图） | 5.17 s（124 帧） | 213.7 s | 23204 MiB (94.5%) | 1024×576 + 32 kHz 立体声 |
| R2V（+ 2.33 s 参考视频与其音轨） | 2.33 s（56 帧） | 204.9 s | 23023 MiB (93.7%) | 同上；动作弧与参考视频的相关系数 0.947 |

生图侧（1024×576，int8）：

| 链路 | 耗时 | 显存峰值 | 产物 |
| - | - | - | - |
| 文生图 Z-Image-Turbo（8 步） | **5.08 s** 冷启 / **1.05 s** 热 | 12827 MiB (52.2%) | 1024×576 PNG |
| 人像生图 Qwen-Image-Edit（**4 步 Lightning**） | **5.0 s** | ~21.8 GB | 888×1184 PNG |
| 图生图 Qwen-Image-Edit（40 步，单图） | 46.9 s | — | 1024×576 PNG |
| 图生图（40 步，双图参考 / 姿态迁移） | 108.1 s | 23625 MiB (96.2%) | 1024×576 PNG |

40 步与 4 步的差距（55.1 s vs 5.0 s，同图同 prompt 同 seed）**不是模型换了**——官方模板内建的
Lightning 4 步分支一直关着，打开即得，画质与身份保持无肉眼可见劣化。

**生图比出视频快约 11 倍**（1～5 s vs 56.5 s），显存也只用到一半——这正是「先定画面、再让它动」
划算的原因：一眼可判的东西在便宜的那一步试错。

两条完整链路，首帧一致性都用 SSIM 验过：

| 链路 | 首帧 SSIM | 总耗时 |
| - | - | - |
| 文生图 → I2V → 超分 | 0.9489 | 约 158 s |
| 文生图 → 图生图 → I2V → 超分 | 0.9149 | 约 205 s |

**全程未使用任何降级参数，未触发 OOM。**

最后两行时长不同却耗时相近，不是巧合：**一段参考视频的代价约等于多生成同样长度的一段视频**
（两次序列长度 20,736 vs 22,464 token）。参考视频的 token 在每个采样步都参与全序列 attention。

1024×576 是刻意选的：它是「精确 16:9 且宽高均为 32 倍数」的最小合适档，×1.875 正好落在
1920×1080。H3 本身生不出 1080 高度（1080 不是 16 的倍数），所以超分是拿到 1080P 的唯一途径。

## 硬件与模型

| 项       | 本机实际                                      |
| -------- | --------------------------------------------- |
| GPU      | RTX 4090 24 GB                                |
| 系统内存 | 62 GB                                         |
| 权重来源 | ModelScope `Comfy-Org/MiniMax-H3`（国内直连） |

H3 官方仓库为 bf16 全量（单 checkpoint 134 GB），24 GB 显存跑不动，本项目使用**量化权重 + offload**。

## 开发流程

本项目遵循 [全局 Constitution](https://github.com/pkulijing/claude-code-global/blob/master/GLOBAL_AGENTS.md) 中定义的「需求 - 计划 - 执行 - 总结」四步开发模式，文档记录见 `docs/`。

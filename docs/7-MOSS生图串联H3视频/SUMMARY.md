# MOSS 生图串联 H3 视频

## 开发项背景

用户需要在现有4090机器上，用一份ComfyUI工作流完成MOSS文生图、将实际首图送入MiniMax H3生成带音轨视频，并能分别修改静态画面和视频动作。复用已安装模型、已升级ComfyUI及其现有环境。

## 实现方案

新增 `configs/workflows/moss_h3_t2i_i2v.json` 界面图、对应 `_api.json` 和 `MossH3Workflow` 构造器。本机侧栏新版登记为 **MOSS-H3-生图转视频-自动对齐**，旧版本保留。

MOSS `VAEDecode.IMAGE` 保留原图保存路径，另一路读取宽高，分别取最近32倍数（平手向上、最小32），经Lanczos缩放后接 `MiniMaxH3ImageToVideo.first_frame`。H3宽高读取缩放后的图片实际尺寸，视频与音频解码同一份H3采样latent，再合成MP4。按用户要求自动对齐，不裁切，宽高比可能轻微变化；没有无关放大、提示词增强、LoRA或近似加速节点。三个文本框分别标明图片正向、图片负向、视频动作与声音；图片和视频seed独立且默认fixed。

### 实际参数与模型

环境沿用ComfyUI 0.43.0、上游提交 `fd7639f477050e5c25b68fc38a9c2a6b6d988211`、Python 3.12.13、PyTorch 2.13.0+cu130。权重路径通过原生extra_model_paths配置接入，没有新模型下载或环境复制。

| 阶段 | 权重 | 文件精度 |
| --- | --- | --- |
| MOSS主干 | moss_image_sft_int8_convrot.safetensors | INT8 ConvRot |
| MOSS编码器 | qwen3.5_9b_int8_convrot.safetensors | INT8 ConvRot |
| MOSS VAE | flux2-vae_small.safetensors | small VAE，自动加载精度 |
| H3主干 | minimax_h3_fl2va_pruned_int8_convrot.safetensors | INT8 ConvRot，混合精度运算 |
| H3编码器 | qwen3vl_32b_minimax_h3_int8_convrot.safetensors | INT8 ConvRot |
| H3视频VAE | minimax_h3_video_vae_fp16.safetensors | FP16 |
| H3音频VAE | minimax_h3_audio_vae_fp32.safetensors | FP32 |

MOSS：1024×576、batch1、seed42、25步、CFG2.5、er_sde/simple、denoise1。H3：20步、res_multistep/simple、BasicGuider、denoise1，视频seed分别为42、123、2026。时长输入2秒，经17k+5对齐为56帧，24fps实际2.333秒。完整描述和节点参数保存在实际请求JSON中。

### 实测结果

首轮通过界面Run实际触发graphToPrompt，保存服务收到的完整API请求并核对first_frame、尺寸、动态帧数输入。后两轮使用首轮实际API图，仅更改视频seed。

| 轮次 | 视频seed | 实际执行耗时 | MOSS首图是否重算 | 首帧灰度SSIM |
| --- | --- | --- | --- | --- |
| 首轮 | 42 | 84.783秒 | 是，加载节点已有缓存 | 0.901512 |
| 第二轮 | 123 | 81.648秒 | 是，前面穿插了其他工作流 | 0.901790 |
| 第三轮 | 2026 | 59.039秒 | 否，1001～1009全部命中精确缓存 | 0.901383 |

三轮均成功、无OOM，均输出1024×576、H.264、56帧/24fps视频，以及AAC双声道32kHz音轨。三份首图的RGB像素SHA256完全一致；PNG整体字节会因内嵌工作流元数据中的视频seed不同而变化。第三轮history直接复用第二轮首图输出路径，证实没有重新生图。

首图与抽取的视频首帧已查看。SSIM均通过预先设定的0.9阈值，但只略高于阈值；不能据此宣称像素级不变或广泛场景质量已验证。音轨通过ffprobe确认存在，未进行听感验收。

### 性能测量与卸载

自动尺寸对齐另做了实际界面回归：MOSS中性狐狸首图720×1280，进入H3后视频736×1280，20步、5帧/24fps，45.476秒成功。该短测试确认此前720宽度导致的张量尺寸错误已消除，不作为长视频质量或性能结论。实际请求、history、ffprobe及原始输出分别在 `assets/alignment-*` 中。横竖尺寸、平手与最小值等回归加入后，相关测试共49项通过。

执行耗时取history的execution_start到execution_success，排除等待队列的时间。日志记录首轮MOSS采样约4秒、H3采样约50秒；初始化与模型切换不另行精确拆分。首轮MOSS模型加载已缓存，因此84.783秒属于当前服务上的首次串联生成，不是全模型冷启动时间。

使用第6轮监测脚本，每0.2秒读取nvidia-smi全卡显存及/proc系统内存、ComfyUI进程RSS。**遥测提前结束，仅覆盖首轮执行前79.098秒，未覆盖最后约5.7秒及后两轮，不能报告完整生成峰值。** 此窗口观察到整卡占用最高23802MiB、系统占用最高33.620GiB（MemTotal−MemAvailable）、进程RSS最高12.058GiB。整卡数值含桌面等其他占用，不是PyTorch allocated；进程RSS也不是模型全部内存成本。

日志显示原生动态显存管理、fast_disk存储策略以及cpu卸载设备。24GB卡能完成默认链路，依靠模型分阶段使用与卸载；没有逐张量传输计数，无法精确报告卸载频次。连续只改视频seed能避免MOSS重算，但缓存存在不等于全部权重常驻GPU。

### 交付与验证

- [操作说明](使用说明.md)、[界面凭证](assets/workflow-ui.png)。
- 首图：[首轮](assets/first-image.png)、[第二轮](assets/second-image.png)、[第三轮复用图](assets/third-image.png)。
- 视频：[seed42](assets/first-video.mp4)、[seed123](assets/second-video.mp4)、[seed2026](assets/third-video.mp4)。全部保留，没有挑选。
- `assets/actual-ui-request.json`、`second-request.json`、`third-request.json`及三份history，保存实际图与缓存证据。
- `assets/validation.json`、各轮frame-check和ffprobe记录、抽取首帧、压缩遥测 `telemetry.jsonl.gz`、运行日志 `comfy-run.log`。日志窗口包含穿插任务的采样行，任务归属和总耗时以专属history为准。
- 新增结构/输入隔离/界面与API契约测试先红后绿，与既有H3测试合计32项通过；全仓ruff check与新增文件格式检查通过。独立三角度review clean，见[REVIEW](REVIEW.md)。

## 局限性

质量与性能样例为1024×576、约2.33秒的中性狐狸场景，另以720×1280首图、736×1280视频做5帧尺寸回归；不能推断更长、更大或复杂主体视频的显存与质量。缓存会受服务重启、清理或其他工作流穿插影响。完整冷启动耗时、全程显存峰值和音频听感未测。

本轮代码、文档和全部测试产物随第7轮收尾纳入主分支；第5、6轮在途分支单独保留。本机UI文件位于主checkout的ComfyUI用户目录，模型路径也引用主目录，使用不依赖第7轮worktree。仓库没有origin，因此没有远端推送。

## 后续 TODO

如日常需要更长视频或更大画幅，按目标规格另测并补齐完整遥测。更严格首帧保真需求需增加多场景检查，不能只依赖本轮略过0.9的单场景结果。

用户确认暂无需要建wontfix issue的刻意不做事项；上述内容继续作为后续事项记录。

## 可沉淀项

暂无新增跨项目资产候选。管线输入输出的真实请求检查、边界尺寸测试已由现有流程覆盖，不重复提出共享规则。

仅当前项目可复用的资产为 `MossH3Workflow`、最近32倍数对齐节点组及对应契约测试；后续其他生图模型接入H3时可复用。若需扩展为新的开发任务，在本项目通过 `/backlog` 单独建issue。

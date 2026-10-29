# MOSS生图串联H3视频计划

状态：已实现，三次实际生成、首帧检查与连续缓存验证通过。

## 现状与依据

- 当前ComfyUI服务可访问，检查时队列为空；GPU总显存24564MiB，已占约15980MiB，系统可用内存约39GiB，磁盘剩约70GiB。不打断用户正在使用的工作流或任务。
- MOSS的SFT INT8主干、Qwen3.5-9B INT8文本编码器、FLUX.2 small VAE已在本机；第6轮已完成实际生成与SHA256核验。
- H3 FL2VA INT8主干、Qwen3-VL-32B INT8编码器、视频FP16 VAE和音频FP32 VAE均已在本机。无需新增模型下载或独立环境。
- 已读本机升级后的 `third_party/ComfyUI/comfy_extras/nodes_minimax_h3.py`，并查询实际服务 `/object_info/MiniMaxH3ImageToVideo`：节点支持可选IMAGE输入first_frame；源码会将其编码为resolved_frame_index=0的关键帧条件。必须真正连线，缺失时会正常退化为纯文生视频，不能只凭成片看起来相似判断成功。
- 既有 `configs/workflows/minimax_h3_i2v.json` 包含约百万像素的自动缩放节点；新链路直接从MOSS输出取尺寸，避免1024×576首图被静默放大。
- H3按17k+5对齐帧数；沿用本仓原生时长表达式，名义2秒对应56帧，24fps下实际约2.33秒。现有H3模板使用20步、res_multistep/simple、BasicGuider，保留原生联合音视频解码。
- 本仓无origin；不具备远端对齐条件。按本地docs、分支与worktree并集选第7轮。主树两份未跟踪的人像工作流不触碰。

工作树：`/home/jing/Developer/minimax/.worktrees/round7-moss-h3-chain`；分支 `round7-moss-h3-chain`。

## 交付方案

1. 新增独立的ComfyUI界面工作流和对应API图，组织为MOSS生图、H3图生视频、结果保存三个清晰分组。不改动已有MOSS试用、Z-Image、人像及H3工作流。
2. 提供独立输入：图片画面描述、图片负向提示词、视频动作与声音描述；两阶段各自提供seed。界面用中文标签标清含义，负向提示词保留MOSS原生默认。采用中性场景作为演示，不读取或复用用户当前试用提示词。
3. MOSS沿用已实测配置：SFT INT8、配套INT8文本编码器、small VAE、25步、CFG2.5、er_sde/simple、SLG=false、关闭提示词增强。默认1024×576、batch1；默认固定图片seed以方便只修改动作时复用首图。
4. MOSS的VAE解码IMAGE输出接原图预览/保存；按用户确认的自动对齐要求，读取原图宽高，分别取最近32倍数（平手向上、最小32），通过原生ImageScale的Lanczos缩放后接H3的first_frame。H3的宽高取缩放后图片真实尺寸，不接约百万像素自动放大节点，不裁切；独立取整可能轻微改变宽高比。默认H3名义2秒、实际约2.33秒、24fps，时长可调；20步与原生音频保留。
5. 一次运行可产出首图PNG与带音轨视频。仅改视频动作、视频seed或时长时，保持MOSS节点输入和图片seed不变，使ComfyUI精确缓存可以复用首图。提示用户改变尺寸或图片输入会重新生图。
6. 沿用ComfyUI原生动态显存管理，依靠first_frame数据依赖串行执行两阶段重计算；允许CPU/磁盘卸载。先按默认配置试跑，OOM时保存失败配置，再单项调整卸载或解码，不静默改分辨率、删提示词或移除首帧约束。
7. 新工作流接入用户侧栏，不替换原minimax分组或现有试用工作流。通过界面运行实际触发graphToPrompt，并核对服务收到的API图，重点检查提升widget、文本编码器type、尺寸及first_frame连线。

## 验证

- 先写结构契约测试，再实现工作流：全部连线有效；MOSS的IMAGE经明确的32倍数对齐缩放后到达H3 first_frame；H3图片与尺寸来源一致，原图保存路径独立；CLIP type分别为moss_image/minimax；MOSS与H3的seed独立；视频和音频从同一采样latent解码；输出同时包含图片与视频；没有无关放大节点。覆盖横竖图、已对齐尺寸、最近向下、平手向上、最小32。
- 对实际界面提交图复核，而不是只验证静态JSON中的默认widgets_values。
- 试跑一段中性场景短视频，保留首图、视频、实际API图、日志和耗时/显存观察。复用本仓FirstFrameCheck提取成片首帧，与实际MOSS输入图做SSIM；默认以0.9为守护阈值，失败时检查连线和尺寸后报告，不把肉眼相似当成首帧约束成立。
- 检查视频实际尺寸、帧数/fps、时长及音轨；再只改视频动作或seed验证MOSS节点走缓存，不强行重画图片。
- 代码与配置完成后按commit/review-loop独立审查、运行受影响测试及lint，提交本轮工作树并写SUMMARY.md。此阶段不自动合并其他在途分支。

## 默认范围

本轮先交付1024×576、约2.33秒的可运行默认链路，时长和提示词可在工作流内调整。暂不加入超分、风格LoRA、参考音频或复杂分镜。1024×1024与更长视频可以后续自行调整，但不承诺未经实测的显存和速度。

## 已确认

用户已回复“ok”，同意按默认规格实施并试跑：一键MOSS首图接H3、两段独立描述、首图与带音轨视频同时保存。

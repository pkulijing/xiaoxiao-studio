# 方案与验收

## 关键设计决策

- 复用 scripts/voice_continuation.py 的 BreezeContinuation 与现有 BreezeEngine 模型加载、模板及输入准备；不复制 vendor 实现，不以独立重启推理代替 attention/cache 继承。
- 使用现有 live_text.sentences 按完整句末分段。中文首段按 4 字符/秒、英文 12.5 字符/秒估算 30 秒，后续根据上一段实际语速平滑校准字数预算；允许句末和停顿导致段长浮动。
- worker 不继承 ComfyUI 的 PYTORCH_CUDA_ALLOC_CONF/PYTORCH_ALLOC_CONF，显式 runtime.env 仍可自行配置；实际 cudaMallocAsync 沙盘复现了 CUDA Graph invalid argument，原生 allocator 已正常生成。
- 同一条语音只建立一个续接 session，所有片段共享 causal/codec trajectory，结束或异常时关闭。
- 扩展本轮独立 worker 的上下文容量，逐块累计输出样本数，超过五分钟报错，不交付截断成功结果；保留每段实际时长及 cache 长度证据。
- Ming 保留原生分段；网站与两层输出校验统一放宽到 300 秒，文字最多 8000 字符。音乐维持原有时长约束。

## 已取得证据

- 原生 Breeze infer.py 没有长度或续接 CLI 参数；FastStreamingConfig 支持原生预算配置。
- 889 字符单段样本生成 127.44 秒，峰值约 10 GiB；1797 字符单段同 seed 样本仅 0.16 秒并被输出校验拒绝，说明不能只扩大单次 token 预算。
- 已有 voice_continuation.py 在同一 turn 使用 iter_start/iter_continue，保留同一 state；vendor 续接明确在预算/上下文耗尽时抛错。
- 本地没有 origin，fetch 失败；轮次按本地目录、分支和工作树三源确定为 50。

## 验收用例

1. 正常：多段文本仅初始化一次模型/续接，首段 start、后段 continue，结果音频顺序完整，metadata 可证明 cache 连续增长。
2. 边界：300 秒音频可登记，超出容差拒绝；长文字 8000 可接受、8001 拒绝。
3. 异常：中段失败、超长、无效样本时不返回成功，续接 state 和文件流关闭。
4. 网站：语音制作显示五分钟和约 30 秒自动续接说明；development 来源真实长样本生成成功，可在网站历史播放、下载，尾部转写与结束语一致。
5. 验证：受影响 Python / 前端测试、lint/typecheck/build；提交前独立 review。

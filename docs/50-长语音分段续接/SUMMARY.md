# 长语音分段续接

## 背景

用户要求放宽网站文字生成语音的时长，并明确采用已验证的口播续接方式，以约30秒为目标分段，总成品最长五分钟。单次长文本扩大解码预算仍可能提前结束，显存余量不能替代长文本生成验证。

## 实现

Breeze离线worker复用现有BreezeEngine与BreezeContinuation。首段建立一次条件与生成状态，后段使用iter_continue，持续保留backbone attention/KV、位置、随机进度和codec状态。按约30秒预算在完整句末切分，首段估算字数，后续根据已生成片段的实测语速平滑校准预算；实际段长随句末和停顿浮动，最终按顺序写入同一个PCM16 WAV。

续接使用与现有口播和语音通话相同的backbone decode、depth decoder及单帧codec快路径，避免双帧codec残余尾帧flush后禁止继续解码。cache容量在初始化与预热前设置为12288；现有实时入口保持2048默认值。独立worker隔离宿主ComfyUI的CUDA allocator变量，避免cudaMallocAsync破坏CUDA Graph；运行配置仍可显式覆盖。各段metadata记录实际时长及cache前后长度。异常和结束均关闭续接状态，超过五分钟、上下文或原生解码预算时失败，不将截断结果视为成功。

Ming保留原生分段。工作流台词放宽到8000字符，worker与网站登记两层校验接受300秒语音（100ms帧容差），网站显示五分钟与Breeze约30秒自动续读说明，结果可试听、下载和复用。音乐与换声沿用各自时长上限。

## 验证

- 109项受影响后端测试通过。TDD覆盖单一续接状态、仅首段准备条件、分段顺序、输出合并、原seed/参考音传递、超长和异常关闭；既有媒体、节点、网站与实时语音/口播回归一并执行。
- 前端lint/typecheck/build及14项语音制作交互测试通过。
- 独立重档review覆盖契约、缺陷、规范、历史及并发/生命周期，无高置信correctness finding。reviewer为独立context，模型/思考档按配置固定，只读由任务书约束。
- 网站development来源Ming样本72c1238e-ac4f-4690-af09-26c2b0251c71完成270.3秒音频。
- 网站development来源Breeze样本da753714-1020-4c8a-a98e-11e8cba007db完成235.12秒，9段为31.60、30.08、25.20、29.68、21.36、24.40、25.76、29.44、17.60秒，cache逐段连续至3582；完整尾部转写包含“河边的阳光很温柔，我们下次再见”。更换seed后实跑，排除ComfyUI相同输入缓存。
- 实际从网页结果卡片播放：duration=235.12、currentTime约20.99、readyState=4。浏览器下载自动化调用阻塞，改用页面相同下载URL验证206范围响应、WAV头及attachment头；完整WAV已下载、解码及SHA256校验。
- 1797字符长样本达到五分钟预算时按预期报错，不发布截断结果。验收元数据与下载/播放证据见assets/breeze-metadata.json和assets/site-verification.json。

## 局限与后续

约30秒是分句目标，不是逐段精确时长承诺；五分钟内可读的字数随语速变化。模型仍可能漏读、重复或改变语气，重要台词应试听。当前不新增视频attention续接实现，视频使用各模型已有能力。

本次没有origin，未推送远端。已有models/.gitignore权限变化和.codex-attachments不属于本轮，保留。

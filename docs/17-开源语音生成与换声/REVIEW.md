# 提交前验证与独立审查

## 运行验证

- Python 全量：632 passed、1 skipped。跳过的是既有某工作流没有 CLIPLoader 的参数化检查，不是跳过语音模型验证。Starlette/httpx 弃用提示不影响本次结果。
- 前端：103 tests passed；lint、typecheck、build 通过。
- Python ruff 与 git diff --check 通过。
- 真实模型：Ming、Breeze 声音设计和克隆，Breeze Direction，MeanVC2 三目标均已执行并输出 WAV；保留 Ming 异常男声结果，未将其记为模型效果成功。
- 端到端：网页→ComfyUI 的换声、TTS 作业完成；浏览器点击播放后成功解码，刷新恢复原任务，下载成功；源/参考引用按 ID 核对。
- 资源：语音结束后 GPU 仅剩原 ComfyUI 与轻量开发实例；磁盘约 34 GiB 余量。

## 第一轮

重档：一个 orchestrator、四个普通 reviewer 覆盖契约/缺陷/规范/历史，一个 deep reviewer 覆盖并发和生命周期。独立 context，普通 `gpt-6.1-sol`、deep `gpt-6-astra`，均 medium；按槽位分批，没有减少角度。只读由任务书约束，未宣称工具强制只读或消除同模型盲区。

返回两条高置信 correctness finding：

1. 网站通用音频允许 0.3 秒，而 MeanVC2 worker 要求至少 0.5 秒，导致 0.3–0.5 秒转换输入入队后必败。增加源/参考各一条 0.4 秒复现测试，先确认两条均失败，再在提交时读取真实时长并入队前拒绝；通用音频和 TTS 最低时长保持原契约。
2. 两进程同目标下载共用 `.chunks/complete`，可在 A 校验后由 B 截断，导致 A 发布损坏 inode。增加确定交错复现：A 校验后暂停，B 同目标并发下载，原实现不能阻止。修复为在分段目录外持久锁文件上持有 Linux flock，覆盖整个事务，第二个下载明确报忙；锁文件不删除，避免新 inode 竞态。对照确认 A 输出字节和校验值正确。

相关回归 17 项通过，全量 606 项通过后进入同档五角度复审。

## 复审

同档五角度独立复审全部 clean：两条原 finding 已消除，修复、三份 API 模板及文档入口无新增高置信 correctness 问题。无编队降级、无未收敛遗留。

修复后对实际试听服务补测：真实 0.4 秒音频入队前返回 409，未创建作业；正常 12 秒源/参考再次通过网页接口进入 ComfyUI 并完成换声。

## 试用后交互增量

用户要求不手填参考文字，新增 CPU 离线自动识别/缓存、TTS 空稿自动补齐；增加 200 MiB 音视频源的 5–30 秒参考片段制作，以及受控 MediaRecorder 组件。用户随后明确本轮不配置 HTTPS，采用手机录音 App 文件上传，故网页麦克风不作为实测交付。

TDD 覆盖转写失败/缓存/删除竞态，真实 ffmpeg 验证 MP3/MP4/WAV/FLAC/M4A/Ogg 和没有 duration 的 WebM；完整应用验证登录/CSRF、流式 multipart 超限 413 及本地 blob 预览策略。全量 Python 632 passed、1 skipped，前端 103 passed；实际 VPN 地址下 60 秒 MP3/MP4 各裁成 12 秒，继续自动转写成功；空稿 TTS 自动补齐且 ComfyUI 完成。同档五角度独立审查全部 clean，无新增高置信 correctness 问题，无编队降级。

## 弱网本地选段增量审查

运行验证：前端 110 项通过，定向 helper/组件 12 项复核通过，lint/typecheck/build 通过；真实浏览器从 55 分钟 MP4 截取 180–192 秒，成功上传短片段并得到 12 秒 WAV 与正确 ASR 正文。服务端长文件同位置裁切约 0.208 秒，等待与用户确认的整文件弱网上传一致。

重档五角度独立审查：契约与装配、缺陷、规范、历史、deep 异步生命周期均 clean，无高置信 correctness finding；未降级。审查由独立 orchestrator 汇总，reviewer 只读由任务书约束。

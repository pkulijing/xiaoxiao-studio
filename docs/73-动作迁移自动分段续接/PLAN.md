# 动作迁移自动分段续接

> 读者：网站使用者与动作迁移维护者 · 如何突破 3.4 秒限制实现长视频动作迁移
> 来源：与用户对话；用户批准通过 `WanAnimate2ToVideo` 的 `continue_motion` 自动分段续接长视频的方案。

## 目标

Round 72 首版动作迁移硬编码单段窗口（`81 帧 / 24 fps = 3.375 秒 ≈ 3.4 秒`），长视频只能手工剪短。本轮通过后端逐段编排 + `WanAnimate2ToVideo` 原生 `continue_motion` 尾帧锚定续接，将动作迁移时长从 `1～3.4 秒` 扩展至 `1～60 秒`，保持角色身份固定、跨段画面无缝衔接、一次性回填原音轨，并在网站交付分段进度、停止、失败继续与合并成片播放下载。

## 关键决策

- **24fps 分段滑窗续接**：先通过实机 GPU Spike 对照 24fps（3 段 `[81, 43, 44]`）与 16fps（2 段 `[81, 31]`）；24fps 跨段接缝无跳变/色偏且动作时间分辨率更高，同时与既有 `MediaProbe.head_swap` 和 `SegmentedHeadSwapMedia.assemble` 保持统一 24fps 时间线。
- **1 帧前置重叠与尾段均衡拆分**：ComfyUI `WanAnimate2ToVideo` 的 `CONTINUE_MOTION_FRAMES = 1` 会锁定续接段第 0 帧并将 `video_frame_offset` 自动回退 1 帧、`trim_image = 1`。因此第 0 段最多生成 81 帧，第 $k \ge 1$ 段最多生成 80 个新帧（驱动视频从 `start_frame - 1` 取 `frames + 1` 帧，推理后 `ImageFromBatch(batch_index=1, length=frames)` 丢弃重叠第 0 帧）；若最后一段不足 20 帧（例如 82 帧拆出 1 帧尾段），则与前一段合并均分，确保每段均在 20～80 帧有效窗口内且总帧数零重复零漏帧。
- **固定角色参考图锁身份**：每段 `reference_image` 始终传原始角色参考图，`continue_motion` 仅传上一段输出的末尾帧 `tail_s{i}_a{attempt}_*.png [output]`，防止多段连续转码导致身份漂移。
- **尾帧生命周期与断点恢复**：复用 `SegmentedHeadSwap` 的持久化状态机、未知提交禁重发、停止控制、GPU 独占协调与等待队列校验；`failed` 状态或主动停止后清理临时输入 `source_s*.mp4` 但保留已完成段的 `tail_s*.png` 供「继续」恢复，任务完成或被删除时统一清理 `tail_s*.png`。
- **网站与开发来源隔离**：前后端接入 `/api/video-motion-transfers/{job_id}/action`，网页展示「动作迁移分段进度」与「合并成片」；所有实机与浏览器验证请求均显式标记 `development`。

## 实施提纲

1. 同步 Round 72 基线代码并完成实机 GPU Spike（24fps vs 16fps 接缝对照与耗时显存记录）。
2. 扩展 `MotionTransferMedia`、`WanAnimateWorkflow`（`continue_motion`、`tail_prefix`、`SaveImage`）与 `MobileWorkflows`，新增 `SegmentedMotionTransferMedia`。
3. 新增 `SegmentedMotionTransfer` 编排器并接入 `MobileService`、`GpuBackends`、`ComfyProgress`、`TaskQueueValidation` 与 `mobile_app` 路由。
4. 更新前端动作迁移提示文案、分段进度控制与历史成片展示，补齐前后端单测与边界测试。
5. 运行全套后端 pytest / ruff 与前端 test / lint / typecheck / build，并在隔离端口下完成真实网站端到端长视频（>3.4 秒含音轨）验收、ffprobe 校验与接缝复核。

## 验收

- 1～3.4 秒（`<= 81` 帧）短片走原单段路径完全兼容；>3.4 秒至 60 秒自动切段，>60 秒明确拒绝。
- 任意合法源时长映射到 24fps 后，各段有效帧之和精确等于目标总帧数；第 $k \ge 1$ 段均带 1 帧前置重叠与 `continue_motion` 衔接，输出裁掉重叠第 0 帧后无重复/漏帧，尾段不足 20 帧自动均衡。
- 编排主入口完成多段至最终成片；未知提交不重发、失败/停止保留成功段及 `tail_s*.png` 并可继续、合成失败单独重试合成、完成或删除后清理全部 `tail_s*.png` 与临时目录。
- 前后端单元测试、lint、typecheck、build 全部通过；真实网站入口（`development` 模式）跑通多段有声动作迁移并完成 `ffprobe` 与接缝帧图复核。

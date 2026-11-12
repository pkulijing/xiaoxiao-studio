# 审查与验证

## 范围与编队

基线为 `734b918`，审查本轮新增 H3 工作流、命令行入口、实验与媒体验证脚本、测试及说明文档。按 `/review-loop` 重档执行：独立 orchestrator，①契约与装配、②缺陷定向扫描、③项目规范、④历史上下文四个普通 reviewer，加⑤并发与生命周期专项 reviewer。受并发槽位限制分批执行，角度不减少。

模型与思考档按共享 `codex-review.toml`：orchestrator / 普通 reviewer 为 `gpt-6.1-sol` medium，专项为 `gpt-6-astra` medium。只读由任务书约束，不宣称工具强制只读或消除同模型盲区。

首次根自证遇到工具沙箱初始化错误 `bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted`；以沙箱外只读方式重试后根自证及编队成功。该错误不是工作目录错误，不计作已完成审查，未降级为主会话自审。

## 第一轮

- ①③④无高置信 finding。
- ②⑤共同发现：命令行取得任务 ID 后，Ctrl+C 只停止本地等待和监控，没有请求服务端中断对应任务。置信 95。
- 修复：仅在 KeyboardInterrupt 且已取得 ID 时调用既有 `client.interrupt(prompt_id)`，不发送全局取消；保留失败元数据和任务 ID。
- 验证：真实媒体 fixture 覆盖主入口与源文件保护；取消路径测试先复现红态，再验证仅取消 `fixture-id`。受影响测试共 58 项通过。

## 第二轮

五个角度复审均 clean，覆盖取消修复、README、使用说明及 benchmark / compare_videos / verify_results 三个实验工具。全部 10 段真实成片通过独立媒体与音轨检查；SoulX 实验 worker 已退出，ComfyUI 队列为空。

最终实测报告与 SUMMARY 另经独立事实一致性检查，结论 clean：指标、版本、实际工作流、样片链接、缓存口径及未合入状态均与证据一致。

## 最终验证口径

收尾补充仅涉及用户文档、开发树和资产保全清单，按 `/review-loop` Step 2 的纯文档规则不重新派生编队。Epic 真源、可视化与索引均包含第 22 轮；100 份主目录资产副本与开发工作树源文件逐项 SHA256 一致。实现及实验工具未改变。

- 确定性工作流构建先有测试红态，再实现；真实 ComfyUI 已完成 5 段 H3 生成。
- 命令行 fixture 使用真实 ffmpeg / ffprobe，覆盖带 B 帧视频的精确裁尾和不存在的新输出目录；媒体处理不是全 mock。
- 口型和画面评价属于有限样片的人工观察，不将音轨相关性、HTTP 成功或 ComfyUI completed 状态当成口型准确证明。

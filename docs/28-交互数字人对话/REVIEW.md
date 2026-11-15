# 提交前审查

按开发起始时的 `/review-loop` 执行重档两轮。目标始终为 `/home/jing/Developer/minimax/.worktrees/round28-avatar-chat`，覆盖全部变动、未跟踪实现与紧邻调用点，不审外部依赖。

## 编队

- 独立 orchestrator：gpt-6.1-sol / medium。
- 普通 reviewer 四位：gpt-6.1-sol / medium，分别审契约装配、缺陷扫描、项目规范、历史上下文。
- 深审 reviewer：gpt-6-astra / medium，审并发、状态机及资源生命周期。
- 使用独立 context，按可用槽位分批；角度清单原文转发。只读由任务书约束，不声称工具层强制只读；没有降级。

## 第一轮与修复

发现一条高置信问题（95分，②⑤）：等待 `getUserMedia` 授权时点击结束，若后端结束请求尚未完成，迟到授权可能仍启动录音。源码提取探针对照：旧路径 starts=1/stops=0；失效版本路径 starts=0/stops=1。

先增加“结束请求待决、随后授权”的组件测试，实际跑红（start调用1次），再在结束处理器同步递增录音版本、清理计时器，并阻止结束请求待决时提交新问题。测试转绿。

真实手机视口另发现512宽视频撑破容器，加入聊天播放器宽度约束；复测有效CSS视口312像素、页面scrollWidth312像素。短分句参数仅用于聊天，原持续口播默认行为由回归测试保持。

## 第二轮

五角度完整复审 clean，无高置信 correctness finding。审查再次核对麦克风竞态：结束待决授权返回 starts=0/stops=1；正常授权对照 starts=1/stops=0。

运行验证：后端977 passed、1项既有条件skip，前端158 passed；Python ruff、前端lint、typecheck/build通过。隔离真实网站完成多轮上下文、音频识别、播放中打断、后续追问、结束、刷新回看与手机布局；最终分句版本另完成两轮真实对话。完整结果见 SUMMARY 与 assets/verification.json。

# Review 记录

## 第一轮

按 `/review-loop` 重档执行，五个独立 context 分别覆盖契约与装配、缺陷扫描、规范合规、历史上下文以及并发/状态机/生命周期。模型和思考档来自共享配置：orchestrator 与普通 reviewer 为 `gpt-6.1-sol / medium`，生命周期专项为 `gpt-6-astra / medium`。只读由委派任务书约束，不宣称工具强制只读。

唯一高置信 finding：数字人会话结束后，`ChatPanel` 的局部快照仍展示规则名，即使父层已取得补齐短标题的同 ID 任务；下载接口已使用新名。

先添加同 ID props 更新的复现测试，确认旧实现失败；修复名称展示消费方，优先读取父层已完成命名的文件，否则保留局部文件名。保留会话、录音和轮询生命周期。后端 `name_pending` 与任务历史跟踪保证完成生成后仍能取得补齐名称，命名结束即停止额外补查。

## 复审

五个独立 reviewer 均返回 clean，原 finding 消除，无置信度 ≥80 的遗留正确性问题。覆盖了名称同步修复、回归测试、`name_pending` 与终态追踪接缝。

最终运行验证：后端 `1280 passed, 1 skipped`；网站 `214 passed`；Ruff、Biome、TypeScript 检查与生产构建通过。跳过项为既有「工作流没有 CLIPLoader」参数场景。实际网站、下载、历史库和重启验证见 SUMMARY 与 assets。

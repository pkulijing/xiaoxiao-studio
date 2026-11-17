# 统一 Prompt 优化 · Review

## 首轮与修复复审

- 范围：第 42 轮完整新增实现、全部网站调用点、配置、测试和紧邻上下文。
- 编队：独立 context 的 review orchestrator，普通 reviewer 分别审①契约与装配、②缺陷扫描、③规范、④历史；deep reviewer 审⑤并发/状态机/资源生命周期。按可用槽位分批，五角度均完成。模型和 medium 思考档取 `codex-review.toml`，只读由任务书约束。
- 发现：工作树存在局部 `.env.local` 时，新配置读取会遗漏主 checkout 的 LLM 配置，置信 100。
- 修复：复用现有 `chat_history.llm_values` 合并逻辑；先复现局部配置仅含视觉开关的红态，再验证主 LLM 配置保留、能力查询正常。
- 复审：配置修复和 H3 原生 JSON 字段适配均经①②增量审查，五角度结果 clean，无置信度 ≥80 的剩余 finding；未降级。
- 运行验证：初始完整回归为后端 1328 passed、1 skipped，前端 223 passed；新增配置边界覆盖后，优化专项为 36 passed。类型检查、lint 与构建通过。最终合入基线变化后的验证另行记录。

## 最终增量

保留模式在模型模板之后明确约束扩写尺度，H3 保留英文叙述及指定文字原样；视觉配置覆盖缺省、裸键、空串、显式开关及未知供应商分支。五角度独立复审均返回 clean，无高置信新增 correctness finding，未降级。

功能提交前最终门禁：后端 1335 passed、1 skipped；前端 223 passed；Python lint、前端 lint、类型检查、构建和差异格式检查通过。

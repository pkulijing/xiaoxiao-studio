# 提交前审查

## 第 1 轮

- 档位：重档，独立 orchestrator + 五个独立 reviewer，按并发槽分批完成。
- 配置：orchestrator / 普通 reviewer 使用 `gpt-6.1-sol`、medium；生命周期专项 reviewer 使用 `gpt-6-astra`、medium，均按 `codex-review.toml` 固定。
- 范围：工作树全部差异、新增原图复用测试、需求/计划/总结及接壤调用代码。
- 覆盖：①契约与装配、②缺陷定向扫描、③项目规范、④历史上下文、⑤并发/状态机/资源生命周期。
- 运行验证：后端相关测试 182 项、前端全部测试 72 项通过；Ruff、Biome、类型检查、构建和差异空白检查通过。
- 结果：无高置信 correctness finding，review clean；无需修复和复审，无能力降级。只读由委派指令约束。

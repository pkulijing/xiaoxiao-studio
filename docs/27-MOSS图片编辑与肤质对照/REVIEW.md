# 提交前审查

## 第一轮

- 范围：MOSS 编辑图构造、后端请求/作业/历史装配、网站模型选择与草稿恢复、相关配置和测试。
- 编队：独立 context 的重档五角度审查，覆盖契约装配、缺陷扫描、项目规范、git 历史、并发/状态机/资源生命周期。
- 模型：orchestrator 与普通 reviewer 使用 `gpt-6.1-sol` / medium；深审使用 `gpt-6-astra` / medium，均按当前编队配置固定。
- 结论：clean，五个角度均无置信度不低于 80 的新增 correctness finding。
- 运行验证：后端 961 passed、1 项既有条件 skip；前端 153 passed，lint、typecheck、build 通过；新增测试已先观察红态再实现。
- 原生集成：已确认编辑节点注册、LoRA 实际附加补丁，MOSS INT8 单图编辑成功。真实界面 `graphToPrompt()` 与 API 图的关键条件、参数一致。

模型画质、完整网站生成/下载和后续选型另以本轮实测报告及最终验证记录为准；单元测试不证明模型效果。

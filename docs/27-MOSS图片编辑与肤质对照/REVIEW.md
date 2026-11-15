# 提交前审查

## 第一轮

- 范围：MOSS 编辑图构造、后端请求/作业/历史装配、网站模型选择与草稿恢复、相关配置和测试。
- 编队：独立 context 的重档五角度审查，覆盖契约装配、缺陷扫描、项目规范、git 历史、并发/状态机/资源生命周期。
- 模型：orchestrator 与普通 reviewer 使用 `gpt-6.1-sol` / medium；深审使用 `gpt-6-astra` / medium，均按当前编队配置固定。
- 结论：clean，五个角度均无置信度不低于 80 的新增 correctness finding。
- 运行验证：后端 961 passed、1 项既有条件 skip；前端 153 passed，lint、typecheck、build 通过；新增测试已先观察红态再实现。
- 原生集成：已确认编辑节点注册、LoRA 实际附加补丁，MOSS INT8 单图编辑成功。真实界面 `graphToPrompt()` 与 API 图的关键条件、参数一致。

模型画质、完整网站生成/下载和后续选型另以本轮实测报告及最终验证记录为准；单元测试不证明模型效果。

## 选型后的收窄复审

- 增量：将 `MossEdit` 默认候选设为 HQ armV5，新增对应权重、编辑布局及 50 步契约测试，先红后绿；显式 chinoll 工作流继续有效。
- 同一重档五角度、固定模型/medium、独立 context 完成收窄复审，结论 clean，无高置信新增 correctness finding。
- 最终验证：后端 965 passed、1 skipped；前端 154 passed，Ruff、Biome、TypeScript、build 全部通过。既有 skip 位于 `tests/test_workflow_validator.py:441`，原因为被枚举工作流没有 CLIPLoader。
- 原生集成：32 张主对照与 4 张补充检查全部成功；独立网站真实 MOSS 生成/预览/下载/刷新恢复成功，随后复用其输出切回千问 4 步生成成功。
- 无合入、部署或服务替换动作；主分支第 26 轮修复已同步到本分支，补丁等价性经 range-diff 核对。

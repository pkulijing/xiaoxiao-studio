# 提交前独立审查

按 `/review-loop` 重档运行独立 orchestrator 与五个角度：①契约装配、②缺陷扫描、
③项目规范、④历史上下文、⑤文件落盘与资源生命周期深审。
普通 reviewer 使用 gpt-6.1-sol / medium，deep 使用 gpt-6-astra / medium，均独立 context，
并发槽位不足时分批执行，只读由任务指令约束。

结果：review clean，无置信度 ≥80 的 correctness finding。
额外复核了根据实测选择的最终快档默认，以及新增真实文件默认测试。

运行验证：全仓 276 passed、1 skipped，Ruff、格式与 bash 语法检查通过。
真机验证包含两组 ReActor、两组 BFS 快慢对照、无脸/索引越界边界，以及主目录原生侧栏入口重新提交。
实测文档与缩略对照图在审查后整理，不改变运行逻辑。

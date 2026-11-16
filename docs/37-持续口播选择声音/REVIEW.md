# 提交前审查

按 `/review-loop` 重档进行，五角度为契约与装配、缺陷扫描、项目规范、git历史、并发与生命周期。orchestrator及普通reviewer使用配置中的 `gpt-6.1-sol / medium`，深审使用 `gpt-6-astra / medium`；独立context，只读由任务书约束。

首次默认沙箱执行根路径自证时报 `bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted`，未读取diff；随后使用经自动审核的 `require_escalated` 只读命令成功自证根路径并完成编队，无审查属性降级。

## 第一轮

- 角度①发现P2，置信95：持续口播参考模式允许空表达补充，但 `prepare_gpu_task` 固定按文字设计校验。旧detached通话线程仍存活、需要回收GPU时，有效提交被“声音配置无效”拒绝。
- 角度②③④⑤无其他高置信正确性finding。
- 修复：前置校验读取持续口播真实声音模式，并统一处理参考模式的 `None` 表达；添加空串/`None` 两个交接回归，实际红态失败后修复通过。受影响76项后端测试通过，最终全量1153项通过、1项无关工作流跳过。

## 第二轮

五角度均完成独立复审。第一轮finding已修复，未发现置信度≥80的新增正确性问题；review clean。前端195项、最终后端1153项通过（1项无关工作流跳过），真实网站3句7片段19.12秒生成并完整播放。规定的lint、类型检查与构建通过。

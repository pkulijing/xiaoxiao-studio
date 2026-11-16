# 提交前审查

按 `/review-loop` 重档覆盖①契约与装配、②缺陷扫描、③项目规范、④历史上下文、⑤并发/状态/生命周期。独立orchestrator与①–④使用配置中的 `gpt-6.1-sol` / medium，⑤使用 `gpt-6-astra` / medium，均独立context。只读由委派指令约束，不声称工具强制只读。并发槽位不足时分批，五个角度均已完成。

默认命令沙箱初始化返回 `bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted`，首次根自证未执行成功；按实际权限使用只读升级调用后自证成功并完成原编队，没有降级或跳过角度。

## 首轮

发现1条高置信正确性问题（99/100）：图片Agent异常/取消时跳过usage回调；普通流虽然有finally，控制器仍在取消检查之后处理统计，导致打断后漏记已发请求。正常工具调用2次可记录2条，第二次超长回复的异常对照只有1条。

先新增3个回归用例并运行，均失败：Agent generator.close()未记录缺失usage、语音epoch取消后未持久化usage、数字人interrupt后未持久化usage。

修复后每次Agent请求在finally报告一次统计；控制器按原轮次ID在输出取消门禁之前保存usage，不恢复迟到文字、声音或视频。数字人选择历史时同时在锁内重新读取当前作业，避免保存旧快照。受影响116个测试通过。

## 复审

五角度复审全部clean。独立探针对照确认正常、取消、generator.close路径均每次请求一条记录，未发现新增高置信正确性问题。

最终后端1168 passed、1 skipped：跳过项为既有工作流没有CLIPLoader的适用性检查。前端204测试通过；前后端lint、TypeScript检查与生产构建通过。真实接口及网站验证分别保留于本轮assets，完整结果见SUMMARY。

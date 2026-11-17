# 独立审查记录

## 编队与验证基线

使用 `/review-loop` 重档：独立 orchestrator，四个 `code-reviewer` 分别审契约、缺陷、规范、历史，一个 `code-reviewer-deep` 审并发与生命周期。按现有配置，orchestrator／普通 reviewer 为 `gpt-6.1-sol` medium，deep 为 `gpt-6-astra` medium，全部独立 context；只读由任务书约束。

初次默认 sandbox 命令遇到 `bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted`，未执行审查。改用已验证可执行的 `require_escalated` 只读命令后，成功核对工作树并完成原编队五角度审查，模型、思考档及独立 context 未降级。

运行基线：后端全量 1356 passed、1 skipped；前端全量 240 passed，lint、类型与构建通过。随后新增非法来源类型守卫及六类边界用例，来源与语音接口受影响子集 19 passed。

## 第一轮

- 契约、缺陷、规范、Git 历史：clean。
- 并发／生命周期：`frontend/src/ResultNaming.tsx`，置信 100。补名请求尚未完成时，同来源的资源 revision 更新会取消旧请求；旧 finally 因 controller 已更换不再清 busy，而新 effect 只在来源变化时清 busy，导致按钮持续禁用。
- 已采纳；按 TDD 补充同来源 revision 更新取消补名请求的用例，再修复对应请求状态清理。新增用例在未修实现上实际失败，修复后相关 23 个前端用例通过。

## 修复后复审

- 修复：每次请求 controller 生命周期重建均结束旧 busy 状态，来源专属数据仍只在来源变化时清理，保留旧成功／失败／finally 的 controller 与版本守卫。
- 修复后前端全量 241 passed；后端来源与语音边界 19 passed，Ruff、Biome、TypeScript、生产构建通过。
- 同一重档五角度重新执行聚焦复审，全部 clean。原 deep reviewer 的真实 React 只读探针确认刷新后按钮恢复，旧响应不能覆盖状态或清除新请求的 busy；来源类型守卫及 context 复原也已核对。
- 结论：review clean，无高置信正确性遗留；无编队降级。

## 正式验收补充：文件读取串行化

正式页面并行加载资源时，既有下载端点在第二次读取文件名称处偶发 `sqlite3.InterfaceError: bad parameter or other API misuse`；部分真实存在的媒体也曾偶发返回 404。核对旧基线确认该裸查询原已存在。为完成网站预览验收，将 `_file` 的查询、取行和字典转换纳入既有 RLock，不改变路径、媒体或响应契约。

新增真实下载接口用例，显式把共享连接要求串行读取设为输入约束，未修实现因名称读取未持锁实际失败；修复后相关 68 项测试通过，全量后端 1363 passed、1 skipped。修复前 48 次并发 Range／资产查询采样全部成功，说明生产异常是偶发问题，未将该采样冒称为确定性复现。

独立重档五角度再次审查这一小范围补丁，全部 clean；核对 RLock 重入、异常释放及端点二次元数据读取。原模型、medium 和独立 context 保持不变，只读由任务书约束。

# 提交前审查

## 第一轮

- 按 `/review-loop` 重档执行：一个独立 context orchestrator，四个普通 reviewer 分别覆盖契约与装配、缺陷定向扫描、项目规范合规、Git 历史上下文；一个 deep reviewer 覆盖并发、状态机与资源生命周期。槽位限制时分批运行，没有减少角度。
- Codex 配置读取自 `~/.coding-agent/agents/codex-review.toml`：orchestrator 与普通 reviewer 使用 `gpt-6.1-sol`、`medium`；deep reviewer 使用 `gpt-6-astra`、`medium`。子 agent 不继承开发对话，固定工作树根；只读由任务书约束，未宣称工具强制只读。
- 首次根目录自证因普通 shell 沙箱报 `bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted` 未执行；明确报告五角度均未审后，使用实际获准的 `require_escalated` 重试成功，再执行完整编队。未降低模型、思考档或独立 context 要求。
- 增补聊天声音参考、通话角色图和短录音接入后，各角度覆盖最终完整差异；契约、缺陷、规范角度分别独立补审。
- 运行验证：31 个测试文件、255 条测试通过，lint／typecheck／build 与 Ruff 通过；真实主站 API 的 75 秒限速上传、取消重传和 6 笔多媒体页面上传均成功，开发用途来源正确。
- 最终结果：**clean**。五个角度均已独立完成最终全部差异审查，未发现置信度 ≥80 的新增 correctness 问题，无遗留 finding。

## 文档收尾

- 用户确认开发树归属后，仅更新开发树及本轮交付状态；依 `/review-loop` Step 2 的用户文档规则跳过独立编队，不涉及业务代码或规则变更。
- 检查 45 条索引无重复、各轮图表节点唯一、第 47 轮 Epic 与索引一致；`git diff --check`、前端 lint 和 Ruff 通过。

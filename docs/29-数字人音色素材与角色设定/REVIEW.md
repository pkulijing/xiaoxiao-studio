# 提交前审查

## 第一轮

重档，独立orchestrator按①契约与装配、②缺陷扫描、③项目规范、④历史上下文、⑤并发生命周期分批起五名独立reviewer。普通与orchestrator为 `gpt-6.1-sol / medium`，⑤为 `gpt-6-astra / medium`，均无主会话历史；只读由任务书约束，非工具强制。

五个角度均clean，无置信≥80的correctness finding。运行验证：后端986通过/1既有跳过，前端162通过，真实参考音克隆与两轮网站角色对话通过。

首轮后补充素材失效与ASR不持大锁的5项回归、解码达到容量时拒绝不完整产物的断言，以及历史中可选声音表达补充的展示；修正ruff导入排序。复审结果随后记录。

## 第二轮

沿用相同重档、配置和五角度独立context，重点复审首轮后新增测试、可选表达补充展示与交付文档。①②③④⑤全部clean，无置信≥80的correctness finding。最新受影响30项及前端8项通过，ruff全库与改动format-check、Biome、typecheck/build通过。两轮无自动修复遗留或能力降级。

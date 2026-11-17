# 提交前独立审查

采用 `/review-loop` 重档：orchestrator 与四位普通 reviewer 使用配置指定的 gpt-6.1-sol / medium，并发与生命周期角度使用 gpt-6-astra / medium。全部独立context，受四并发槽限制分批完成五角度；只读由任务书约束，不宣称工具强制只读。

## 第一轮

契约、缺陷两角度发现两条高置信问题，合规、历史、并发角度无额外finding：

1. `music_comparison.py` 分析匹配音频和频谱登记未显式继承所属任务origin，development任务在普通请求分析时会进入user素材。补user/development参数化真实分析测试：原development分支失败，修复为显式`service.origins.job_origin(job_id)`后两分支通过。已知正确对照为普通输出登记的同一继承方式。
2. `verify_music_comparison.mjs` 新context未启用development就能提交验收生成。补真实脚本+隔离浏览器桩集成测试，修复为设置sessionStorage、刷新、确认开发模式后再操作。脚本副本变异为user时保护测试失败，正确development对照通过；不实际创建GPU任务。

另外补齐已计划的普通音乐结果实际时长显示，将请求时长文案改为最长。App用28.75秒输出期望28.8秒显示，先红后绿。

## 第二轮

针对上述修复、测试、时长展示及接壤代码，五个新的独立reviewer context复审，五角度全部clean，无置信度≥80的新增问题。无降级、无未收敛遗留。

## 运行验证

- 后端全量1398通过、1项跳过；前端全量250通过；Ruff、Biome、TypeScript与build通过。
- 两访客浏览器隔离评分、原12评分保持、刷新恢复、媒体播放、Range下载、撤销邀请和手机布局通过。
- 实际数据库副本导入演练保持原记录，12任务/38素材/48引用/12评分完整且幂等。
- 邀请权限保护在隔离源码副本变异开放管理汇总：真实访客GET应401变成200，断言失败；逐字节恢复后通过。未变异生产源码。另一个错误开放普通jobs的探针仍被cookie路径限制挡住，不以该探针作为权限测试有效性证据。

正式主线同步、真实数据切换与网站生成的后续验证见SUMMARY与assets。

## 主线同步与最终交付

rebase保留第47轮上传功能，两个文本冲突只做双方已有结构的机械组合；range-diff核对无音乐逻辑改变，上传样式完整保留。最终前端264通过、lint/typecheck/build通过，后端1398通过1跳过。正式网站两模型生成、Prompt采用撤销、受限邀请与撤销、原评分和媒体核对通过。收尾提交仅用户文档与验收资产，按review-loop Step 2的纯用户文档判定跳过新编队，无规则或配置改动。

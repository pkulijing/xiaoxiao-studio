# 独立审查

## 第一轮 · 重档

使用review-orchestrator与4个普通角度、1个并发深审角度，各独立context；普通gpt-6.1-sol medium，深审gpt-6-astra medium。只读由任务书约束，未宣称工具强制只读。

| 问题 | 证据与修复 |
| --- | --- |
| 预校验误拒绝原有声音默认值 | 持续口播的voice_mode=None无需验证；数字人参考音模式沿用reference_id推断并兼容instruct=None。新增两个真实控制器入口夹具回归。 |
| 无效基础参数先释放了热模型 | aspect/seed/fast三项红态均证实worker已关闭但任务未受理；提前校验，长视频复用原validate。修复后无效请求不关闭worker。 |
| 冷恢复提前发送旧ready | 阻塞新runner.prepare时原实现发送ready、实际new.ready=False；恢复时重置model_phase=preparing，回归改为只发送preparing。真实网站也已复验冷准备等待。 |

5条新增测试先红，修复后通过。补充服务重启中断旧轮/取消旧图片、不自动重发，删除素材/清理作业/60轮限制及恢复鉴权/HTTP释放CSRF边界。

修复后后端1117 passed、1 skipped；前端183 passed，ruff及前端lint/typecheck/build通过。第二轮已完成5角度，原三项已消除；发现长视频历史聚合prompt超过8000字时，新增统一校验误拒绝resume/redo。已先补3段×2000字的正确对照与5段×2000字两种操作回归；5段两红、3段两绿。仅为long_video跳过汇总prompt检查，保留原逐段validate。修复后四分支全绿，受影响后端51 passed、ruff通过。末项独立重档核验五个角度全部clean，无置信分≥80的新增问题。TestClient的end测试在退出context前等待服务端stop事件，保留worker退出和runner.closed断言；最终后端1121 passed、1 skipped，ruff通过。review clean。

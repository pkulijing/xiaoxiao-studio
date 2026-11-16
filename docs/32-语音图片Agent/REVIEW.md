# 独立审查

## 首轮

按`/review-loop`重档，在独立context中由orchestrator汇总①契约装配、②缺陷扫描、③规范、④历史、⑤并发/生命周期五个角度。模型与effort取共享配置：orchestrator和普通reviewer为gpt-6.1-sol/medium，深审为gpt-6-astra/medium；槽位不足分批执行，角度未减少。

首次根目录自证遇到实际沙箱错误`bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted`，未记作通过。显式使用已验证可用的require_escalated只读入口重新自证后完成全部角度。首轮返回clean，无置信度≥80的新增correctness finding。

只读由任务书约束，不宣称工具强制只读；review没有修改文件、调用GPU或加载模型。独立context不保证消除同模型盲区。

## 限定增量复审

真实网页观察到模型口头暗示未来自动补图，补充“没有自动排队、只回答最新问题”两句指令，并先跑对应测试红态，再实现。最终相关45项通过；真实DeepSeek模拟忙碌状态回归要求用户稍后重新请求。

相同重档五角度限定复审仅核对上述提示与新增测试，返回clean。没有降低角度或模型配置；没有遗留高置信finding。

## 验证边界

完整后端1060通过、1项既有条件跳过，完整前端177通过；此全量早于最后一条提示约束测试。最终代码以受影响45项回归、前端类型/构建和提交前lint为准。真实网站主流程见SUMMARY和assets/verification.json，不把mock或静态检查作为GPU效果证据。

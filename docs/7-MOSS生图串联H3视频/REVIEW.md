# 提交前审查

采用 `/review-loop` 默认三角度，独立 context 审查本轮新增构造器、界面/API 图、测试、模型路径配置及说明文档。

| 审查者 | 角度 | 实际配置 | 结果 |
| --- | --- | --- | --- |
| round7_angle1 | ①契约与装配 | gpt-6.1-sol / medium / fork_turns=none | clean |
| round7_angle2 | ②缺陷定向扫描 | gpt-6.1-sol / medium / fork_turns=none | clean |
| round7_angle3 | ③项目规范合规 | gpt-6.1-sol / medium / fork_turns=none | clean |

无置信度不低于80的新增 correctness finding，无降级。受并发槽位限制分批执行；只读由委派任务书约束。

补查 README、使用说明与实际界面提交图、首段 history：first_frame 连线、独立 seed、尺寸、采样参数、56帧/24fps 和输出路径一致，clean。

运行验证：新增结构、缓存隔离、界面/API一致性与既有H3测试合计32项通过；全仓ruff check通过，新增Python文件格式检查通过。实际ComfyUI界面已运行首段成功，首帧SSIM为0.901512，略高于预设0.9阈值。采样与性能证据见SUMMARY及assets。

## 自动尺寸对齐

用户要求宽高分别取最近32倍数。对新增计算节点、Lanczos缩放、H3尺寸来源和原图保存路径再次运行①②③独立审查：三名reviewer均为gpt-6.1-sol / medium / fork_turns=none，全部clean，无降级。

先改契约与边界测试，旧实现14项失败；实现后相关测试49项通过。覆盖横竖图、已对齐、向下取整、平手向上和最小32。原生“scale to multiple”会向下取整并裁切，故使用计算节点与普通ImageScale实现用户指定语义。

实际界面运行中性720×1280首图、5帧20步回归成功，输出视频736×1280；服务接收的动态计算输入、ImageScale参数及H3连线已复核，ffprobe再次确认输出尺寸。全仓ruff与新增修改文件格式检查通过。

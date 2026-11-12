# 对口型保留输入画幅 · 审查记录

## 验证

- 尺寸几何测试首次因实现缺失而红；横竖屏真实 ffmpeg 与主站预期尺寸用例在旧实现上 5 failed，再实现通过。
- 更高显存门槛与 worker 连续尺寸切换/异常恢复在旧实现上 2 failed，再实现通过。
- 后端全量 797 passed、1 个既有 skip；后补 EXIF 实际旋转用例后，受影响 runner 23 passed。
- 前端 131 passed，lint、typecheck 与 build 通过；ruff check 与格式检查通过。
- 原生尺寸六次对照与完整隔离主站横/竖/方形真实生成、播放、下载通过，证据见 assets/ 下 JSON 与 JPEG。

## 独立审查

按 `/review-loop` 重档，由独立 orchestrator 分批委派五角度。普通 reviewer 为 `gpt-6.1-sol/medium`，生命周期专项为 `gpt-6-astra/medium`，各自独立 context；只读由任务书约束。①契约与装配、②缺陷定向、③规范合规、④历史上下文、⑤并发与生命周期均 clean；新增 EXIF 测试、注释和验证文档增量已补核。无置信度 ≥80 的 finding，review clean ✅。

## 生产发布验收

`8e04d52` 快进合入主分支后重新发布。主站实际横屏 1024×576、竖屏 576×1024、方形 512×512 生成与下载均通过，使用新生成虚构人物，未读取或使用用户图片。视频真实宽高、H.264/AAC 及原声时长已通过独立 ffprobe 检查。主站恢复 HTTP 200，验证后模型释放，8190 继续 masked、8191 QA 已退出。

发布记录、最终状态和 JSON 证据为用户文档增量，无新的运行时修改，按 review-loop 纯文档分支核对后提交。

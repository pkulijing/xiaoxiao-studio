# 提交前审查

## 范围与编队

基线 `a5ad6afca4fa980f656a86ab0443d64ee3ae560f`，根固定为 `/home/jing/Developer/minimax/.worktrees/round15-video-head-web`。对象为全部修改及新文件、调用点和相邻代码，未扩大到无关代码。按 `/review-loop` 重档：独立 orchestrator（gpt-6.1-sol / medium），4 个普通 reviewer（同模型/档位）覆盖①契约②缺陷③规范④历史，deep reviewer（gpt-6-astra / medium）覆盖⑤并发和资源生命周期；槽位不足分批，全部角度完成后汇总。只读由任务书约束，不宣称工具结构性强制。

## 第一轮修复

1. **手机旋转矩阵**：inspect 只读取编码尺寸，ffmpeg 自动旋转后内容会被放进错误方向的画布。补 90/270/180 度真实 MP4 用例，使用 ffmpeg 实际支持的 `-display_rotation` 生成矩阵；旧实现 90/270 红、180 控制组绿。读取 Display Matrix / rotate 后按显示宽高计算画布，全部转绿。
2. **锁内预处理**：submit 持服务锁运行转码，认证中间件同步等同一锁会阻塞事件循环。新增受控并发红态：prepare 阻塞时 session/get_job 无法及时返回。改为短锁持久化任务、引用与 sending，锁外 prepare/build，短锁合并最新 hidden / 延迟删除状态；refresh 不把尚未发送的本地准备任务当失联，finally 回收 sending。并发测试转绿，重复 ID、处理中移除、刷新和单次入队均覆盖。

## 第二轮修复

- 原两项复审通过。新增同类媒体边界：非方形像素 SAR 被 setsar=1 丢弃，合法 MP4 人物比例失真。
- SAR2:1 / 1:2 和 rotation0 / 90 共四组真实 MP4 用例在旧实现均红。inspect 先换算显示像素宽度再处理旋转；prepare 根据显示尺寸显式缩放内容、设 square pixels 再补边。除容器宽高外，解码白色画面检查有效内容边界，防止只改画布导致假绿；全部转绿，SAR1 和旋转对照保持通过。

## 最终收窄核验

按既定五角度检查上述 finding 是否消除、修复是否引入回归，独立编队返回 clean，无置信度 ≥80 遗留项。两轮自动修复后收敛，无模型/档位/角度降级，无未修遗留。

## 运行验证

- 最终全量 pytest：547 passed，1 skipped。skip 为原有工作流不含 CLIPLoader 的不适用参数化项；新增用例没有跳过。上游 TestClient 弃用提示一条，未改无关依赖。
- Vitest：77 passed；Biome、TypeScript、Vite build 通过。
- Ruff 全树与本轮 Python format 检查通过。
- 两次网站真实 GPU 提交完成，采样节点均未缓存，56 帧 / 24 fps / 1024×576 / AAC，耗时 78.439 / 82.998 秒；第二次复用同一对输入 ID，没有新增上传副本，网页实际播放和下载通过。两次预处理回收标记均为 true。
- SAR 修复后相关媒体/服务集成 38 passed，再运行最终全量；对本次验收的 SAR1、1024×576 素材，缩放内容尺寸保持相同，未重复进行无新增关注点的 GPU 采样。

Git LFS 和最终提交门禁结果以提交实际执行结果为准；没有关闭或绕过检查。

## 合入与上线记录

后续增量仅包含经用户确认的开发树归属、部署记录、截图与用户说明，按 `/review-loop` Step 2 的纯用户文档条件跳过代码编队。没有改动运行时代码、配置或检查规则。主目录部署前再次通过完整后端回归、Ruff 和生产构建；原数据逐行与媒体 stat 核对通过。

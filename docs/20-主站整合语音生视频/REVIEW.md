# 主站整合语音生视频 · 审查

## 首轮重档独立审查

按 `/review-loop` 由独立 orchestrator 分批委派五角度 reviewer；普通角色 `gpt-6.1-sol/medium`，并发生命周期专项 `gpt-6-astra/medium`。独立 context 保留；只读由任务书约束，不宣称工具强制只读。

①②③⑤ clean。④ git 历史角度发现新图片上传仅认后缀，回归了既有 Android 相册无后缀图片兼容；置信 100。复核既有主站上传及 `f91f4b2` 历史后，补上三种 MIME 的无后缀图片测试，未修实现下 3 failed。实现沿用主站 MIME 与后缀判定、HEIC 拒绝、短上传名以及不预读图片 File.size 的方式。

真实手机页面发现原生音频控件横向溢出，已修复为新组件窄屏单列与音频宽度约束；390px 浏览器复核无横向溢出。该增量已包含在首轮补审。

## 运行验证

- 后端全量 702 passed、1 个既有 skip；ruff check 与受影响文件格式检查通过。
- 首轮前端全量 128 passed；Android 修复后新增 3 个用例，前端全量 131 passed，lint、typecheck、build 均通过。
- 隔离主站实例真实上传与生成 3.9 秒语音，得到 512×512 视频；刷新恢复、实际播放与下载通过。
- 运行中向隔离主站发送 SIGTERM，约 0.30 秒退出，worker 无残留，中断任务落为 failed。
- 证据见 `assets/verification.json`。

## 复审

五角度复审全部 clean。原 Android 上传 finding 已消除，未发现修复引入的新 correctness 问题；新增文档、验证证据及待发布状态一致。review clean ✅。

## 主分支发布验收

用户确认保留开发期间合入的第 8 轮存储迁移与第 20 轮。rebase 仅在 DEVTREE 轮次链与归属列表发生冲突，按确认方案保留双方，索引共 19 轮；业务代码没有冲突。快进合入 master 的实现提交为 `0bb35b2`。

主目录服务重新构建前端并重启后，生产 API 实际上传、生成、下载和释放成功；3.9 秒语音约 45.32 秒完成，视频 512×512、下载 390522 字节。浏览器刷新后播放 readyState=4、播放时间推进；实际 CSS 视口 360px/390px 均无横向溢出。生产证据见 `assets/deployment.json`。

主站 8189 与原 Tailscale 地址 HTTP 200；8190 独立服务已停止，并通过用户级 systemd 持久 mask，未再监听。ComfyUI 保持后台运行。发布后的文档与验收 JSON 变更属于用户文档，无新的运行时改动，按 review-loop 琐碎文档分支核对后提交。

# 审查与验证

## 独立编队

基线 `e63e975`。按 /review-loop 重档，独立 orchestrator 与①契约、②缺陷、③规范、④历史、⑤并发/生命周期五个 reviewer 分批执行。模型及 medium 档固定取共享 codex-review.toml：普通与 orchestrator 为 gpt-6.1-sol，专项为 gpt-6-astra。只读由任务书约束，不宣称工具强制或消除同模型盲区。工具沙箱初始化失败的只读命令按权限规则在沙箱外重试，未降级为自审。

## 第一轮与修复

①②发现同一问题，置信 99：H3 收尾的 CalledProcessError / TimeoutExpired 外泄会终止主站后台轮询，使作业留在活动状态。③④⑤未发现其他高置信问题。

修复将原始视频探测、格式校验与编码失败归一为 ValueError，主站收集边界另防御 SubprocessError，错误转为失败并清理内部文件。参数化测试先复现红态，再确认任务 failed、准备文件回收且下一任务可正常提交。

原生释放协议由本机 ComfyUI server.py 的 /free 路由和真实调用核实：成功为 HTTP 200 空正文。MobileGateway 只为 POST /free 的此种响应兼容，其余端点保持严格 JSON；独立沙盘先红后绿。修复后隔离站释放接口实际返回 200，GPU worker 已退出。

## 第二轮

五个角度复审全部 clean，覆盖实现、CLI 复用、前端选择与历史、API 和 verify_site.py 实测入口。

## 自动验证

- 后端完整测试：833 passed、1 skipped。跳过为既有工作流没有 CLIPLoader 的条件用例，不是本轮 GPU 功能跳过。
- 前端：134 项通过；Biome lint、TypeScript typecheck、Vite build 通过。H3 草稿恢复及历史模型标记已在主入口组件测试中覆盖。
- ruff 全仓通过；媒体 fixture 使用真实 ffmpeg / ffprobe，覆盖 B 帧裁尾、对齐补边、错误及超时；CPU 测试不冒充真实模型生成。
- 隔离站 8191 已实际上传虚构人物及合成语音，完成两模型生成、下载和 ffprobe / 原音相关性核对。另在 H3 真正 running 时停止并重启隔离主站，同一作业 ID 继续完成并下载，没有重复提交。

## 浏览器与上线验收

内置 cua.getBrowser / createBrowserTab / listBrowsers 实测均无可用浏览器。采用本机已缓存的 Playwright 与 Chromium，无安装新软件。生产主站从真实登录入口进入视频页，完成模型选择、图音上传、切换保留输入、SoulX / H3 分别提交、播放时间推进及下载。SoulX 浏览器任务 `39de86bb-5474-4bbd-994a-121a88ac8a76`，H3 浏览器任务 `649e6571-ba4c-4fcd-bbcc-d3f6afb427c0`。390px 视口 document scrollWidth 为 390，无横向溢出，H3 验收会话无 pageerror。

首个顺序验收脚本未在第二次生成前重新选择人物图片；既有主站成功提交会清空该输入，因此第二次按钮没有发请求，等待超时。随后新会话重新上传并用精确作业 ID 定位 H3 结果，完成剩余流程。没有为测试失败重复提交未知任务，也未将脚本超时当作生成失败。SoulX 下载通过 SHA256 与其准确作业输出核对。

生产 API 竖屏验收、浏览器方形验收与运行资源状态见 [部署验收](部署验收.md)。本轮最终仅补交付文档与证据，按 /review-loop Step 2 纯用户文档跳过编队；原实现已完成五角度复审。

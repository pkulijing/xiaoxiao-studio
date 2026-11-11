# 提交前审查

## 首轮

按 `/review-loop` 重档进行独立审查，覆盖契约装配、缺陷扫描、项目规范、历史上下文、并发与资源生命周期五个角度。orchestrator 和普通 reviewer 使用配置中的 gpt-6.1-sol / medium，deep reviewer 使用 gpt-6-astra / medium，独立 context；只读由任务书约束。因并发槽位限制分批完成，未减少角度。

发现并修复两项高置信问题：

1. 仓库外启动页面时，Gradio 默认文件许可范围不含工作树输出，导致已生成视频无法返回。用同一有效文件和真实 Gradio `_check_allowed` 先复现 `InvalidPathError`，再将许可限定为输出根目录；`assets/verify_ui_paths.py` 复测通过。
2. 页面生成中退出时，独立进程组中的推理可能残留。统一纳管推理、ffmpeg、ffprobe 子进程，互斥保护进程注册与关闭，页面退出回收进程组并阻止新进程。真实父/孙进程测试先红后绿，同时覆盖忽略 SIGTERM、3 秒后 SIGKILL 的路径。

## 修复后验证

- Python 全量：673 passed、1 个既有 skip；13 个受影响入口测试通过。
- ruff 全项目检查通过，新增 Python 格式检查通过，两个 shell 入口语法检查通过，`git diff --check` 通过。
- 实际从 `/tmp` 启动独立页面，上传人物图片及中文音频，完整推理、返回并下载视频成功。再次推理时发送 SIGINT，页面 5.37 秒退出，记录中的推理 PID 全部停止。见 `assets/ui-lifecycle.json` 与日志。
- 模型准备脚本重复执行，11 个模型校验并跳过，环境依赖检查通过；无脸输入实测明确失败。

## 复审

按同一五角度编队完成复审，结论 clean：两条原 finding 已消除，未发现置信分 ≥80 的新增 correctness 问题。未合入主分支，不清理本轮工作树。

本轮资产目录新增局部 `.gitattributes`，将 PNG/WAV/MP4 按现有机制纳入 Git LFS，原文件和校验值保持。收尾五角度复审仍为 clean；实际提交钩子的 ruff、格式、空白、EOF、TOML、大文件检查全部通过。

## SoulX 替换复核

采用相同五角度重档编队，独立 context、固定模型与思考档；只读由任务书约束。首次复核确认两个并发/生命周期问题：

1. `_drop_worker()` 关闭有缓冲 stdin 时再次 flush，EPIPE 会中断清理并阻止尚未接收任务时的重启。测试先复现 BrokenPipeError，再令流关闭的 OSError 不遮蔽清理流程。
2. stdout 已注册到 epoll 后被另一线程关闭，随后 select 可能等满整个任务时限。测试先复现关闭后仍等待，再使用最多 0.1 秒分段等待并检查关闭状态。

显存不足的真机 OOM 另促成资源就绪检查：显存足够不接触 ComfyUI；不足时只对有效空队列调用原生卸载缓存，繁忙/排队/无效状态/请求失败/超时均明确失败。测试显式注入空闲显存、队列、时钟与等待，不继承真实机器状态。真机从空闲 ComfyUI 约 20.45GiB 缓存成功卸载后，页面首次和重复生成均通过。

修复后全量 689 passed、1 个既有 skip；入口及资源就绪 29 passed。真实父进程 SIGTERM 退出 5.27 秒，worker 无残留。nvidia-smi 独立采样核实总显存：峰值约 11GiB，CPU offload 待机约 0.55GiB；张量计数约 13MiB 不是进程总显存。

第二轮五角度全部完成，结论 clean；两个原 finding 已消除，无置信分 ≥80 的新增问题。全项目 ruff、8 个本轮 Python 文件格式、两个 shell 入口语法和 diff 空白检查均通过。工作树未安装前端 node_modules，直接 npm lint 报 biome 不存在；使用主 checkout 已安装的同项目 Biome 对本工作树 frontend 检查，34 个文件通过，无修改。

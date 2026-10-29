# MOSS 本地复杂指令遵循对照计划

状态：用户已确认直接升级现有 ComfyUI，复用现有 venv，可停止当前实例；不建立第二份环境。部署、九张正式生成、原图验收和脚本验证已完成。

## 已核实资源（2026-10-29）

- RTX 4090，24564 MiB；驱动 595.99.02，驱动报告 CUDA 13.2。沙箱内 NVML 不可用，沙箱外只读检查正常。
- 基线 GPU 总占用 21971 MiB，约剩 2593 MiB；既有 ComfyUI PID 3265327 占 20598 MiB。
- RAM 62 GiB，约可用 12 GiB；swap 2 GiB 已用约 1.8 GiB。既有 ComfyUI RSS 约 30.7 GiB。
- 项目所在盘剩余约 85 GiB。模型目录约 114 GiB，不删除现有权重。
- 现有 ComfyUI 0.30.0，源码 9a9fdb10ed144ce760d9682cb247526ea23cc525；Python 3.12.13、torch 2.13.0+cu130、transformers 5.14.1。源码搜索未发现 MOSS 原生实现。当前上游 sd.py 已包含 MOSS_IMAGE 和 Qwen3.5-9B 分支。
- 原服务使用 round5-face-head-swap 的配置；停止前 API 队列为空，已按用户授权停止。原配置和工作流文件保留。
- Z-Image 已有主干 z_image_turbo_int8_convrot.safetensors（6201001296 字节）、qwen_3_4b_fp8_mixed.safetensors（5631994051 字节）、ae.safetensors（335304388 字节）。已有 UI 模板为 8 步、CFG 1、res_multistep/simple、AuraFlow shift 3；是否在本轮完整提示词下正常运行仍待实测。
- 本仓无 origin，远端对齐无法进行；按本地 docs、分支及 worktree 编号并集确定第 6 轮。主树两份未跟踪工作流不触碰。

工作树：`/home/jing/Developer/minimax/.worktrees/round6-moss-image-check`；分支 `round6-moss-image-check`。

## 官方依据与下载预算

已读取：

- https://github.com/OpenMOSS/MOSS-Image
- https://huggingface.co/OpenMOSS-Team/MOSS-Image-SFT
- https://huggingface.co/Comfy-Org/MOSS-Image
- https://github.com/Comfy-Org/workflow_templates/blob/main/templates/image_moss_image_t2i.json
- https://github.com/Comfy-Org/workflow_templates/blob/main/templates/image_moss_image_t2i_bboxes.json
- https://github.com/OpenMOSS/MOSS-Image/blob/main/USERGUIDE_ZH.md

Comfy-Org 权重仓查询版本：`530a4c94f92c35ef6818b1b035a983fe9dcf5f54`。下载时固定该版本并核对 LFS SHA256；树与模板快照保存在 assets/。

| 文件（仓内相对路径） | 字节 | 十进制 GB |
| --- | ---: | ---: |
| diffusion_models/moss_image_sft_int8_convrot.safetensors | 5413698958 | 5.414 |
| text_encoders/qwen3.5_9b_int8_convrot.safetensors | 9748121532 | 9.748 |
| vae/flux2-vae_small.safetensors | 249521340 | 0.250 |
| 合计 | 15411341830 | 15.411 |

权重共约 14.35 GiB。复用现有源码与 venv，仅增量更新必要依赖；不创建第二份 ComfyUI。图片日志预留 2 GiB。依赖解析先 dry-run，连同权重下载若超过 25GB 或空间不足则先确认。

## 实施步骤

1. 用户确认后，核验当前原生代码对所选 INT8 文本编码器的量化路径；固定升级后的 ComfyUI commit，在主 checkout 的 third_party/ComfyUI 原地更新源码与 venv。升级前保存旧 commit、依赖清单和本地修改；用 uv 管理增量依赖。对照测试禁用 custom nodes，使用独立 user/output 路径和原生 extra_model_paths.yaml 引用已有 Z-Image 与新增 MOSS 权重，不复制旧模型。
2. 重新检查原服务队列。仅空闲时停止旧 ComfyUI 进程释放缓存，升级后重启；测试串行运行。不删除队列与工作流文件。
3. 从原生模板生成可导入 UI 工作流及实际 API 图，关闭 TextGenerate/prompt enhancer，避免改写用户要求。主模型与 VAE 按模板；将 GPTQ 编码器替换为用户指定且官方仓提供的 INT8 ConvRot 编码器。
4. 当前两个 Comfy-Org 原生模板均为 25 步、CFG 2.5、er_sde/simple、denoise 1，两组统一沿用自然语言模板 SLG=false，直接主模型接采样器；bbox 专用模板的外层默认 SLG=true，但本实验仅把 Layout JSON 送入同一自然语言图以控制变量。核对并保存最终 API 图、正负提示词与生效参数，不把 Python/旧插件推荐的 50 步 Euler、CFG 3、shift 5 混入原生模板。A/B 采样配置保持一致；除 Layout 内容外不改变条件。
5. A 原样使用 PROMPT.md 中完整提示词。B 以该完整文本作 summary.caption，items 显式定位两名成人、木桌、杯子、书、三个苹果区域、黑猫、白色招牌、纸条；text 字段保留准确中文及纸条换行。使用 yxyx、abs_centralized，1024 画布坐标范围 -512～512。不得加风格词或删除原要求。
6. 每组依次运行 seed 42、123、2026，1024×1024、batch 1。C 使用已有 Z-Image 工作流参数；保留其蒸馏模型身份并在报告说明。所有成功与失败都保留，意外中断不静默重跑覆盖。
7. OOM 时先保存日志与失败配置，然后每次只调整一项：CPU 文本编码器/原生 lowvram 卸载、VAE CPU、分块解码。先核对原生参数实际支持。记录影响，不降低尺寸或删提示要求。关键方案不成立则按项目规则报告选项，等用户决定。
8. 用原图逐张验收八项，每项通过/失败/无法判断，文字单独逐字核对，OCR 可选；美观另列主观观察，不计入指令得分。统计各组通过项数与严格整图通过数，3 seed 仅作描述性对照，不推断统计显著性。
9. 保存 SUMMARY.md 与对照报告，汇总是否稳定、是否频繁卸载、A/B 改善、相对 Z-Image 改善类别与成本、日常保留建议。代码提交前按 commit/review-loop skill 执行独立 review。

## 性能测量

- 升级后的服务启动到就绪记初始化耗时；首次模型加载取节点事件/日志，首次提交到图片落盘记首张总耗时；同模型后续 seed 记热运行。文本随组变化导致的重新编码单独注明。
- 采样耗时取采样节点事件或服务日志；拿不到时写不可获得，不以总耗时冒充采样耗时。不得把多模型切换后的首张称为纯热运行。
- 以约 0.2 秒间隔采样 nvidia-smi GPU memory.used；服务进程用 /proc 的 RSS/HWM统计（未单独采集其GPU进程显存），报告全卡观察峰值、基线及其他进程干扰。采样峰值可能低估瞬时峰值。
- 同期读取 /proc/meminfo 的 MemAvailable、SwapFree，以及服务 /proc/PID/status 的 VmRSS/VmHWM。区分系统总占用与进程 RSS；共享页及缓存口径限制在报告说明。
- 记录原生 offload 日志/CPU加载节点与模型切换次数；不能把文件大小或 torch allocated 当成全卡显存。

## 脚本测试契约

如实现自动化脚本，先测：完整提示词含准确两行文字；三组 seed、分辨率、batch 不漂移；Layout 所有 bbox 坐标有效且覆盖要求；失败 API 响应不能报成功；性能事件缺失明确为空。网络、时钟、环境路径由测试显式注入，不在单测中真实请求 GPU/网络。

## 已确认的部署取舍

用户选择直接升级现有 ComfyUI 以节省磁盘，接受已有工作流可能暂时不兼容并在需要时修复；允许停止旧实例。权重预算 15.41 GB，下载前继续检查增量依赖与剩余空间。

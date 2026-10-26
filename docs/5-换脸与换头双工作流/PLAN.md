# 实现计划：换脸与换头双工作流

## 一、范围与交付

| 入口 | 用途 | 输入顺序 | 计划文件 |
| --- | --- | --- | --- |
| ReActor 换脸 | 替换面部身份，尽量保留图一身体、动作和发型 | 图一接 input_image，图二接 source_image | configs/workflows/reactor_face_swap.json |
| Qwen BFS 换头 | 迁移图二整个头部及头发 | image1 为身体底图，image2 为头部参考 | configs/workflows/qwen_bfs_head_swap.json |

两套均使用 UI 格式、中文节点标题与使用说明，输出有独立文件前缀。准备脚本负责必要的版本固定、
下载完整性和依赖检查；不替上游重造模型推理逻辑。更新 README，收尾提供 SUMMARY 与实测记录。

## 二、计划前已核实的事实

- 主工作树干净，master 为 `50c671b`，文档编号占用 0–4，仅有一个工作树，无本地或远端第五轮分支。
  `git fetch origin` 因 FETCH_HEAD 只读失败，随后 `git remote -v` 确认仓库没有远端配置；本轮按本地信息编号为 5。
- 新工作树为 `/home/jing/Developer/minimax/.worktrees/round5-face-head-swap`，分支 `round5-face-head-swap`。
- 现有 ComfyUI 的 custom_nodes 中无 ReActor。通过其独立 Python 环境的包元数据查询确认：
  torch 2.13.0、numpy 2.5.1；onnxruntime、onnx、opencv-python、albumentations、ultralytics、segment-anything 均未安装。
  磁盘可用约 90 GB。
- [ReActor 节点源码](https://github.com/Gourieff/ComfyUI-ReActor/blob/main/nodes.py) 明确输入 input_image/source_image；
  当前插件清单版本为 0.7.2-b2，依赖含 ONNX、OpenCV 等。
  [上游安装器](https://github.com/Gourieff/ComfyUI-ReActor/blob/main/install.py) 会下载模型并调用 pip，
  其中 subprocess.run 未启用 check，故不能仅凭安装器退出码或末尾 Ok 判断安装成功。
  后续必须检查实际包导入、模型文件和服务端节点注册。
- [BFS 作者版本指南](https://huggingface.co/Alissonerdx/BFS-Best-Face-Swap/blob/main/docs/qwen-image-edit.md)
  明确 V5 对应 2511、身体图在前，参考头部在后；拟用 merged rank16 FP16 文件，仓库标示约 307 MB。
  配套 head_swap 提示词属于该 LoRA 的使用约定，不作为通用模型保证。
- 实际下载并解析作者的
  [Head Swap 2511 - V5 Simple Workflow.json](https://huggingface.co/Alissonerdx/BFS-Best-Face-Swap/blob/main/workflows/Head%20Swap%202511%20-%20V5%20Simple%20Workflow.json)，
  临时原文在 `/tmp/minimax-bfs-v5-upstream.json`。读取节点 widgets_values 得到：
  BasicScheduler 为 simple/20/denoise 1，CFGGuider 为 2.5，ModelSamplingAuraFlow 的 shift 为 1，
  BFS 强度为 1；另用 custom_lightning_4or8steps_rank_4_fp32.safetensors、BiRefNetRMBG、
  KJ 图像节点等。裁剪/拼回节点在此模板中处于 bypass。
  因此作者的整套结果不能直接外推到本仓 int8 主干与既有 Lightning 4 步组合。

## 三、实施方案

### T1：准备插件与模型

- ReActor 安装在主 checkout 的 ComfyUI/custom_nodes，固定实际验证过的 commit。
  依赖仅进入 ComfyUI 自己的 venv，按 Python playbook 的外部应用规则使用 uv pip。
  先保存依赖版本清单，以现有 torch/CUDA 栈为约束核对解析结果，不主动升级 torch 或 ComfyUI。
  本轮允许一次必要的 ComfyUI 重启，执行前检查队列空闲。
- 核查并下载插件实际需要的人脸检测/换脸模型及自动加载的辅助资源。先使用基础换脸链，
  人脸修复默认关闭，避免修复模型改变身份或额外拖慢。
  ReActor 若使用硬编码原生模型目录，按其原生目录落到 ComfyUI/models 并记录位置；
  这是本轮明确允许的外部插件资源目录例外，不造资源软链。
- BFS LoRA 落到本仓 models/Qwen-Image-Edit/loras，沿用已有模型路径配置、int8 主干、文本编码器和 VAE。
- 核实上游自定义 Lightning 文件来源与许可后再决定是否需要。默认不为复刻上游画面安装整套去背景、
  裁剪等辅助节点；先用本机原生节点构造最小双图链路。
- 记录源码 revision、模型来源/校验值和准备命令。下载优先查 ModelScope 中可核验的同源文件，
  无匹配时使用作者原始仓库，不取来历不明的同名镜像。

### T2：ReActor UI 工作流

图一 LoadImage → ReActor input_image；图二 LoadImage → source_image；换脸输出 → Preview/SaveImage。
默认选择单人脸索引 0，标明多人场景如何更换索引。用服务端 object_info 的真实 schema 构造节点，
不凭 README 猜控件顺序。无脸、索引越界等情况检查上游日志与输出，不能把原图透传误报为换脸成功。

### T3：Qwen BFS UI 工作流

- 明确两个 LoadImage 的职责，正负编码器使用同一组输入，预填对应 V5 的 head_swap 提示词。
- 先准备效果对照档：BFS + 无 Lightning 的常规采样（20 步、CFG 2.5、shift 1 为待验证起点）。
  这是结合上游配置形成的本地实验档，不能宣称与作者含自定义 Lightning 的图完全相同。
- 再验证 BFS + 本仓现有 Lightning 的 4 步、CFG 1 快速档；同图同提示词比较身份保持、头部接缝、
  构图和耗时。设置明确开关或可见控件，避免提升 widget 与内部值漂移。
- 默认档位按预先授权的顺序选择：快速档效果合格则默认快速；快速档明显失真而常规档可用则默认常规，
  在界面注明实测耗时。两个档都不合格时停止并报告证据，不把“成功保存图片”等同于交付成功。
- 换头允许头发变化；全图重生成可能影响背景，说明实际边界。若必须增加自动分割、裁剪拼回或新增主干
  才能满足要求，先报告所需方案与成本，等待确认后扩大范围。

### T4：回归与真实验收

先写真实工作流文件的契约测试并跑红，再实现连线与参数：

| 用例 | 期望 |
| --- | --- |
| ReActor 输入映射 | 图一进入 input_image，图二进入 source_image，保存的是换脸结果 |
| BFS 图片顺序 | body 为 image1，reference 为 image2，正负编码器一致 |
| BFS 模型链 | 活跃主干为 2511 int8，模型经过 BFS，LoRA 强度有效 |
| BFS 采样模式 | 快慢档的 Lightning、steps、CFG、shift 与选定配置一致 |
| 原入口回归 | 第四轮原单图工作流仍默认 Lightning 4 步 |
| 准备脚本（如新增） | 外部调用失败、下载不完整或节点缺失时返回失败；重复准备不覆盖已有资源 |

测试不继承真实网络、用户 HOME 或宿主 GPU 状态。外部安装的验收另做真机检查，不用 mock 代替。

- 用可追溯的合成人像样例做至少两组身体/身份组合，兼顾清晰近景与较小人脸；如用户提供实际图片，
  优先额外验证其场景。没有用户样本时不猜其文件路径，也不把合成人像结论当成用户图片的保证。
- 从侧栏原生文件接口重新加载两份 UI JSON，调用真实 graphToPrompt 核对提交参数，再从界面排队执行。
  改 seed 避免 Qwen 采样结果缓存，并记录缓存事件。
- 分别记录首次加载与连续出图耗时、输出尺寸、实际运行设备及显存情况；ReActor 原生节点如命中缓存，
  通过更换输入样例触发真实计算，不记录为推理速度。
- 人工对照两张输入和结果，检查身份是否迁移、动作/服装/背景是否保持、发型变化是否符合路线。
  ReActor 检查未编辑区域的像素差；BFS 记录全图重生成的实际变化，不承诺逐像素保留。
- 跑相关测试、全仓测试、Ruff 和独立 review；在主目录同步新增工作流并核对侧栏路径，确保日常入口可用。
  所有新增文件先备份/检查不覆盖用户已有同名内容；合并清理仍按后续 /finish 执行。

## 四、风险与停机条件

- ReActor 的 ONNX Runtime/CUDA 兼容性、插件导入和辅助资源需要实际核验，安装器返回成功不代表可用。
  若需要升级 torch、驱动或 ComfyUI 才能继续，先给出证据与选择，不自行改动基础栈。
- BFS 与现有量化主干、Lightning 的组合效果尚未验证；不预先承诺速度或身份相似度。
- 不引入 LLM 自动改写提示词，不需要任何外部 LLM API 或密钥。

## 五、执行前确认

用户已以“go”确认执行。本轮按计划完成安装、工作流、测试和真实界面验收。

## 六、已采用的默认与交付状态

- 两组样例的 BFS 4 步档均能迁移头部和头发，按预先确定的优先级选择快速档为默认，保留常规档。
- ReActor 使用原生换脸节点，关闭人脸修复；未修改上游源码、ComfyUI 或 torch 版本。
- 两份新 UI 文件已应用主目录，侧栏恢复指向主目录，并分别从该路径重新加载出图。
  源码与文档保留在本轮独立分支，后续按 /finish 合并清理。

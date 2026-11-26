# 本地 mOrpheus 语音

> 读者：项目维护者与语音使用者 · 如何在现有 ComfyUI 与文字转语音入口完全本地运行 mOrpheus
> 来源：与用户对话；用户批准使用非 NSFW 测试文本，并明确仅作为现有文字转语音的第三个模型选项。

## 目标

复用现有 ComfyUI，在其独立环境安装 ShmuelRonen/ComfyUI-Orpheus-TTS，下载 MrDragonFox/mOrpheus_3B-1Base_early_preview-v1-25000 与 hubertsiuzdak/snac_24khz，使用 baddy 生成普通英文音频。网页沿用「语音 → 文字生成语音」模型选择、任务、播放与下载，不新增功能页面。

## 关键决策

- 首选节点使用 Transformers、没有原生 GGUF 推理路径，因此使用原始 BF16 Safetensors（约 6.6 GB），适配本机 24 GB RTX 4090。已查到同版 Q4_K_M/Q8_0 GGUF，但不为量化另建后端。
- 权重进入主 checkout 的 models/audio/morpheus 与 models/audio/snac_24khz；节点及其依赖仅进入现有 ComfyUI 与其 venv，不进入本项目依赖。
- 对上游节点提供可复现的补丁：本地加载、baddy、禁止下载及禁止静音伪成功。网页通过现有队列提交相同节点。
- 使用 SNAC 1.2.1，与官方 24 kHz checkpoint 架构及配置一致；部署脚本将节点 requirements 中的旧版本固定值修正为 1.2.1。
- mOrpheus 结果使用本地模型名与序号，不进入远端 LLM 语义命名队列，台词不会因命名功能外发。
- 复用现有音频任务、GPU 协调与结果展示。当前接入仅开放已验证的英语与固定 baddy，不支持参考音克隆或音色设计。checkpoint 作者没有声明中文支持；这项集成限制不等同于已经验证模型绝对无法生成中文。中文及参考音克隆继续使用现有 Ming/Breeze。
- 验收只使用普通英文对白与非性化情绪标签。下载需要网络，加载与推理不调用在线 API；离线验证与联网下载分开。
- 首次 git fetch origin 因缺少 GitHub HTTPS 认证失败，按本地工作树、文档及分支编号开轮；不修改已有未提交工作。

## 实施提纲

1. 记录现有环境基线，安装首选节点全部 requirements，固定节点上游 revision。
2. 下载主模型、完整 tokenizer 与 SNAC，校验文件及模型加载。
3. 先测试本地加载、说话人与错误传播，再实现节点适配及补丁安装入口。
4. 新增可从 ComfyUI 侧栏发现的最简工作流：加载 → 生成 → 预览/保存。
5. 在现有文字转语音能力列表新增 mOrpheus，构建相同节点工作流；按模型显示固定音色、语言及输入限制。
6. 重启现有 ComfyUI，运行普通英文测试并验证非静音 WAV；接入现有网站后从页面实际入口验收。
7. 跑受影响测试、静态检查和独立 context review，提交本轮代码与验收记录。

## 验收

- ComfyUI 正常注册 OrpheusModelLoader、OrpheusGenerate；工作流可打开、运行、预览并保存。
- baddy 朗读 “Hello, this is a local speech test. <chuckle> Everything is running on this computer.”，得到可解码、有限值且非静音的 24 kHz 音频。
- 使用本地绝对路径及离线开关验证；缺失模型、生成失败、无有效音频码时明确报错，不静默生成静音。
- 网站语音页仅新增第三个 TTS 模型选项，支持提交、播放、下载；现有模型行为不变。
- 浏览器设置 minimax.origin=development 并确认开发模式；验证任务明确归 development，完成后清除标签页设置。
- 记录实际环境、权重来源、文件位置、耗时与未验证范围。

## 安装与运行

- 主模型：`models/audio/morpheus/`，完整 tokenizer、配置及两个 Safetensors 分片；来源 revision `c038a57949437650061fe2b5fee237ccfbdbac2c`。
- 编解码器：`models/audio/snac_24khz/`，来源 revision `d73ad176a12188fcf4f360ba3bf2c2fbbe8f58ec`。
- 节点：`third_party/ComfyUI/custom_nodes/ComfyUI-Orpheus-TTS/`，上游 revision `a622c51567492483829ff20ea416c28e599ddc51`。
- 环境：ComfyUI 0.46.0、Python 3.12.13、Torch 2.13.0+cu130、Transformers 5.14.1、SNAC 1.2.1。节点全部 requirements 对应包已安装，仅新增音频依赖，原有 Torch/Transformers 保持原版本。
- 本地适配保存在 `configs/comfy_nodes/orpheus_local.py`，纯资源/解码契约保存在 `src/minimax/orpheus.py`。部署脚本核对上游版本、模型完整性及既有文件内容，拒绝覆盖未知修改；重复部署幂等。
- 从项目根恢复适配：`uv run python scripts/install_orpheus_local.py --project-root /home/jing/Developer/minimax`，之后重启现有 `minimax-comfy.service`。不另建 ComfyUI 实例。
- ComfyUI 侧栏：`minimax/morpheus_tts.json`；API 模板：`configs/audio/tts-morpheus.api.json`。模板默认输出归入 `development/orpheus/`。网站真实作品由用途标记决定来源，默认仍归“我的”。
- 模型采用 [CC-BY-NC-4.0](https://huggingface.co/MrDragonFox/mOrpheus_3B-1Base_early_preview-v1-25000)，作者 MrDragonFox；本项目修改了节点的加载与生成编排，没有修改模型权重。SNAC 权重采用 MIT。

## 验证结果

- 使用 Hugging Face/Transformers 离线开关并拦截 socket connect/connect_ex；节点导入、加载与生成期间网络连接尝试为零。
- 规定普通英文样本生成 6.229 秒、单声道 24 kHz PCM16 WAV，峰值幅度 0.4844；含加载耗时约 11.44 秒。生成结束后语言模型与 SNAC 均回 CPU。
- 现有 CPU Whisper-base 离线识别得到 “Hello, this is a local speech test. Everything is running on this computer.”，与台词正文一致；情绪标签不应读出。
- 重启现有 ComfyUI 后，从实际侧栏打开三节点工作流并点击 Run，任务 `9615dac2-00bc-4bf2-a277-3b9f120170d2` 成功，耗时 10.81 秒。核对服务实际收到的图确认本地路径、baddy、seed=42、情绪标签及输出目录均正确；结果 `output/development/orpheus/ComfyUI_00001_.wav`。
- 网站原有语音页显示第三个 TTS 模型 mOrpheus、英语、baddy 及 1000 字符限制，不显示音色设计与参考音克隆。
- 通过网站真实 API 携带 `X-MiniMax-Origin: development` 提交任务 `02eb9f76-5f92-409a-9cb1-f77f1b4ece14`，成功生成同长音频；结果与任务均归 development，本地命名为 `音频_mOrpheus语音合成_001.wav`，没有命名请求排队。WAV 下载 299052 字节，播放器 Range 请求返回 206。
- 浏览器生成按钮验收尚待当前标签页设置开发用途标记；自动化浏览器拒绝 javascript 协议执行，已请用户手动设置 sessionStorage，未绕过安全策略，也未在浏览器中创建 user 用途测试任务。
- 会话标题更新脚本运行失败（app-server daemon version 检查未通过），没有启动或修改额外服务，不影响功能。

- 网页实际播放器已开始播放（duration=6.229333、readyState=4、paused=false、无媒体错误）；网页下载到 `~/Downloads/音频_mOrpheus语音合成_001.wav`，为 299052 字节 WAV。截图保存在 `/tmp/minimax-morpheus-web.jpg`。
- 开发验证期间，现有 minimax-web/minimax-comfy 服务曾通过本轮 round64.conf 指向工作树。用户调用 `/finish` 后，功能提交 `2c8ae5c` 已 FF 合入本地 master，主目录重新构建前端并幂等部署节点适配；仅删除本轮服务覆盖配置，两个现有服务及 ComfyUI 工作流入口均已恢复使用主 checkout，不再依赖开发工作树。未推送远端。
- 切回主 checkout 后，再次通过网站 API 携带 development 标记提交任务 `ec90d607-9b57-485c-9eea-58883c0ce3d7`，成功生成 4.693 秒、24 kHz 单声道 WAV，225324 字节，任务及音频均归 development，且没有远端命名请求排队。
- 主目录原有 models/.gitignore 权限变化、.codex-attachments/ 与 docs/design/短片制作流程沉淀.md 已独立备份并核对内容保持不变，未纳入本轮提交。主目录与开发工作树的 frontend/dist 全部六个文件内容一致，构建产物已保全。
- 网页生成按钮仍未实点验收；已请求用户选择补做浏览器开发模式验收，或明确同意以已完成的网站 API 提交、网页播放和下载结果调整验收范围。得到答复前不将全部计划验收标记完成。
- 审查发现的“仅 mOrpheus 就绪时，从声音转换返回 TTS 不初始化默认音色”已用先红后绿的组件测试修复；标签切换与模型选择统一初始化语言、音色和转换模式。

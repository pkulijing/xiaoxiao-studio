# MiniMax H3 Playground

MiniMax H3 全模态视频生成模型的本地推理实验场：在单卡 RTX 4090 上跑通 H3，试各种输入模式，攒 prompt 与生成样例。

## 目录结构

```
minimax/
├── configs/          # ComfyUI 权重路径配置（extra_model_paths.yaml）、工作流 json
├── docs/             # 开发文档（按轮次分目录）+ DEVTREE.md
├── models/           # 模型权重，不入 git（自带 .gitignore）
├── scripts/          # 启动脚本
├── src/minimax/      # 本项目自己的代码
├── tests/
└── third_party/      # ComfyUI 等外部应用，不入 git（自带 .gitignore）
```

### ComfyUI 是外部应用，不是本项目依赖

`third_party/ComfyUI/` 有**自己的 venv**（`third_party/ComfyUI/.venv`），依赖由上游
`requirements.txt` 定义。**不要把它的依赖 `uv add` 进本项目 `pyproject.toml`** —— 那会绑死
一堆无关版本，且 ComfyUI 升级时无法跟随上游。本项目 `pyproject.toml` 只管自己的代码。

权重通过 `configs/extra_model_paths.yaml` 接给 ComfyUI（它的原生能力），
**不做软链、不复制 70 GB**。

## 开发注意事项

### 模型权重

- 权重**不入 git**，统一放 `models/`（已在 `.gitignore` 中忽略）。
- 权重来源优先 **ModelScope**（`.cn` 在 `no_proxy` 里走国内直连，速度远好于走代理拉 HuggingFace）。
- 官方 `MiniMax/MiniMax-H3` 是 bf16 全量共 464 GB，**不要整仓 clone**；按需从 `Comfy-Org/MiniMax-H3` 取量化分片。

### 硬件约束（决定了所有选型）

- **24 GB 显存装不下任何一份未量化权重**：bf16 transformer 单个就 61.73 GB。必须量化 + offload 到系统内存。
- **4090 是 Ada 架构，不支持 nvfp4**（那是 Blackwell / 50 系特性）。选权重时走 **fp8 / int8**，`*_nvfp4_*` 一律不用。
- 系统内存 62 GB 是 offload 的上限，同时加载 transformer + text encoder 时要留意峰值。

### 环境

- Python 依赖一律走 `uv`（见 `~/.claude/playbooks/python.md`），禁止 `pip install`。
- 涉及 Python 代码 / 依赖 / 风格判断时，先读 `~/.claude/playbooks/python.md`。

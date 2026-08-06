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
- **本机统一走 int8**，`*_nvfp4_*` 与 `*_fp8_scaled` 都不用。
  - nvfp4 **实测在 4090（Ada）上能跑**，画面正常——多份公开资料称「NVFP4 requires Blackwell / RTX 50 系」，与实测不符（推测非 Blackwell 上走反量化路径，能算但无原生 fp4 加速）。不用它是因为**换不来收益**：同参数下耗时持平（57.4 vs 56.5 s）、画质无肉眼差异，而 int8 在快速运镜下伪影更少。实测数据见 `docs/1-ComfyUI界面跑通生成与超分/UI操作记录.md`。
  - 显存峰值**不能用来比较两种量化**：H3 分阶段执行，峰值由 transformer 阶段（19.5 GB）决定，text encoder 那段的体积差被 offload 吃掉了，所以 nvfp4 与 int8 的峰值只差 241 MiB。
- 系统内存 62 GB 是 offload 的上限，同时加载 transformer + text encoder 时要留意峰值。
- **1024×576 是安全档**：实测显存峰值 24024 MiB / 24564（97.8%），未 OOM、未用任何降级参数。它也是能精确 ×1.875 放大到 1920×1080 的最小合适档。

### 环境

- Python 依赖一律走 `uv`（见 `~/.claude/playbooks/python.md`），禁止 `pip install`。
- 涉及 Python 代码 / 依赖 / 风格判断时，先读 `~/.claude/playbooks/python.md`。

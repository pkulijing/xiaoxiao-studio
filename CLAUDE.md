# MiniMax H3 Playground

MiniMax H3 全模态视频生成模型的本地推理实验场：在单卡 RTX 4090 上跑通 H3，试各种输入模式，攒 prompt 与生成样例。

链路已从「纯视频模型」扩到「先生图、再从图生视频」——画面质量交给图像模型，运动质量交给视频模型，
各自专精，且生图是秒级、试错成本比直接出视频低一个数量级。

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

### 生图链路的两个模型

| 环节 | 模型 | CLIPLoader 的 `type` |
| --- | --- | --- |
| 文生图 | Z-Image-Turbo（阿里通义，6B S3-DiT 蒸馏版，8 步） | **`lumina2`** |
| 图生图 | Qwen-Image-Edit-2511（20B，配 Lightning 4 步 LoRA） | **`qwen_image`** |

**`type` 这一栏是硬坑**：填错不报错，只会走错文本编码分支、得到无意义的 conditioning。
Z-Image 尤其反直觉——它在 ComfyUI 里没有独立模型分支，走的是 Lumina2
（`comfy/supported_models.py` 的 `class ZImage(Lumina2)`），所以填 `lumina2` 而非 `z_image`。
`src/minimax/workflow_validator.py` 按文本编码器文件名逐节点校验这一项。

**subgraph 的「提升 widget」覆盖内层同名 widget**：官方模板把关键节点收在 subgraph 里，
prompt 之类的值被提升到实例节点上。改内层节点不生效，要改实例节点的 `widgets_values`。
**任何改动都要用 `graphToPrompt()` 复核实际提交的内容**，别信改完的界面。

**Qwen-Image-Edit 模板里的 `FluxKontextImageScale` 会改掉分辨率**：它把输入图缩到 Kontext
偏好档（1024×576 进 → 1392×752 出，宽高比也从 16:9 变掉），而两个文本编码器与 VAEEncode
全吃它的输出。要接进 I2V 就得把它旁路（`"mode": 4`），旁路后尺寸对齐且快 36%。

**Qwen-Image-Edit 是重生成而非局部编辑**：主体身份保得住，构图会位移。要严格保留未改区域
得走 Inpainting。它支持 1～3 张输入图（`TextEncodeQwenImageEditPlus` 的 `image1/2/3`），
双图可做姿态迁移。

### 长驻服务与 worktree

本项目只维护现有一套 ComfyUI 实例。新模型需要较新版本时，优先升级这套实例并验证、必要时回退；不能仅因版本要求不同就另建 ComfyUI checkout、环境或服务实例。另起实例须有用户明确授权。用户已说明这是个人实验环境，可以接受升级期间服务中断。

`scripts/_paths.sh` 统一解析路径：**ComfyUI 与权重取主 checkout，配置取当前树**。
每轮在独立 worktree 开发，而 `third_party/` 与 `models/` 都在 gitignore 里、worktree 里是空的；
反过来，配置若也取主 checkout，就会出现「在 worktree 里改了 `extra_model_paths.yaml`、
ComfyUI 却读主树旧配置」——现象是权重在磁盘上但下拉框看不见，提交时报 `value_not_in_list`。
起服务后看它打印的「权重配置」那一行确认读的是哪棵树。

**工作流也有同一层「你以为在哪、其实在哪」**：ComfyUI 的侧栏只列它自己的 user 目录
（`third_party/ComfyUI/user/default/workflows/`），仓库里的 `configs/workflows/` 它根本看不见，
路径从 `folder_paths.get_user_directory()` 起算还带逃逸检查，进不来。`run_comfyui.sh` 起服务时
会把**当前树**的 `configs/workflows/` 软链成侧栏里的 `minimax/` 分组（`scripts/link_workflows.sh`），
源同样取当前树，与配置一个分野。改完在界面里点保存，写回的就是仓库里那份，可直接 commit。

### 硬件约束（决定了所有选型）

- **24 GB 显存装不下任何一份未量化权重**：bf16 transformer 单个就 61.73 GB。必须量化 + offload 到系统内存。
- **扩散主干统一走 int8**（`*_int8_convrot`），`*_nvfp4_*` 与 `*_fp8_scaled` 都不用。
  规则的适用对象是**扩散主干**，不是权重目录里的每个文件——依据见下面第三条。
  - nvfp4 **实测在 4090（Ada）上能跑**，画面正常——多份公开资料称「NVFP4 requires Blackwell / RTX 50 系」，与实测不符（推测非 Blackwell 上走反量化路径，能算但无原生 fp4 加速）。不用它是因为**换不来收益**：同参数下耗时持平（57.4 vs 56.5 s）、画质无肉眼差异，而 int8 在快速运镜下伪影更少。实测数据见 `docs/1-ComfyUI界面跑通生成与超分/UI操作记录.md`。
  - 显存峰值**不能用来比较两种量化**：H3 分阶段执行，峰值由 transformer 阶段（19.5 GB）决定，text encoder 那段的体积差被 offload 吃掉了，所以 nvfp4 与 int8 的峰值只差 241 MiB。
  - **文本编码器是记录在案的例外，不是疏漏。** 第 2 轮引入的两个生图模型**根本没有 int8 文本编码器**：
    Z-Image 只有 bf16 8.04 GB / fp8_mixed 5.63 GB / fp4_mixed 3.48 GB，Qwen-Image-Edit 只有
    bf16 16.58 GB / fp8_scaled 9.38 GB / nvfp4 6.11 GB（均为 ModelScope 实查）。官方 int8 模板指定的
    就是那两个 fp8 文件，本仓照官方走。
    **为什么这不算破例**：这条规则的实证依据是第 1 轮查明的「int8 比 fp8 快 40%」，而那个收益来自
    `linear_input_act` 的 INT8 算子融合，它长在**扩散主干的 MLP** 里（`comfy/ldm/minimax/model.py:192`
    调用，`comfy/ops.py` 里按 `TensorWiseINT8Layout` 判分支）。文本编码器不走这条路径，收益不转移，
    换 fp8 不损失这 40%。两个主干仍是 `int8_convrot`，规则的实质被满足。
- 系统内存 62 GB 是 offload 的上限，同时加载 transformer + text encoder 时要留意峰值。
- **1024×576 是贯穿全链路的安全档**：H3 实测显存峰值 24024 MiB / 24564（97.8%），未 OOM、未用任何降级参数。
  它也是能精确 ×1.875 放大到 1920×1080 的最小合适档。**生图阶段也出这个尺寸**，产物可直接喂 I2V，无需裁剪。

### 环境

- Python 依赖一律走 `uv`（见 `~/.claude/playbooks/python.md`），禁止 `pip install`。
- 涉及 Python 代码 / 依赖 / 风格判断时，先读 `~/.claude/playbooks/python.md`。

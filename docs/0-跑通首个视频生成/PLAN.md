# 实现计划：在 RTX 4090 上跑通 MiniMax H3

## 实证结论（先验证，再设计）

写计划前验证了四条对外部世界的技术假设，其中一条推翻了原有选型。

### 1. ComfyUI v0.30.0 原生支持 H3 —— 确认

Release notes 明写 `feat: Support MiniMax-H3 (CORE-375) by @kijai in #15224`，并有后续的 "768P resolution for H3 model"。官方提供 T2V / I2V / R2V 三套工作流模板。本机 clone 到的即 v0.30.0。

### 2. H3 官方仓库没有本地推理代码 —— 确认，这决定了路径选择

`MiniMax/MiniMax-H3` 的 `scripts/` 下 20 个脚本**全是 API 调用**（`*-by-directly-calling-open-platform-api.sh`、`reproducible-768p-*-request.sh`），没有一个是本地推理入口。本地跑只能靠 ComfyUI / diffusers / sglang，而下载的权重本身就是 Comfy-Org 为 ComfyUI 重打包的（仓库 README 直书 "Repackaged model files for ComfyUI"）→ **选 ComfyUI**。

### 3. ⚠️ 原选的 FL2VA 权重不在官方清单里 —— 原假设被推翻

Comfy-Org README 的放置清单列了 6 个扩散模型，**不含 `minimax_h3_fl2va_pruned_fp8_scaled`** —— 正是此前为「4090 是 Ada 架构、原生支持 fp8」而选的那份（19.52 GB）。该文件存在于仓库但没进官方放置说明，官方 T2V 教程用的是 `fl2va_pruned_int8_convrot`。

而本轮第一个目标 T2V 恰恰走 FL2VA 分支 → **补下 `minimax_h3_fl2va_pruned_int8_convrot.safetensors`（19.53 GB，在官方清单内）作为主力**。fp8 那份保留，作为后续 fp8-vs-int8 对比实验的素材。

其余四个文件（`ref2va_pruned_int8_convrot`、`qwen3vl_32b_int8_convrot`、两个 VAE）**均在官方清单内**，选型无误。

### 4. ComfyUI 原生支持外部权重目录 —— 用 `extra_model_paths.yaml`，不造软链

ComfyUI 支持 `base_path` + `diffusion_models` / `text_encoders` / `vae` 键指向任意目录。而下载落盘的结构恰好是 `models/MiniMax-H3/{diffusion_models,text_encoders,vae}/`，与 ComfyUI 的目录约定同构 → 一个 `base_path` 指过去即可，**无需软链或复制 70 GB**。

## 实施步骤

### 1. 补下 FL2VA int8 权重

```bash
uv run modelscope download Comfy-Org/MiniMax-H3 \
  --include 'diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors' \
  --local-dir models/MiniMax-H3
```

`--local-dir` 复用同一目录，已完成文件不会重下。

### 2. 装 ComfyUI 到 `third_party/ComfyUI/`（gitignored）

```bash
git clone --depth 1 https://github.com/comfyanonymous/ComfyUI third_party/ComfyUI
cd third_party/ComfyUI && uv venv --python 3.12
uv pip install --index-url <清华源> -r requirements.txt
```

> **偏离说明**：`playbooks/python.md` §1 禁 `uv pip install`，那条管的是**本项目自身依赖**（应 `uv add` 记进 `pyproject.toml`）。ComfyUI 是外部应用，依赖树由上游 `requirements.txt` 定义、版本由上游锁定，把它拆进本项目 pyproject 会绑死一堆无关版本，且 ComfyUI 升级时无法跟随上游。故给它独立 venv。
>
> torch 未在 requirements 中 pin 版本，交由解析器决定（ComfyUI v0.28.0 起已 drop pytorch 2.4，即 ≥ 2.5）。装完**必须验证 `torch.cuda.is_available()`**，若拿到 CPU 版或 CUDA 不匹配，再按 playbook 切 aliyun pytorch-wheels 镜像重装。

### 3. 接权重：`configs/extra_model_paths.yaml`

配置进 git（保证可复现），权重不进 git。

### 4. 起服务 + 跑官方 T2V 工作流

从 `Comfy-Org/workflow_templates` 取 `video_minimax_h3_t2v.json` 存进 `configs/workflows/`。

显存策略：**先用默认启动**，让 ComfyUI 自动按需 offload（62 GB 内存足以容纳换出的 25 GB text encoder）。**若 OOM 再逐级降**：`--normalvram` → `--lowvram`。不预先加 flag —— ComfyUI 的自动显存管理通常优于手动指定，先观察真实行为再决定。

### 5. 固化「怎么再跑一次」

启动命令写成 `scripts/run_comfyui.sh`，工作流 json 与 `extra_model_paths.yaml` 一并入库。验收标准要求「不能是只有当时能复现的一次性操作」。

## 关于测试

本轮**不写单测**，符合宪法 TDD 章的例外条款：「与外部系统的集成可以先跑通再补测试，因为这类代码『对的形状』往往要先实现出来才看得清」。本轮产物是环境搭建 + 配置文件 + 一条启动脚本，没有可断言「输入 X 得输出 Y」的自有业务逻辑。等后续轮次出现自己的封装代码（批量生成、参数编排）再按 TDD 走。

## 验证

1. ComfyUI 启动无报错，Web UI 可访问（默认 `127.0.0.1:8188`）
2. 加载 T2V 工作流，四个模型节点均能在下拉里看到权重文件（证明 `extra_model_paths.yaml` 生效）
3. 跑一次 768p 生成，全程用 `nvidia-smi` 采样显存峰值
4. 产出的视频能播放、画面与 prompt 相关、**含音轨**（`ffprobe` 确认存在 audio stream）
5. 记录显存峰值、单次耗时、最终生效的启动参数 → 写进 `SUMMARY.md`

## 风险

| 风险                                              | 应对                                                           |
| ------------------------------------------------- | -------------------------------------------------------------- |
| fp8 那份权重可能用不上（19.52 GB）                | 步骤 1 已兜底；留作对比素材，不算沉没                          |
| torch 可能装成 CPU 版或 CUDA 版本不匹配           | 装完立即验证 `torch.cuda.is_available()`，失败则切 aliyun 镜像 |
| 24 GB 显存跑 19.5 GB transformer 余量薄，可能 OOM | 降级路径已在步骤 4 列明                                        |
| ComfyUI 对 `fp8_scaled` 的支持未经证实            | 本轮不依赖它，留待后续实测                                     |

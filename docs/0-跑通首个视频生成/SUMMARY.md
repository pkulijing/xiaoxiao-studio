# 开发总结：在 RTX 4090 上跑通 MiniMax H3

## 开发项背景

MiniMax 于 2026-08-03 开源全模态视频生成模型 H3（~33B，2K / 4–15 秒视频 + 32kHz 立体声）。本项目要在单卡 RTX 4090（24 GB）上把它跑起来，作为后续所有玩法的地基。

核心矛盾是**显存**：H3 官方权重是 bf16 全量，单个 checkpoint 就 134 GB，transformer 一个 61.73 GB。而 4090 只有 24 GB，量化后的 transformer（19.5 GB）+ text encoder（25.3 GB）= 44.8 GB 仍然装不下，必须靠 offload。

## 实现方案

### 技术路线：ComfyUI

选它的决定性理由是**官方仓库根本没有本地推理代码** —— `MiniMax/MiniMax-H3` 的 `scripts/` 下 20 个脚本全是 API 调用（`*-by-directly-calling-open-platform-api.sh`）。而下载的权重本身就是 Comfy-Org 为 ComfyUI 重打包的（README 直书 "Repackaged model files for ComfyUI"），ComfyUI v0.30.0 又刚好原生支持 H3（`feat: Support MiniMax-H3 (CORE-375)`）。

### 权重接入：用原生能力，不造软链

ComfyUI 支持 `extra_model_paths.yaml` 指向任意目录，而下载落盘的结构恰好与它的目录约定同构，于是一个 `base_path` 就接上了，**没有复制或软链 70 GB**：

```yaml
minimax_h3:
  base_path: /home/jing/Developer/minimax/models/MiniMax-H3
  diffusion_models: diffusion_models
  text_encoders: text_encoders
  vae: vae
```

### 代码产物

| 文件 | 职责 |
| - | - |
| `scripts/run_comfyui.sh` | 启动 ComfyUI，参数原样透传（`--lowvram` 等） |
| `scripts/t2v.py` | CLI：提交一次文生视频任务 |
| `src/minimax/comfy_client.py` | `ComfyClient`：提交工作流、轮询、收集产物 |
| `src/minimax/h3_workflow.py` | `H3TextToVideo`：构造 API 格式工作流 + 参数对齐 |
| `configs/workflows/minimax_h3_t2v.json` | 官方 UI 工作流（text encoder 已换成 int8） |
| `tests/` | 62 项单测（含 ComfyUI 通信的故障注入用例） |

补充文档 [`MODELS-AND-PIPELINE.md`](MODELS-AND-PIPELINE.md)：权重溯源、量化格式（int8 / fp8 / nvfp4 / convrot / pruned）与生成链路逐模块拆解，含本机算子级实测。

`ComfyClient` 的健壮性处理不是过度设计：这台机器 24 GB 显存跑 45 GB 权重，
**加载期阻塞、OOM 被杀、中途换档重启都是常态**。轮询必须分清三件事 ——
「这一次请求成功了吗」「任务处于什么状态」「服务端还活着吗」，塌缩成一个二值
判断就会变成任务孤儿化或静默死等两小时。详见 `REVIEW.md`。

走 API 提交而非手点 Web UI，是为了满足「不能是只有当时能复现的一次性操作」这条验收要求。

### 两个隐藏约束（踩对了才跑得通）

1. **`length % 17 == 5`**。官方模板用表达式 `n + (5 - n % 17) % 17` 把秒数对齐到合法帧数，其不变量即此。填不满足的值不会被拒绝，会在采样阶段炸在张量形状上。
2. **`CLIPLoader` 的 `type` 必须是 `"minimax"`**。H3 的文本编码器是 Qwen3-VL，走专属分支。

`align_length(5, 24)` 算出 124，与 ComfyUI 节点 `MiniMaxH3ImageToVideo` 的 `length default=124` 吻合 —— 两条独立路径撞上同一个数，才敢确认推导没错。

## 实测数据

864×480、56 帧（2.33 秒）、20 steps、seed 42、同一 prompt：

| 权重 | 采样速度 | 总耗时 | 显存峰值 |
| - | - | - | - |
| `fl2va_pruned_fp8_scaled` | 1.63 s/it | 60.0 s | 23733 MiB |
| `fl2va_pruned_int8_convrot` | **1.07 s/it** | 36.0 s | 23767 MiB |

产物：h264 864×480@24fps + **aac 32000 Hz 立体声**，时长 2.333 s。画面与 prompt 高度吻合。

**显存峰值 23.7 GB / 24 GB，占用率 96.6%** —— 全程未 OOM，但余量极薄。ComfyUI 的动态 VRAM 管理（`Model ... prepared for dynamic VRAM loading`）是跑通的关键，它把 text encoder 与 transformer 分阶段换入换出，62 GB 系统内存接住了换出的部分。**未使用任何 `--lowvram` 类降级参数。**

### 一个被推翻的预期

原以为「4090 是 Ada 架构、原生支持 fp8，所以 fp8 权重更快」。**实测 int8 反而快约 40%**（1.07 vs 1.63 s/it）。总耗时的差距（36 vs 60 秒）还叠加了 text encoder 缓存因素，不如 s/it 可靠。

**原因已用微基准定位**（见 `MODELS-AND-PIPELINE.md` §2.8）：在 H3 那几个 Linear 形状上，ComfyUI 的 int8 路径命中 comfy_kitchen 的专用 CUDA 核（3.5× 于 bf16），而 fp8 路径退化成「解包成 bf16 再普通矩阵乘」，**比纯 bf16 还慢 25%**。不是 Ada 的 fp8 张量核不行 —— 单测 `torch._scaled_mm` 有 1.9×，是 ComfyUI 这条路径没走到它。

另外，`fl2va_pruned_fp8_scaled` **不在 Comfy-Org README 的放置清单里**，但 ComfyUI 能正常枚举并加载它 —— 属于「能用但未被官方文档收录」。

## 局限性

- **只验证了 T2V**。I2V（首尾帧）、R2V（多模态参考）未跑，Ref2VA 权重已下载但未验证。
- **只跑了最保守的参数档**：864×480 / 2.33 秒。官方默认 1344×768 / 5 秒未试，考虑到 96.6% 的显存占用率，**更大分辨率或更长时长很可能 OOM**。
- **2K 重生成（H3-Regenerate-2K）完全未涉及**。
- **text encoder 用 int8（25.28 GB）而非官方工作流默认的 nvfp4（14.61 GB）**。当初判断「nvfp4 是 Blackwell 特性、Ada 用不了」。**已实测订正**（见 `MODELS-AND-PIPELINE.md` §2.7）：Ada 确实没有 FP4 张量核（`scaled_mm_nvfp4` 报 `CUBLAS_STATUS_NOT_SUPPORTED`），但 comfy_kitchen 有解包降级路径，nvfp4 权重在算子层**能正常出结果**。所以「换 int8」的理由要改成「用了没有速度收益」而非「不能用」—— 决策本身没错，但错过了 10.7 GB 的显存收益，值得端到端复测。
- `ComfyClient.wait()` 靠轮询 `/history`，没用 WebSocket，拿不到细粒度进度。
- 没有沙盘测试覆盖 `run_comfyui.sh`（它只是薄封装，暂不值得）。
- **`submit` 非幂等**：网络超时后重试可能产生两份任务，且第一份的 `prompt_id` 从未打印、无法关联。提交前 review 评为置信 70、低于阈值，本轮未修，详见 `REVIEW.md`「遗留」。
- **`run_comfyui.sh` 无实例互斥**：显式 `--port` 起第二个实例会双实例抢 GPU（默认端口冲突时 aiohttp 会 bind 失败自保）。

## 后续 TODO

1. **端到端验证 nvfp4 text encoder** —— 收益最大的一项，直接决定显存余量。算子层已实测能跑（见上），待验的是加载路径与 25 B 参数规模上的解包代价。
2. 试更大分辨率 / 更长时长，摸出这台机器的实际上限（预期会 OOM，正好验证降级链 `--normalvram` → `--lowvram`）。
3. 跑通 I2V 与 R2V，Ref2VA 权重已就位。
4. 用官方 `docs/VIDEO_PROMPT_WRITING_GUIDE_base_en.md`（15.4 KB）建立 prompt 体系。
5. 考虑装 Sage Attention（官方称提速约 2 倍，需 KJNodes）。
6. 若要批量生成，把 `ComfyClient` 的轮询换成 WebSocket 进度订阅。

## 可沉淀项

**1（跨项目资产）· `playbooks/python.md` 缺「外部 Python 应用如何与本项目共存」的规则。**

现行 §1 只有一条硬禁令「禁止 `pip install` / `uv pip install`」，管的是**本项目自身依赖**。但集成大型第三方 Python 应用（本轮的 ComfyUI，同类还有 SD WebUI、vLLM、各种推理框架）时，这条禁令没有对应出口：把它的 `requirements.txt` 拆进本项目 `pyproject.toml` 会绑死一堆无关版本、且升级时无法跟随上游。本轮的做法是给它独立 venv（`third_party/<app>/.venv`）+ `uv pip install -r requirements.txt`，并在 PLAN 里写偏离说明。

这属于规则空白而非规则违反 —— 判据（是本项目的依赖，还是一个恰好用 Python 写的外部应用？）和做法（独立 venv、gitignore、用应用自己的配置机制接资源而非软链）都可复用。**落点**：`playbooks/python.md` 新增一节，明确「外部应用」的判据与独立 venv 姿势。

**2（仅记录，不够格提 issue）· PLAN 阶段对「本轮有无可测逻辑」的判断偏乐观。**

PLAN 里写「本轮产物是环境搭建 + 配置文件，没有可断言输入 X 得输出 Y 的自有业务逻辑」，结果实现时冒出了 `align_length` / `align_size` 两个纯函数（帧数与分辨率对齐），契约清晰、边界明确，正是该先写测试的那类。事后补了 36 项单测。

模式可能是：凡涉及「对齐 / 换算 / 校验」的辅助逻辑，即使主线是外部集成，也容易长出可测契约。但本轮只出现 1 次、且不算明显通用，按判据（≥2 次或明显通用）**不提 issue**，先记在这里，若他轮复现再提。

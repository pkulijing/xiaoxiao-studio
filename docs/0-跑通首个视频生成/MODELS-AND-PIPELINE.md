# 模型溯源、量化格式与生成链路详解

> 本文回答 round 0 之后的三个追问：权重到底下到哪儿去了、我们用的是哪种量化、这条链路每个模块在干什么。
>
> **文中所有数字，除标注「推测」外，均来自本机实测**：读 safetensors 头部、读 ComfyUI 源码、在这块 4090 上真跑算子。凡是推断，都会显式说明。

---

## 一、下载来源：ModelScope 下的 90 GB 白下了吗？

**没有。一个字节都没浪费，而且 ComfyUI 自己的 `models/` 目录到现在是空的。**

实测：

```
$ find third_party/ComfyUI/models -type f -size +1M
（无输出）
```

那个目录树（`checkpoints/` `diffusion_models/` `vae/` …）是 ComfyUI 仓库里自带的**空占位目录**，只是它的*默认*搜索路径，不是*唯一*搜索路径。ComfyUI 启动日志显示它实际去哪里找权重：

```
>> 权重配置 : /home/jing/Developer/minimax/configs/extra_model_paths.yaml
[INFO] Adding extra search path diffusion_models /home/jing/Developer/minimax/models/MiniMax-H3/diffusion_models
[INFO] Adding extra search path text_encoders   /home/jing/Developer/minimax/models/MiniMax-H3/text_encoders
[INFO] Adding extra search path vae             /home/jing/Developer/minimax/models/MiniMax-H3/vae
```

`extra_model_paths.yaml` 是 ComfyUI 的原生机制：给一个 `base_path` 加几个子目录键，它就把这些路径**追加**进搜索列表。ModelScope 下载落盘的目录结构恰好与 ComfyUI 的约定同构，所以一个 base_path 就接上了 —— **没有复制、没有软链、没有第二份 90 GB**。

### 但有一个更容易踩的坑：两个不同的 ModelScope 仓库

| 仓库 | 内容 | 体积 | 我们的处置 |
| - | - | - | - |
| `MiniMax/MiniMax-H3` | **官方原始发布**，bf16 全量 + diffusers 配置 + API 调用脚本 | 464 GB | **没下**（只在写这篇文档时拉了几个 `config.json`） |
| `Comfy-Org/MiniMax-H3` | Comfy-Org 为 ComfyUI 重打包 + 量化 | 按需取分片 | **下的是这个**，取了 6 个文件 |

官方仓库是 MiniMax 训练时的产物形态：13 个分片的 transformer、独立的 text_encoder、diffusers 的 `config.json`。它的 `scripts/` 下 20 个脚本**全是调 MiniMax 开放平台 API 的**（`*-by-directly-calling-open-platform-api.sh`），没有一行本地推理代码。整仓 464 GB 且下完也跑不起来。

Comfy-Org 那份做了三件事：把分片合并成单文件、把 diffusers 的键名转成 ComfyUI 的、做量化。所以是它而不是官方仓库能在 24 GB 卡上跑。

### 磁盘上现在到底躺着什么

```
 20.96 GB / 19.52 GiB  diffusion_models/minimax_h3_fl2va_pruned_fp8_scaled.safetensors
 20.97 GB / 19.53 GiB  diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors   ← 主力
 20.97 GB / 19.53 GiB  diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors  ← 还没验证
 27.14 GB / 25.28 GiB  text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors
  5.21 GB /  4.85 GiB  vae/minimax_h3_video_vae_fp16.safetensors
  0.61 GB /  0.56 GiB  vae/minimax_h3_audio_vae_fp32.safetensors
 95.85 GB / 89.27 GiB  合计
```

唯一算得上「多下」的是 `fp8_scaled` 那份 19.52 GiB —— 当初为「4090 原生支持 fp8 所以应该更快」而下的。它没白下：**这轮最反直觉的那条结论正是靠它测出来的**（见 §2.7），而且这个问题不下下来就没法回答。

---

## 二、量化：这些名词在视频生成里到底指什么

### 2.1 为什么视频生成对量化的依赖比 LLM 更极端

LLM 量化主要是为了**吞吐**（同样显存塞更多 KV cache、更大 batch）。视频生成不一样，是**能不能跑**的问题：

- H3 的 DiT 单个 bf16 是 66 GB，text encoder 是 64 GB，加起来 130 GB。一块 4090 是 24 GB。
- 而且视频生成没有 KV cache 可省 —— 每一步都要把整个模型过一遍，权重就是全部开销。
- 扩散模型跑 20 步就要过 20 遍模型。权重从显存换出换入的代价被乘以 20。

所以对我们来说，量化的第一目标是**把权重压进「显存 + 系统内存」这 86 GB 里**，速度是第二位的。

### 2.2 数值格式本身

一个浮点数由 **符号位 + 指数位 + 尾数位** 构成。指数位决定**动态范围**（能表示多大到多小），尾数位决定**精度**（同一量级内分几档）。

| 格式 | 位宽 | 构成 | 相对 bf16 | Ada (SM 8.9) 张量核支持 |
| - | - | - | - | - |
| `bf16` | 16 | 1+8+7 | 1× | ✅ 原生 |
| `fp8_e4m3` | 8 | 1+4+3 | 2× | ✅ 原生（`torch._scaled_mm` 实测可用） |
| `fp8_e5m2` | 8 | 1+5+2 | 2× | ✅ 原生 |
| `int8` | 8 | 定点（1+7），配一个 fp32 缩放因子 | 2× | ✅ 原生 |
| `nvfp4` | 4 | 1+2+1（E2M1），每 16 个数配一个 fp8 块缩放 | ~3.6× | ❌ **实测不支持**，见 §2.7 |
| `int4` | 4 | 定点 | ~4× | 部分（走 `convrot_w4a4`，本轮未涉及） |

**`fp8_e4m3` vs `int8` 的本质区别**：fp8 是浮点，动态范围大（±448），一个张量里既有 0.0001 也有 100 时它能同时表示；int8 是定点，一个 scale 把 [-127, 127] 线性映射到实际范围，动态范围完全由 scale 决定。

直觉上神经网络权重有离群值，fp8 该更合适。**但实际做法是先把离群值消掉再用 int8** —— 这就是 `convrot` 干的事（§2.5）。

**`nvfp4` 不是"4 位浮点"那么简单**：E2M1 只有 16 个可表示值（±0, ±0.5, ±1, ±1.5, ±2, ±3, ±4, ±6），单独用毫无意义。它靠**两级缩放**工作：每 16 个数一组共享一个 `fp8_e4m3` 的块缩放因子，整个张量再共享一个 fp32 全局缩放。实测存储开销：

```
bf16 原始字节: 524288    nvfp4 字节: 147456   （3.56×压缩，含块缩放）
```

### 2.3 量化有三个正交维度，文件名同时编码了三个

看权重文件名 `minimax_h3_fl2va_pruned_int8_convrot.safetensors`，拆开是：

```
minimax_h3 _ fl2va _ pruned _ int8 _ convrot
   模型      任务分支   结构裁剪  数值格式  离群值处理
```

而量化本身的三个维度是：

1. **量化对象**：只量化权重（weight-only），还是权重 + 激活都量化？
2. **量化粒度**：整个张量共享一个 scale（per-tensor）、每个输出通道一个（per-row）、还是每 N 个元素一个（per-group / block）？粒度越细越准，元数据开销越大。
3. **数值格式**：见 §2.2。

粒度这一维最容易被忽略，却常常比格式本身影响更大 —— 一个 per-row int8 往往比 per-tensor fp8 更准，因为它对每个输出通道单独适配。

### 2.4 我们这两份 DiT 权重实际是什么（读 safetensors 头部实测）

权重文件里每个量化过的层都带一个 `comfy_quant` 张量，内容是一段 JSON。直接读出来：

```
int8 版: blocks.0.attn.qkv_proj.comfy_quant
         -> {"format": "int8_tensorwise", "convrot": true, "convrot_groupsize": 256}
fp8 版: blocks.0.attn.qkv_proj.comfy_quant
         -> {"format": "float8_e4m3fn"}
```

配合张量形状与 dtype 统计，两者的完整差异是：

| | `fp8_scaled` | `int8_convrot` |
| - | - | - |
| 权重格式 | `float8_e4m3fn` | `int8` |
| 权重 scale 粒度 | per-tensor | **per-row**（`weight_scale` 形状 `[21504, 1]`，每个输出通道一个） |
| 激活量化 | **静态**，权重里带 150 个 `input_scale` | **动态**，运行时按行现算（文件里 0 个 `input_scale`） |
| 离群值处理 | 无 | **Hadamard 旋转**，组大小 256 |
| 量化层数 | 200 个（50 层 × 4：qkv / out / fc1 / fc2） | 同 |
| 文件大小 | 19.52 GiB | 19.53 GiB |

两个文件大小几乎相同 —— 都是 8 bit 权重，差别全在 scale 的组织方式和有没有旋转。

**没被量化的部分**（两份一样，都保持 bf16 / fp16 / fp32）：所有 RMSNorm 权重、`adaln_proj`（fp16）、`adaln_t_table`（fp32）、输入输出投影头（`video_patch_proj` / `audio_patch_proj` / `final_layer.*_out`，fp32）。这是标准做法：这些层参数量小但对数值误差敏感，量化收益小、风险大。

### 2.5 `convrot` 是什么 —— 用旋转消灭离群值

`convrot` = **conv**olutional **rot**ation，本质是 QuaRot / SpinQuant 那一系的旋转量化。

**要解决的问题**：神经网络的权重和激活里常有少数几个维度数值特别大（离群值 / outlier）。量化时 scale 必须照顾最大值，于是绝大多数正常值被压缩到 int8 的很小一段区间里，有效位数大幅损失。

**解法**：量化之前，先把向量乘一个**正交矩阵**（这里用 Hadamard 矩阵 —— 元素只有 ±1，乘法可以用加减法快速实现）。正交变换保持内积不变，所以矩阵乘法的结果不变，但它会把能量在各维度间**均匀摊开**，离群值被打散。旋转后再量化，动态范围小得多，同样 8 bit 能表达的有效精度高得多。

在 comfy_kitchen 里能直接看到这个算子的签名：

```python
"quantize_and_rotate_rowwise": FunctionConstraints(
    params={
        "x": ..., "H": ...,              # H 就是 Hadamard 矩阵
        "group_size": ...,               # 我们的权重里是 256
        "stochastic_rounding": ...,
    },
)
```

`convrot_groupsize: 256` 意思是按 256 维一组做旋转，而不是对整个 5376 维做 —— 组内做 256×256 的 Hadamard 变换，代价小得多，效果差不多。

关键是：**旋转是数学上无损的**（正交变换），代价只是推理时多一次快速 Hadamard 变换。它换来的是 int8 能达到接近 fp8 甚至更好的精度。这解释了为什么 Comfy-Org 把 `int8_convrot` 而不是 `fp8_scaled` 列进官方推荐清单。

### 2.6 `pruned` 是什么 —— 本文最有意思的发现

文件名里的 `pruned` 不是通常意义的「剪掉不重要的神经元」。实测下来它是一次**精确的低秩重参数化**，省掉了整个模型 **39% 的参数**，而且几乎无损。

**先看官方原始配置**（从 `MiniMax/MiniMax-H3` 拉的 `FL2VA/transformer/config.json`）：

```json
{
  "hidden_size": 5376,   "num_layers": 50,
  "num_attention_heads": 56,  "attention_head_dim": 128,
  "ffn_hidden_size": 14336,   "text_dim": 5120,
  "time_embed_dim": 2688,           ← 注意这个
  "adaln_out_features": 96768,      ← 和这个
  "final_adaln_out_features": 10752
}
```

**再看我们手上这份权重的实际形状**：

```
adaln_t_table                        [1025, 8]      F32   ← 官方配置里没有这个
blocks.0.adaln_proj.linear.weight    [96768, 8]     F16   ← 输入维度是 8，不是 2688
（没有 time_embedder.* 任何键）
```

**这里发生了什么**。DiT 的每一层都要用当前时间步 `t` 去调制特征（AdaLN，自适应层归一化）。原始结构是：

```
t (标量) → TimeEmbedder → [2688] → 每层 Linear(2688 → 96768) → 6 组 shift/scale/gate
```

那个 `Linear(2688 → 96768)` 每层就是 **2688 × 96768 ≈ 2.60 亿参数**，50 层合计 **130 亿**。

而 AdaLN 的输入**只是一个标量 t**。也就是说，`t ↦ 调制参数` 整体是 96768 维空间里的**一条一维曲线**。一条曲线不需要 2688 维的表示 —— 用少数几个基函数就能张成。Comfy-Org 做的正是这件事：

```
t → 在 [1025, 8] 的查找表里线性插值 → [8] → 每层 Linear(8 → 96768)
```

ComfyUI 源码里对此有明确注释（`comfy/ldm/minimax/model.py:438`）：

> curve-form checkpoints replace the time embedder and full-width adaln weights with **a small shared basis of the time-embedding curve**

前向逻辑（`model.py:602-607`）：

```python
if self.use_adaln_curves:
    table = cast_to(self.adaln_t_table, device=device)     # [1025, 8]
    pos = t_vals.clamp(0.0, 1.0) * (table.shape[0] - 1)    # t∈[0,1] → 分数索引
    i0  = pos.floor().long().clamp(max=table.shape[0] - 2)
    t_emb = torch.lerp(table[i0], table[i0+1], (pos-i0).unsqueeze(1))  # 相邻两行插值
else:
    t_emb = self.time_embedder(t_vals).to(dtype)           # 原始路径
```

**账算得上**：

| | 每层参数 | 50 层合计 |
| - | - | - |
| 原始 `Linear(2688 → 96768)` | 260.1 M | 13.00 B |
| 曲线形 `Linear(8 → 96768)` | 0.77 M | 0.04 B |
| **省下** | | **≈ 12.97 B** |

加上 `final_layer` 的 AdaLN（省 28.8 M）和整个 `TimeEmbedder`（省 15.9 M）：

```
20.11 B（pruned，实测参数量）+ 13.02 B ≈ 33.1 B  ← 这就是 H3「~33B」这个数的来源
33.1 B × 2 byte（bf16）= 66.3 GB = 61.7 GiB      ← 与官方 transformer 13 个分片的总和吻合
```

**所以 `pruned` 的收益是纯赚的**：它砍掉的 13 B 参数本来就是在冗余地表示一条一维曲线。1025 个网格点 + 线性插值对一条光滑曲线来说精度绰绰有余。这也解释了为什么量化后的 DiT 只有 19.5 GiB 而不是预期的 33 GiB —— **不是量化到 int8 那么简单（33 B × 1 byte = 33 GB），是先 prune 掉 13 B 再量化**。

顺带说明一件事：ComfyUI 是**从权重形状自动检测**这一切的，不读任何配置文件（`comfy/model_detection.py:375-385`）：

```python
table_key = '{}adaln_t_table'.format(key_prefix)
if table_key in state_dict_keys:
    dit_config["adaln_curve_grid"] = table[0]   # 1025
    dit_config["time_embed_dim"]   = table[1]   # 8
else:
    ...  # 走原始 TimeEmbedder 路径
```

同一份代码能同时吃原始版和 pruned 版。

### 2.7 nvfp4 到底能不能在 4090 上跑 —— 把 round 0 的悬案实测了

round 0 的 SUMMARY 里留了一条：官方工作流默认用 nvfp4 text encoder（14.61 GiB），我换成了 int8（25.28 GiB），理由是「nvfp4 是 Blackwell 特性、Ada 用不了」，并注明**该判断未经实测证实**。现在测了。

**先看代码证据**。comfy_kitchen 的 triton 后端明确标注了硬件门槛：

```python
# Uses inline PTX: cvt.rn.f16x2.e2m1x2 (SM100/Blackwell instruction)
"dequantize_nvfp4": FunctionConstraints(
    ...
    min_compute_capability=(10, 0),   # SM100 required
),
```

**再实跑**（4090，SM 8.9，torch 2.13+cu130）：

```
quantize_nvfp4       OK   权重打包成 uint8 (512,256) + fp8_e4m3 块缩放 (512,32)
dequantize_nvfp4     OK   走 CUDA 后端，可用
scaled_mm_nvfp4      FAIL RuntimeError: CUDA error: CUBLAS_STATUS_NOT_SUPPORTED
                          when calling cublasLtMatmulAlgoGetHeuristic(...)
```

**结论要分两半，我原来的判断只对了一半：**

- ✅ **对的部分**：Ada **没有 FP4 张量核**，cuBLAS 里根本没有对应的 GEMM 算法，`scaled_mm_nvfp4` 硬失败。nvfp4 在这块卡上拿不到任何速度收益。
- ❌ **错的部分**：我当时说的是「用不了」，但实测**能用**。comfy_kitchen 捕获这个失败并自动降级：

```python
except (RuntimeError, TypeError) as e:
    logger.warning(f"NVFP4 mm failed: {e}, falling back to dequantization")
    return torch.mm(*dequantize_args(args))
```

跑一个真实的 nvfp4 量化 Linear 验证降级路径：

```
WARNING:comfy_kitchen.tensor.nvfp4: NVFP4 mm failed: CUBLAS_STATUS_NOT_SUPPORTED, falling back to dequantization
linear(bf16 激活, nvfp4 权重)  OK   相对误差=0.0946
linear(nvfp4 激活, nvfp4 权重) OK   相对误差=0.1349
```

（误差数字是在随机高斯数据上测的，**不代表真实权重的质量损失**，只用于证明这条路能走通。）

**所以正确的说法是**：nvfp4 text encoder 在 4090 上**大概率能跑**，代价是每个 Linear 都要先把 fp4 权重解包成 bf16 再做普通矩阵乘 —— 慢，但**权重在显存和内存里始终是 fp4 的**，14.61 GiB vs 25.28 GiB 这 **10.7 GiB 的省是真省**。

对这台 96.6% 显存占用率的机器来说，这个权衡值得实测：text encoder 只在采样前跑一次（编码 prompt），慢一点无所谓；而省下的 10.7 GiB 直接转化为分辨率和时长的上限。

> ⚠️ 尚未验证的部分：以上是**算子层**的实测，不是端到端。真正下载 nvfp4 权重跑一遍才算数 —— ComfyUI 的模型加载路径可能有额外的格式校验，而且解包开销在 25 B 参数规模上的实际代价没测过。这条留作后续 TODO。

### 2.8 为什么 int8 比 fp8 快 40% —— 微基准给出了答案

round 0 实测 int8 1.07 s/it vs fp8 1.63 s/it，与「Ada 原生支持 fp8 所以更快」的预期相反。SUMMARY 里当时只能推测「int8_convrot 有针对性 kernel」。现在用微基准定位到了具体原因。

取 H3 DiT 里最大的三个 Linear 形状，4096 token，在这块 4090 上实测：

```
attn.qkv_proj  [21504, 5376]   bf16  6.37ms   fp8  8.16ms (0.78x)   int8  1.79ms (3.55x)
mlp.fc1        [28672, 5376]   bf16  8.36ms   fp8 10.88ms (0.77x)   int8  2.39ms (3.49x)
mlp.fc2        [5376, 14336]   bf16  4.12ms   fp8  5.47ms (0.75x)   int8  1.34ms (3.09x)
```

**fp8 比 bf16 还慢**。这不是硬件的锅 —— 单独测 Ada 的原生 fp8 张量核路径，它工作得很好：

```
torch._scaled_mm  fp8 双端量化 :  4.09 ms   ← Ada 的 fp8 张量核，1.9× 于 bf16
bf16 baseline                 :  7.83 ms
ComfyUI int8 (bf16 激活)      :  2.22 ms   ← 3.5×
ComfyUI fp8  (bf16 激活)      : 10.24 ms   ← 0.76×，比 bf16 还慢
```

**读法**：

1. Ada 的 fp8 张量核确实存在且可用（4.09 ms，1.9×）。
2. 但 **ComfyUI 在这个配置下的 fp8 路径没有走到那个快速核**，而是把权重解包成 bf16 再做普通矩阵乘 —— 于是比纯 bf16 还多了一次解包开销。
3. int8 路径则命中了 comfy_kitchen 的专用 `int8_linear` CUDA 核（激活在核内按行动态量化），拿到 3.5×。
4. 即便拿 int8（2.22 ms）去比 fp8 的**理论最优**路径（4.09 ms），int8 仍快 1.84× —— 和端到端实测的 1.63/1.07 = 1.52× 方向一致、量级相符。

> 说明：`torch._scaled_mm` 那 4.09 ms 不含激活量化成本（x 在循环外预量化），而 int8 的 2.22 ms **含**核内的激活量化。这个对比是偏袒 fp8 的，int8 依然赢。
>
> 「ComfyUI 的 fp8 路径为什么没走快速核」这一层我没有继续追 —— 真实 fp8 权重里带 150 个 `input_scale`，实际加载后的调度路径可能与这个微基准不同。以上足以支撑「换 int8」这个决策，但不构成对 ComfyUI fp8 实现的完整结论。

---

## 三、生成链路：每个模块在干什么

一次文生视频的完整数据流（节点编号对应 [h3_workflow.py](../../src/minimax/h3_workflow.py)）：

```
  prompt 文本
      │
      ▼
 ┌─────────────────────┐        ┌──────────────────────────┐
 │ [13] CLIPLoader     │        │ [11] VAELoader  video vae│
 │  Qwen3-VL-32B       │        │ [24] VAELoader  audio vae│
 │  截断到 50 层       │        └──────────────────────────┘
 └─────────┬───────────┘                    │
           │ hidden states [L, 5120]        │
           │ + 每 token 的模态标签          │
           ▼                                │
 ┌──────────────────────────────────────┐   │
 │ [104] MiniMaxH3ImageToVideo          │   │
 │   → conditioning（文本 + 关键帧）    │   │
 │   → 空 AV latent（视频 + 音频 一对） │   │
 └───────┬───────────────────┬──────────┘   │
         │ conditioning      │ latent       │
         ▼                   │              │
 ┌───────────────────┐       │              │
 │ [6] UNETLoader    │       │              │
 │   H3 DiT 20.11 B  │       │              │
 └───┬───────────────┘       │              │
     │        [15] RandomNoise│              │
     │        [17] KSamplerSelect res_multistep
     │        [9]  BasicScheduler simple, 20 steps
     ▼                       ▼              │
 ┌──────────────────────────────────────┐   │
 │ [16] BasicGuider → [14] SamplerCustomAdvanced │
 │   flow matching，20 步去噪            │   │
 │   音视频在同一个 token 序列里联合生成 │   │
 └───────────────┬──────────────────────┘   │
                 │ 去噪后的 AV latent        │
        ┌────────┴────────┐                 │
        ▼                 ▼                 │
 ┌──────────────┐  ┌────────────────┐◄──────┘
 │[10] VAEDecode│  │[23] VAEDecode  │
 │  视频 VAE    │  │      Audio     │
 │  → 图像帧    │  │  → 波形        │
 └──────┬───────┘  └───────┬────────┘
        └────────┬─────────┘
                 ▼
        [91] CreateVideo → [92] SaveVideo → .mp4 (h264 + aac)
```

下面逐个说，数字都是**本轮实跑那次**（864×480、56 帧、2.333 秒、20 步）的真实值。

### 3.1 文本编码器：Qwen3-VL-32B，截断到 50 层

**节点** `[13] CLIPLoader`，`type` 必须填 `"minimax"`。

H3 不用 CLIP 或 T5，用的是一个**完整的多模态大语言模型** Qwen3-VL-32B。这是近两年视频生成模型的共同趋势：LLM 的文本表示远比 CLIP 丰富，能理解长 prompt 里的时序、因果和空间关系。

从权重文件的 metadata 直接读出它被怎么改造过：

```json
{"num_hidden_layers": 50, "output": "unnormalized_hidden_after_layer_50"}
```

对照官方 `text_encoder/config.json`，原始 Qwen3-VL-32B 是 **64 层**、hidden 5120、64 个注意力头（8 个 KV 头，GQA）、词表 151936。Comfy-Org 把它**截断到 50 层**并取**未经最终归一化的隐藏状态**作为条件。

> 为什么能截断：LLM 的后几层主要服务于「预测下一个 token」这个任务头，而这里只需要语义表示，不需要生成能力。截掉最后 14 层省了约 22% 参数，实测参数量 25.75 B（其中 `model.*` 25.16 B + `visual.*` 0.60 B 的视觉塔）。

**视觉塔也在里面**（`visual.*`，0.60 B，27 层 ViT，patch 16，spatial_merge 2）。这是 I2V / R2V 模式的入口 —— 首尾帧和参考图会先过这个视觉塔，变成 token 插进文本序列里。T2V 用不到它，但权重是一体的。

**prompt 的组装方式很特别**（`comfy/text_encoders/minimax.py`）：**不套 chat template**，直接是裸的 token id，视觉块用显式标签拼进去：

```
t2va:   <prompt>
fl2va:  "<Picture 1>: " <视觉块> ["<Picture 2>: " <视觉块>] <prompt>
ref2va: "<Picture i>: " <视觉块>            图片
        "<Audio j>: "                       音频（音频从不进 Qwen，只占一个标签位）
        "<Video k>: " "<T.T seconds>" <视觉块(2帧)> …   视频按 2 fps 采样，每 2 帧一块，带时间戳
        <prompt>
```

也就是说 **R2V 模式下你在 prompt 里写 `<Picture 1>` `<Video 2>` 就是在直接引用参考素材** —— 这是 H3 多模态参考能力的接口，不是什么隐式的注意力对齐。

输出还额外带一个 **每 token 的模态标签**（`minimax_token_tags`）：视觉块位置标 0（视频模态），文本位置标 1。DiT 里用它选不同的 AdaLN 调制行。

**本轮实跑**：显存里 25882 MB，占了整块卡还多，靠 offload 撑住。

### 3.2 条件构造与空 latent

**节点** `[104] MiniMaxH3ImageToVideo`。名字叫 ImageToVideo，但 **T2V 是它在「零图像输入」下的退化形态** —— 不接 `first_frame` / `last_frame` 就是纯文生视频。这也是为什么 T2V 要用 FL2VA 权重。

它做两件事：

**① 调用 text encoder 编码 prompt**（上一步）。

**② 造一个空的音视频 latent 对**：

```python
video = torch.zeros([B, 24, latent_t, height // 16, width // 16])
audio = torch.zeros([B, 32, 2, audio_t])
return {"samples": NestedTensor((video, audio))}
```

注意这是一个 **NestedTensor 对** —— 视频和音频两个形状完全不同的张量被绑成一个 latent 在链路里传递。ComfyUI 的 latent format 声明 `latent_channels = 32`（取两者最大值），好让通用的 latent 操作不至于把某一路切坏。

**帧数的两个硬约束**（这是 round 0 踩过的坑）：

```python
def align_frame_count(n):
    while n % 17 != 5: n += 1          # 帧数必须 ≡ 5 (mod 17)

def video_latent_t(frame_count):
    return 2 if frame_count <= 5 else ((frame_count - 5) // 17) * 5 + 2
```

即 **17 帧原始 ↔ 5 帧 latent**，另有 2 帧的基底。这是视频 VAE 的时间压缩结构决定的，填不满足的值不会被拒绝，会在采样阶段炸在张量形状上。

**本轮实跑的具体形状**：

```
2.0 秒 @ 24fps → 48 帧 → 对齐到 56 帧（2.333 秒）
视频 latent  [1, 24, 17, 30, 54]      ← 56 帧 → 17；480/16=30；864/16=54
音频 latent  [1, 32,  2, 93]          ← 2.333s × 40Hz = 93；中间那个 2 是立体声
```

压缩比：视频 56×480×864×3 = 6970 万个像素值 → 66 万个 latent 值，**105×**；音频 2.333s×32000Hz×2ch = 14.9 万采样点 → 5952 个 latent 值，**25×**。

### 3.3 DiT：单流打包 Transformer，音视频联合生成

**节点** `[6] UNETLoader`。名字是 ComfyUI 的历史包袱，H3 里是个纯 Transformer，没有 U-Net。

**结构**（实测参数量 20.11 B）：

| 组件 | 规格 | 参数量 |
| - | - | - |
| `blocks` × 50 | hidden 5376，56 头 × 128 dim，FFN 14336（SwiGLU 门控） | 19.31 B |
| `token_refiner` × 2 | 同宽度，对文本条件做二次精炼 | 0.77 B |
| `condition_proj` | 5120 → 5376，把 Qwen 的输出接进 DiT 宽度 | 0.03 B |
| `video_patch_proj` | 96 → 5376（24 通道 × patch 1×2×2） | fp32 |
| `audio_patch_proj` | 32 → 5376 | fp32 |
| `adaln_t_table` + 50 个 `adaln_proj` | 见 §2.6 | 0.04 B |

**最关键的设计：单流打包序列（single-stream packed tokens）**。视频、音频、文本**不是**通过 cross-attention 交互的，而是被拼成**一条 token 序列**送进同一组自注意力：

```
[text | cond rows  | audio | video]     t2va / fl2va
[text | reference blocks | audio | video]   ref2va
```

视频 latent 按 patch (1, 2, 2) 展平（时间不压、空间 2×2 一块），音频按 (通道, 时间) 展平。**本轮实跑的序列长度**：

```
视频 token: 17 × (30/2) × (54/2) = 17 × 15 × 27 = 6885
音频 token: 2 × 93                              =  186
                                          合计 ≈ 7071（+ 文本 token）
```

这就是 H3 「全模态」的技术根基 —— **音画在每一层的每一个注意力头里都能互相看见**，不是先生成视频再配音，也不是两个模型并行跑再对齐。唇形同步、脚步声对上落脚、音乐节奏跟上剪辑，都是这个结构自然涌现的。

**时间步调制用 AdaLN**（不是 cross-attention 里的 time embedding）：每层从 `adaln_t_table` 插值出 8 维时间码，投影成 6 组 `shift/scale/gate` × 3 个模态，分别调制注意力前后和 MLP 前后。「3 个模态」对应文本 / 音频 / 视频三段各有自己的调制行 —— 同一层里不同模态的 token 用不同的调制参数。

### 3.4 采样：flow matching，双时间轴

**节点** `[15] RandomNoise` → `[17] KSamplerSelect` → `[9] BasicScheduler` → `[16] BasicGuider` → `[14] SamplerCustomAdvanced`。

H3 是 **flow matching**（不是 DDPM）。模型预测的是从噪声到数据的**速度场**，采样就是解一个 ODE。ComfyUI 里对应 `ModelType.FLOW` + `ModelSamplingDiscreteFlow`。

**sigma shift = 12.0**（`supported_models.py:965`）。shift 把 sigma 调度往高噪声端拉：

```
sigma_shifted = s·σ / (1 + (s-1)·σ)
```

视频生成普遍用大 shift（对比 HunyuanVideo 是 7.0），因为视频 latent 的信息量远大于图像，需要在高噪声阶段花更多步来确定全局结构（构图、运动轨迹），细节可以后面少数几步补。

**最精巧的一处：音频和视频跑在不同的时间轴上。**

```python
sigma_shift_video = 12.0     # 采样器看到的调度
sigma_shift_audio = 3.0      # 音频流内部的调度
```

DiT 从采样器只收到**视频的 sigma**，内部把它反解回共享的基准网格，再按音频的 shift 重新映射，得到音频流该用的时间步。而返回的音频速度要乘一个雅可比修正 `d(σ_audio)/d(σ_video)`：

```python
def time_shift_slope(sigma, from_shift, to_shift):
    """让任何采样器在 from-调度上积分的那个"平坦" ODE，
    等价于该流在自己调度上的真实 ODE。"""
```

**这个设计的意义**：任何现成的 ComfyUI 采样器（`res_multistep`、`euler`、`dpmpp_2m`…）都能直接用，不需要知道里面还藏着第二条时间轴 —— 模型自己把账平了。音频的最优去噪节奏和视频不同（音频 latent 稀疏得多，186 个 token vs 6885 个），但这个差异对采样器完全透明。

**本轮实跑**：`res_multistep` + `simple` 调度，20 步，seed 42。int8 权重下 **1.07 s/it，总 36 秒**。

### 3.5 两个 VAE 各自解码

**节点** `[10] VAEDecode`（视频）与 `[23] VAEDecodeAudio`（音频）。**注意两者吃的是同一份 latent** `["14", 0]` —— 音视频从同一个去噪结果里各取自己那一路。

**视频 VAE**（4.85 GiB，fp16，2.60 B 参数）—— 结构非常不对称：

```
encoder  0.18 B   3D 因果 CNN（CausalConv3d：空间 reflect padding，时间只往前 padding）
decoder  2.42 B   ViT3D（Transformer，不是 CNN）
```

**解码器比编码器大 13 倍**，这是视频 VAE 的典型取舍：编码只要把像素压成 latent（训练时用，推理时只在 I2V / R2V 用到），解码要从 105× 压缩里重建出时间连贯、无闪烁的帧，难得多。用 Transformer 而非 CNN 做解码器是为了让每一帧都能看到全局时空上下文。

「因果」（causal）指时间维只向前 padding —— 保证第 t 帧的 latent 不依赖未来帧，这是支持流式 / 变长生成的前提。

压缩规格：**空间 16×，时间 17 帧 ↔ 5 latent**，24 通道。权重里带 `latents_mean` / `latents_std` 做逐通道归一化。VAE **内部自己分块**（空间 256px、时间 17 帧一块），所以不需要外面再套 tiled decode。

**音频 VAE**（0.56 GiB，fp32，0.15 B 参数）—— 血统在源码注释里写得很清楚：

```
DAC encoder      descript-audio-codec (MIT)
BigVGAN decoder  NVIDIA BigVGAN (MIT)
alias-free ops   junjun3518/alias-free-torch (Apache-2.0)
```

规格：**32000 Hz，立体声，800× 时间压缩**（32000 / 40 = 800），latent `[B, 32, 2, T]`。

技术要点是 **Snake 激活** `x + sin²(αx)/β` 和**抗混叠重采样**。普通的 ReLU / GELU 会在波形上引入谐波失真和混叠噪声（人耳对此极其敏感）；Snake 是周期性激活，天然适合建模音频这种周期信号，BigVGAN 靠它 + Kaiser 窗 sinc 滤波把高频伪影压下去。这是「生成的音频听起来不像合成器」的关键。

注意它是 **fp32 不量化**的 —— 才 0.56 GiB，量化收益微乎其微，而音频质量对数值误差很敏感。

### 3.6 封装

`[91] CreateVideo` 把帧序列 + 音频轨合成，`[92] SaveVideo` 写盘。

**本轮实跑产物**：h264 864×480@24fps + **aac 32000 Hz 立体声**，2.333 秒，`ffprobe` 确认音轨存在。

---

## 四、这台机器上的数字总账

| 阶段 | 规模 | 实测 |
| - | - | - |
| 权重（磁盘） | 6 个文件 | 89.27 GiB |
| Text encoder | Qwen3-VL-32B 截断 50 层，25.75 B 参数，int8+convrot | 25882 MB staged |
| DiT | 50 层，20.11 B 参数（pruned 掉 13 B），int8+convrot | 19995 MB staged |
| 视频 VAE | 2.60 B，fp16 | 4965 MB staged |
| 音频 VAE | 0.15 B，fp32 | 576 MB staged |
| **合计 staged** | | **≈ 51.4 GB** |
| **显存** | | **24 GB，峰值 23767 MiB (96.6%)** |
| 采样 | 7071 token，20 步 | 1.07 s/it，36 s 总耗时 |

**51.4 GB 的模型跑在 24 GB 的卡上**，靠 ComfyUI 的动态 VRAM 管理分阶段换入换出，62 GB 系统内存接住换出的部分。全程未用 `--lowvram` 类降级参数。

这条链路能成立，是三层压缩叠出来的：

1. **结构层**：`pruned` —— AdaLN 曲线低秩化，33 B → 20 B（−39%），几乎无损。
2. **数值层**：`int8 + convrot` —— Hadamard 旋转消离群值后按 8 bit 存，per-row scale，2× 压缩且在 Ada 上比 bf16 快 3.5×。
3. **调度层**：ComfyUI 动态 offload —— 把「同时装得下」放宽成「同时用得到的那部分装得下」。

任何一层缺席，这块 4090 都跑不动 H3。

---

## 五、本文订正与新增的待办

**订正 SUMMARY 的一条结论**：

> 原文：「当初判断『nvfp4 是 Blackwell 特性、Ada 用不了』…该判断未经实测证实。」

实测后应表述为：**Ada 没有 FP4 张量核（`scaled_mm_nvfp4` 硬失败于 `CUBLAS_STATUS_NOT_SUPPORTED`），但 comfy_kitchen 有解包降级路径，nvfp4 权重在算子层能正常出结果。** 换 int8 这个决策的*理由*要改（不是「不能用」，是「用了没有速度收益」），但决策本身在当时是对的 —— 只是错过了 10.7 GiB 的显存收益。

**新增 / 细化的 TODO**：

1. **端到端验证 nvfp4 text encoder**（原 TODO 1，现有了明确的验证方法与预期）：下 `qwen3vl_32b_..._nvfp4_awq.safetensors`（14.61 GiB）实跑，看 ① ComfyUI 加载路径是否有额外格式校验、② 解包开销在 25 B 参数上的实际代价、③ 省下的 10.7 GiB 能把分辨率 / 时长推到哪。
2. **DiT 也有 nvfp4 版本**可以同样评估 —— 但 DiT 要跑 20 步，解包开销要乘 20，收益可能远不如 text encoder（只跑一次）。**优先测 text encoder。**
3. **追一下 ComfyUI 的 fp8 调度路径**（§2.8 遗留）：真实 fp8 权重带 `input_scale`，实际加载后是否会走到 `torch._scaled_mm` 的快速核。这只影响对 fp8 那份权重的评价，不影响当前选型。

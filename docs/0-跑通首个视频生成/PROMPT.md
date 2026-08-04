# 需求：在 RTX 4090 上跑通 MiniMax H3，产出第一个视频

## 背景

MiniMax 于 2026-08-03 开源了全模态视频生成模型 H3（~33B，2K / 4–15 秒视频 + 32kHz 立体声）。本机已从 ModelScope `Comfy-Org/MiniMax-H3` 下载量化权重共 69.7 GB：

| 组件 | 文件 | 大小 |
| - | - | - |
| FL2VA transformer | `diffusion_models/minimax_h3_fl2va_pruned_fp8_scaled.safetensors` | 19.52 GB |
| Ref2VA transformer | `diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors` | 19.53 GB |
| Text encoder | `text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors` | 25.28 GB |
| Video VAE | `vae/minimax_h3_video_vae_fp16.safetensors` | 4.85 GB |
| Audio VAE | `vae/minimax_h3_audio_vae_fp32.safetensors` | 0.56 GB |

## 目标

**跑通端到端的一次生成**：给一段文本 prompt，产出一个带音频的视频文件。这是整个 playground 的地基——后续所有玩法（首尾帧、多模态参考、2K 重生成、批量生成）都建立在「能跑起来」之上。

## 硬约束

这台机器的物理限制决定了所有技术选型，任何方案必须先满足：

- **显存 24 GB**（RTX 4090，Ada 架构）。transformer 19.5 GB + text encoder 25.3 GB = 44.8 GB，**两者绝不可能同时在显存里**，必须分阶段加载 / offload。
- **系统内存 62 GB**，是 offload 的落脚处，同时也是上限。
- **Ada 架构不支持 nvfp4**（Blackwell 特性），已选 fp8 / int8 权重。
- 磁盘剩余约 140 GB（下载完成后）。

## 范围

**做**：

- 选定一条能在本机跑通的推理路径并搭好环境
- 成功生成至少 1 个视频文件（有画面 + 有音频）
- 记录实测的显存占用、耗时、以及跑通所需的关键配置
- 把「怎么再跑一次」固化下来，不能是只有当时能复现的一次性操作

**不做**（留给后续轮次）：

- 画质调优、prompt 工程体系
- 2K 重生成（H3-Regenerate-2K）
- 首尾帧 / 多模态参考等其他输入模式的系统性试验
- 批量生成、服务化、Web UI

## 验收标准

1. 执行一条命令或一个明确记录的流程，能产出视频文件
2. 视频可正常播放，画面与 prompt 相关，且含音轨
3. 全程未 OOM
4. 关键实测数据（显存峰值、单次耗时）落进 `SUMMARY.md`

## 待确认

- 推理路径选 ComfyUI 还是 diffusers——见 `PLAN.md` 的实证结论

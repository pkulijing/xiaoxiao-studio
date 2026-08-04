# MiniMax H3 Playground

MiniMax H3 全模态视频生成模型的本地推理实验场：在单卡 RTX 4090 上跑通 H3，试各种输入模式，攒 prompt 与生成样例。

## 目录结构

```
minimax/
├── configs/          # ComfyUI 权重路径配置、工作流 json
├── docs/             # 开发文档（按轮次分目录）+ DEVTREE.md
├── models/           # 模型权重，不入 git
├── scripts/          # 启动脚本
├── src/minimax/      # 本项目自己的代码
├── tests/
└── third_party/      # ComfyUI 等外部应用，不入 git
```

## 快速开始

先起 ComfyUI（它是生成的后端，两种用法都依赖它）：

```bash
bash scripts/run_comfyui.sh
```

**命令行生成**（可复现，适合脚本化）：

```bash
uv run python scripts/t2v.py "A cat wearing tiny glasses plays a grand piano, warm amber lighting"
uv run python scripts/t2v.py "..." --seconds 5 --width 1344 --height 768 --seed 42
```

**图形界面**：浏览器打开 `http://127.0.0.1:8188`，加载 `configs/workflows/` 下的工作流。

显存不够时逐级降档：`bash scripts/run_comfyui.sh --normalvram` → `--lowvram`（参数原样透传给 ComfyUI）。

首次使用需先安装 ComfyUI 并下载权重，见 `docs/0-跑通首个视频生成/`。

## 实测参考

864×480 / 56 帧（2.33 秒）/ 20 steps，RTX 4090：

| 权重 | 采样速度 | 显存峰值 |
| - | - | - |
| `fl2va_pruned_int8_convrot` | 1.07 s/it | 23767 MiB |
| `fl2va_pruned_fp8_scaled` | 1.63 s/it | 23733 MiB |

显存占用率 96.6%，**未使用任何降级参数**。更大分辨率或更长时长很可能 OOM。

## 硬件与模型

| 项       | 本机实际                                      |
| -------- | --------------------------------------------- |
| GPU      | RTX 4090 24 GB                                |
| 系统内存 | 62 GB                                         |
| 权重来源 | ModelScope `Comfy-Org/MiniMax-H3`（国内直连） |

H3 官方仓库为 bf16 全量（单 checkpoint 134 GB），24 GB 显存跑不动，本项目使用**量化权重 + offload**。

## 开发流程

本项目遵循 [全局 Constitution](https://github.com/pkulijing/claude-code-global/blob/master/GLOBAL_AGENTS.md) 中定义的「需求 - 计划 - 执行 - 总结」四步开发模式，文档记录见 `docs/`。

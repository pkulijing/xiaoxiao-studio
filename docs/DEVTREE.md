# 开发树

## 分类图例

| 图标 | 类型 | 说明 |
| - | - | - |
| 🌱 | 初建 | 某功能域首次从零建立 |
| ✨ | 功能 | 扩展用户可感知的能力 |
| 🐛 | 修复 | 纠正缺陷或回归 |
| 🏗️ | 重构 | 内部结构改善，用户行为不变 |
| 📦 | 工程 | 打包/CI/分发/工具链 |
| 🔬 | 探索 | 调研，可能被搁置 |

## 可视化

```mermaid
%%{init: {'flowchart': {'rankSpacing': 30, 'nodeSpacing': 20}}}%%
graph TD
  classDef genesis fill:#d4edda,stroke:#28a745,color:#155724,font-weight:bold
  classDef feature fill:#cce5ff,stroke:#0d6efd,color:#003d8f,font-weight:bold
  classDef bugfix fill:#f8d7da,stroke:#dc3545,color:#721c24,font-weight:bold
  classDef refactor fill:#fff3cd,stroke:#ffc107,color:#664d03,font-weight:bold
  classDef infra fill:#e2d9f3,stroke:#6f42c1,color:#3d1a78,font-weight:bold
  classDef research fill:#e2e3e5,stroke:#6c757d,color:#383d41,font-weight:bold
  classDef epic fill:#f8f9fa,stroke:#adb5bd,color:#495057,font-weight:bold,font-size:15px

  ROOT["minimax"]:::epic
  ROOT --> epic0
  ROOT --> epic1
  ROOT --> epic2
  ROOT --> epic3

  subgraph epic0["✅ 本地推理链路"]
    direction TB
    N0["🌱 0 · 跑通首个视频生成"]:::genesis
    N1["✨ 1 · ComfyUI 界面跑通生成与超分"]:::feature
    N7["✨ 7 · MOSS 生图串联 H3 视频"]:::feature
    N8["📦 8 · 模型与容器存储迁移"]:::infra
    N19["✨ 19 · 人物图片语音对口型"]:::feature
    N20["✨ 20 · 主站整合语音生视频"]:::feature
    N21["🐛 21 · 对口型保留输入画幅"]:::bugfix
    N0 ~~~ N1
    N1 ~~~ N7
    N7 ~~~ N8
    N8 ~~~ N19
    N19 ~~~ N20
    N20 ~~~ N21
  end

  subgraph epic1["✅ 生图链路"]
    direction TB
    N2["🌱 2 · 生图工作流调研与跑通"]:::genesis
    N4["🐛 4 · 默认千问编辑工作流提速"]:::bugfix
    N6["🔬 6 · MOSS 本地指令遵循对照"]:::research
    N9["✨ 9 · 手机远程生图与换脸"]:::feature
    N10["✨ 10 · 网站图生图与图生视频"]:::feature
    N11["✨ 11 · 历史分页与统一资产库"]:::feature
    N12["✨ 12 · 作业与资产批量删除"]:::feature
    N13["🐛 13 · 资产原图直接复用"]:::bugfix
    N15["✨ 15 · 网站视频换头"]:::feature
    N16["🐛 16 · 视频换头免填文字"]:::bugfix
    N2 ~~~ N4
    N4 ~~~ N6
    N6 ~~~ N9
    N9 ~~~ N10
    N10 ~~~ N11
    N11 ~~~ N12
    N12 ~~~ N13
    N13 ~~~ N15
    N15 ~~~ N16
  end

  subgraph epic2["✅ 人像一致性生图"]
    direction TB
    N3["✨ 3 · 人像一致性生图"]:::feature
    N5["✨ 5 · 换脸与换头双工作流"]:::feature
    N3 ~~~ N5
  end

  subgraph epic3["✅ 语音链路"]
    direction TB
    N17["🌱 17 · 开源语音生成与换声"]:::genesis
  end
```

## 节点索引

> 最后更新：2026-11-12 | 共 20 轮

| # | 名称 | 类型 | 所属 Epic | 一句话描述 |
| - | - | - | - | - |
| 0 | 跑通首个视频生成 | 🌱 初建 | 本地推理链路 | 用 ComfyUI v0.30.0 在 4090 上跑通 H3 量化权重，产出首个带 32kHz 立体声的视频 |
| 1 | ComfyUI 界面跑通生成与超分 | ✨ 功能 | 本地推理链路 | 在图形界面里跑通 T2V / I2V / SeedVR2 超分三条链路，输出精确 1920×1080，并实测了结 nvfp4 悬案 |
| 2 | 生图工作流调研与跑通 | 🌱 初建 | 生图链路 | 补上「先生图、再从图生视频」的上游：Z-Image-Turbo 文生图 + Qwen-Image-Edit 图生图（含双图姿态迁移），两条完整链路的首帧 SSIM 均过 0.9 |
| 3 | 人像一致性生图 | ✨ 功能 | 人像一致性生图 | 给一张人像照片按文字指令生成这个人做某事：打开模板内建的 Lightning 4 步开关得 11× 提速，并把腿部畸变归因到 prompt 内容而非分辨率（40 张对照证伪了面积假设） |
| 4 | 默认千问编辑工作流提速 | 🐛 修复 | 生图链路 | 原 UI 入口默认启用 Lightning 4 步，实测快慢档 6.73/52.18 秒，主目录入口热跑 3.22 秒 |
| 5 | 换脸与换头双工作流 | ✨ 功能 | 人像一致性生图 | 用 ReActor 换脸与 Qwen + BFS 换头封装双图身份迁移，包含快速档、准备脚本与真实入口验收 |
| 6 | MOSS 本地指令遵循对照 | 🔬 探索 | 生图链路 | 在 RTX 4090 上完成 MOSS 自然语言、Layout 与 Z-Image 三 seed 对照，保留原图、参数和遥测证据 |
| 7 | MOSS 生图串联 H3 视频 | ✨ 功能 | 本地推理链路 | MOSS 首图自动对齐到最近32倍数后接入 H3，独立描述与 seed、原生音轨及首图缓存均已实测 |
| 8 | 模型与容器存储迁移 | 📦 工程 | 本地推理链路 | 权重与下载缓存迁至 2 TB 盘，运行环境与 Docker 迁至 1 TB ext4 盘，清理旧副本释放约 245 GiB |
| 9 | 手机远程生图与换脸 | ✨ 功能 | 生图链路 | 将 MOSS 生图与 Qwen + BFS 换头封装为手机网页，支持上传、下载、恢复任务和清理电脑图片副本，已获用户确认交付 |
| 10 | 网站图生图与图生视频 | ✨ 功能 | 生图链路 | 在手机网站加入 Qwen 单图编辑和 H3 带音轨视频，时长 2～8 秒、默认 5 秒，支持复用、播放、下载和受控清理 |
| 11 | 历史分页与统一资产库 | ✨ 功能 | 生图链路 | 历史按需分页、活动任务独立轮询，统一查看上传及生成资产，全部图片输入可复用历史图片 |
| 12 | 作业与资产批量删除 | ✨ 功能 | 生图链路 | 历史作业与资产库支持批量删除，删作业联动清理输出，删输出保留 Prompt，自动回收空目录并恢复延迟清理 |
| 13 | 资产原图直接复用 | 🐛 修复 | 生图链路 | 选择已有图片直接引用原文件和原 ID，不新增副本，保留任务引用与删除保护 |
| 15 | 网站视频换头 | ✨ 功能 | 生图链路 | 接入无 TaoMate 的 H3 整头替换，支持短视频上传与原 ID 复用、静音、播放下载及任务回收，网站真实生成验证通过 |
| 16 | 视频换头免填文字 | 🐛 修复 | 生图链路 | 参考图直接指定整头身份，外貌文字可选，合并安卓相册上传兼容与失败反馈 |
| 17 | 开源语音生成与换声 | 🌱 初建 | 语音链路 | 将 Ming、Breeze 与 MeanVC2 接入主站和 ComfyUI，支持语音生成、换声、参考音自动转写及本地选段 |
| 19 | 人物图片语音对口型 | ✨ 功能 | 本地推理链路 | 用 SoulX Pro 将单人人像与原语音生成对口型视频，512×512、连续生成 3.9 秒片段约 11 秒，支持卸载与释放模型 |
| 20 | 主站整合语音生视频 | ✨ 功能 | 本地推理链路 | 将 SoulX 对口型接入主站视频页、认证、任务历史与媒体管理，只保留主站页面入口 |
| 21 | 对口型保留输入画幅 | 🐛 修复 | 本地推理链路 | 原生支持横屏、竖屏和方形对口型，保留完整画面并统一 worker、编排与主站尺寸校验 |

## Epic 结构

（此区块由作者维护。在此用 Markdown 标题层级定义目标树。叶 Epic 包含「状态」（已完成 / 进行中 / 已放弃）与「轮次」（逗号分隔的开发项编号列表）字段；非叶 Epic 仅作为分组节点。完整规范见 ~/.claude/skills/devtree/SKILL.md。）

### 本地推理链路

- 状态：已完成
- 轮次：0, 1, 7, 8, 19, 20, 21

### 生图链路

- 状态：已完成
- 轮次：2, 4, 6, 9, 10, 11, 12, 13, 15, 16

### 人像一致性生图

- 状态：已完成
- 轮次：3, 5

### 语音链路

- 状态：已完成
- 轮次：17

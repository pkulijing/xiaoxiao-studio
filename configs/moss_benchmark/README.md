# 固定指令遵循对照配置

`prompt.txt` 是用户原始完整提示词；A、C 逐字使用。B 的 `layout.json` 使用 OpenMOSS 官方用户指南的 `summary/items/bbox_coord_space/bbox_format` 格式；summary 保留原文，items 只重述原有对象、文字和属性，增加明确位置。坐标采用 1024 方形画布、中心原点、yxyx，范围为 -512～512。

`A-seed42-api.json`、`B-seed42-api.json`、`C-seed42-api.json` 可直接提交给 ComfyUI `/prompt`，外面包一层 `{"prompt": 图}`。正式脚本每次保存实际提交图；示例不代表实际运行记录。

## 原生模板与控制变量

来源为 Comfy-Org `workflow_templates` 的 `image_moss_image_t2i.json`、`image_moss_image_t2i_bboxes.json`，以及本仓 `configs/workflows/z_image_t2i.json`。原始模板快照由本轮文档 assets 保存。

MOSS 自然语言模板外层 SLG 开关为 false；其子图模型连接为 UNETLoader → SkipLayerGuidanceDiTSimple → switch 的 true 输入，而 UNETLoader 直接接 switch 的 false 输入，switch 输出接 KSampler。SLG 节点参数为 double_layers 空字符串、single_layers `22`、start_percent 0、end_percent 0.5。外层开关决定实际选择，不能只看子图节点显示的默认值。

Layout 专用模板的外层 SLG 为 true。为使 A/B 除输入格式之外采样图完全一致，本实验统一使用自然语言模板的 SLG=false，直接连接 UNETLoader → KSampler。B 将官方 JSON 字符串交给同一个 CLIPTextEncode；没有执行 bbox 专用模板的全部默认设置。

A/B 均关闭 prompt enhancer，不运行 TextGenerate，均使用 25 步、CFG 2.5、er_sde/simple、denoise 1、1024×1024、batch 1。文本编码器按需求选 INT8 ConvRot，替换模板展示的 W4A8 GPTQ。负提示词沿用模板的 `nsfw, worst quality, bad anatomy, watermark, jpeg artifact`。不加独立 shift 节点，使用模型默认值。

C 为已有 Z-Image-Turbo INT8，文本编码器为 Qwen3 4B FP8 mixed，VAE 为 ae；8 步、CFG 1、res_multistep/simple、denoise 1、AuraFlow shift 3，负条件为正条件的 ConditioningZeroOut。

## 运行与数据

入口是 `scripts/moss_benchmark.py`。用 `--groups` 指定 A/B/C，`--seeds` 指定 42、123、2026 中任意子集；默认只跑 A/B。`--output` 必填，`--url` 默认本机 8188。`--export-only` 只导出 API 图，不连接服务。必要时单项添加 `--text-device cpu` 或 `--tiled`，实际配置随请求和结果保存，不能将调整后的重试覆盖失败。

每张生成一个带 UTC 时间和随机后缀的目录；目录已存在即报错。内含 request、submission、逐次轮询 polls、最终 history、result 及全部图片副本。失败保留 failure.log，并停止后续生成。超时不会自动取消或重新提交任务，需检查服务队列后决定后续操作。

总耗时使用 monotonic，包含排队、history 轮询和图片取回。普通 HTTP history 不含完整逐节点起止事件，因此 sampling_seconds 和 node_seconds 明确为空；采样耗时需要结合服务日志另记。GPU、RAM 与 CPU 卸载由外部监测记录，本脚本不把模型体积或 PyTorch allocated 当成全卡显存。

## 带节点事件的运行方式

`scripts/moss_benchmark_events.py` 在提交前连接 WebSocket，用既有 ComfyUI 环境中的 aiohttp 记录每张的 `events.jsonl` 和 `events_summary.json`。节点 walltime 是客户端接收相邻 executing 事件的时间差，含调度与传输；采样节点含首次 GPU 加载，不能当成纯采样内核时间。缓存节点另列，不伪造零耗时。

在本轮工作树根执行（服务须已启动，复跑会新增完整记录）：

```bash
uv run --no-project \
  --python /home/jing/Developer/minimax/third_party/ComfyUI/.venv/bin/python \
  python scripts/moss_benchmark_events.py \
  --output docs/6-MOSS本地指令遵循对照/assets/results \
  --groups A B C --seeds 42 123 2026
```

监测入口为 `scripts/moss_monitor.py --pid <ComfyUI进程PID> --output <新JSONL路径> --interval .2`，需具有主机 GPU 访问权限；`--summary <已有JSONL路径>` 输出基线与峰值汇总。脚本只记录全卡总显存，未把 PyTorch allocator 统计当成全部 GPU 占用。

取消事件采集任务时，脚本会协作停止本地轮询与下载，等待本地 worker 退出并保留已收集事件及实际请求。它不会自动中断服务端 GPU 任务，重新提交前应检查队列。在途 HTTP 操作不能瞬时停止，需等待其返回或默认60秒socket超时；该超时不是整个请求的硬截止时间。

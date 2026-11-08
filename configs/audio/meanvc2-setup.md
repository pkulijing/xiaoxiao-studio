# MeanVC2 独立运行记录

源码：`ASLP-lab/MeanVC2@13acf84c1bf135ea5edad9c245b345289b06b33e`（2026-09-13）。权重：`ASLP-lab/MeanVC2@39cdd19522fe896c227da691314d9a0e3b995486`。代码和主权重的官方标注均为 Apache-2.0；WavLM 原始权重以 Microsoft 上游条款为准。

环境位于主 checkout 的 `third_party/MeanVC2/.venv`，使用 uv 管理的 Python 3.11.14。PyTorch/torchaudio 为 2.5.1。实际环境完整锁定在 `meanvc2-requirements.lock`；不安装到 ComfyUI 环境。

安装顺序是创建 Python 3.11 uv venv，先安装 `torch==2.5.1 torchaudio==2.5.1`，再从清华镜像安装本目录锁文件。安装时去除 `NO_PROXY/no_proxy` 以使用当前已配置代理。原生包的 `src.model.__init__` 会导入训练及评估模块，所以文件推理环境也需要它们的依赖；这些 import 不会启动训练或自动下载 FunASR 模型。当前实际文件链路不使用 FunASR 权重或 fairseq。

## 权重来源

HF 的最小清单为 `fastu2pp_160ms.pt`、`meanvc2_120ms_40ms.safetensors`、`vocos.pt`，合计约 350 MB；尺寸及 SHA256 见 `meanvc2.json`。没有下载 40 ms 档，也没有下载训练数据。

说话人模型使用官方 `initialization.py` 指定的 Google Drive 文件 `1-aE1NfzpRCLxA4GUxX9ITI3F9LlbtEGP`（1,301,926,579 字节）。基础 WavLM-Large 原始文件仅用于提取原生 `cfg`，转换时由 fine-tune checkpoint 提供全部说话人模型权重。

上游 initialization.py 指定的 Microsoft GitHub release URL 实测 HTTP 404；Microsoft 官方 `unilm/wavlm/README.md` 提供的 Azure 链接实测签名失败，因此使用该 README 同时列出的 Google Drive 原始文件 `12-cB34qCTvByWT-QtOcZaqwwO21FLSqU`。这是同一 Microsoft WavLM-Large 的原始下载源，没有替换成其他编码器。Google Drive 需确认大文件下载，但不需要登录。网络较慢时对原文件使用 HTTP Range 分段，逐块核实 Content-Range 和长度，最终合并；HF 文件另外核对官方 LFS SHA256。

## 运行契约

用该独立环境的 Python 执行项目 `scripts/audio_meanvc_worker.py --request /absolute/request.json`，请求字段见 `meanvc2-request.example.json`。桥接节点直接调用同一入口，不需将音频搬到上游目录。

仅支持 `conversion_mode=preserve`。使用上游推荐质量档 `120ms_40ms`，默认 3 steps，可设置上游原生 steps 参数。没有风格迁移模式。音频输入解码为单声道 PCM16 后交给上游特征提取，允许 0.5–120 秒的非静音音频；输出为 16 kHz 单声道 WAV。

调用上游 `infer_e2e` 的 ASR 特征提取与 VC 推理。说话人部分采用其 `runtime.src.speaker` 提供的配置构造器，免去重复加载基础 WavLM 权重；用 fine-tune 全量权重严格匹配，不允许静默遗漏。ASR 在 CPU、其余模型按请求设备执行；默认 CUDA，设备不可用时报错，不静默切到 CPU。

输出先写临时 WAV 并实际解码，成功后以不覆盖既存文件的方式发布 WAV，再写 JSON 元数据。子进程退出释放模型。真实耗时、显存峰值与音频时长以产物旁的元数据为准，不将论文实时性结果作为本机结论。

## 本机首次验证

2026-11-08 在 RTX 4090、ComfyUI 另常驻约 13.5 GiB 的条件下完成 Obama → Michelle 的 8 秒输入文件换声。生成 WAV 为 7.83 秒、16 kHz 单声道；含冷加载总耗时 15.67 秒，PyTorch 记录的峰值分配 1,615,674,880 字节（约 1.50 GiB）。这是文件转换冒烟，未测试首包延迟，不当作实时性能结论。该时长差异来自上游流式分帧的边界处理，需在人声停顿/尾音对照中检查。

官方 fine-tune checkpoint 含 `loss_calculator.projection.weight` 训练分类头，推理的 ECAPA-TDNN 没有此模块。worker 只排除这一明确的训练头，其余说话人权重和 VC 权重严格全量匹配；未知缺键/多键直接报错。

WAV 发布前进行峰值检查：原始峰值超过 0.98 时按统一比例衰减到 0.98，避免写入 PCM16 时削波；低于该阈值的音频不放大。衰减量和原始峰值写入元数据，保留原有相对音量变化。输入的 source/reference SHA256 同样写入产物元数据。

正式对照使用同一个 12 秒 Biden 原音，目标参考分别为 Trump、Obama、Michelle，各 12 秒；种子均为 42，steps=3。产物、请求与完整元数据位于本轮 `assets/results/meanvc2/`。

| 目标参考 | 输出时长 | 冷加载总耗时 | PyTorch 峰值分配 |
| --- | ---: | ---: | ---: |
| Trump | 11.83 s | 10.01 s | 1.60 GiB |
| Obama | 11.83 s | 9.34 s | 1.60 GiB |
| Michelle | 11.83 s | 9.28 s | 1.60 GiB |

三次原始输出峰值均低于 0.98，未触发幅度衰减。上述只证明文件推理、解码与输出契约成功，不证明人物相似度或真人感达到主观要求。源内容经 ASR bottleneck features 而非文字重写进入转换模型；是否漏音、误发音仍需独立 ASR 和人工对照。音色及表演保留需用户试听源/参考/结果。

## 本地运行注册

`scripts/register_audio_runtime.py` 只注册已经存在的模型环境，不下载、不安装，也不修改 ComfyUI 版本。参数 `--project-root` 指主 checkout，`--code-root` 指包含当前 worker 与桥接代码的 checkout/worktree。执行后原子更新主 checkout 的 `third_party/audio/runtime.json`，并将 ComfyUI 的 `MinimaxLocalAudio/__init__.py` 链接到当前代码。已有其他节点文件、其他运行配置和指向其他内容的软链会拒绝覆盖。

注册时检查三个模型的 Python、worker 与模型目录。`ready` 不根据目录存在或手动写入的旧标志决定，而从当前代码树 `docs/*/assets/results/{ming3,breeze2,meanvc2}/` 查找已完成的 metadata，并实际读取关联 PCM16 WAV，核对采样率、时长、非空与非静音。缺少成功样本的模型保留 `ready=false`；下载未完成的 Breeze 不能因目录已经创建而可用。重新注册会保留各模型既有的 `env` 等附加配置。

在当前代码根目录运行一条命令即可注册：

```sh
uv run scripts/register_audio_runtime.py --project-root /home/jing/Developer/minimax --code-root "$PWD"
```

此步骤不重启 ComfyUI；首次加载新节点仍需按项目服务管理方式正常重启。注册只改变本地桥接位置，模型与输出大文件继续留在主 checkout。

正式测试：`tests/test_audio_meanvc_worker.py` 覆盖请求路径、模式、覆盖保护、静音/短音频/非有限值、防削波及原子发布；`tests/test_register_audio_runtime.py` 通过临时完整目录运行真实注册 CLI，覆盖正常注册、未验证模型保持不可用、已有外部节点/配置拒绝覆盖，以及已管理软链修复。测试不加载模型、访问网络或使用 GPU；真实推理由上面的固定样本另行验证。

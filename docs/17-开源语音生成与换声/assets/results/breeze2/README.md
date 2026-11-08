# Breeze TTS 2 本机样本

已验证声音设计、参考音频克隆、参考音频加方向指令三条原生 eager 路径。所有样本使用 seed 42，输出 24 kHz、单声道 PCM16 WAV；对应 `.request.json` 保留完整输入，`.metadata.json` 保留版本、耗时与 CUDA 峰值。样本仅用于个人研究，声音设计使用成年人物描述，克隆参考是本目录自行生成的中文音频。

## 固定版本与环境

- 官方源码：`https://github.com/breezeblue-ai/breeze-tts`，commit `daa6cb2efe5471f09369229f322d20bb956cb3c3`，提交日期 2026-11-02。
- 权重：`BreezeBlue/breeze-tts-2`，Hugging Face revision `3e28c5151381a722f1d8661b4118c298caa77aa4`。
- 三份 safetensors 通过发布者的 ModelScope 镜像下载，大小与 SHA256 已同固定 Hugging Face revision 核对一致，使用项目 `scripts/download_audio_file.py` 分段下载后再次校验。精确哈希在 `configs/audio/breeze-smoke.json`。
- Python 3.12.13；torch / torchaudio `2.9.1+cu128`；transformers `4.57.3`；qwen-tts `0.1.1`；triton `3.5.1`。完整实际包版本在 `configs/audio/breeze-environment.txt`。
- 独立环境：主 checkout 的 `third_party/audio-breeze/.venv`；权重位于 `models/audio/breeze2`。官方 SoX 二进制探测和 flash-attn 缺失会打印提示，本次三种模式仍全部执行成功；没有启用 fast-all 或修改 ComfyUI 依赖。
- 官方代码为 Apache 2.0；模型权重及自托管输出按发布者研究和非商业许可使用，见 [官方权重许可](https://huggingface.co/BreezeBlue/breeze-tts-2/blob/3e28c5151381a722f1d8661b4118c298caa77aa4/LICENSE)。

## 实测结果

耗时包括每条独立进程内的模型冷加载和生成；CUDA 数字来自该进程 `torch.cuda.max_memory_allocated/max_memory_reserved`，包含模型与推理，不包含另一个 ComfyUI 进程。最初两句测试的整卡基线为 14677 / 24564 MiB，未退出或卸载 ComfyUI 即生成成功；这不是任意输入长度都能共存的保证。

| 样本 | 内容 | 时长 / 秒 | 耗时 / 秒 | CUDA allocated / reserved 峰值 MiB |
| --- | --- | ---: | ---: | ---: |
| breeze-design-zh | 中文，成熟女声，温柔自然 | 4.56 | 10.68 | 7965 / 8100 |
| breeze-design-en | 英文，成熟女声，平静 | 5.12 | 9.66 | 7964 / 8098 |
| breeze-zh-male-calm | 中文，成年低沉男声，平静 | 4.88 | 9.54 | 7967 / 8100 |
| breeze-en-male-caring | 英文，成年低沉男声，关心 | 5.20 | 9.77 | 7967 / 8104 |
| breeze-zh-female-teasing | 中文，成熟女声，调侃 | 4.88 | 9.45 | 7967 / 8100 |
| breeze-en-female-surprised | 英文，成熟女声，惊讶 | 4.72 | 9.37 | 7966 / 8100 |
| breeze-zh-bright-surprised | 中文，成年明亮女声，惊讶 | 5.92 | 10.39 | 7967 / 8104 |
| breeze-en-bright-calm | 英文，成年明亮女声，平静 | 4.48 | 9.09 | 7966 / 8100 |
| breeze-zh-clone | 原中文音频作参考，生成不同台词 | 6.48 | 10.69 | 7805 / 7850 |
| breeze-zh-direction | 相同参考和新台词，增加关心及较慢语速指令 | 6.24 | 10.62 | 8051 / 8174 |
| breeze-zh-long-calm | 344 字中文连续文本 | 60.96 | 57.42 | 8035 / 8092 |
| breeze-zh-long-final | 298 字中文连续文本 | 61.92 | 58.20 | 8008 / 8142 |

表中的性别、音色和情绪是输入要求，实际表达程度仍需试听。八条短句、克隆和方向样本都已完成 ffprobe 时长/编码检查及 PCM 振幅检查；汇总在 `configs/audio/breeze-validation.json`。文件哈希均不同，但文件不同不能单独证明音色与指令的语义效果。

两段连续文本都略超 30–60 秒目标，不能计作该项验收通过；未通过裁剪音频改变时长。已经准备 `breeze-zh-long-40s.request.json`（209 字）等待 GPU 空档生成。前两段长文尚未独立 ASR 或逐字听审，尾句完整性、漏读与重复仍未核实，不能仅凭一分钟输出判定连续文本稳定性成功。

克隆参考文字采用合成时提供的原始中文文本，包含 `[笑]` 事件标记；保留原始参考及生成台词以供对照。克隆身份相似度、方向控制效果和真人感均未设置未经标定的自动评分，需人工试听。

## 最终长文

`breeze-zh-long-40s.wav`：209 字输入，40.40 秒音频，含冷加载生成 40.22 秒，CUDA allocated 峰值 7996.5 MiB、reserved 8144 MiB。该条达到 30–60 秒时长要求；前两条超过一分钟的原始结果仍保留。内容完整性另见内容核对报告，真人感需试听。

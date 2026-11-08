# Ming 3.0 运行记录

模型为 `inclusionAI/Ming-3.0-tts-0.5B@7247f4c94a5b2e987404ed28a5cfec41b1a4ca61`，MIT。模型权重约 2.76 GiB；模型目录另有 CAMPPlus ONNX、分词器和配置，三份大文件大小及 SHA256 见 `ming3-samples.json`。使用官方 ModelScope 镜像下载，同固定 Hugging Face revision 的 LFS SHA256 核对一致。

本机不将官方旧版依赖安装进现有 ComfyUI，而是使用社区原生适配 `Saganaki22/ComfyUI-Ming-3-tts@1b154ead25d22bea6457f79cee26ed80afb45052` 的 loader/runtime。源码放在主目录 `third_party/ComfyUI-Ming-3-tts`，模型放在 `models/audio/ming3`。配置、分词器、词表、模型及 `campplus.onnx` 均取上述固定模型 revision；不可只放 safetensors。

执行 Python 是主目录 `third_party/ComfyUI/.venv/bin/python`。本机 Python 3.12.13、torch 2.13.0+cu130、transformers 5.14.1。仅补充缺少的 `onnxruntime==1.31.1`，安装时将全部既有已安装版本作为约束，没有升级或降级其他 ComfyUI 包。其他机器应先核对实际依赖，不能机械降级整套环境。

`scripts/audio_ming_worker.py` 仅导入适配中的推理模块，不加载其训练或 Whisper 节点。独立进程保留 ComfyUI 的 `torch.inference_mode()` 契约，使用 bf16、CUDA、CFG 2、10 flow steps、每段至多 750 steps。无参考音用 voice_design；有参考且无描述用 clone；同时有描述和参考用 freeform。后两者均需在页面提供参考音准确文字稿。

注册三个已准备环境的方法见 `meanvc2-setup.md` 的注册章节。完整样本批处理入口：在项目根用 `uv run python scripts/audio_batch.py configs/audio/ming3-samples.json --output-dir /tmp/ming3-comparison-new`。目标目录必须不存在；每段独立加载和退出，保留 request、worker log、metadata、WAV，失败直接报错，不把部分完成当全部成功。清单中的参考音路径来自本机实验工作树，搬迁时需改成新位置。该入口直接串行调用 worker；网页和 ComfyUI API 工作流使用 ComfyUI 队列，批处理实验时须确保其他推理空闲。

ComfyUI API 模板为 `tts-ming3.api.json`，标准节点输出 AUDIO；换声模板见 `voice-convert-meanvc2.api.json`，LoadAudio 文件名需对应 ComfyUI input 内文件。模板是 API prompt JSON，提交时作为 `/prompt` 请求的 `prompt` 字段，不是宣称已经含图形布局的前端 workflow JSON。

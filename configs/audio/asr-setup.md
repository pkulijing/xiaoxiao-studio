# 参考音自动识别

网页使用本地 `openai/whisper-base`，固定 revision `e37978b90ca9030d5170a5c07aadb050351a65bb`；权重、分词器及 SHA256 清单见本轮 `assets/asr/model_manifest.json`。模型放主 checkout 的 `models/audio/asr/whisper-base`，约 282 MiB。使用既有 `third_party/MeanVC2/.venv/bin/python` 中的 Transformers/PyTorch，无新增依赖。

`scripts/audio_transcribe_worker.py` 只读本地模型，显式 CPU 和离线模式，音频分段识别，不传台词提示。网页通过 `POST /api/files/{id}/transcript` 自动取参考文字，可按需校正。TTS 提交时没有参考文字则后台自动补齐；声音转换不识别文字。

每次启动隔离子进程、单并发，最长 180 秒；不持有任务数据库全局锁等待识别。缓存按资产 ID 和音频 SHA256，参考被删除或修改时不会发布旧识别结果。当前 12 秒公开参考实测约 3.4 秒；已缓存时直接返回。

本机已准备上述资源。其他机器复现时应先安装对应三个语音环境，再从官方固定 revision 按清单准备 Whisper-base 文件；本项目不会在用户选择参考音时临时联网下载或上传音频至外部 ASR 服务。

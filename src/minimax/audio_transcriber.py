"""有界、离线、仅 CPU 的参考语音转写进程。"""

import json
import os
import subprocess
import threading
from pathlib import Path

from minimax.repo_paths import main_checkout


class AudioTranscriber:
    _slot = threading.BoundedSemaphore(1)

    def __init__(self, repo_root: Path):
        self.repo_root = repo_root

    def transcribe(self, path: Path) -> str:
        root = main_checkout(self.repo_root)
        python = root / "third_party/MeanVC2/.venv/bin/python"
        model = root / "models/audio/asr/whisper-base"
        worker = self.repo_root / "scripts/audio_transcribe_worker.py"
        if not python.is_file() or not worker.is_file() or not model.is_dir():
            raise ValueError("本地语音识别环境尚未准备完成，请稍后重试")
        if not self._slot.acquire(timeout=1):
            raise ValueError("正在识别另一段参考音，请稍后重试")
        try:
            env = os.environ.copy()
            env.update(CUDA_VISIBLE_DEVICES="", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
            result = subprocess.run(
                [str(python), str(worker), "--model-root", str(model), "--audio", str(path)],
                env=env,
                check=True,
                capture_output=True,
                text=True,
                timeout=180,
            )
            value = json.loads(result.stdout)
            text = value.get("text") if isinstance(value, dict) else None
            if not isinstance(text, str) or not text.strip():
                raise ValueError("没有识别到有效文字，请更换清晰参考音或重试")
            if len(text) > 8000:
                raise ValueError("识别文字过长，请使用更短的参考音")
            return text.strip()
        except subprocess.TimeoutExpired as exc:
            raise ValueError("参考音识别超时，请缩短音频后重试") from exc
        except (OSError, subprocess.CalledProcessError, json.JSONDecodeError) as exc:
            raise ValueError("参考音识别失败，请确认音频清晰后重试") from exc
        finally:
            self._slot.release()

"""以背压逐句驱动原生Breeze和Lite，不在内存累计整场视频。"""

import os
import threading
from pathlib import Path

from dotenv import dotenv_values
from PIL import Image, ImageOps

from minimax.audio_media import AudioMedia
from minimax.live_media import assemble, command
from minimax.live_text import sentences
from minimax.llm_text import LlmTextSource
from minimax.native_worker import NativeWorker
from minimax.repo_paths import main_checkout


class LiveAvatarRunner:
    assemble = staticmethod(assemble)

    def __init__(self, repo):
        self.repo = Path(repo)
        self.root = main_checkout(repo)
        self.lock = threading.Lock()
        self.workers = []
        self.closing = False

    def text_source(self):
        return LlmTextSource(dotenv_values(self.root / ".env.local", interpolate=False))

    def require_ready(self):
        app = self.root / "third_party"
        required = [
            app / "audio-breeze/.venv/bin/python",
            app / "SoulX-FlashHead/.venv/bin/python",
            self.repo / "scripts/live_avatar_worker.py",
            self.root
            / "models/SoulX-FlashHead-1_3B/Model_Lite/diffusion_pytorch_model.safetensors",
            self.root / "models/SoulX-FlashHead-1_3B/VAE_LTX/diffusion_pytorch_model.safetensors",
            self.root / "models/SoulX-FlashHead-1_3B/wav2vec2-base-960h/config.json",
            self.root / "models/audio/breeze2/config.json",
        ]
        if any(not path.is_file() for path in required):
            raise ValueError("持续口播的Lite、Breeze或原生运行环境尚未就绪")

    def close(self):
        with self.lock:
            self.closing = True
            workers = list(self.workers)
        for worker in workers:
            worker.close()

    def _worker(self, kind, folder):
        app = (
            self.root / "third_party" / ("audio-breeze" if kind == "speech" else "SoulX-FlashHead")
        )
        env = os.environ.copy()
        for name in ("PYTHONPATH", "DEEPSEEK_API_KEY", "LIVE_LLM_API_KEY"):
            env.pop(name, None)
        env.update(
            HF_HUB_OFFLINE="1",
            TRANSFORMERS_OFFLINE="1",
            OMP_NUM_THREADS="4",
            TORCHINDUCTOR_COMPILE_THREADS="2",
            TORCHINDUCTOR_CACHE_DIR=str(app / ".compile-cache"),
            XDIT_LOGGING_LEVEL="ERROR",
        )
        native = NativeWorker(
            [
                str(app / ".venv/bin/python"),
                "-u",
                str(self.repo / "scripts/live_avatar_worker.py"),
                "--kind",
                kind,
                "--root",
                str(self.root),
            ],
            cwd=app,
            log=folder / f"{kind}.log",
            env=env,
        )
        with self.lock:
            if self.closing:
                raise InterruptedError("口播已停止")
            self.workers.append(native)
        return native

    def run(self, job, image, folder, emit, check):
        check()
        with self.lock:
            self.closing = False
            self.workers = []
        reference = None
        if job.get("voice_mode") == "reference":
            emit({"event": "phase", "phase": "preparing_reference"})
            reference = folder / "voice-reference-input.wav"
            AudioMedia.prepare(Path(job["_reference_path"]), reference, max_duration=30)
            check()
        picture = folder / "portrait.png"
        with Image.open(image) as source:
            ImageOps.pad(
                ImageOps.exif_transpose(source).convert("RGB"), (512, 512), color="black"
            ).save(picture)
        video, speech = self._worker("video", folder), self._worker("speech", folder)
        try:
            emit({"event": "phase", "phase": "loading_video"})
            list(
                video.events(
                    {"action": "init", "image": str(picture), "output": str(folder)}, check=check
                )
            )
            emit({"event": "phase", "phase": "loading_voice"})
            list(
                speech.events(
                    {
                        "action": "init",
                        "output": str(folder),
                        "instruct": job["instruct"],
                        "reference": str(reference) if reference else None,
                        "reference_text": job.get("reference_text", "") if reference else "",
                        "language": job["language"],
                        "fast_options": {
                            "fast_backbone_decode": True,
                            "fast_depth_decoder": True,
                            "fast_codec": True,
                        },
                    },
                    check=check,
                )
            )
            fragments = (
                self.text_source().fragments(job["prompt"], check=check)
                if job["live_source"] == "llm"
                else (job["prompt"][i : i + 32] for i in range(0, len(job["prompt"]), 32))
            )
            spoken = 0
            try:
                for text in sentences(fragments):
                    check()
                    emit({"event": "phase", "phase": "speech"})
                    found = False
                    for event in speech.events({"action": "speak", "text": text}, check=check):
                        if event["event"] != "speech":
                            continue
                        if (
                            found
                            or event["index"] != spoken
                            or event["path"] != f"speech-{spoken:04}.wav"
                        ):
                            raise ValueError("语音片段序号无效")
                        found = True
                        audio = folder / event["path"]
                        AudioMedia.validate_output(audio, max_duration=60)
                        pcm = audio.with_name(audio.stem + "-16k.wav")
                        command(
                            [
                                "ffmpeg",
                                "-v",
                                "error",
                                "-nostdin",
                                "-i",
                                str(audio),
                                "-ar",
                                "16000",
                                "-ac",
                                "1",
                                "-c:a",
                                "pcm_s16le",
                                str(pcm),
                            ],
                            check=check,
                            timeout=20,
                        )
                        emit({**event, "event": "sentence", "text": text})
                        emit({"event": "phase", "phase": "video"})
                        for chunk in video.events(
                            {"action": "push", "audio": str(pcm)}, check=check
                        ):
                            if chunk["event"] == "chunk":
                                emit({**chunk, "path": str(folder / chunk["path"])})
                        audio.unlink()
                        pcm.unlink()
                    if not found:
                        raise ValueError("本地语音模型没有交付本句输出")
                    spoken += 1
                if not spoken:
                    raise ValueError("文本来源没有返回可朗读正文")
                for chunk in video.events({"action": "finish"}, check=check):
                    if chunk["event"] == "chunk":
                        emit({**chunk, "path": str(folder / chunk["path"])})
            finally:
                if hasattr(fragments, "close"):
                    fragments.close()
        finally:
            self.close()

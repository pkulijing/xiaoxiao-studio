"""常驻本地识别与原生流式合成；轮次取消不销毁已预热模型。"""

import base64
import os
import threading
import wave
from pathlib import Path
from uuid import uuid4

from dotenv import dotenv_values

from minimax.audio_media import AudioMedia
from minimax.chat_history import llm_values
from minimax.live_text import sentences
from minimax.llm_text import LlmTextSource
from minimax.native_worker import NativeWorker
from minimax.repo_paths import main_checkout
from minimax.voice_expression import VOCAL_TAGS, VoiceExpression


class VoiceCallRunner:
    def __init__(self, repo):
        self.repo = Path(repo)
        self.root = main_checkout(self.repo)
        self.workers = []
        self.lock = threading.Lock()
        self.closing = False

    def text_source(self):
        return LlmTextSource(llm_values(self.repo))

    def asr_paths(self):
        values = dotenv_values(self.root / ".env.local", interpolate=False)
        python = Path(
            values.get("VOICE_ASR_PYTHON") or "~/.local/share/uv/tools/daobidao/bin/python3"
        ).expanduser()
        model = Path(
            values.get("VOICE_ASR_MODEL_DIR")
            or "~/.cache/modelscope/hub/models/zengshuishui/Qwen3-ASR-onnx"
        ).expanduser()
        return python, model

    def require_ready(self, *, ramble=False):
        asr_python, asr_model = self.asr_paths()
        required = [
            self.root / "third_party/audio-breeze/.venv/bin/python",
            self.root / "models/audio/breeze2/config.json",
            self.repo / "scripts/voice_speech_worker.py",
            self.repo / "scripts/live_avatar_worker.py",
        ]
        if not ramble:
            required += [
                asr_python,
                self.repo / "scripts/voice_asr_worker.py",
                *(
                    asr_model / "model_0.6B" / name
                    for name in ("conv_frontend.onnx", "encoder.int8.onnx", "decoder.int8.onnx")
                ),
                *(
                    asr_model / "tokenizer" / name
                    for name in (
                        "vocab.json",
                        "merges.txt",
                        "tokenizer_config.json",
                        "config.json",
                        "chat_template.json",
                        "preprocessor_config.json",
                    )
                ),
            ]
        if any(not path.is_file() for path in required):
            raise ValueError("本地语音通话的识别、合成模型或运行环境尚未准备完成")

    def _worker(self, kind, folder):
        app = self.root / "third_party/audio-breeze"
        python = app / ".venv/bin/python"
        arguments = []
        if kind == "asr":
            python, model = self.asr_paths()
            app = python.parent
            arguments = ["--model-root", str(model)]
        env = os.environ.copy()
        for name in ("PYTHONPATH", "LIVE_LLM_API_KEY", "DEEPSEEK_API_KEY", "OPENROUTER_API_KEY"):
            env.pop(name, None)
        env.update(
            HF_HUB_OFFLINE="1",
            TRANSFORMERS_OFFLINE="1",
            OMP_NUM_THREADS="4",
            TORCHINDUCTOR_COMPILE_THREADS="2",
            TORCHINDUCTOR_CACHE_DIR=str(app / ".compile-cache"),
        )
        if kind == "asr":
            env["CUDA_VISIBLE_DEVICES"] = ""
        worker = NativeWorker(
            [
                str(python),
                "-u",
                str(self.repo / f"scripts/voice_{kind}_worker.py"),
                "--root",
                str(self.root),
                *arguments,
            ],
            cwd=app,
            log=folder / f"{kind}.log",
            env=env,
        )
        with self.lock:
            if self.closing:
                raise InterruptedError("语音通话已结束")
            self.workers.append(worker)
        return worker

    def close(self):
        with self.lock:
            self.closing = True
            workers = list(self.workers)
        for worker in workers:
            worker.close()

    def prepare(self, job, folder, emit, check):
        with self.lock:
            if self.closing:
                raise InterruptedError("语音通话已结束")
        self.folder, self.persona = Path(folder), job.get("persona")
        self.ramble = job.get("conversation_mode") == "ramble"
        self.folder.mkdir(parents=True, exist_ok=True)
        reference = None
        if job.get("voice_mode") == "reference":
            emit({"event": "phase", "phase": "preparing_reference"})
            reference = self.folder / "voice-reference-input.wav"
            AudioMedia.prepare(Path(job["_reference_path"]), reference, max_duration=30)
            check()
        if not self.ramble:
            self.asr = self._worker("asr", self.folder)
            emit({"event": "phase", "phase": "loading_asr"})
            list(self.asr.events({"action": "init"}, check=check))
        self.speech = self._worker("speech", self.folder)
        emit({"event": "phase", "phase": "loading_voice"})
        list(
            self.speech.events(
                {
                    "action": "init",
                    "output": str(self.folder),
                    "instruct": job["instruct"],
                    "reference": str(reference) if reference else None,
                    "reference_text": job.get("reference_text", "") if reference else "",
                    "fast_options": {
                        "fast_backbone_decode": True,
                        "fast_depth_decoder": True,
                        "fast_codec": True,
                    },
                },
                check=check,
            )
        )
        emit({"event": "phase", "phase": "warming"})
        self._speak("你好，我已经准备好了，我们开始聊天吧。", lambda _: None, check, check)

    def transcribe(self, pcm, check):
        if not isinstance(pcm, bytes) or len(pcm) % 2 or not 9600 <= len(pcm) <= 640000:
            raise ValueError("通话语音须为0.3～20秒的16kHz单声道PCM16")
        path = self.folder / f"incoming-{uuid4().hex}.wav"
        cancelled = None

        def poll():
            nonlocal cancelled
            if cancelled is None:
                try:
                    check()
                except InterruptedError as error:
                    cancelled = error

        try:
            with wave.open(str(path), "wb") as stream:
                stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                stream.writeframes(pcm)
            events = list(self.asr.events({"action": "transcribe", "path": str(path)}, check=poll))
            poll()
            if cancelled is not None:
                raise cancelled
            records = [event for event in events if event["event"] == "transcript"]
            if len(records) != 1 or not isinstance(records[0].get("text"), str):
                raise ValueError("本地识别没有返回有效结果")
            text = records[0]["text"].strip()
            if len(text) > 500:
                raise ValueError("识别文字超过500字，请缩短单次话语")
            return text
        finally:
            path.unlink(missing_ok=True)

    def _speak(self, text, emit, check, alive, *, turn_id=None, delivery=None):
        cancel_path = self.folder / f"cancel-{uuid4().hex}"
        cancelled = None
        samples = 0

        def poll():
            nonlocal cancelled
            alive()
            if cancelled is None:
                try:
                    check()
                except InterruptedError as error:
                    cancelled = error
                    cancel_path.touch()

        try:
            for event in self.speech.events(
                {
                    "action": "speak",
                    "text": text,
                    "cancel_path": str(cancel_path),
                    **({"turn_id": turn_id} if turn_id is not None else {}),
                    **({"delivery": delivery} if delivery is not None else {}),
                },
                check=poll,
            ):
                poll()
                if event["event"] != "audio" or cancelled is not None:
                    continue
                try:
                    pcm = base64.b64decode(event["pcm"], validate=True)
                except (ValueError, TypeError, KeyError) as error:
                    raise ValueError("本地合成返回了无效音频块") from error
                if (
                    event.get("sample_rate") != 24000
                    or not pcm
                    or len(pcm) % 2
                    or len(pcm) >= 65536
                ):
                    raise ValueError("本地合成音频块格式或大小无效")
                samples += len(pcm) // 2
                if samples > 60 * 24000:
                    raise ValueError("本地合成语音超过60秒")
                try:
                    emit({"event": "audio", "pcm": event["pcm"], "sample_rate": 24000})
                except InterruptedError as error:
                    cancelled = error
                    cancel_path.touch()
            if cancelled is not None:
                raise cancelled
            check()
            if not samples:
                raise ValueError("本地合成没有返回可播放声音")
        finally:
            cancel_path.unlink(missing_ok=True)

    def answer(self, messages, emit, check, alive):
        sequence = 0
        turn_id = uuid4().hex
        expression = VoiceExpression()

        def fragments():
            raw = self.text_source().chat(
                messages,
                persona=self.persona,
                check=check,
                voice_expression=True,
                **({"ramble": True} if self.ramble else {}),
                on_diagnostic=lambda event: emit({"event": "llm_diagnostic", "diagnostic": event}),
                on_usage=lambda usage: emit({"event": "llm_usage", "usage": usage}),
            )
            clean = expression.fragments(raw)
            announced = False
            try:
                for fragment in clean:
                    check()
                    if not announced:
                        emit({"event": "delivery", "instruction": expression.delivery})
                        announced = True
                    emit({"event": "text", "text": fragment})
                    yield fragment
            finally:
                clean.close()

        def audio(event):
            nonlocal sequence
            emit({**event, "sequence": sequence})
            sequence += 1

        source = fragments()
        try:
            for text in sentences(
                source, minimum=6, maximum=24, limit=240, clauses=True, protected=VOCAL_TAGS
            ):
                check()
                self._speak(
                    text, audio, check, alive, turn_id=turn_id, delivery=expression.delivery
                )
        finally:
            source.close()
            if not self.closing and not self.speech.closed:
                list(self.speech.events({"action": "reset"}, check=alive))

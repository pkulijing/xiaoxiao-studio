"""跨轮复用原生模型；打断等待当前原生调用返回后丢弃旧轮输出。"""

import hashlib
import shutil
import wave
from pathlib import Path

from PIL import Image, ImageOps

from minimax.audio_media import AudioMedia
from minimax.chat_history import llm_values
from minimax.live_avatar_runner import LiveAvatarRunner
from minimax.live_media import command
from minimax.live_text import sentences
from minimax.llm_text import LlmTextSource


class ChatAvatarRunner(LiveAvatarRunner):
    def text_source(self):
        return LlmTextSource(llm_values(self.repo))

    def prepare(self, job, image, folder, emit, check):
        self.folder = folder
        self.persona = job.get("persona")
        reference = None
        if job.get("voice_mode") == "reference":
            emit({"event": "phase", "phase": "preparing_reference"})
            original = Path(job["_reference_path"])
            source = folder / f"reference-source{original.suffix}"
            shutil.copyfile(original, source)
            reference = folder / "voice-reference-input.wav"
            with source.open("rb") as stream:
                input_digest = hashlib.file_digest(stream, "sha256").hexdigest()
            info = AudioMedia.prepare(source, reference, max_duration=30)
            check()
            with reference.open("rb") as stream:
                prepared_digest = hashlib.file_digest(stream, "sha256").hexdigest()
            emit(
                {
                    "event": "voice_reference",
                    "input_sha256": input_digest,
                    "prepared_sha256": prepared_digest,
                    "seconds": info.duration,
                }
            )
        with self.lock:
            if self.closing:
                raise InterruptedError("对话已结束")
        picture = folder / "portrait.png"
        with Image.open(image) as source:
            ImageOps.pad(
                ImageOps.exif_transpose(source).convert("RGB"), (512, 512), color="black"
            ).save(picture)
        self.video = self._worker("video", folder)
        self.speech = self._worker("speech", folder)
        emit({"event": "phase", "phase": "loading_video"})
        list(
            self.video.events(
                {
                    "action": "init",
                    "image": str(picture),
                    "output": str(folder),
                    "blocks_per_chunk": 1,
                },
                check=check,
            )
        )
        emit({"event": "phase", "phase": "loading_voice"})
        list(
            self.speech.events(
                {
                    "action": "init",
                    "output": str(folder),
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
        audio = self._say("你好，我已经准备好了，我们开始聊天吧。", check, check)
        try:
            self._video_audio(audio, lambda event: Path(event["path"]).unlink(), check, check)
            self._finish_video(lambda event: Path(event["path"]).unlink(), check, check)
        finally:
            audio.unlink(missing_ok=True)
        list(self.video.events({"action": "reset"}, check=check))

    def _say(self, text, check, alive):
        # 完整消费原生响应再检查轮次取消，避免生成器提前关闭杀掉已预热进程。
        events = list(self.speech.events({"action": "speak", "text": text}, check=alive))
        check()
        records = [event for event in events if event["event"] == "speech"]
        if len(records) != 1:
            raise ValueError("语音模型没有返回唯一片段")
        name = records[0]["path"]
        if Path(name).name != name or not name.startswith("speech-") or not name.endswith(".wav"):
            raise ValueError("语音输出路径无效")
        audio = self.folder / name
        AudioMedia.validate_output(audio, max_duration=60)
        return audio

    def _video_audio(self, audio, emit, check, alive):
        pcm = self.folder / "incoming.wav"
        command(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-y",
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
        packet = self.folder / "packet.wav"
        try:
            with wave.open(str(pcm), "rb") as stream:
                while data := stream.readframes(15360):
                    check()
                    with wave.open(str(packet), "wb") as output:
                        output.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                        output.writeframes(data)
                    events = list(
                        self.video.events({"action": "push", "audio": str(packet)}, check=alive)
                    )
                    check()
                    for event in events:
                        if event["event"] == "chunk":
                            emit({**event, "path": str(self.folder / event["path"])})
        finally:
            pcm.unlink(missing_ok=True)
            packet.unlink(missing_ok=True)

    def _finish_video(self, emit, check, alive):
        events = list(self.video.events({"action": "finish"}, check=alive))
        check()
        for event in events:
            if event["event"] == "chunk":
                emit({**event, "path": str(self.folder / event["path"])})

    def answer(self, messages, emit, check, alive):
        list(self.video.events({"action": "reset"}, check=alive))
        check()

        def fragments():
            for fragment in self.text_source().chat(
                messages,
                persona=self.persona,
                check=check,
                on_usage=lambda usage: emit({"event": "llm_usage", "usage": usage}),
            ):
                check()
                emit({"event": "text", "text": fragment})
                yield fragment

        source = fragments()
        try:
            for text in sentences(source, minimum=8, maximum=24, limit=240, clauses=True):
                check()
                audio = self._say(text, check, alive)
                try:
                    self._video_audio(audio, emit, check, alive)
                finally:
                    audio.unlink(missing_ok=True)
            self._finish_video(emit, check, alive)
        finally:
            source.close()
            # 未发布的迟到片段与被打断语音不跨轮残留，声音参考独立保留。
            for pattern in ("chunk-*.mp4", "speech-*.wav"):
                for path in self.folder.glob(pattern):
                    path.unlink(missing_ok=True)

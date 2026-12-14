"""模型继续生成 PCM；结果交付时按任务选择编码，成功后移除中间 WAV。"""

import subprocess
import tempfile
import wave
from pathlib import Path

from minimax.audio_media import AudioMedia
from minimax.audio_workflow import TTS_MAX_SECONDS


def speech_format(value):
    if not isinstance(value, str) or value not in {"mp3", "wav"}:
        raise ValueError("语音保存格式须为 MP3 或 WAV")
    return value


def prepare_speech_output(job, source: Path, expected_duration: float | None = None) -> Path:
    if job.get("audio_format", "wav") != "mp3" or source.suffix != ".wav":
        return source
    target = source.with_suffix(".mp3")
    # ComfyUI 历史会重复报告同一 WAV；编码后的结果以同名 MP3 为准。
    if target.is_symlink():
        raise ValueError("语音输出路径包含符号链接")
    if target.is_file():
        return target
    call = job["workflow"] == "voice_chat"
    limit = 60 if call else 600.1 if job["workflow"] == "voice_convert" else TTS_MAX_SECONDS + 0.1
    if call:
        with wave.open(str(source), "rb") as stream:
            if (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) != (
                1,
                2,
                24000,
            ) or not 0 < stream.getnframes() <= 60 * 24000:
                raise ValueError("通话音频格式或时长无效")
            duration = stream.getnframes() / 24000
    else:
        expected = job.get("source_duration") if expected_duration is None else expected_duration
        info = AudioMedia.validate_output(source, max_duration=limit, expected_duration=expected)
        duration = info.duration
    with tempfile.TemporaryDirectory(prefix=".encode-", dir=source.parent) as temporary:
        output = Path(temporary) / "result.mp3"
        try:
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-nostdin",
                    "-xerror",
                    "-y",
                    "-protocol_whitelist",
                    "file,pipe",
                    "-i",
                    str(source),
                    "-map",
                    "0:a:0",
                    "-map_metadata",
                    "-1",
                    "-c:a",
                    "libmp3lame",
                    "-b:a",
                    "128k",
                    str(output),
                ],
                check=True,
                capture_output=True,
                timeout=max(30, limit / 4),
            )
            info = AudioMedia.inspect(
                output, max_duration=limit + 0.2, min_duration=0 if call else 0.3
            )
            if abs(info.duration - duration) > 0.2:
                raise ValueError("MP3 编码时长与原始语音不符")
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-xerror",
                    "-nostdin",
                    "-protocol_whitelist",
                    "file,pipe",
                    "-i",
                    str(output),
                    "-map",
                    "0:a:0",
                    "-f",
                    "null",
                    "-",
                ],
                check=True,
                capture_output=True,
                timeout=max(30, limit / 4),
            )
            output.replace(target)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("语音 MP3 编码失败，请重试或选择 WAV") from exc
    source.unlink()
    return target

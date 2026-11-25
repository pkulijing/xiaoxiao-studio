"""复用口播的 Breeze 原生续接，将长台词按约30秒分段合成一个 WAV。"""

import argparse
import json
import re
import sys
import tempfile
import time
import wave
from pathlib import Path

SOURCE_COMMIT = "daa6cb2efe5471f09369229f322d20bb956cb3c3"
MODEL_REVISION = "3e28c5151381a722f1d8661b4118c298caa77aa4"
SESSION_SECONDS = 120


class SpeechSegments:
    def __init__(self, text, language):
        self.remaining = text.strip()
        self.maximum_rate = 12.5 if language == "English" else 4.0
        self.characters_per_second = self.maximum_rate

    def __iter__(self):
        return self

    def __next__(self):
        from minimax.live_text import sentences

        if not self.remaining:
            raise StopIteration
        budget = max(24, min(600, round(self.characters_per_second * 30)))
        minimum, maximum = max(1, int(budget * 0.8)), int(budget * 1.15)
        # 先完整句末，再找逗号等停顿；短句也可作为断点，避免硬切到下一句中间。
        boundary = None
        for pattern in (r"[。！？!?；;\n]|\.(?=\s|$)", r"[，,、：:]"):
            ends = [m.end() for m in re.finditer(pattern, self.remaining) if m.end() <= maximum]
            if ends:
                boundary = next((end for end in ends if end >= minimum), ends[-1])
                break
        part = (
            self.remaining[:boundary].strip()
            if boundary
            else next(sentences([self.remaining], minimum=minimum, maximum=maximum))
        )
        self.remaining = self.remaining[len(part) :].lstrip()
        return part

    def observe(self, characters, seconds):
        # 尾句和极短片段不足以代表稳定语速；使用相邻片段的平滑速度调整下一段。
        if seconds >= 5 and characters > 0:
            self.characters_per_second = min(
                self.maximum_rate, (self.characters_per_second + characters / seconds) / 2
            )


def run(request, *, engine_factory=None, continuation_factory=None):
    output, metadata = Path(request["output"]), Path(request["metadata_output"])
    for path in (output, metadata):
        if path.exists():
            raise FileExistsError(f"语音输出已存在：{path}")
    text = request.get("text", "").strip()
    if not text or len(text) > 8000:
        raise ValueError("请提供1～8000字符的台词")
    reference, transcript = request.get("reference"), request.get("reference_text", "").strip()
    if bool(reference) != bool(transcript):
        raise ValueError("参考音频与准确文字稿必须成对提供")
    instruction = request.get("instruct", "").strip()
    if not reference and not instruction:
        raise ValueError("声音设计需要音色描述")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    if engine_factory is None:
        from live_avatar_worker import BreezeEngine

        engine_factory = BreezeEngine
    if continuation_factory is None:
        from voice_continuation import BreezeContinuation

        continuation_factory = BreezeContinuation
    import torch

    from minimax.audio_workflow import TTS_MAX_SECONDS

    cuda = torch.cuda.is_available()
    if cuda:
        torch.cuda.reset_peak_memory_stats()
    started = time.monotonic()
    root = Path(request["model_root"]).resolve().parents[2]
    # 与口播一致使用单帧codec及已验证的decode快路径，避免分段尾帧flush后不能续接。
    engine = engine_factory(
        root,
        {
            **request,
            "output": str(output.parent),
            "instruct": instruction,
            "fast_options": {
                "fast_backbone_decode": True,
                "fast_depth_decoder": True,
                "fast_codec": True,
            },
        },
        max_seq_len=12288,
    )
    continuation = continuation_factory(engine.runtime)
    seed = int(request.get("seed", 42))
    segments, frames, session, session_start = [], 0, 0, 0
    rate = engine.runtime.sample_rate
    parts = SpeechSegments(text, request.get("language", "Chinese"))
    try:
        with (
            tempfile.TemporaryDirectory(prefix="tts-reference-", dir=output.parent) as scratch,
            torch.inference_mode(),
            output.open("xb") as file,
            wave.open(file, "wb") as stream,
        ):
            stream.setparams((1, 2, rate, 0, "NONE", "not compressed"))
            for index, part in enumerate(parts):
                inputs = None
                if index and (
                    (frames - session_start) / rate >= SESSION_SECONDS
                    or not continuation.has_capacity(part)
                ):
                    continuation.close()
                    session += 1
                    session_start = frames
                if continuation.state is None:
                    native = {"id": "offline-tts", "text": part, "speaker": "S0"}
                    if instruction:
                        native["instruction"] = instruction
                    if reference:
                        native.update(ref_audio_path=reference, ref_text=transcript)
                    engine.set_seeds(seed)
                    inputs = engine.prepare_inputs(
                        engine.tokenizer,
                        engine.audio_tokenizer,
                        engine.model,
                        [native],
                        engine.get_template(engine.select_template(native)),
                        guidance_scale=4.0 if instruction else 1.0,
                        guidance_scale_ref=None,
                        guidance_scale_ins=None,
                    )
                before = continuation.state.cache_length if continuation.state else 0
                segment_start = frames
                anchor = [] if index == 0 and not reference else None
                for chunk in continuation.stream("offline-tts", part, inputs, seed):
                    audio = engine.np.asarray(chunk.audio, dtype=engine.np.float32)
                    if audio.ndim != 1 or not audio.size or not engine.np.isfinite(audio).all():
                        raise ValueError("Breeze 输出了无效音频")
                    frames += audio.size
                    if frames / rate > TTS_MAX_SECONDS + 0.1:
                        raise ValueError("语音超过60分钟，请缩短台词后重试")
                    pcm = (engine.np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
                    stream.writeframes(pcm)
                    if anchor is not None:
                        anchor.append(pcm)
                if frames == segment_start:
                    raise ValueError("Breeze 当前片段没有生成声音，请重试")
                if anchor is not None:
                    # 音色设计只在首段执行；后续新会话始终锚定这段，而非逐段漂移。
                    reference, transcript = str(Path(scratch) / "voice.wav"), part
                    with wave.open(reference, "wb") as handle:
                        handle.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                        for pcm in anchor:
                            handle.writeframes(pcm)
                parts.observe(len(part), (frames - segment_start) / rate)
                segments.append(
                    {
                        "session": session,
                        "characters": len(part),
                        "seconds": (frames - segment_start) / rate,
                        "cache_before": before,
                        "cache_after": continuation.state.cache_length,
                    }
                )
    finally:
        continuation.close()
    result = {
        "model": "breeze2",
        "source_commit": SOURCE_COMMIT,
        "model_revision": MODEL_REVISION,
        "mode": "voice_direction"
        if request.get("reference") and instruction
        else ("voice_clone" if request.get("reference") else "voice_design"),
        "elapsed_seconds": time.monotonic() - started,
        "duration": frames / rate,
        "sample_rate": rate,
        "seed": seed,
        "execution": "continuation",
        "sessions": session + 1,
        "target_session_seconds": SESSION_SECONDS,
        "voice_anchor": "external" if request.get("reference") else "first_segment",
        "target_segment_seconds": 30,
        "peak_allocated_mib": torch.cuda.max_memory_allocated() / 1024**2 if cuda else None,
        "peak_reserved_mib": torch.cuda.max_memory_reserved() / 1024**2 if cuda else None,
        "cfg_scale": 4 if instruction else 1,
        "segments": segments,
    }
    with metadata.open("x") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", required=True, type=Path)
    args = parser.parse_args()
    run(json.loads(args.request.read_text()))


if __name__ == "__main__":
    main()

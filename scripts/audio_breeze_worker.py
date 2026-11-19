"""复用口播的 Breeze 原生续接，将长台词按约30秒分段合成一个 WAV。"""

import argparse
import json
import sys
import time
import wave
from pathlib import Path

SOURCE_COMMIT = "daa6cb2efe5471f09369229f322d20bb956cb3c3"
MODEL_REVISION = "3e28c5151381a722f1d8661b4118c298caa77aa4"


class SpeechSegments:
    def __init__(self, text, language):
        self.remaining = text.strip()
        self.characters_per_second = 12.5 if language == "English" else 4.0

    def __iter__(self):
        return self

    def __next__(self):
        from minimax.live_text import sentences

        if not self.remaining:
            raise StopIteration
        budget = max(24, min(600, round(self.characters_per_second * 30)))
        part = next(
            sentences(
                [self.remaining], minimum=max(1, int(budget * 0.8)), maximum=int(budget * 1.15)
            )
        )
        self.remaining = self.remaining[len(part) :].lstrip()
        return part

    def observe(self, characters, seconds):
        # 尾句和极短片段不足以代表稳定语速；使用相邻片段的平滑速度调整下一段。
        if seconds >= 5 and characters > 0:
            self.characters_per_second = (self.characters_per_second + characters / seconds) / 2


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
    segments, frames = [], 0
    rate = engine.runtime.sample_rate
    parts = SpeechSegments(text, request.get("language", "Chinese"))
    try:
        with torch.inference_mode(), output.open("xb") as file, wave.open(file, "wb") as stream:
            stream.setparams((1, 2, rate, 0, "NONE", "not compressed"))
            for index, part in enumerate(parts):
                inputs = None
                if index == 0:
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
                for chunk in continuation.stream("offline-tts", part, inputs, seed):
                    audio = engine.np.asarray(chunk.audio, dtype=engine.np.float32)
                    if audio.ndim != 1 or not audio.size or not engine.np.isfinite(audio).all():
                        raise ValueError("Breeze 输出了无效音频")
                    frames += audio.size
                    if frames / rate > 300.1:
                        raise ValueError("语音超过5分钟，请缩短台词后重试")
                    stream.writeframes(
                        (engine.np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
                    )
                if frames == segment_start:
                    raise ValueError("Breeze 当前片段没有生成声音，请重试")
                parts.observe(len(part), (frames - segment_start) / rate)
                segments.append(
                    {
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
        if reference and instruction
        else ("voice_clone" if reference else "voice_design"),
        "elapsed_seconds": time.monotonic() - started,
        "duration": frames / rate,
        "sample_rate": rate,
        "seed": seed,
        "execution": "continuation",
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

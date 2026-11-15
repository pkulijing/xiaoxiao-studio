"""在各自原生环境中持有Breeze或Lite模型，以JSON行协议逐句、逐块交付。"""

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import time
import traceback
import wave
from collections import deque
from pathlib import Path


class BreezeEngine:
    def __init__(self, root, request):
        app = root / "third_party/audio-breeze"
        sys.path.insert(0, str(app))
        import numpy as np
        import soundfile as sf
        import torch
        from breeze_infer.runtime import (
            load_runtime,
            set_all_seeds,
            update_generation_config_for_breeze,
        )
        from breeze_infer.templates import get_template, prepare_inputs, select_template_name
        from models.fast_streaming import FastBreezeStreamingRuntime, FastStreamingConfig

        self.np, self.sf, self.torch = np, sf, torch
        self.set_seeds = set_all_seeds
        self.get_template, self.prepare_inputs, self.select_template = (
            get_template,
            prepare_inputs,
            select_template_name,
        )
        self.tokenizer, self.model, self.audio_tokenizer = load_runtime(
            root / "models/audio/breeze2", device="cuda:0", attn_implementation="eager"
        )
        update_generation_config_for_breeze(self.model)
        fast_options = request.get("fast_options")
        if fast_options is None:
            fast_options = {"fast_all": bool(request.get("fast", False))}
        self.runtime = FastBreezeStreamingRuntime(
            self.model,
            self.audio_tokenizer,
            FastStreamingConfig(
                max_new_tokens=1500, max_seq_len=2048, repetition_penalty=1.1, **fast_options
            ),
            tokenizer=self.tokenizer,
        )
        self.fast = self.runtime.fast_enabled
        if self.fast:
            from dataclasses import replace

            from models.warmup_profile import load_warmup_profile

            profile = load_warmup_profile(app / "configs/fast.json")
            self.runtime.warmup_from_profile(
                replace(profile, codec_chunk_frames=self.runtime.codec_chunk_frames)
            )
        self.output = Path(request["output"])
        self.instruct = request["instruct"]
        self.reference = None
        self.reference_text = ""
        self.index = 0

    def run(self, request, emit):
        if request["action"] != "speak":
            raise ValueError("不支持的语音操作")
        text, started = request["text"], time.perf_counter()
        seed = 42 + self.index
        self.set_seeds(seed)
        native = {"id": f"speech-{self.index:04}", "text": text, "speaker": "S0"}
        if self.reference is None:
            native["instruction"] = self.instruct
            cfg = 4.0
        else:
            native.update(ref_audio_path=str(self.reference), ref_text=self.reference_text)
            cfg = 1.0
        template = self.get_template(self.select_template(native))
        inputs = self.prepare_inputs(
            self.tokenizer,
            self.audio_tokenizer,
            self.model,
            [native],
            template,
            guidance_scale=cfg,
            guidance_scale_ref=None,
            guidance_scale_ins=None,
        )
        output = self.output / f"speech-{self.index:04}.wav"
        if output.exists():
            raise FileExistsError(output)
        frames, first = 0, None
        with self.sf.SoundFile(
            output, mode="w", samplerate=self.runtime.sample_rate, channels=1, subtype="PCM_16"
        ) as stream:
            for chunk in self.runtime.iter_audio_chunks(inputs, request_id=native["id"], seed=seed):
                if not self.np.isfinite(chunk.audio).all():
                    raise ValueError("Breeze输出了无效样本")
                if first is None:
                    first = time.perf_counter() - started
                stream.write(chunk.audio)
                frames += chunk.audio.size
        if not frames:
            raise ValueError("Breeze没有生成可播放声音")
        if self.reference is None:
            self.reference = self.output / "voice-reference.wav"
            shutil.copyfile(output, self.reference)
            self.reference_text = text
        emit(
            {
                "event": "speech",
                "index": self.index,
                "path": output.name,
                "seconds": frames / self.runtime.sample_rate,
                "compute_seconds": time.perf_counter() - started,
                "first_audio_seconds": first,
                "audio_model": "breeze2",
                "execution": "fast" if self.fast else "eager",
            }
        )
        self.index += 1


class VideoEngine:
    def __init__(self, root, request):
        app = root / "third_party/SoulX-FlashHead"
        os.chdir(app)
        sys.path.insert(0, str(app))
        import imageio
        import numpy as np
        import torch
        from flash_head import inference
        from flash_head.utils.cpu_face_handler import CPUFaceHandler
        from PIL import Image

        from minimax.gpu_readiness import comfy_request, ensure_gpu_ready
        from minimax.live_audio import PcmChunks

        face = CPUFaceHandler(min_detection_confidence=0.5)
        try:
            with Image.open(request["image"]) as image:
                boxes, _ = face(np.asarray(image.convert("RGB")))
            if len(boxes) != 1:
                raise ValueError("请使用能检测到一张人脸的清晰单人人像")
        finally:
            face.detector.close()
        ensure_gpu_ready(
            lambda: torch.cuda.mem_get_info()[0],
            lambda: comfy_request("/queue"),
            lambda: comfy_request("/free", {"unload_models": True, "free_memory": True}),
        )
        self.np, self.torch, self.imageio, self.inference = np, torch, imageio, inference
        models = root / "models/SoulX-FlashHead-1_3B"
        self.pipeline = inference.get_pipeline(
            1, str(models), "lite", str(models / "wav2vec2-base-960h")
        )
        inference.get_base_data(self.pipeline, request["image"], 42, False)
        self.params = inference.get_infer_params()
        self.rate, self.fps = self.params["sample_rate"], self.params["tgt_fps"]
        self.frames = self.params["frame_num"] - self.params["motion_frames_num"]
        self.audio = PcmChunks(frames=self.frames, sample_rate=self.rate, fps=self.fps)
        self.cache = deque(
            [0.0] * self.rate * self.params["cached_audio_duration"],
            maxlen=self.rate * self.params["cached_audio_duration"],
        )
        self.output = Path(request["output"])
        self.index, self.buffers, self.speech = 0, [], []
        self.compute = 0
        self.blocks_per_chunk = request.get("blocks_per_chunk", 3)
        if self.blocks_per_chunk not in (1, 3):
            raise ValueError("画面块数须为1或3")

    def reset(self):
        from minimax.live_audio import PcmChunks

        self.audio = PcmChunks(frames=self.frames, sample_rate=self.rate, fps=self.fps)
        self.cache.clear()
        self.cache.extend([0.0] * self.rate * self.params["cached_audio_duration"])
        self.buffers.clear()
        self.speech.clear()
        self.compute = 0
        self.pipeline.reset_person_name()

    def run(self, request, emit):
        if request["action"] == "reset":
            self.reset()
            return
        final = request["action"] == "finish"
        if not final and request["action"] != "push":
            raise ValueError("不支持的视频操作")
        data = b""
        if not final:
            with wave.open(request["audio"], "rb") as stream:
                if (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) != (
                    1,
                    2,
                    self.rate,
                ) or stream.getnframes() > 60 * self.rate:
                    raise ValueError("流式语音须为不超过60秒的16kHz单声道PCM16")
                data = stream.readframes(stream.getnframes())
        for pcm, valid in self.audio.feed(data, final=final):
            started = time.perf_counter()
            samples = self.np.frombuffer(pcm, dtype="<i2").astype(self.np.float32) / 32768
            self.cache.extend(samples.tolist())
            end = self.params["cached_audio_duration"] * self.fps
            embedding = self.inference.get_audio_embedding(
                self.pipeline, self.np.asarray(self.cache), end - self.params["frame_num"], end
            )
            video = self.inference.run_pipeline(self.pipeline, embedding)[
                self.params["motion_frames_num"] :
            ]
            frames = math.ceil(valid * self.fps / self.rate)
            self.buffers.append(video[:frames].to("cpu", dtype=self.torch.uint8).numpy())
            self.speech.append(pcm[: valid * 2].ljust(frames * self.rate // self.fps * 2, b"\0"))
            self.torch.cuda.synchronize()
            self.compute += time.perf_counter() - started
            if len(self.buffers) == self.blocks_per_chunk:
                self.save(emit)
        if final and self.buffers:
            self.save(emit)

    def save(self, emit):
        started = time.perf_counter()
        stem = self.output / f"chunk-{self.index:04}"
        silent, audio, video = (stem.with_suffix(ext) for ext in (".silent.mp4", ".wav", ".mp4"))
        frames = sum(len(array) for array in self.buffers)
        with self.imageio.get_writer(
            str(silent), fps=self.fps, codec="libx264", ffmpeg_params=["-bf", "0"]
        ) as writer:
            for array in self.buffers:
                for frame in array:
                    writer.append_data(frame)
        with wave.open(str(audio), "wb") as stream:
            stream.setparams((1, 2, self.rate, 0, "NONE", "not compressed"))
            stream.writeframes(b"".join(self.speech))
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-y",
                "-i",
                str(silent),
                "-i",
                str(audio),
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-t",
                str(frames / self.fps),
                "-movflags",
                "+faststart",
                str(video),
            ],
            check=True,
            timeout=30,
        )
        silent.unlink()
        audio.unlink()
        emit(
            {
                "event": "chunk",
                "index": self.index,
                "path": video.name,
                "seconds": frames / self.fps,
                "frames": frames,
                "compute_seconds": self.compute,
                "export_seconds": time.perf_counter() - started,
            }
        )
        self.buffers.clear()
        self.speech.clear()
        self.compute = 0
        self.index += 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=("speech", "video"), required=True)
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    sys.argv = [sys.argv[0]]
    protocol = os.fdopen(os.dup(sys.stdout.fileno()), "w", buffering=1)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())

    def emit(event):
        protocol.write(json.dumps(event, ensure_ascii=False) + "\n")

    engine = None
    for line in sys.stdin:
        try:
            request = json.loads(line)
            if engine is None:
                if request.get("action") != "init":
                    raise ValueError("请先初始化模型")
                started = time.perf_counter()
                engine = (BreezeEngine if args.kind == "speech" else VideoEngine)(
                    args.root, request
                )
                emit({"event": "initialized", "seconds": time.perf_counter() - started})
            else:
                engine.run(request, emit)
            emit({"event": "done"})
        except Exception as error:
            traceback.print_exc(file=sys.stderr)
            emit({"event": "error", "message": str(error)[:500]})
            break
    protocol.close()


if __name__ == "__main__":
    main()

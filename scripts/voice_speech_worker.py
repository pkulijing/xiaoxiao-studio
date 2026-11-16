"""复用Breeze原生流式推理，逐块交付PCM并保留会话声音参考。"""

import argparse
import base64
import json
import os
import sys
import time
import traceback
from contextlib import closing, nullcontext
from pathlib import Path

from live_avatar_worker import BreezeEngine
from voice_continuation import BreezeContinuation


class StreamingBreezeEngine(BreezeEngine):
    def reset(self):
        if continuation := getattr(self, "continuation", None):
            continuation.close()
        self.turn_delivery = None

    def run(self, request, emit):
        if request.get("action") == "reset":
            self.reset()
            emit({"event": "reset"})
            return
        if request.get("action") != "speak":
            raise ValueError("不支持的语音操作")
        text = request["text"]
        if not isinstance(text, str) or not 1 <= len(text) <= 240:
            raise ValueError("合成文字长度无效")
        cancel = Path(request["cancel_path"])
        if cancel.parent.resolve() != self.output.resolve() or not cancel.name.startswith(
            "cancel-"
        ):
            raise ValueError("取消标记路径无效")
        turn = request.get("turn_id")
        if turn is not None and (not isinstance(turn, str) or not 1 <= len(turn) <= 128):
            raise ValueError("续接回答编号无效")
        delivery = request.get("delivery", "")
        if not isinstance(delivery, str) or len(delivery) > 120:
            raise ValueError("本轮语气格式或长度无效")
        if turn is not None and not getattr(self, "continuation", None):
            self.continuation = BreezeContinuation(self.runtime)
        continuing = turn is not None and self.continuation.continuing(turn)
        if continuing and delivery != self.turn_delivery:
            raise ValueError("同一回答不能改变语气")
        if not continuing:
            self.turn_delivery = delivery
        seed, started = 42 + self.index, time.perf_counter()
        self.index += 1
        native = {"id": f"voice-{self.index:04}", "text": text, "speaker": "S0"}
        if self.reference is None:
            native["instruction"] = self.instruct
        else:
            native.update(ref_audio_path=str(self.reference), ref_text=self.reference_text)
            if self.external_reference and self.instruct.strip():
                native["instruction"] = self.instruct
        if delivery:
            native["instruction"] = "\n".join(
                part
                for part in (
                    self.instruct.strip(),
                    "保持参考人物的音色和身份，仅调整本轮说话方式。" if self.reference else "",
                    delivery,
                )
                if part
            )
        cfg = 4.0 if native.get("instruction") else 1.0
        template_name = self.select_template(native)
        inputs = None
        if continuing:
            prefill = self.continuation.state.cache_length
        else:
            self.set_seeds(seed)
            inputs = self.prepare_inputs(
                self.tokenizer,
                self.audio_tokenizer,
                self.model,
                [native],
                self.get_template(template_name),
                guidance_scale=cfg,
                guidance_scale_ref=None,
                guidance_scale_ins=None,
            )
            prefill = max(
                value.shape[1]
                for key, value in inputs.items()
                if key in {"input_ids", "cfg_negative_prompt_ids"} and value is not None
            )
        capacity = min(
            self.runtime.config.max_new_tokens, self.runtime.config.max_seq_len - prefill - 1
        )
        if capacity < 512 and not continuing:
            raise ValueError("声音参考或文字超出实时上下文，请缩短参考音、准确文字或表达补充")
        # 预热仍走原生单段；正式回答复用已验证的原样上游续接生成器。
        chunks_source = (
            self.continuation.stream(turn, text, inputs, seed)
            if turn is not None
            else self.runtime.iter_audio_chunks(inputs, request_id=native["id"], seed=seed)
        )
        designed = self.output / "voice-reference-designed.wav" if self.reference is None else None
        output = (
            self.sf.SoundFile(
                designed,
                mode="w",
                samplerate=self.runtime.sample_rate,
                channels=1,
                subtype="PCM_16",
            )
            if designed
            else nullcontext()
        )
        frames, codec_frames, first = 0, 0, None
        cancelled = False
        try:
            with (
                output as stream,
                closing(chunks_source) as chunks,
            ):
                for chunk in chunks:
                    if cancel.exists():
                        cancelled = True
                        break
                    if not self.np.isfinite(chunk.audio).all():
                        raise ValueError("Breeze输出了无效样本")
                    if first is None:
                        first = time.perf_counter() - started
                    codec_frames += chunk.codec_frames
                    if codec_frames >= capacity and turn is None:
                        raise ValueError("语音达到实时解码上限，请缩短参考音或问题后重试")
                    audio = self.np.asarray(chunk.audio, dtype=self.np.float32)
                    if stream is not None:
                        stream.write(audio)
                    frames += audio.size
                    pcm = (self.np.clip(audio, -1, 1) * 32767).astype("<i2", copy=False).tobytes()
                    for offset in range(0, len(pcm), 32768):
                        emit(
                            {
                                "event": "audio",
                                "pcm": base64.b64encode(pcm[offset : offset + 32768]).decode(),
                                "sample_rate": self.runtime.sample_rate,
                            }
                        )
            if cancelled:
                emit({"event": "cancelled"})
                return
            if not frames:
                raise ValueError("Breeze没有生成可播放声音")
            if designed:
                self.reference, self.reference_text = designed, text
            emit(
                {
                    "event": "speech",
                    "seconds": frames / self.runtime.sample_rate,
                    "compute_seconds": time.perf_counter() - started,
                    "first_audio_seconds": first,
                    "voice_template": template_name,
                    "prefill_tokens": prefill,
                }
            )
        except BaseException:
            self.reset()
            raise
        finally:
            if cancelled:
                self.reset()
            if designed and self.reference != designed:
                designed.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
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
                import torch

                from minimax.gpu_readiness import comfy_request, ensure_gpu_ready

                ensure_gpu_ready(
                    lambda: torch.cuda.mem_get_info()[0],
                    lambda: comfy_request("/queue"),
                    lambda: comfy_request("/free", {"unload_models": True, "free_memory": True}),
                )
                engine = StreamingBreezeEngine(args.root, request)
                emit({"event": "initialized"})
            else:
                engine.run(request, emit)
            emit({"event": "done"})
        except Exception as error:
            traceback.print_exc(file=sys.stderr)
            emit({"event": "error", "message": str(error)[:500]})
            break
    if engine is not None:
        engine.reset()
    protocol.close()


if __name__ == "__main__":
    main()

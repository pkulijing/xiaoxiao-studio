"""按作者 Guide Latent 接法构建 H3 Head Swap 的单遍探索工作流。"""

import math
from dataclasses import dataclass

from minimax.h3_workflow import H3TextToVideo, align_length


@dataclass
class HeadSwapWorkflow:
    video: str
    reference: str
    prompt: str
    width: int = 1024
    height: int = 576
    seconds: float = 2
    seed: int = 42
    steps: int = 8
    turbo: str | None = None
    head_lora: str = "minimax_h3_head_swap_v1.0_r32.safetensors"
    filename_prefix: str = "video/round14_head_swap"

    def _base(self) -> dict:
        if any(size <= 0 or size % 32 for size in (self.width, self.height)):
            raise ValueError("宽高必须为正数且为 32 的倍数，不静默缩放源视频")
        if not math.isfinite(self.seconds) or not 0 < self.seconds <= 15:
            raise ValueError("视频长度须在 (0, 15] 秒")
        if self.steps <= 0:
            raise ValueError("采样步数必须为正数")
        return H3TextToVideo(
            prompt=self.prompt,
            width=self.width,
            height=self.height,
            seconds=self.seconds,
            seed=self.seed,
            filename_prefix=self.filename_prefix,
        ).build()

    def source(self, image: str, prompt: str) -> dict:
        """源片制作用已有 20 步 I2V，计时与换头分开。"""
        graph = self._base()
        graph["30"] = {"class_type": "LoadImage", "inputs": {"image": image}}
        graph["104"]["inputs"].update(first_frame=["30", 0], prompt=prompt)
        return graph

    def build(self) -> dict:
        graph = self._base()
        graph["6"]["inputs"]["unet_name"] = "minimax_h3_ref2va_pruned_int8_convrot.safetensors"
        if self.turbo:
            graph["40"] = {
                "class_type": "LoraLoaderModelOnly",
                "inputs": {"model": ["6", 0], "lora_name": self.turbo, "strength_model": 1.0},
            }
        graph["41"] = {
            "class_type": "LoraLoaderModelOnly",
            "inputs": {
                "model": ["40" if self.turbo else "6", 0],
                "lora_name": self.head_lora,
                "strength_model": 1.0,
            },
        }
        graph["30"] = {"class_type": "LoadImage", "inputs": {"image": self.reference}}
        graph["33"] = {"class_type": "LoadVideo", "inputs": {"file": self.video}}
        graph["31"] = {"class_type": "GetVideoComponents", "inputs": {"video": ["33", 0]}}
        graph["104"]["class_type"] = "MiniMaxH3ReferenceToVideo"
        graph["104"]["inputs"].update(
            audio_vae=["24", 0],
            ref_image_size="match",
            **{"ref_images.ref_image_0": ["30", 0]},
        )
        graph["32"] = {
            "class_type": "MiniMaxH3AddGuide",
            "inputs": {
                "positive": ["104", 0],
                "latent": ["104", 1],
                "vae": ["11", 0],
                "audio_vae": ["24", 0],
                "audio": ["35", 0],
                "image": ["31", 0],
                "frame_idx": 0,
            },
        }
        graph["35"] = {
            "class_type": "EmptyAudio",
            "inputs": {
                "duration": align_length(self.seconds) / 24,
                "sample_rate": 44100,
                "channels": 2,
            },
        }
        graph["17"]["inputs"]["sampler_name"] = "euler"
        graph["9"]["inputs"].update(model=["41", 0], scheduler="beta", steps=self.steps)
        graph["16"]["inputs"].update(model=["41", 0], conditioning=["32", 0])
        graph["91"]["inputs"]["audio"] = ["31", 1]
        del graph["23"]
        return graph

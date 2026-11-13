"""H3 首图与固定音频 latent 驱动的单片段口播工作流。"""

import math
from dataclasses import dataclass

from minimax.h3_workflow import H3TextToVideo

# 官方训练范围约为 15 秒；20 秒作为本地口播的实验上限。
H3_TALKING_MAX_SECONDS = 20


@dataclass
class H3TalkingWorkflow(H3TextToVideo):
    prompt: str = (
        "A person speaks naturally to the camera, with precise lip movements synchronized "
        "to the supplied speech, natural blinking and subtle expressive head movements. "
        "The camera is locked. Preserve the person's identity, clothing, background and lighting."
    )
    image: str = ""
    audio: str = ""
    width: int = 512
    height: int = 512
    seconds: float = 3.9
    sampler: str = "euler"
    scheduler: str = "beta"
    filename_prefix: str = "video/h3_talking"

    def build(self) -> dict:
        if not self.image or not self.audio:
            raise ValueError("必须提供人物图片和音频")
        if not math.isfinite(self.seconds) or not 0 < self.seconds <= H3_TALKING_MAX_SECONDS:
            raise ValueError(f"语音长度须在 (0, {H3_TALKING_MAX_SECONDS}] 秒")
        if self.fps != 24:
            raise ValueError("H3 使用 24fps")
        if any(type(v) is not int or v < 32 or v % 32 for v in (self.width, self.height)):
            raise ValueError("宽高必须为正数且为 32 的倍数")
        if type(self.steps) is not int or self.steps < 1:
            raise ValueError("采样步数必须为正整数")
        graph = super().build()
        graph["30"] = {"class_type": "LoadImage", "inputs": {"image": self.image}}
        graph["31"] = {"class_type": "LoadAudio", "inputs": {"audio": self.audio}}
        graph["104"]["inputs"]["first_frame"] = ["30", 0]
        graph["32"] = {
            "class_type": "MiniMaxH3AddGuide",
            "inputs": {
                "positive": ["104", 0],
                "latent": ["104", 1],
                "audio_vae": ["24", 0],
                "audio": ["31", 0],
                "frame_idx": 0,
            },
        }
        graph["33"] = {
            "class_type": "LTXVAudioVAEEncode",
            "inputs": {"audio": ["31", 0], "audio_vae": ["24", 0]},
        }
        graph["34"] = {
            "class_type": "SolidMask",
            "inputs": {"value": 0.0, "width": 64, "height": 64},
        }
        graph["35"] = {
            "class_type": "SetLatentNoiseMask",
            "inputs": {"samples": ["33", 0], "mask": ["34", 0]},
        }
        # 直接传 AV latent，原生合并节点按其音频长度对齐输入；避免先拆视频而丢失长度基准。
        graph["36"] = {
            "class_type": "LTXVConcatAVLatent",
            "inputs": {"video_latent": ["104", 1], "audio_latent": ["35", 0]},
        }
        graph["16"]["inputs"]["conditioning"] = ["32", 0]
        graph["14"]["inputs"]["latent_image"] = ["36", 0]
        graph["91"]["inputs"]["audio"] = ["31", 0]
        del graph["23"]
        return graph

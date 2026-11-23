"""H3-Image 原生六步文生图／参考图编辑，直接使用用户确认的描述。"""

import math
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath


@dataclass
class H3ImageWorkflow:
    repo_root: Path
    prompt: str
    image: str | None = None
    reference: str | None = None
    width: int = 1024
    height: int = 1024
    preserve_input_aspect: bool = True
    seed: int = 42
    filename_prefix: str = "image/H3_Image"

    @staticmethod
    def _path(value: str, *, image: bool = False) -> bool:
        if not isinstance(value, str):
            return False
        value = value.removesuffix(" [output]") if image else value
        return (
            bool(re.fullmatch(r"[A-Za-z0-9_./-]+", value))
            and not PurePosixPath(value).is_absolute()
            and all(part not in {"", ".", ".."} for part in value.split("/"))
        )

    def build(self) -> dict:
        if not isinstance(self.prompt, str) or not self.prompt.strip():
            raise ValueError("请填写画面描述或编辑指令")
        if any(type(side) is not int or side <= 0 for side in (self.width, self.height)):
            raise ValueError("图片宽高必须为正整数")
        if type(self.seed) is not int or not 0 <= self.seed < 2**64:
            raise ValueError("seed 必须为 0 至 2^64-1 的整数")
        if not self._path(self.filename_prefix):
            raise ValueError("输出路径必须是安全相对路径")
        if self.reference is not None and self.image is None:
            raise ValueError("请先选择需要编辑的图片")
        images = [value for value in (self.image, self.reference) if value is not None]
        if any(not self._path(value, image=True) for value in images):
            raise ValueError("图片路径必须是安全相对路径")
        # 以约4MP生成，再按32像素网格对齐；不把输入的小图尺寸当成模型的工作分辨率。
        ratio = self.width / self.height
        width = max(32, round(math.sqrt(4 * 1024**2 * ratio) / 32) * 32)
        height = max(32, round(math.sqrt(4 * 1024**2 / ratio) / 32) * 32)
        if max(width, height) > 16384:
            raise ValueError("图片比例超出 H3-Image 支持范围")
        graph = {
            "1": {
                "class_type": "UNETLoader",
                "inputs": {
                    "unet_name": "minimax_h3_image_pruned_int8_convrot.safetensors",
                    "weight_dtype": "default",
                },
            },
            "2": {
                "class_type": "CLIPLoader",
                "inputs": {
                    "clip_name": "qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
                    "type": "minimax",
                    "device": "default",
                },
            },
            "3": {
                "class_type": "VAELoader",
                "inputs": {
                    "vae_name": "minimax_h3_image_vae_fp16.safetensors",
                },
            },
            "4": {
                "class_type": "MiniMaxH3ImageConditioning",
                "inputs": {
                    "clip": ["2", 0],
                    "vae": ["3", 0],
                    "prompt": self.prompt.strip(),
                    "width": width,
                    "height": height,
                },
            },
            "5": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["4", 0]}},
            "6": {
                "class_type": "KSampler",
                "inputs": {
                    "model": ["1", 0],
                    "positive": ["4", 0],
                    "negative": ["5", 0],
                    "latent_image": ["4", 1],
                    "seed": self.seed,
                    "steps": 6,
                    "cfg": 1.0,
                    "sampler_name": "euler",
                    "scheduler": "simple",
                    "denoise": 1.0,
                },
            },
            "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["3", 0]}},
            "8": {
                "class_type": "SaveImage",
                "inputs": {
                    "images": ["7", 0],
                    "filename_prefix": self.filename_prefix,
                },
            },
        }
        for index, image in enumerate(images):
            node = str(9 + index)
            graph[node] = {"class_type": "LoadImage", "inputs": {"image": image}}
            graph["4"]["inputs"][f"images.image_{index + 1}"] = [node, 0]
        if images:
            # 官方编辑图先处理主图，将处理结果送入参考latent。
            graph.update(
                {
                    "15": {
                        "class_type": "ResizeImageMaskNode",
                        "inputs": {
                            "input": ["9", 0],
                            "resize_type": "scale total pixels",
                            "resize_type.megapixels": 4,
                            "scale_method": "area",
                        },
                    },
                    "16": {
                        "class_type": "ResizeImageMaskNode",
                        "inputs": {
                            "input": ["15", 0],
                            "resize_type": "scale to multiple",
                            "resize_type.multiple": 32,
                            "scale_method": "area",
                        },
                    },
                    "17": {"class_type": "GetImageSize", "inputs": {"image": ["16", 0]}},
                }
            )
            if self.preserve_input_aspect:
                graph["4"]["inputs"].update(width=["17", 0], height=["17", 1])
            graph["4"]["inputs"]["images.image_1"] = ["16", 0]
        return graph

"""H3-Image 原生六步文生图／参考图编辑，按模式选择本地提示词扩写。"""

import json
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
    seed: int = 42
    filename_prefix: str = "image/H3_Image"
    enhance: bool | None = None

    @staticmethod
    def expanded_caption(record: dict) -> str:
        """校验原生扩写结果；JsonExtractString 对无效输入会静默返回空串。"""
        message = "H3 提示词扩写未返回有效描述；请修改指令重试，或关闭提示词扩写后提供完整描述"
        try:
            texts = record["outputs"]["14"]["text"]
        except (KeyError, TypeError) as exc:
            raise ValueError(message) from exc
        if not isinstance(texts, list) or len(texts) != 1 or not isinstance(texts[0], str):
            raise ValueError(message)
        # 与原生节点一致，取文本中的首个有效JSON对象，兼容Markdown代码围栏。
        decoder = json.JSONDecoder()
        for match in re.finditer(r"\{", texts[0]):
            try:
                value, _ = decoder.raw_decode(texts[0], match.start())
            except json.JSONDecodeError:
                continue
            caption = value.get("expanded_caption")
            if isinstance(caption, str) and caption.strip():
                return caption.strip()
            break
        raise ValueError(message)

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
        if self.enhance is not None and type(self.enhance) is not bool:
            raise ValueError("扩写选项必须为布尔值")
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
            # 官方编辑图先处理主图，再将同一张处理结果送进视觉扩写与参考latent。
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
            graph["4"]["inputs"].update(width=["17", 0], height=["17", 1])
            graph["4"]["inputs"]["images.image_1"] = ["16", 0]
        enhance = bool(images) if self.enhance is None else self.enhance
        if enhance:
            template = (
                self.repo_root
                / "configs/prompts"
                / ("h3_image_edit.txt" if images else "h3_image_t2i.txt")
            ).read_text()
            if template.count("{input text}") != 1:
                raise ValueError("H3-Image 扩写模板缺少唯一的输入占位符")
            divisor = math.gcd(self.width, self.height)
            selected_ratio = f"{self.width // divisor}:{self.height // divisor}"
            expansion_request = (
                f"{self.prompt.strip()}\nUser Aspect Ratio Selection: {selected_ratio}"
            )
            expansion = {
                "clip": ["11", 0],
                "prompt": template.replace("{input text}", expansion_request),
                "max_length": 8196 if images else 8192,
                "sampling_mode": "on",
                "sampling_mode.temperature": 1.0,
                "sampling_mode.top_k": 20,
                "sampling_mode.top_p": 0.95,
                "sampling_mode.min_p": 0.0,
                "sampling_mode.repetition_penalty": 1.0,
                "sampling_mode.presence_penalty": 0.0,
                "sampling_mode.seed": 0,
                "thinking": True,
                "use_default_template": True,
                "mtp": "auto",
                "system_prompt": (self.repo_root / "configs/prompts/h3_image_system.txt")
                .read_text()
                .strip(),
            }
            for index in range(len(images)):
                expansion[f"images.image{index + 1}"] = ["16" if index == 0 else str(9 + index), 0]
            graph.update(
                {
                    "11": {
                        "class_type": "CLIPLoader",
                        "inputs": {
                            "clip_name": "qwen3.5_9b_w4a8_gptq.safetensors",
                            "type": "minimax",
                            "device": "default",
                        },
                    },
                    "12": {"class_type": "TextGenerateV2", "inputs": expansion},
                    "13": {
                        "class_type": "JsonExtractString",
                        "inputs": {
                            "json_string": ["12", 0],
                            "key": "expanded_caption",
                        },
                    },
                    "14": {"class_type": "PreviewAny", "inputs": {"source": ["12", 0]}},
                }
            )
            graph["4"]["inputs"]["prompt"] = ["13", 0]
        return graph

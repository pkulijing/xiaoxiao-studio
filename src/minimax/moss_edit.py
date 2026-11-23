"""使用原生 MOSS 参考图条件与社区编辑 LoRA 构造质量档工作流。"""

import re
from dataclasses import dataclass
from pathlib import PurePosixPath


@dataclass
class MossEdit:
    image: str
    prompt: str
    width: int = 1024
    height: int = 1024
    seed: int = 42
    filename_prefix: str = "image/MOSS_Edit"
    variant: str = "hq"
    reference: str | None = None
    reference_size: tuple[int, int] | None = None
    input_size: tuple[int, int] | None = None

    @staticmethod
    def _size(width: int, height: int, edge: int) -> tuple[int, int]:
        scale = min(1.0, edge / max(width, height))
        return tuple(max(16, int(side * scale / 16 + 0.5) * 16) for side in (width, height))

    @staticmethod
    def _path(value: str) -> bool:
        return (
            isinstance(value, str)
            and bool(re.fullmatch(r"[A-Za-z0-9_./-]+", value))
            and not PurePosixPath(value).is_absolute()
            and all(part not in {"", ".", ".."} for part in value.split("/"))
        )

    def build(self) -> dict:
        image = self.image.removesuffix(" [output]") if isinstance(self.image, str) else ""
        if not self._path(image) or not self._path(self.filename_prefix):
            raise ValueError("图片与输出路径必须是安全相对路径")
        if not isinstance(self.prompt, str) or not self.prompt.strip():
            raise ValueError("请填写编辑指令")
        if any(type(side) is not int or side <= 0 for side in (self.width, self.height)):
            raise ValueError("图片宽高必须为正整数")
        if type(self.seed) is not int or not 0 <= self.seed < 2**64:
            raise ValueError("seed 必须为 0 至 2^64-1 的整数")
        if self.variant not in {"chinoll", "hq"}:
            raise ValueError("不支持的 MOSS 编辑版本")
        if self.reference is not None:
            if not self._path(
                self.reference.removesuffix(" [output]") if isinstance(self.reference, str) else ""
            ):
                raise ValueError("参考图片路径必须是安全相对路径")
            if (
                not isinstance(self.reference_size, tuple)
                or len(self.reference_size) != 2
                or any(type(side) is not int or side <= 0 for side in self.reference_size)
            ):
                raise ValueError("参考图片尺寸必须为正整数宽高")
        if self.input_size is not None and (
            not isinstance(self.input_size, tuple)
            or len(self.input_size) != 2
            or any(type(side) is not int or side <= 0 for side in self.input_size)
        ):
            raise ValueError("输入图片尺寸必须为正整数宽高")
        hq = self.variant == "hq"
        width, height = self._size(self.width, self.height, 1024)
        ref_width, ref_height = self._size(
            *(self.input_size or (self.width, self.height)), 1024 if hq else 512
        )
        layout = "ai-toolkit" if hq else "Moss-Image-Edit"
        conditioning = {
            "clip": ["2", 0],
            "vae": ["3", 0],
            "images.image_0": ["5", 0],
            "edit_format": layout,
            "image_strength": 1.0,
        }
        graph = {
            "1": {
                "class_type": "UNETLoader",
                "inputs": {
                    "unet_name": "moss_image_sft_int8_convrot.safetensors",
                    "weight_dtype": "default",
                },
            },
            "2": {
                "class_type": "CLIPLoader",
                "inputs": {
                    "clip_name": "qwen3.5_9b_int8_convrot.safetensors",
                    "type": "moss_image",
                    "device": "default",
                },
            },
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": "flux2-vae_small.safetensors"}},
            "4": {"class_type": "LoadImage", "inputs": {"image": self.image}},
            "5": {
                "class_type": "ImageScale",
                "inputs": {
                    "image": ["4", 0],
                    "upscale_method": "lanczos",
                    "width": ref_width,
                    "height": ref_height,
                    "crop": "disabled",
                },
            },
            "6": {
                "class_type": "TextEncodeMOSSImageEdit",
                "inputs": {**conditioning, "prompt": self.prompt.strip()},
            },
            "7": {
                "class_type": "TextEncodeMOSSImageEdit",
                "inputs": {**conditioning, "prompt": ""},
            },
            "8": {
                "class_type": "LoraLoaderModelOnly",
                "inputs": {
                    "model": ["1", 0],
                    "lora_name": f"MOSS-Image-Edit/{'armV5' if hq else 'chinoll'}.safetensors",
                    "strength_model": 1.0,
                },
            },
            "9": {
                "class_type": "SkipLayerGuidanceDiTSimple",
                "inputs": {
                    "model": ["8", 0],
                    "double_layers": "",
                    "single_layers": "22",
                    "start_percent": 0.0,
                    "end_percent": 1.0,
                },
            },
            "10": {
                "class_type": "EmptyFlux2LatentImage",
                "inputs": {"width": width, "height": height, "batch_size": 1},
            },
            "11": {
                "class_type": "KSampler",
                "inputs": {
                    "model": ["9", 0],
                    "positive": ["6", 0],
                    "negative": ["7", 0],
                    "latent_image": ["10", 0],
                    "seed": self.seed,
                    "steps": 50 if hq else 30,
                    "cfg": 3.0 if hq else 4.0,
                    "sampler_name": "euler",
                    "scheduler": "simple" if hq else "normal",
                    "denoise": 1.0,
                },
            },
            "12": {"class_type": "VAEDecode", "inputs": {"samples": ["11", 0], "vae": ["3", 0]}},
            "13": {
                "class_type": "SaveImage",
                "inputs": {"images": ["12", 0], "filename_prefix": self.filename_prefix},
            },
        }

        if self.reference is not None:
            rw, rh = self._size(*self.reference_size, 1024 if hq else 512)
            graph["14"] = {"class_type": "LoadImage", "inputs": {"image": self.reference}}
            graph["15"] = {
                "class_type": "ImageScale",
                "inputs": {
                    "image": ["14", 0],
                    "upscale_method": "lanczos",
                    "width": rw,
                    "height": rh,
                    "crop": "disabled",
                },
            }
            for key in ("6", "7"):
                graph[key]["inputs"]["images.image_1"] = ["15", 0]
        return graph

    def build_ui(self) -> dict:
        graph = self.build()
        widgets = {
            "UNETLoader": ("unet_name", "weight_dtype"),
            "CLIPLoader": ("clip_name", "type", "device"),
            "VAELoader": ("vae_name",),
            "LoadImage": ("image", "upload"),
            "ImageScale": ("upscale_method", "width", "height", "crop"),
            "TextEncodeMOSSImageEdit": ("prompt", "edit_format", "image_strength"),
            "LoraLoaderModelOnly": ("lora_name", "strength_model"),
            "SkipLayerGuidanceDiTSimple": (
                "double_layers",
                "single_layers",
                "start_percent",
                "end_percent",
            ),
            "EmptyFlux2LatentImage": ("width", "height", "batch_size"),
            "KSampler": (
                "seed",
                "control_after_generate",
                "steps",
                "cfg",
                "sampler_name",
                "scheduler",
                "denoise",
            ),
            "SaveImage": ("filename_prefix",),
        }
        outputs = {
            "UNETLoader": ["MODEL"],
            "CLIPLoader": ["CLIP"],
            "VAELoader": ["VAE"],
            "LoadImage": ["IMAGE", "MASK"],
            "ImageScale": ["IMAGE"],
            "TextEncodeMOSSImageEdit": ["CONDITIONING"],
            "LoraLoaderModelOnly": ["MODEL"],
            "SkipLayerGuidanceDiTSimple": ["MODEL"],
            "EmptyFlux2LatentImage": ["LATENT"],
            "KSampler": ["LATENT"],
            "VAEDecode": ["IMAGE"],
            "SaveImage": [],
        }
        positions = {
            1: (20, 20),
            2: (20, 180),
            3: (20, 380),
            4: (20, 540),
            5: (360, 540),
            6: (710, 20),
            7: (710, 420),
            8: (360, 20),
            9: (360, 210),
            10: (710, 750),
            11: (1120, 20),
            12: (1470, 20),
            13: (1810, 20),
            14: (20, 900),
            15: (360, 900),
        }
        nodes = {}
        for key, api in graph.items():
            kind = api["class_type"]
            defaults = {"upload": "image", "control_after_generate": "fixed"}
            nodes[key] = {
                "id": int(key),
                "type": kind,
                "pos": list(positions[int(key)]),
                "size": [
                    330,
                    320 if kind in {"TextEncodeMOSSImageEdit", "KSampler", "LoadImage"} else 150,
                ],
                "flags": {},
                "order": int(key),
                "mode": 0,
                "properties": {"Node name for S&R": kind},
                "inputs": [],
                "outputs": [{"name": t, "type": t, "links": []} for t in outputs[kind]],
                "widgets_values": [
                    api["inputs"].get(name, defaults.get(name)) for name in widgets.get(kind, ())
                ],
            }
        links = []
        for key, api in graph.items():
            for name, value in api["inputs"].items():
                if not isinstance(value, list):
                    continue
                source, slot = value
                output = nodes[source]["outputs"][slot]
                link = len(links) + 1
                links.append(
                    [link, int(source), slot, int(key), len(nodes[key]["inputs"]), output["type"]]
                )
                nodes[key]["inputs"].append({"name": name, "type": output["type"], "link": link})
                output["links"].append(link)
        return {
            "last_node_id": max(int(key) for key in graph),
            "last_link_id": len(links),
            "nodes": list(nodes.values()),
            "links": links,
            "groups": [],
            "config": {},
            "extra": {},
            "version": 0.4,
        }

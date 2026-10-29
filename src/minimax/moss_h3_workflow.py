"""MOSS 首图对齐后作为 H3 首帧，保留独立输入和原生音视频数据依赖。"""

from dataclasses import dataclass

from minimax.h3_workflow import H3TextToVideo


@dataclass
class MossH3Workflow:
    image_prompt: str = "A lone red fox standing on a snow-covered ridge at sunrise, full body visible, thick winter coat, warm golden rim light, distant pine forest, clear natural wildlife photograph."
    negative_prompt: str = "nsfw, worst quality, bad anatomy, watermark, jpeg artifact"
    video_prompt: str = "The fox gently turns its head toward the camera, its ears twitch slightly. The camera stays still. Audio: soft wind blowing across the snowy ridge."
    image_seed: int = 42
    video_seed: int = 42
    seconds: float = 2.0

    def build(self) -> dict:
        graph = H3TextToVideo(
            prompt=self.video_prompt,
            seed=self.video_seed,
            seconds=self.seconds,
            filename_prefix="video/MOSS_H3",
        ).build()
        graph.update(
            {
                "1001": {
                    "class_type": "UNETLoader",
                    "inputs": {
                        "unet_name": "moss_image_sft_int8_convrot.safetensors",
                        "weight_dtype": "default",
                    },
                },
                "1002": {
                    "class_type": "CLIPLoader",
                    "inputs": {
                        "clip_name": "qwen3.5_9b_int8_convrot.safetensors",
                        "type": "moss_image",
                        "device": "default",
                    },
                },
                "1003": {
                    "class_type": "VAELoader",
                    "inputs": {"vae_name": "flux2-vae_small.safetensors"},
                },
                "1004": {
                    "class_type": "CLIPTextEncode",
                    "inputs": {"clip": ["1002", 0], "text": self.image_prompt},
                },
                "1005": {
                    "class_type": "CLIPTextEncode",
                    "inputs": {"clip": ["1002", 0], "text": self.negative_prompt},
                },
                "1006": {
                    "class_type": "EmptyFlux2LatentImage",
                    "inputs": {"width": 1024, "height": 576, "batch_size": 1},
                },
                "1007": {
                    "class_type": "KSampler",
                    "inputs": {
                        "model": ["1001", 0],
                        "positive": ["1004", 0],
                        "negative": ["1005", 0],
                        "latent_image": ["1006", 0],
                        "seed": self.image_seed,
                        "steps": 25,
                        "cfg": 2.5,
                        "sampler_name": "er_sde",
                        "scheduler": "simple",
                        "denoise": 1,
                    },
                },
                "1008": {
                    "class_type": "VAEDecode",
                    "inputs": {"samples": ["1007", 0], "vae": ["1003", 0]},
                },
                "1009": {
                    "class_type": "SaveImage",
                    "inputs": {
                        "images": ["1008", 0],
                        "filename_prefix": "image/MOSS_H3_first_frame",
                    },
                },
                "120": {"class_type": "GetImageSize", "inputs": {"image": ["1008", 0]}},
                "121": {
                    "class_type": "ComfyMathExpression",
                    "inputs": {
                        "expression": "max(32, ((a + 16) // 32) * 32)",
                        "values.a": ["120", 0],
                    },
                },
                "122": {
                    "class_type": "ComfyMathExpression",
                    "inputs": {
                        "expression": "max(32, ((a + 16) // 32) * 32)",
                        "values.a": ["120", 1],
                    },
                },
                "123": {
                    "class_type": "ImageScale",
                    "inputs": {
                        "image": ["1008", 0],
                        "upscale_method": "lanczos",
                        "width": ["121", 1],
                        "height": ["122", 1],
                        "crop": "disabled",
                    },
                },
                "124": {"class_type": "GetImageSize", "inputs": {"image": ["123", 0]}},
                "111": {"class_type": "PrimitiveFloat", "inputs": {"value": self.seconds}},
                "107": {
                    "class_type": "ComfyMathExpression",
                    "inputs": {
                        "expression": "max(5, round(a * 24)) + (5 - (max(5, round(a * 24)) % 17)) % 17",
                        "values.a": ["111", 0],
                    },
                },
            }
        )
        graph["104"]["inputs"].update(
            first_frame=["123", 0], width=["124", 0], height=["124", 1], length=["107", 1]
        )
        return graph

    def build_ui(self) -> dict:
        graph = self.build()
        widgets = {
            "UNETLoader": ("unet_name", "weight_dtype"),
            "CLIPLoader": ("clip_name", "type", "device"),
            "VAELoader": ("vae_name",),
            "CLIPTextEncode": ("text",),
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
            "ImageScale": ("upscale_method", "width", "height", "crop"),
            "MiniMaxH3ImageToVideo": ("prompt", "width", "height", "length"),
            "RandomNoise": ("noise_seed", "control_after_generate"),
            "KSamplerSelect": ("sampler_name",),
            "BasicScheduler": ("scheduler", "steps", "denoise"),
            "CreateVideo": ("fps", "bit_depth", "color_space", "codec"),
            "SaveVideo": ("filename_prefix", "format", "codec"),
            "PrimitiveFloat": ("value",),
            "ComfyMathExpression": ("expression",),
        }
        outputs = {
            "UNETLoader": ["MODEL"],
            "CLIPLoader": ["CLIP"],
            "VAELoader": ["VAE"],
            "CLIPTextEncode": ["CONDITIONING"],
            "EmptyFlux2LatentImage": ["LATENT"],
            "KSampler": ["LATENT"],
            "VAEDecode": ["IMAGE"],
            "SaveImage": [],
            "GetImageSize": ["INT", "INT", "INT"],
            "ImageScale": ["IMAGE"],
            "MiniMaxH3ImageToVideo": ["CONDITIONING", "LATENT"],
            "RandomNoise": ["NOISE"],
            "KSamplerSelect": ["SAMPLER"],
            "BasicScheduler": ["SIGMAS"],
            "BasicGuider": ["GUIDER"],
            "SamplerCustomAdvanced": ["LATENT", "LATENT"],
            "VAEDecodeAudio": ["AUDIO"],
            "CreateVideo": ["VIDEO"],
            "SaveVideo": ["VIDEO"],
            "PrimitiveFloat": ["FLOAT"],
            "ComfyMathExpression": ["FLOAT", "INT", "BOOLEAN"],
        }
        positions = {
            1001: [50, 650],
            1002: [50, 700],
            1003: [50, 750],
            1004: [350, 100],
            1005: [350, 410],
            1006: [850, 500],
            1007: [850, 100],
            1008: [1220, 100],
            1009: [1680, 100],
            120: [50, 2500],
            121: [420, 2400],
            122: [420, 2660],
            123: [920, 2500],
            124: [1300, 2500],
            6: [50, 1600],
            13: [50, 1650],
            11: [50, 1700],
            24: [50, 1750],
            104: [350, 1000],
            15: [350, 1500],
            17: [350, 1650],
            9: [850, 1200],
            16: [850, 1000],
            14: [1220, 1000],
            10: [1220, 1350],
            23: [1220, 1500],
            91: [1680, 1000],
            92: [1680, 1250],
            111: [350, 1800],
            107: [750, 1600],
        }
        titles = {
            1004: "① 图片画面描述（MOSS 正向）",
            1005: "② 图片负向提示词（排除内容）",
            104: "③ 视频动作与声音描述（H3）",
            1007: "图片采样：固定 seed 可复用首图",
            15: "视频 seed：仅影响 H3",
            111: "视频名义时长（秒）",
            107: "24fps 帧数对齐：2 秒 → 56 帧",
            1008: "MOSS 原始首图解码",
            120: "读取 MOSS 原图宽高",
            121: "宽度 → 最近 32 倍数（平手向上）",
            122: "高度 → 最近 32 倍数（平手向上）",
            123: "Lanczos 对齐首图 → H3 first_frame",
            124: "读取对齐后真实宽高 → H3",
            1009: "保存 / 预览 MOSS 首图",
            92: "保存带原生音轨的视频",
        }
        defaults = {
            "control_after_generate": "fixed",
            "width": 1024,
            "height": 576,
            "length": 56,
            "color_space": "sRGB",
            "codec": "none",
        }
        nodes = {}
        for order, (key, api) in enumerate(graph.items()):
            node_id = int(key)
            kind = api["class_type"]
            names = widgets.get(kind, ())
            values = {name: api["inputs"].get(name, defaults.get(name)) for name in names}
            values = {
                name: defaults.get(name) if isinstance(value, list) else value
                for name, value in values.items()
            }
            node = {
                "id": node_id,
                "type": kind,
                "pos": positions[node_id],
                "size": [310, 150],
                "flags": {"collapsed": kind in ("UNETLoader", "CLIPLoader", "VAELoader")},
                "order": order,
                "mode": 0,
                "title": titles.get(node_id, kind),
                "inputs": [],
                "outputs": [
                    {"name": output, "type": output, "links": [], "slot_index": index}
                    for index, output in enumerate(outputs[kind])
                ],
                "properties": {"Node name for S&R": kind},
                "widgets_values": [values[name] for name in names],
                "widgets_values_named": values,
            }
            if node_id in (1004, 1005, 104):
                node["size"] = [450, 260 if node_id != 104 else 400]
            if node_id in (1009, 92):
                node["size"] = [550, 650]
            if kind == "ComfyMathExpression":
                node["size"] = [400, 180]
            nodes[node_id] = node
        links = []
        for key, api in graph.items():
            node = nodes[int(key)]
            for name, value in api["inputs"].items():
                if isinstance(value, list):
                    source, slot = int(value[0]), value[1]
                    output = nodes[source]["outputs"][slot]
                    link_id = len(links) + 1
                    links.append(
                        [link_id, source, slot, int(key), len(node["inputs"]), output["type"]]
                    )
                    node["inputs"].append(
                        {
                            "name": name,
                            "type": output["type"],
                            "link": link_id,
                            **(
                                {"widget": {"name": name}}
                                if name in widgets.get(api["class_type"], ())
                                else {}
                            ),
                        }
                    )
                    output["links"].append(link_id)
        nodes[1100] = {
            "id": 1100,
            "type": "MarkdownNote",
            "pos": [1680, 1950],
            "size": [550, 320],
            "flags": {},
            "order": len(nodes),
            "mode": 0,
            "inputs": [],
            "outputs": [],
            "properties": {},
            "widgets_values": [
                "## MOSS 首图 → H3 原生音视频\n\n① 图片画面描述决定静态首图；② 负向提示词仅排除图片内容；③ 视频动作与声音描述决定后续运动及音轨。\n\n图片与视频 seed 各自独立，默认都为 42 / fixed。只修改视频描述、视频 seed 或时长时，保持图片输入不变，可使用 ComfyUI 精确缓存复用首图；修改图片尺寸或描述会重新生图。\n\n默认 1024×576 不变；送入 H3 前，宽高分别对齐到最近的 32 倍数，平手向上，最小 32。例如 720×1280 → 736×1280。使用 Lanczos，不裁切；宽高分别取整可能轻微改变宽高比。保存的首图 PNG 保留 MOSS 原图；H3 读取对齐后的实际尺寸，不做百万像素放大。24fps 下名义 2 秒对齐为 56 帧，实际约 2.33 秒。两阶段使用原生显存管理，模型切换可能卸载到 CPU。首图 PNG 和带音轨视频同时保存。"
            ],
        }
        return {
            "id": "9e4486e9-734d-48dd-9923-d5b9ab027b46",
            "revision": 0,
            "last_node_id": 1100,
            "last_link_id": len(links),
            "nodes": list(nodes.values()),
            "links": links,
            "groups": [
                {
                    "id": 4,
                    "title": "4 · 原图 → 最近 32 倍数对齐（平手向上）",
                    "bounding": [20, 2330, 1640, 590],
                    "color": "#9a774b",
                    "font_size": 24,
                    "flags": {},
                },
                {
                    "id": 1,
                    "title": "1 · MOSS 生成首图（正向 / 负向独立）",
                    "bounding": [20, 30, 1560, 820],
                    "color": "#3f789e",
                    "font_size": 24,
                    "flags": {},
                },
                {
                    "id": 2,
                    "title": "2 · H3 首图生成视频与原生音轨",
                    "bounding": [20, 930, 1560, 1000],
                    "color": "#8a6c9f",
                    "font_size": 24,
                    "flags": {},
                },
                {
                    "id": 3,
                    "title": "3 · 同时保存首图与视频",
                    "bounding": [1620, 30, 680, 2290],
                    "color": "#789b58",
                    "font_size": 24,
                    "flags": {},
                },
            ],
            "config": {},
            "extra": {"ds": {"scale": 0.55, "offset": [50, 50]}},
            "version": 0.4,
        }

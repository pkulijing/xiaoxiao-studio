"""构建 Wan-Animate-2 蒸馏 INT8 全身动作迁移 ComfyUI 工作流与可用性检查。"""

from dataclasses import dataclass

from minimax.head_swap_media import VideoInfo
from minimax.motion_transfer_media import MotionTransferMedia

WAN_ANIMATE_UNET = "wan_animate_2_distill_int8_convrot.safetensors"
WAN_ANIMATE_CLIP = "umt5_xxl_fp8_e4m3fn_scaled.safetensors"
WAN_ANIMATE_CLIP_VISION = "clip_vision_h.safetensors"
WAN_ANIMATE_VAE = "Wan2_1_VAE_bf16.safetensors"

DEFAULT_POSITIVE_PROMPT = (
    "Character appearance description: Preserve the exact person, face, hairstyle, "
    "clothing, and proportions from the reference image.\n"
    "Background description: Match a clean, cohesive stage or scene background "
    "with consistent lighting."
)
DEFAULT_POSE_PROMPT = (
    "A performer accurately following the full-body choreography, limb positions, "
    "torso orientation, and facial expressions from the driving video."
)
DEFAULT_NEGATIVE_PROMPT = (
    "色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，"
    "最差质量，低质量，JPEG压缩残留，丑陋的，残缺的，多余的手指，画得不好的手部，"
    "画得不好的脸部，畸形的，毁容的，形态畸形的肢体，手指融合，静止不动的画面，杂乱的背景"
)

REQUIRED_NODES = (
    "UNETLoader",
    "CLIPLoader",
    "CLIPVisionLoader",
    "VAELoader",
    "LoadImage",
    "LoadVideo",
    "GetVideoComponents",
    "ImageScale",
    "ImageFromBatch",
    "CLIPVisionEncode",
    "CLIPTextEncode",
    "WanAnimate2ToVideo",
    "WanAnimate2Cache",
    "ModelSamplingSD3",
    "BasicScheduler",
    "KSamplerSelect",
    "SamplerCustom",
    "TrimVideoLatent",
    "VAEDecode",
    "CreateVideo",
    "SaveVideo",
    "SaveImage",
)


def _node_choices(object_info: dict, node: str, field: str) -> set[str]:
    spec = (
        object_info.get(node, {}).get("input", {}).get("required", {}).get(field)
        if isinstance(object_info, dict)
        else None
    )
    if not isinstance(spec, list) or not spec:
        return set()
    first = spec[0]
    if isinstance(first, list):
        return {item for item in first if isinstance(item, str)}
    return {item for item in spec if isinstance(item, str)}


def wan_animate_capabilities(object_info: dict) -> dict:
    if not isinstance(object_info, dict) or not object_info:
        return {
            "available": False,
            "model": "wan_animate_2_distill_int8",
            "reason": "无法连接视频生成后端，请稍后重试",
        }
    missing_nodes = [node for node in REQUIRED_NODES if node not in object_info]
    if missing_nodes:
        return {
            "available": False,
            "model": "wan_animate_2_distill_int8",
            "reason": f"缺少 Wan-Animate-2 节点：{', '.join(missing_nodes[:4])}",
        }
    checks = (
        ("UNETLoader", "unet_name", WAN_ANIMATE_UNET),
        ("CLIPLoader", "clip_name", WAN_ANIMATE_CLIP),
        ("CLIPVisionLoader", "clip_name", WAN_ANIMATE_CLIP_VISION),
        ("VAELoader", "vae_name", WAN_ANIMATE_VAE),
    )
    missing_weights = [
        weight
        for node, field, weight in checks
        if weight not in _node_choices(object_info, node, field)
    ]
    if missing_weights:
        return {
            "available": False,
            "model": "wan_animate_2_distill_int8",
            "reason": f"缺少动作迁移模型权重：{', '.join(missing_weights)}",
        }
    return {"available": True, "model": "wan_animate_2_distill_int8", "reason": None}


@dataclass
class WanAnimateWorkflow:
    video: str
    reference: str
    video_info: VideoInfo
    prompt: str = ""
    seed: int = 42
    steps: int = 10
    filename_prefix: str = "video/wan_animate2"
    continue_motion: str | None = None
    tail_prefix: str | None = None

    def build(self) -> dict:
        width = self.video_info.width
        height = self.video_info.height
        sample_frames = self.video_info.sample_frames
        frame_count = self.video_info.frame_count
        overlap = 1 if self.continue_motion else 0
        if width <= 0 or height <= 0 or width % 16 or height % 16:
            raise ValueError("动作迁移分辨率须为正数且为 16 的倍数")
        if width * height > MotionTransferMedia.MAX_AREA:
            raise ValueError("动作迁移分辨率超出 24GB 显存上限")
        if not 5 <= sample_frames <= MotionTransferMedia.MAX_FRAMES or (sample_frames - 1) % 4:
            raise ValueError("动作迁移采样帧数须满足 5～81 且为 4k+1")
        if not 1 <= frame_count <= sample_frames - overlap:
            raise ValueError("动作迁移输出帧数无效")
        if self.steps <= 0:
            raise ValueError("采样步数必须为正数")

        positive_prompt = self.prompt.strip() or DEFAULT_POSITIVE_PROMPT
        create_video_inputs: dict = {
            "images": ["26", 0],
            "fps": float(MotionTransferMedia.FPS),
            "bit_depth": 8,
        }
        if self.video_info.has_audio:
            create_video_inputs["audio"] = ["7", 1]

        node_16_inputs: dict = {
            "positive": ["13", 0],
            "negative": ["14", 0],
            "vae": ["4", 0],
            "width": width,
            "height": height,
            "length": sample_frames,
            "batch_size": 1,
            "reference_image": ["8", 0],
            "pose_video": ["9", 0],
            "clip_vision_output": ["11", 0],
            "positive_pose": ["15", 0],
            "clip_vision_output_pose": ["12", 0],
            "video_frame_offset": 0,
            "pose_strength": 1.0,
            "pose_start_percent": 0.0,
            "pose_end_percent": 1.0,
            "reference_image_strength": 1.0,
        }
        graph: dict = {
            "1": {
                "class_type": "UNETLoader",
                "inputs": {"unet_name": WAN_ANIMATE_UNET, "weight_dtype": "default"},
            },
            "2": {
                "class_type": "CLIPLoader",
                "inputs": {"clip_name": WAN_ANIMATE_CLIP, "type": "wan", "device": "default"},
            },
            "3": {
                "class_type": "CLIPVisionLoader",
                "inputs": {"clip_name": WAN_ANIMATE_CLIP_VISION},
            },
            "4": {
                "class_type": "VAELoader",
                "inputs": {"vae_name": WAN_ANIMATE_VAE},
            },
            "5": {"class_type": "LoadImage", "inputs": {"image": self.reference}},
            "6": {"class_type": "LoadVideo", "inputs": {"file": self.video}},
            "7": {"class_type": "GetVideoComponents", "inputs": {"video": ["6", 0]}},
            "8": {
                "class_type": "ImageScale",
                "inputs": {
                    "image": ["5", 0],
                    "upscale_method": "lanczos",
                    "width": width,
                    "height": height,
                    "crop": "center",
                },
            },
            "9": {
                "class_type": "ImageScale",
                "inputs": {
                    "image": ["7", 0],
                    "upscale_method": "lanczos",
                    "width": width,
                    "height": height,
                    "crop": "center",
                },
            },
            "10": {
                "class_type": "ImageFromBatch",
                "inputs": {"image": ["9", 0], "batch_index": 0, "length": 1},
            },
            "11": {
                "class_type": "CLIPVisionEncode",
                "inputs": {"clip_vision": ["3", 0], "image": ["8", 0], "crop": "none"},
            },
            "12": {
                "class_type": "CLIPVisionEncode",
                "inputs": {"clip_vision": ["3", 0], "image": ["10", 0], "crop": "none"},
            },
            "13": {
                "class_type": "CLIPTextEncode",
                "inputs": {"clip": ["2", 0], "text": positive_prompt},
            },
            "14": {
                "class_type": "CLIPTextEncode",
                "inputs": {"clip": ["2", 0], "text": DEFAULT_NEGATIVE_PROMPT},
            },
            "15": {
                "class_type": "CLIPTextEncode",
                "inputs": {"clip": ["2", 0], "text": DEFAULT_POSE_PROMPT},
            },
            "16": {
                "class_type": "WanAnimate2ToVideo",
                "inputs": node_16_inputs,
            },
            "17": {
                "class_type": "WanAnimate2Cache",
                "inputs": {"model": ["1", 0], "device": "gpu", "dtype": "int8"},
            },
            "18": {
                "class_type": "ModelSamplingSD3",
                "inputs": {"model": ["17", 0], "shift": 5.0},
            },
            "19": {
                "class_type": "BasicScheduler",
                "inputs": {
                    "model": ["17", 0],
                    "scheduler": "simple",
                    "steps": self.steps,
                    "denoise": 1.0,
                },
            },
            "20": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "lcm"}},
            "21": {
                "class_type": "SamplerCustom",
                "inputs": {
                    "model": ["18", 0],
                    "positive": ["16", 0],
                    "negative": ["16", 1],
                    "sampler": ["20", 0],
                    "sigmas": ["19", 0],
                    "latent_image": ["16", 2],
                    "add_noise": True,
                    "noise_seed": self.seed,
                    "cfg": 1.0,
                },
            },
            "22": {
                "class_type": "TrimVideoLatent",
                "inputs": {"samples": ["21", 0], "trim_amount": ["16", 3]},
            },
            "23": {
                "class_type": "VAEDecode",
                "inputs": {"samples": ["22", 0], "vae": ["4", 0]},
            },
            "26": {
                "class_type": "ImageFromBatch",
                "inputs": {"image": ["23", 0], "batch_index": overlap, "length": frame_count},
            },
            "24": {"class_type": "CreateVideo", "inputs": create_video_inputs},
            "92": {
                "class_type": "SaveVideo",
                "inputs": {
                    "video": ["24", 0],
                    "filename_prefix": self.filename_prefix,
                    "format": "mp4",
                    "codec": "h264",
                },
            },
        }
        if self.continue_motion:
            graph["27"] = {"class_type": "LoadImage", "inputs": {"image": self.continue_motion}}
            node_16_inputs["continue_motion"] = ["27", 0]
        if self.tail_prefix:
            graph["tail"] = {
                "class_type": "ImageFromBatch",
                "inputs": {"image": ["26", 0], "batch_index": frame_count - 1, "length": 1},
            }
            graph["save_tail"] = {
                "class_type": "SaveImage",
                "inputs": {"images": ["tail", 0], "filename_prefix": self.tail_prefix},
            }
        return graph

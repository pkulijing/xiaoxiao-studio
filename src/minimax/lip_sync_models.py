"""口播模型能力与本地资源、ComfyUI 注册状态。"""

import json
import os

from minimax.h3_talking_workflow import H3_TALKING_MAX_SECONDS
from minimax.h3_workflow import H3TextToVideo

H3_NODES = {
    "UNETLoader",
    "CLIPLoader",
    "VAELoader",
    "MiniMaxH3ImageToVideo",
    "MiniMaxH3AddGuide",
    "LoadImage",
    "LoadAudio",
    "LTXVAudioVAEEncode",
    "SolidMask",
    "SetLatentNoiseMask",
    "LTXVConcatAVLatent",
    "RandomNoise",
    "KSamplerSelect",
    "BasicScheduler",
    "BasicGuider",
    "SamplerCustomAdvanced",
    "VAEDecode",
    "CreateVideo",
    "SaveVideo",
}


def lip_sync_models(root, gateway):
    models = [
        {
            "id": "soulx",
            "label": "SoulX-FlashHead Pro",
            "available": True,
            "capabilities": {"max_seconds": 60, "prompt": False, "seed": False},
            "description": "适合快速口播，自然表情和轻微头动。",
        },
        {
            "id": "h3",
            "label": "MiniMax H3",
            "available": True,
            "capabilities": {"max_seconds": H3_TALKING_MAX_SECONDS, "prompt": True, "seed": True},
            "description": "可描述表演和手势，生成时间较长。15 秒以上为实验范围。",
        },
    ]
    app = root / "third_party/SoulX-FlashHead"
    try:
        manifest = json.loads((root / "configs/flashhead-models.json").read_text())
        ready = (
            bool(manifest)
            and (app / "generate_video.py").is_file()
            and os.access(app / ".venv/bin/python", os.X_OK)
            and all(
                (root / m["path"]).is_file() and (root / m["path"]).stat().st_size > 0
                for m in manifest
            )
        )
    except (OSError, ValueError, KeyError, TypeError):
        ready = False
    if not ready:
        models[0].update(available=False, reason="SoulX 运行环境或权重尚未就绪")
    paths = [
        ("diffusion_models", H3TextToVideo.unet_name),
        ("text_encoders", H3TextToVideo.clip_name),
        ("vae", H3TextToVideo.video_vae),
        ("vae", H3TextToVideo.audio_vae),
    ]
    if not all((root / "models/MiniMax-H3" / folder / name).is_file() for folder, name in paths):
        models[1].update(available=False, reason="H3 本地权重尚未就绪")
    else:
        try:
            nodes = gateway.request("GET", "/object_info")
            if not isinstance(nodes, dict) or not nodes.keys() >= H3_NODES:
                models[1].update(available=False, reason="ComfyUI 缺少 H3 所需节点，请检查运行实例")
        except Exception:
            models[1].update(available=False, reason="暂时无法核对 ComfyUI 的 H3 节点")
    return models

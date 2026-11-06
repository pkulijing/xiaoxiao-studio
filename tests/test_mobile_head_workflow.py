from pathlib import Path

import pytest

from minimax.head_swap_media import VideoInfo
from minimax.mobile_workflows import MobileWorkflows


def build(**changes):
    return MobileWorkflows(Path(__file__).resolve().parents[1]).build(
        "video_head_swap",
        **{
            "prompt": "银白头发、白胡须的老年男性",
            "target": "minimax-mobile/job/source.mp4",
            "reference": "minimax-mobile/ref.png [output]",
            "video_info": VideoInfo(1024, 576, 2.0, True, 48, 56),
            "prefix": "minimax-mobile/job/result",
            **changes,
        },
    )


def test_website_head_swap_uses_verified_identity_path_without_acceleration():
    g = build()
    assert g["6"]["inputs"]["unet_name"].startswith("minimax_h3_ref2va")
    loras = [
        n["inputs"]["lora_name"] for n in g.values() if n["class_type"] == "LoraLoaderModelOnly"
    ]
    assert loras == ["minimax_h3_head_swap_v1.0_r32.safetensors"]
    assert g["104"]["inputs"]["length"] == 56
    assert g["104"]["inputs"]["ref_images.ref_image_0"] == ["30", 0]
    assert "ref_videos" not in str(g["104"]["inputs"])
    assert g["32"]["inputs"]["image"] == ["31", 0]
    assert g["9"]["inputs"]["steps"] == 8
    assert "head_swap:" in g["104"]["inputs"]["prompt"]
    assert "银白头发、白胡须的老年男性" in g["104"]["inputs"]["prompt"]
    assert g["trim_frames"]["inputs"]["length"] == 48
    assert g["91"]["inputs"]["images"] == ["trim_frames", 0]
    assert g["91"]["inputs"]["audio"] == ["31", 1]


def test_silent_source_has_no_audio_connection_to_video_muxer():
    g = build(video_info=VideoInfo(1024, 576, 2.0, False, 48, 56))
    assert "audio" not in g["91"]["inputs"]


@pytest.mark.parametrize(
    "changes",
    [{"video_info": None}, {"target": "../bad.mp4"}, {"reference": "/ref.png"}],
)
def test_invalid_head_swap_input(changes):
    with pytest.raises(ValueError):
        build(**changes)


def test_blank_description_uses_reference_image_without_caption_model():
    g = build(prompt="  ")
    prompt = g["104"]["inputs"]["prompt"]
    assert isinstance(prompt, str)
    assert "head_swap:" in prompt
    assert "Facial details of <Subject 1>:" not in prompt
    assert "{reference_details}" not in prompt
    assert "from <Picture 1>" in prompt
    assert g["104"]["inputs"]["ref_images.ref_image_0"] == ["30", 0]
    assert not any(n["class_type"] == "TextGenerate" for n in g.values())
    alternate = build(prompt="", reference="minimax-mobile/new.png")
    assert alternate["104"]["inputs"]["prompt"] == prompt
    assert alternate["30"]["inputs"]["image"] == "minimax-mobile/new.png"


def test_manual_description_bypasses_caption_model():
    g = build(prompt="白胡须老人")
    assert not any(n["class_type"] == "TextGenerate" for n in g.values())
    assert "白胡须老人" in g["104"]["inputs"]["prompt"]

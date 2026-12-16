"""Wan-Animate-2 动作迁移工作流与后端能力探测的单元测试。"""

import pytest

from minimax.head_swap_media import VideoInfo
from minimax.wan_animate_workflow import (
    DEFAULT_POSITIVE_PROMPT,
    REQUIRED_NODES,
    WAN_ANIMATE_CLIP,
    WAN_ANIMATE_CLIP_VISION,
    WAN_ANIMATE_UNET,
    WAN_ANIMATE_VAE,
    WanAnimateWorkflow,
    wan_animate_capabilities,
)


def full_object_info():
    info = {name: {"input": {"required": {}}} for name in REQUIRED_NODES}
    info["UNETLoader"]["input"]["required"]["unet_name"] = [[WAN_ANIMATE_UNET]]
    info["CLIPLoader"]["input"]["required"]["clip_name"] = [[WAN_ANIMATE_CLIP]]
    info["CLIPVisionLoader"]["input"]["required"]["clip_name"] = [[WAN_ANIMATE_CLIP_VISION]]
    info["VAELoader"]["input"]["required"]["vae_name"] = [[WAN_ANIMATE_VAE]]
    return info


def test_capabilities_available_with_nodes_and_weights():
    result = wan_animate_capabilities(full_object_info())
    assert result == {
        "available": True,
        "model": "wan_animate_2_distill_int8",
        "reason": None,
    }


def test_capabilities_reports_offline_missing_node_and_missing_weight():
    assert wan_animate_capabilities({})["available"] is False
    without_node = full_object_info()
    without_node.pop("WanAnimate2ToVideo")
    res_node = wan_animate_capabilities(without_node)
    assert res_node["available"] is False
    assert "WanAnimate2ToVideo" in res_node["reason"]

    without_weight = full_object_info()
    without_weight["UNETLoader"]["input"]["required"]["unet_name"] = [["other.safetensors"]]
    res_weight = wan_animate_capabilities(without_weight)
    assert res_weight["available"] is False
    assert WAN_ANIMATE_UNET in res_weight["reason"]


def test_workflow_build_trims_frames_and_preserves_audio():
    info = VideoInfo(480, 768, 2.5, True, 60, 61)
    graph = WanAnimateWorkflow(
        video="minimax-mobile/job/source.mp4",
        reference="minimax-mobile/ref.png",
        video_info=info,
        prompt="The bearded man in a brown jacket dancing on stage",
        seed=123,
        filename_prefix="minimax-mobile/job/result",
    ).build()
    assert graph["1"]["inputs"]["unet_name"] == WAN_ANIMATE_UNET
    assert graph["13"]["inputs"]["text"] == "The bearded man in a brown jacket dancing on stage"
    assert graph["16"]["inputs"]["width"] == 480
    assert graph["16"]["inputs"]["height"] == 768
    assert graph["16"]["inputs"]["length"] == 61
    assert graph["21"]["inputs"]["noise_seed"] == 123
    assert graph["26"]["class_type"] == "ImageFromBatch"
    assert graph["26"]["inputs"]["length"] == 60
    assert graph["24"]["inputs"]["images"] == ["26", 0]
    assert graph["24"]["inputs"]["audio"] == ["7", 1]
    assert graph["92"]["class_type"] == "SaveVideo"
    assert graph["92"]["inputs"]["filename_prefix"] == "minimax-mobile/job/result"


def test_workflow_build_silent_omits_audio_and_uses_default_prompt():
    info = VideoInfo(432, 768, 2.0, False, 48, 49)
    graph = WanAnimateWorkflow(
        video="minimax-mobile/job/source.mp4",
        reference="minimax-mobile/ref.png",
        video_info=info,
        prompt="  ",
    ).build()
    assert graph["13"]["inputs"]["text"] == DEFAULT_POSITIVE_PROMPT
    assert "audio" not in graph["24"]["inputs"]


@pytest.mark.parametrize(
    "info",
    [
        VideoInfo(481, 768, 2.0, False, 48, 49),
        VideoInfo(1024, 768, 2.0, False, 48, 49),
        VideoInfo(480, 768, 2.0, False, 48, 50),
        VideoInfo(480, 768, 2.0, False, 60, 49),
    ],
)
def test_workflow_rejects_invalid_video_geometry(info):
    with pytest.raises(ValueError):
        WanAnimateWorkflow(
            video="minimax-mobile/job/source.mp4",
            reference="minimax-mobile/ref.png",
            video_info=info,
        ).build()


def test_workflow_build_continue_motion_and_tail_prefix():
    assert "SaveImage" in REQUIRED_NODES
    info = VideoInfo(480, 768, 80 / 24, False, 80, 81)
    graph = WanAnimateWorkflow(
        video="minimax-mobile/job/source_s1_a0.mp4",
        reference="minimax-mobile/ref.png",
        video_info=info,
        filename_prefix="minimax-mobile/job/result_s1_a0",
        continue_motion="minimax-mobile/job/tail_s0_a0_00001_.png [output]",
        tail_prefix="minimax-mobile/job/tail_s1_a0",
    ).build()
    assert graph["27"] == {
        "class_type": "LoadImage",
        "inputs": {"image": "minimax-mobile/job/tail_s0_a0_00001_.png [output]"},
    }
    assert graph["16"]["inputs"]["continue_motion"] == ["27", 0]
    assert graph["16"]["inputs"]["video_frame_offset"] == 0
    assert graph["16"]["inputs"]["length"] == 81
    assert graph["26"]["inputs"]["batch_index"] == 1
    assert graph["26"]["inputs"]["length"] == 80
    assert graph["tail"] == {
        "class_type": "ImageFromBatch",
        "inputs": {"image": ["26", 0], "batch_index": 79, "length": 1},
    }
    assert graph["save_tail"] == {
        "class_type": "SaveImage",
        "inputs": {"images": ["tail", 0], "filename_prefix": "minimax-mobile/job/tail_s1_a0"},
    }


def test_workflow_continue_motion_rejects_overflow_frame_count():
    info = VideoInfo(480, 768, 81 / 24, False, 81, 81)
    with pytest.raises(ValueError, match="输出帧数"):
        WanAnimateWorkflow(
            video="minimax-mobile/job/source_s1_a0.mp4",
            reference="minimax-mobile/ref.png",
            video_info=info,
            continue_motion="minimax-mobile/job/tail_s0_a0_00001_.png [output]",
        ).build()

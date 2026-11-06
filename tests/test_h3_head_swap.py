import pytest

from minimax.h3_head_swap import HeadSwapWorkflow


def test_guide_and_reference_use_separate_paths():
    graph = HeadSwapWorkflow("guide.mp4", "person.png", "head_swap: test").build()
    ref = graph["104"]["inputs"]
    assert ref["ref_images.ref_image_0"] == ["30", 0]
    assert not any(key.startswith("ref_videos") for key in ref)
    guide = graph["32"]["inputs"]
    assert guide["image"] == ["31", 0]
    assert guide["frame_idx"] == 0
    assert guide["latent"] == ["104", 1]
    assert guide["audio"] == ["35", 0]
    assert graph["35"]["inputs"]["duration"] == 56 / 24
    assert graph["16"]["inputs"]["conditioning"] == ["32", 0]
    assert graph["91"]["inputs"]["audio"] == ["31", 1]
    assert graph["9"]["inputs"]["steps"] == 8
    assert graph["17"]["inputs"]["sampler_name"] == "euler"
    assert graph["14"]["inputs"]["latent_image"] == ["104", 1]
    assert "23" not in graph  # 不解码生成音轨，保留原音轨。


@pytest.mark.parametrize(("seconds", "frames"), [(2, 56), (5, 124)])
def test_aligned_frame_counts(seconds, frames):
    graph = HeadSwapWorkflow("guide.mp4", "ref.png", "head_swap: test", seconds=seconds).build()
    assert graph["104"]["inputs"]["length"] == frames


@pytest.mark.parametrize(
    "changes", [{"width": 1025}, {"seconds": 0}, {"seconds": float("nan")}, {"steps": 0}]
)
def test_invalid_inputs(changes):
    with pytest.raises(ValueError):
        HeadSwapWorkflow("guide.mp4", "ref.png", "head_swap: test", **changes).build()


def test_source_workflow_builds_real_i2v():
    graph = HeadSwapWorkflow("guide.mp4", "ref.png", "head_swap: test").source(
        "base.png", "A man turns his head slightly."
    )
    assert graph["104"]["class_type"] == "MiniMaxH3ImageToVideo"
    assert graph["104"]["inputs"]["first_frame"] == ["30", 0]
    assert graph["6"]["inputs"]["unet_name"] == "minimax_h3_fl2va_pruned_int8_convrot.safetensors"
    assert "40" not in graph
    assert graph["9"]["inputs"]["steps"] == 20

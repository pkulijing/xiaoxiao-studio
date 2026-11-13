import pytest

from minimax.h3_talking_workflow import H3TalkingWorkflow


def test_audio_drives_sampling_and_source_audio_is_saved():
    graph = H3TalkingWorkflow(image="face.png", audio="voice.wav", seconds=3.9).build()
    assert graph["104"]["inputs"]["length"] == 107
    assert graph["104"]["inputs"]["first_frame"] == ["30", 0]
    assert "last_frame" not in graph["104"]["inputs"]
    assert graph["32"]["inputs"]["audio"] == ["31", 0]
    assert graph["16"]["inputs"]["conditioning"] == ["32", 0]
    assert graph["36"]["inputs"]["video_latent"] == ["104", 1]
    assert graph["36"]["inputs"]["audio_latent"] == ["35", 0]
    assert graph["35"]["inputs"]["samples"] == ["33", 0]
    assert graph["34"]["inputs"]["value"] == 0
    assert graph["14"]["inputs"]["latent_image"] == ["36", 0]
    assert graph["91"]["inputs"]["audio"] == ["31", 0]
    assert not any(n["class_type"] == "VAEDecodeAudio" for n in graph.values())
    for node in graph.values():
        for value in node["inputs"].values():
            if isinstance(value, list):
                assert value[0] in graph


@pytest.mark.parametrize(
    "kwargs",
    [
        {"seconds": 0},
        {"seconds": float("nan")},
        {"seconds": 20.01},
        {"width": 511},
        {"height": 0},
        {"steps": 0},
        {"steps": 1.5},
        {"fps": 25},
        {"image": ""},
        {"audio": ""},
    ],
)
def test_reject_invalid_experiment_parameters(kwargs):
    params = {"image": "face.png", "audio": "voice.wav", "seconds": 3.9}
    params.update(kwargs)
    with pytest.raises(ValueError):
        H3TalkingWorkflow(**params).build()


@pytest.mark.parametrize("seconds,frames", [(15.6, 379), (20, 481)])
def test_extended_audio_uses_full_aligned_video_length(seconds, frames):
    graph = H3TalkingWorkflow(image="face.png", audio="voice.wav", seconds=seconds).build()
    assert graph["104"]["inputs"]["length"] == frames

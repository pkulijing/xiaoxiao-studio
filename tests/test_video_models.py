from pathlib import Path

import pytest

from minimax.mobile_app import JobRequest
from minimax.mobile_workflows import MobileWorkflows
from minimax.video_models import VIDEO_MODELS, execution_metrics, video_capabilities, video_options

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("model", ["flash_int8", "flash_q8", "flash_q4"])
@pytest.mark.parametrize("steps", [4, 6, 8])
def test_flash_i2v_graph(model, steps):
    graph = MobileWorkflows(ROOT).build(
        "i2v",
        prompt="turn and clap",
        target="portrait.png",
        target_size=(1024, 576),
        video_model=model,
        video_steps=steps,
        seconds=5,
        prefix="mobile/experiment",
    )
    assert graph["6"] == {
        "class_type": "HyperFlowLoader",
        "inputs": {"unet_name": VIDEO_MODELS[model]["filename"]},
    }
    assert graph["9"] == {
        "class_type": "HyperFlowSigmas",
        "inputs": {"model": ["6", 0], "steps": steps},
    }
    assert graph["17"]["inputs"]["sampler_name"] == "euler"
    assert graph["16"]["class_type"] == "BasicGuider"
    assert graph["104"]["inputs"]["length"] == 124
    assert graph["104"]["inputs"]["first_frame"] == ["resize", 0]
    assert graph["13"]["inputs"]["clip_name"] == "qwen3vl_32b_minimax_h3_int8_convrot.safetensors"
    assert graph["trim_frames"]["inputs"]["length"] == 120
    assert graph["91"]["inputs"]["audio"] == ["trim_audio", 0]


@pytest.mark.parametrize(
    "values",
    [
        {"video_model": "unknown"},
        {"video_model": []},
        {"video_model": "flash_int8", "video_steps": True},
        {"video_model": "flash_q4", "video_steps": 5},
        {"video_model": "flash_q8", "seconds": 4},
        {"video_model": "h3", "video_steps": 6},
    ],
)
def test_invalid_video_options(values):
    with pytest.raises(ValueError):
        video_options("i2v", **values)


def test_options_preserve_baseline_and_do_not_leak_to_other_workflows():
    assert video_options("i2v") == ("h3", 20)
    assert video_options("i2v", video_model="flash_int8") == ("flash_int8", 6)
    with pytest.raises(ValueError):
        video_options("lip_sync", video_model="flash_int8")
    graph = MobileWorkflows(ROOT).build(
        "i2v", prompt="move", target="a.png", target_size=(1024, 576), seconds=2, prefix="x"
    )
    assert graph["6"]["class_type"] == "UNETLoader"
    assert graph["9"]["inputs"]["steps"] == 20
    assert graph["17"]["inputs"]["sampler_name"] == "res_multistep"


def test_request_keeps_flash_options_and_strict_steps():
    request = JobRequest(id="x", workflow="i2v", video_model="flash_q8", video_steps=8)
    assert request.model_dump()["video_model"] == "flash_q8"
    assert request.model_dump()["video_steps"] == 8
    with pytest.raises(ValueError):
        JobRequest(id="x", workflow="i2v", video_steps=True)


def test_capabilities_require_nodes_weights_and_gguf_backend():
    names = [spec["filename"] for spec in VIDEO_MODELS.values()]
    info = {
        "HyperFlowLoader": {"input": {"required": {"unet_name": [names]}}},
        "HyperFlowSigmas": {},
    }
    rows = {row["id"]: row for row in video_capabilities(info)["models"]}
    assert rows["flash_int8"]["available"]
    assert not rows["flash_q8"]["available"]
    info["UnetLoaderGGUF"] = {}
    assert all(
        row["available"]
        for row in video_capabilities(info)["models"]
        if row["id"].startswith("flash_")
    )
    missing = {row["id"]: row for row in video_capabilities({})["models"]}
    assert not missing["flash_int8"]["available"]
    assert missing["flash_int8"]["reason"]


def test_execution_metrics_use_backend_clock_and_flag_cached_sampling():
    record = {
        "status": {
            "messages": [
                ["execution_start", {"timestamp": 1000}],
                ["execution_cached", {"nodes": ["14"]}],
                ["execution_success", {"timestamp": 3500}],
            ]
        }
    }
    assert execution_metrics(record) == {
        "video_execution_seconds": 2.5,
        "video_sampling_cached": True,
    }
    assert execution_metrics({}) == {}
    record["status"]["messages"][-1][1]["timestamp"] = 0
    assert execution_metrics(record) == {"video_sampling_cached": True}

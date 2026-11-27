from uuid import uuid4

import pytest

from minimax.h3_workflow import H3TextToVideo
from minimax.mobile_app import JobRequest
from minimax.mobile_service import MobileService
from minimax.mobile_workflows import MobileWorkflows
from minimax.video_models import video_capabilities, video_options
from tests.test_long_video import complete_stage
from tests.test_long_video import long_video as long_video
from tests.test_mobile_service import image_bytes
from tests.test_mobile_service import setup as setup

MODEL = "sulphur3_int8"
FILENAME = "sulphur3-int8-convrot.safetensors"


def ready_info():
    info = {
        name: {}
        for name in (
            "UNETLoader",
            "CLIPLoader",
            "VAELoader",
            "MiniMaxH3ImageToVideo",
            "MiniMaxH3AddGuide",
            "RandomNoise",
            "KSamplerSelect",
            "BasicScheduler",
            "BasicGuider",
            "SamplerCustomAdvanced",
            "VAEDecode",
            "VAEDecodeAudio",
            "CreateVideo",
            "SaveVideo",
            "LoadImage",
            "ImageScale",
            "ImageFromBatch",
            "TrimAudioDuration",
            "SaveImage",
        )
    }
    for node, field, names in (
        ("UNETLoader", "unet_name", [FILENAME]),
        ("CLIPLoader", "clip_name", [H3TextToVideo.clip_name]),
        ("VAELoader", "vae_name", [H3TextToVideo.video_vae, H3TextToVideo.audio_vae]),
    ):
        info[node] = {"input": {"required": {field: [names]}}}
    return info


def expose_model(fake, monkeypatch):
    original = fake.request
    monkeypatch.setattr(
        fake,
        "request",
        lambda method, path, payload=None: (
            ready_info() if path == "/object_info" else original(method, path, payload)
        ),
    )


@pytest.mark.parametrize("seconds", [2, 5, 8])
def test_sulphur_uses_regular_h3_graph(setup, seconds):
    config, _, _ = setup
    graph = MobileWorkflows(config.repo_root).build(
        "i2v",
        prompt="clap",
        target="portrait.png",
        target_size=(1024, 576),
        video_model=MODEL,
        seconds=seconds,
        prefix="test",
    )
    assert graph["6"] == {
        "class_type": "UNETLoader",
        "inputs": {
            "unet_name": FILENAME,
            "weight_dtype": "default",
        },
    }
    assert graph["9"]["class_type"] == "BasicScheduler"
    assert graph["9"]["inputs"]["steps"] == 20
    assert graph["9"]["inputs"]["scheduler"] == "simple"
    assert graph["17"]["inputs"]["sampler_name"] == "res_multistep"
    assert graph["trim_frames"]["inputs"]["length"] == seconds * 24
    assert video_options("i2v", video_model=MODEL, seconds=seconds) == (MODEL, 20)


@pytest.mark.parametrize(
    "values", [{"seconds": 1}, {"seconds": 10}, {"seconds": True}, {"video_steps": 6}]
)
def test_sulphur_rejects_invalid_i2v(values):
    with pytest.raises(ValueError):
        video_options("i2v", video_model=MODEL, **values)


def test_sulphur_contract_is_limited_to_video_workflows():
    assert video_options("long_video", video_model=MODEL) == (MODEL, 20)
    with pytest.raises(ValueError):
        video_options("long_video", video_model="flash_int8")
    with pytest.raises(ValueError):
        video_options("lip_sync", video_model=MODEL)
    request = JobRequest(id="x", workflow="long_video", video_model=MODEL)
    assert request.model_dump()["video_model"] == MODEL


def test_sulphur_capabilities_use_native_h3_nodes_and_companions():
    info = ready_info()

    def row():
        return next(item for item in video_capabilities(info)["models"] if item["id"] == MODEL)

    assert row()["available"]
    info["VAELoader"]["input"]["required"]["vae_name"] = [[H3TextToVideo.video_vae]]
    assert not row()["available"]
    info = ready_info()
    del info["BasicScheduler"]
    assert not row()["available"]
    info = ready_info()
    info["UNETLoader"]["input"]["required"]["unet_name"] = [[FILENAME + ".part"]]
    assert not row()["available"]


def test_sulphur_submit_keeps_model_and_refuses_missing_backend(setup, monkeypatch):
    config, fake, service = setup
    expose_model(fake, monkeypatch)
    picture = service.upload(image_bytes((1024, 576)), "test.png")
    payload = {
        "id": str(uuid4()),
        "workflow": "i2v",
        "prompt": "clap",
        "target_id": picture["id"],
        "video_model": MODEL,
    }
    job = service.submit(payload)
    assert (job["video_model"], job["video_steps"]) == (MODEL, 20)
    restored = MobileService(config, fake)
    assert restored.get_job(job["id"])["video_model"] == MODEL
    restored.close()
    monkeypatch.setattr(fake, "request", lambda *args, **kwargs: {})
    assert service.submit(payload)["id"] == job["id"]
    monkeypatch.setattr(
        service, "prepare_gpu_task", lambda *args: pytest.fail("should not prepare GPU")
    )
    with pytest.raises(ValueError):
        service.submit({**payload, "id": str(uuid4())})


@pytest.mark.parametrize("seconds", [5, 10])
@pytest.mark.parametrize("continuity", ["tail", "reference"])
def test_sulphur_long_video_keeps_model_across_stages_and_redo(
    long_video, monkeypatch, seconds, continuity
):
    config, fake, service, payload = long_video
    expose_model(fake, monkeypatch)
    monkeypatch.setattr(
        "minimax.long_video.MediaProbe.video", lambda *args, **kw: (512, 512, seconds)
    )
    payload.update(video_model=MODEL, continuity=continuity)
    payload["segments"] = [
        {"prompt": "turn", "seconds": seconds},
        {"prompt": "look back", "seconds": seconds},
    ]
    job = service.submit(payload)
    assert (job["video_model"], job["video_steps"]) == (MODEL, 20)
    assert fake.sent[-1]["prompt"]["6"]["inputs"]["unet_name"] == FILENAME
    assert fake.sent[-1]["prompt"]["trim_frames"]["inputs"]["length"] == seconds * 24
    restored = MobileService(config, fake)
    assert restored.get_job(job["id"])["video_model"] == MODEL
    restored.close()
    service.long_video.action(job["id"], "stop")
    complete_stage(fake, service, job, 0)
    assert service.get_job(job["id"])["status"] == "failed"
    service.long_video.action(job["id"], "resume")
    assert fake.sent[-1]["prompt"]["6"]["inputs"]["unet_name"] == FILENAME
    if continuity == "tail":
        assert fake.sent[-1]["prompt"]["load"]["inputs"]["image"].endswith(" [output]")
    else:
        assert "anchor_end" in fake.sent[-1]["prompt"]
    backend = service.get_job(job["id"])["segments"][1]["backend_id"]
    fake.records[backend] = {"status": {"status_str": "error"}}
    fake.queue = {"queue_running": [], "queue_pending": []}
    service.refresh()
    original = fake.request
    monkeypatch.setattr(
        fake,
        "request",
        lambda method, path, payload=None: (
            {} if path == "/object_info" else original(method, path, payload)
        ),
    )
    with pytest.raises(ValueError):
        service.long_video.action(job["id"], "redo", 1)
    expose_model(fake, monkeypatch)
    service.long_video.action(job["id"], "redo", 1)
    assert fake.sent[-1]["prompt"]["6"]["inputs"]["unet_name"] == FILENAME

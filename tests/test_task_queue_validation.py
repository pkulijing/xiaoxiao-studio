"""等待任务在占用 GPU 前完成参数与素材校验。"""

from types import SimpleNamespace

import pytest

from minimax.task_queue_validation import TaskQueueValidation
from tests.test_mobile_service import image_bytes, job_payload
from tests.test_mobile_service import setup as setup


def validator(service, monkeypatch):
    monkeypatch.setattr(service.gpu, "prepare", lambda *_: pytest.fail("校验不能准备 GPU"))
    return TaskQueueValidation(service)


def test_valid_payload_is_copied_and_seed_is_stable(setup, monkeypatch):
    _, fake, service = setup
    payload = job_payload(prompt="  狐狸  ")
    check = validator(service, monkeypatch)
    normalized, protected = check.validate(payload)
    assert normalized["prompt"] == "狐狸"
    assert 0 <= normalized["seed"] < 2**32
    assert "seed" not in payload
    assert check.validate(normalized)[0] == normalized
    assert protected == []
    assert fake.sent == []


@pytest.mark.parametrize(
    "options",
    [
        {"prompt": "  "},
        {"fast": "yes"},
        {"video_model": "flash_int8"},
        {"seed": True},
        {"edit_model": "missing"},
        {"self_correction": "yes"},
    ],
)
def test_invalid_options_rejected_before_gpu(setup, monkeypatch, options):
    _, _, service = setup
    with pytest.raises(ValueError):
        validator(service, monkeypatch).validate(job_payload(**options))


def test_image_roles_are_checked_and_protected(setup, monkeypatch):
    _, _, service = setup
    image = service.upload(image_bytes(), "input.png")
    check = validator(service, monkeypatch)
    payload, protected = check.validate(job_payload(workflow="i2v", target_id=image["id"]))
    assert protected == [image["id"]]
    assert payload["video_steps"] == 20
    with pytest.raises(ValueError, match="原片"):
        check.validate(
            job_payload(workflow="video_head_swap", target_id=image["id"], reference_id=image["id"])
        )


def test_corrupt_image_is_rejected(setup, monkeypatch):
    _, _, service = setup
    image = service.upload(image_bytes(), "input.png")
    service.file_path(image["id"]).write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="图片"):
        validator(service, monkeypatch).validate(job_payload(workflow="i2v", target_id=image["id"]))


def audio_file(service):
    row = service._register("input", "voice.wav", 0, 0, "audio/wav", 1, 24000, 1)
    service._path({"kind": "input", "path": "voice.wav"}).write_bytes(b"fixture")
    return row["id"]


def test_audio_duration_checked_before_queuing(setup, monkeypatch):
    _, _, service = setup
    audio = audio_file(service)
    monkeypatch.setattr(
        "minimax.audio_media.AudioMedia.inspect", lambda *a, **k: SimpleNamespace(duration=0.2)
    )
    with pytest.raises(ValueError, match="0.5"):
        validator(service, monkeypatch).validate(
            job_payload(workflow="voice_convert", target_id=audio, reference_id=audio)
        )


def test_tts_transcript_is_saved_once(setup, monkeypatch):
    _, _, service = setup
    audio = audio_file(service)
    monkeypatch.setattr(
        "minimax.audio_media.AudioMedia.inspect", lambda *a, **k: SimpleNamespace(duration=1)
    )
    calls = []
    monkeypatch.setattr(
        service, "transcript", lambda identifier: calls.append(identifier) or {"text": "参考台词"}
    )
    check = validator(service, monkeypatch)
    normalized, protected = check.validate(job_payload(workflow="tts", reference_id=audio))
    assert normalized["reference_text"] == "参考台词"
    assert protected == [audio]
    check.validate(normalized)
    assert calls == [audio]


@pytest.mark.parametrize("workflow", ["voice_chat", "avatar_chat", "live_avatar"])
def test_continuous_sessions_are_not_finite_tasks(setup, monkeypatch, workflow):
    _, _, service = setup
    with pytest.raises(ValueError):
        validator(service, monkeypatch).validate(job_payload(workflow=workflow))


def test_lip_sync_validates_without_creating_runner(setup, monkeypatch):
    _, _, service = setup
    picture = service.upload(image_bytes((512, 512)), "portrait.png")
    audio = audio_file(service)
    monkeypatch.setattr(service.lip_sync, "require_model", lambda _: None)
    monkeypatch.setattr(
        "minimax.audio_media.AudioMedia.inspect", lambda *a, **k: SimpleNamespace(duration=3)
    )
    _, protected = validator(service, monkeypatch).validate(
        job_payload(workflow="lip_sync", target_id=picture["id"], reference_id=audio)
    )
    assert protected == [picture["id"], audio]
    assert service.lip_sync._runner is None


@pytest.mark.parametrize(
    "workflow", ["moss", "h3_image", "z_image", "sensenova", "qwen", "i2i", "i2v"]
)
def test_image_workflow_graphs_are_validated(setup, monkeypatch, workflow):
    _, _, service = setup
    picture = service.upload(image_bytes((512, 512)), "portrait.png")
    normalized, protected = validator(service, monkeypatch).validate(
        job_payload(
            workflow=workflow,
            target_id=picture["id"],
            reference_id=picture["id"],
            seed=42,
        )
    )
    assert normalized["seed"] == 42
    assert protected == ([picture["id"]] if workflow in {"qwen", "i2i", "i2v"} else [])


def test_long_video_normalizes_segments_and_validates_readiness(setup, monkeypatch):
    _, fake, service = setup
    picture = service.upload(image_bytes((512, 512)), "portrait.png")
    models = []
    monkeypatch.setattr(service.lip_sync, "require_model", models.append)
    normalized, protected = validator(service, monkeypatch).validate(
        job_payload(
            workflow="long_video",
            target_id=picture["id"],
            segments=[{"prompt": "  转身  ", "seconds": 10}, {"prompt": " 微笑 ", "seconds": 5}],
        )
    )
    assert normalized["segments"] == [
        {"prompt": "转身", "seconds": 10},
        {"prompt": "微笑", "seconds": 5},
    ]
    assert normalized["continuity"] == "tail"
    assert protected == [picture["id"]]
    assert models == ["h3"]
    assert fake.sent == []


def test_long_head_swap_only_inspects_source(setup, monkeypatch):
    from minimax.head_swap_media import VideoInfo

    _, fake, service = setup
    picture = service.upload(image_bytes(), "portrait.png")
    video = service._register("input", "source.mp4", 1920, 1080, "video/mp4", 12)
    service._path({"kind": "input", "path": "source.mp4"}).write_bytes(b"fixture")
    monkeypatch.setattr(
        "minimax.segmented_head_swap_media.SegmentedHeadSwapMedia.inspect",
        lambda _: VideoInfo(1920, 1080, 12, True, 288, 294),
    )
    monkeypatch.setattr(
        "minimax.segmented_head_swap_media.SegmentedHeadSwapMedia.prepare",
        lambda *a: pytest.fail("入队不能转换视频"),
    )
    _, protected = validator(service, monkeypatch).validate(
        job_payload(
            workflow="video_head_swap",
            target_id=video["id"],
            reference_id=picture["id"],
        )
    )
    assert set(protected) == {video["id"], picture["id"]}
    assert fake.sent == []


def test_music_normalizes_options_and_requires_selected_model(setup, monkeypatch):
    _, fake, service = setup
    monkeypatch.setattr(
        service,
        "music_capabilities",
        lambda: {
            "models": [
                {"id": "heartmula3", "available": True},
                {"id": "yue2", "available": False, "reason": "未安装"},
            ]
        },
    )
    check = validator(service, monkeypatch)
    normalized, protected = check.validate(job_payload(workflow="music", music_mode="instrumental"))
    assert normalized["music_engine"] == "heartmula3"
    assert normalized["music_seconds"] == 60
    assert protected == []
    with pytest.raises(ValueError, match="未安装"):
        check.validate(
            job_payload(workflow="music", music_mode="instrumental", music_engine="yue2")
        )
    assert fake.sent == []


@pytest.mark.parametrize("duration", [0.2, 20.1])
def test_h3_lip_sync_audio_bounds(setup, monkeypatch, duration):
    _, _, service = setup
    picture = service.upload(image_bytes((512, 512)), "portrait.png")
    audio = audio_file(service)
    monkeypatch.setattr(
        "minimax.audio_media.AudioMedia.inspect", lambda *a, **k: SimpleNamespace(duration=duration)
    )
    with pytest.raises(ValueError, match="语音"):
        validator(service, monkeypatch).validate(
            job_payload(
                workflow="lip_sync",
                lip_sync_model="h3",
                target_id=picture["id"],
                reference_id=audio,
            )
        )


def test_h3_lip_sync_build_does_not_create_runner(setup, monkeypatch):
    _, fake, service = setup
    picture = service.upload(image_bytes((512, 512)), "portrait.png")
    audio = audio_file(service)
    monkeypatch.setattr(service.lip_sync, "require_model", lambda _: None)
    monkeypatch.setattr(
        "minimax.audio_media.AudioMedia.inspect", lambda *a, **k: SimpleNamespace(duration=3)
    )
    validator(service, monkeypatch).validate(
        job_payload(
            workflow="lip_sync", lip_sync_model="h3", target_id=picture["id"], reference_id=audio
        )
    )
    assert service.lip_sync._runner is None
    assert fake.sent == []

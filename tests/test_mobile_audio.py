"""音频资产、ComfyUI 任务和下载的集成契约。"""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from tests.test_mobile_service import image_bytes, job_payload
from tests.test_mobile_service import setup as setup


@pytest.fixture
def audio(monkeypatch):
    from minimax.audio_media import AudioMedia

    info = SimpleNamespace(duration=2.0, sample_rate=24000, channels=1)

    def normalize(source, destination):
        if source.read_bytes() == b"broken":
            raise ValueError("音频无法解码")
        destination.write_bytes(b"normalized-wav")
        return info

    def inspect(path, **kwargs):
        if path.read_bytes() == b"broken":
            raise ValueError("音频无法解码")
        return info

    monkeypatch.setattr(AudioMedia, "normalize", normalize)
    monkeypatch.setattr(AudioMedia, "inspect", inspect)
    monkeypatch.setattr(AudioMedia, "validate_output", inspect)
    return info


def test_audio_upload_normalize_reuse_and_filter(setup, audio):
    _, _, service = setup
    for suffix in ("wav", "mp3", "flac"):
        item = service.upload(b"audio", "recording." + suffix)
        assert item["media_type"] == "audio/wav"
        assert item["duration"] == 2
        assert item["sample_rate"] == 24000
        assert item["channels"] == 1
        assert service.file_path(item["id"]).read_bytes() == b"normalized-wav"
        assert service.reuse(item["id"], media_type="audio") == item
    assert service.assets_page(media_type="audio")["total"] == 3
    with pytest.raises(ValueError):
        service.reuse(item["id"])
    before = service.assets_page()["total"]
    with pytest.raises(ValueError, match="解码"):
        service.upload(b"broken", "bad.wav")
    assert service.assets_page()["total"] == before


@pytest.mark.parametrize("short_role", ["target_id", "reference_id"])
def test_conversion_rejects_below_worker_minimum_before_queue(
    setup, audio, monkeypatch, short_role
):
    from minimax.audio_media import AudioMedia

    _, _, service = setup
    ids = {
        key: service.upload(b"audio", key + ".wav")["id"] for key in ("target_id", "reference_id")
    }
    short_path = service.file_path(ids[short_role])
    monkeypatch.setattr(
        AudioMedia,
        "inspect",
        lambda path, **kwargs: SimpleNamespace(duration=0.4 if path == short_path else 2.0),
    )
    with pytest.raises(ValueError, match="0.5"):
        service.submit(job_payload(workflow="voice_convert", audio_model="meanvc2", **ids))


def test_audio_job_lifecycle_and_output_reuse(setup, audio, monkeypatch):
    config, fake, service = setup
    calls = []

    def build(workflow, **kwargs):
        calls.append((workflow, kwargs))
        return {"save": {"class_type": "SaveAudio", "inputs": {}}}

    monkeypatch.setattr(service.workflows, "build", build)
    source = service.upload(b"audio", "source.wav")
    reference = service.upload(b"audio", "reference.mp3")
    payload = job_payload(
        workflow="voice_convert",
        target_id=source["id"],
        reference_id=reference["id"],
        audio_model="meanvc2",
        conversion_mode="preserve",
    )
    job = service.submit(payload)
    assert calls[-1][1]["audio_model"] == "meanvc2"
    assert job["target_id"] == source["id"]
    assert job["reference_id"] == reference["id"]
    assert job["conversion_mode"] == "preserve"
    assert service.submit(payload)["id"] == job["id"]
    assert not service.delete_assets([source["id"]])["results"][0]["deleted"]
    directory = config.comfy_dir / "output/minimax-mobile" / job["id"]
    directory.mkdir()
    (directory / "result_00001_.flac").write_bytes(b"output-audio")
    fake.records[job["id"]] = {
        "status": {"completed": True},
        "outputs": {
            "save": {
                "audio": [
                    {
                        "type": "output",
                        "subfolder": f"minimax-mobile/{job['id']}",
                        "filename": "result_00001_.flac",
                    }
                ]
            }
        },
    }
    fake.queue["queue_pending"] = []
    service.refresh()
    done = service.get_job(job["id"])
    assert done["status"] == "completed", done
    output = done["outputs"][0]
    assert output["media_type"] == "audio/flac"
    assert output["sample_rate"] == 24000
    assert service.reuse(output["id"], media_type="audio") == output
    next_job = service.submit({**payload, "id": job_payload()["id"], "target_id": output["id"]})
    assert calls[-1][1]["target"].endswith(" [output]")
    assert not service.delete_assets([output["id"]])["results"][0]["deleted"]
    next_job["status"] = "failed"
    service._save(next_job)
    assert service.delete_assets([output["id"]])["results"][0]["deleted"]


def test_audio_inputs_reject_images_and_require_references(setup, audio, monkeypatch):
    _, _, service = setup
    photo = service.upload(image_bytes(), "photo.png")
    with pytest.raises(ValueError, match="音频"):
        service.submit(
            job_payload(workflow="voice_convert", target_id=photo["id"], reference_id=photo["id"])
        )
    with pytest.raises(ValueError, match="音频"):
        service.submit(job_payload(workflow="voice_convert"))


def test_audio_api_download_range_and_parameter_persistence(setup, audio, monkeypatch):
    config, fake, _ = setup
    with TestClient(create_app(config, fake, poll=False)) as client:
        csrf = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        headers = {"X-CSRF-Token": csrf}
        reply = client.post(
            "/api/jobs",
            headers=headers,
            json=job_payload(
                workflow="tts",
                audio_model="breeze2",
                language="English",
                voice="",
                instruct="calm",
                reference_text="hello",
                conversion_mode="preserve",
            ),
        )
        assert reply.status_code == 200, reply.text
        assert fake.sent[-1]["prompt"]["audio"]["class_type"] == "MinimaxSpeech"
        assert reply.json()["audio_model"] == "breeze2"
        assert reply.json()["language"] == "English"
        assert reply.json()["voice"] == ""
        assert reply.json()["instruct"] == "calm"
        assert reply.json()["reference_text"] == "hello"
        item = client.post(
            "/api/files", files={"file": ("a.mp3", b"audio")}, headers=headers
        ).json()
        url = "/api/files/" + item["id"]
        assert client.get(url).headers["content-type"] == "audio/wav"
        assert client.get(url, headers={"Range": "bytes=0-3"}).content == b"norm"
        assert "attachment" in client.get(url + "?download=true").headers["content-disposition"]
        assert (
            client.post(url + "/reuse?media_type=audio", headers=headers).json()["id"] == item["id"]
        )
        assert client.get("/api/assets?media_type=audio").json()["total"] == 1


def test_corrupt_audio_output_fails_but_remains_cleanable(setup, audio, monkeypatch):
    config, fake, service = setup
    monkeypatch.setattr(service.workflows, "build", lambda workflow, **kw: {})
    job = service.submit(job_payload(workflow="tts"))
    directory = config.comfy_dir / "output/minimax-mobile" / job["id"]
    directory.mkdir()
    (directory / "result_00001_.wav").write_bytes(b"broken")
    fake.records[job["id"]] = {"status": {"completed": True}, "outputs": {}}
    fake.queue["queue_pending"] = []
    service.refresh()
    done = service.get_job(job["id"])
    assert done["status"] == "failed"
    assert "解码" in done["error"]
    assert done["outputs"]
    assert service.delete_job_files(job["id"])["deleted"]


def test_audio_output_path_traversal_rejected(setup, audio, monkeypatch):
    _, fake, service = setup
    monkeypatch.setattr(service.workflows, "build", lambda workflow, **kw: {})
    job = service.submit(job_payload(workflow="tts"))
    fake.records[job["id"]] = {
        "status": {"completed": True},
        "outputs": {
            "save": {
                "audio": [
                    {
                        "type": "output",
                        "subfolder": f"minimax-mobile/{job['id']}",
                        "filename": "../other.wav",
                    }
                ]
            }
        },
    }
    fake.queue["queue_pending"] = []
    service.refresh()
    done = service.get_job(job["id"])
    assert done["status"] == "failed"
    assert not done["outputs"]


def test_audio_models_api_is_authenticated_and_lists_capabilities(setup):
    config, fake, _ = setup
    with TestClient(create_app(config, fake, poll=False)) as client:
        assert client.get("/api/audio/models").status_code == 401
        client.post("/api/login", json={"password": "test-password"})
        models = client.get("/api/audio/models").json()["models"]
        assert {item["id"] for item in models} == {
            "ming3",
            "breeze2",
            "voxcpm2",
            "morpheus",
            "meanvc2",
        }
        assert all(isinstance(item["available"], bool) for item in models)
        assert all("capabilities" in item for item in models)


def test_voice_convert_default_model_and_original_paths(setup, audio):
    _, fake, service = setup
    source = service.upload(b"audio", "source.wav")
    reference = service.upload(b"audio", "reference.wav")
    job = service.submit(
        job_payload(workflow="voice_convert", target_id=source["id"], reference_id=reference["id"])
    )
    assert job["audio_model"] == "meanvc2"
    graph = fake.sent[-1]["prompt"]
    assert graph["audio"]["inputs"]["audio_model"] == "meanvc2"
    assert (
        graph["source"]["inputs"]["audio"]
        == "minimax-mobile/" + service.file_path(source["id"]).name
    )
    assert (
        graph["reference"]["inputs"]["audio"]
        == "minimax-mobile/" + service.file_path(reference["id"]).name
    )


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("Obama-reference.wav", "Obama-reference.wav"),
        ("../references/Trump.mp3", "Trump.mp3"),
        (r"C:\recordings\Michelle.flac", "Michelle.flac"),
        ("bad\n\x00name.wav", "badname.wav"),
    ],
)
def test_audio_original_display_name_is_safe_and_independent_of_uuid_path(
    setup, audio, filename, expected
):
    _, _, service = setup
    item = service.upload(b"audio", filename)
    assert item["name"] == expected
    path = service.file_path(item["id"])
    assert path.suffix == ".wav"
    assert path.name != expected
    assert "/" not in item["name"] and "\\" not in item["name"]
    assert service.assets_page(media_type="audio", query=expected)["assets"][0]["id"] == item["id"]
    assert service.reuse(item["id"], media_type="audio")["name"] == expected


def test_legacy_audio_keeps_existing_display_name(setup, audio):
    _, _, service = setup
    item = service._register("input", "legacy.wav", 0, 0, "audio/wav")
    assert item["name"] == "legacy.wav"


def test_audio_registration_accepts_long_tts_limit(setup, audio, monkeypatch):
    from minimax.audio_media import AudioMedia

    config, fake, service = setup
    monkeypatch.setattr(service.workflows, "build", lambda workflow, **kw: {})
    job = service.submit(job_payload(workflow="tts"))
    directory = config.comfy_dir / "output/minimax-mobile" / job["id"]
    directory.mkdir()
    (directory / "result_00001_.wav").write_bytes(b"fixture")
    observed = []

    def validate(path, **kwargs):
        observed.append(kwargs["max_duration"])
        return audio

    monkeypatch.setattr(AudioMedia, "validate_output", validate)
    fake.records[job["id"]] = {"status": {"completed": True}, "outputs": {}}
    fake.queue["queue_pending"] = []
    # Keep this contract test on the real registration/refresh path.
    service.refresh()
    assert service.get_job(job["id"])["status"] == "completed"
    assert observed == [3600.1]


def test_voxcpm2_reference_audio_skips_forced_transcription(setup, audio, monkeypatch):
    _, fake, service = setup
    ref = service.upload(b"audio", "ref.wav")
    monkeypatch.setattr(
        service,
        "transcript",
        lambda _id: pytest.fail("voxcpm2 should not force transcription"),
    )
    job = service.submit(
        job_payload(
            workflow="tts",
            audio_model="voxcpm2",
            prompt="你好世界",
            language="Auto",
            instruct="语气轻快",
            reference_id=ref["id"],
            reference_text="",
        )
    )
    assert job["audio_model"] == "voxcpm2"
    assert job["reference_text"] == ""
    assert fake.sent[-1]["prompt"]["audio"]["inputs"]["audio_model"] == "voxcpm2"

import json
import math
import struct
import wave

import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from minimax.music_comparison import MusicComparison
from tests.test_mobile_music import music as music
from tests.test_mobile_music import payload
from tests.test_mobile_service import setup as setup


def write_audio(path):
    samples = b"".join(
        struct.pack("<hh", value, value)
        for value in (round(4000 * math.sin(2 * math.pi * n / 48)) for n in range(4800))
    )
    with wave.open(str(path), "wb") as handle:
        handle.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
        handle.writeframes(samples * 300)


@pytest.fixture
def comparison(music):
    config, fake, service = music
    reference = service.roots["input"] / "reference.wav"
    write_audio(reference)
    registered = service._register("input", reference.name, 0, 0, "audio/wav", 30, 48000, 2)
    root = config.data_dir / "music-comparison"
    root.mkdir()
    case = {
        "id": "test-case",
        "prompt": "acoustic pop",
        "lyrics": "[Verse]\n晚风吹过街角",
        "music_seconds": 30,
        "seeds": [43, 44, 45],
        "reference_file": registered,
    }
    (root / "case.json").write_text(json.dumps(case))
    return config, fake, service, case


def complete(comparison):
    config, fake, service, case = comparison
    job = service.submit(payload(comparison_case=case["id"], seed=43))
    folder = service.roots["output"] / job["id"]
    folder.mkdir()
    write_audio(folder / "result_00001_.wav")
    fake.records[job["id"]] = {
        "status": {"completed": True},
        "outputs": {
            "save": {
                "audio": [
                    {
                        "type": "output",
                        "subfolder": f"minimax-mobile/{job['id']}",
                        "filename": "result_00001_.wav",
                    }
                ]
            }
        },
    }
    fake.queue["queue_pending"] = []
    service.refresh()
    assert service.get_job(job["id"])["status"] == "completed"
    return job["id"]


@pytest.mark.parametrize("origin", ["user", "development"])
def test_analysis_inherits_job_origin_instead_of_request_origin(comparison, origin):
    _, _, service, _ = comparison
    with service.origins.using(origin):
        identifier = complete(comparison)
    with service.origins.using("user"):
        metrics = MusicComparison(service).analyze(identifier)
    assert service.origins.job_origin(identifier) == origin
    for key in ("source_id", "matched_id", "spectrum_id"):
        row = service.db.execute("SELECT origin FROM files WHERE id=?", (metrics[key],)).fetchone()
        assert row["origin"] == origin


def test_same_input_checked_before_enqueue_and_reference_protected(comparison):
    _, fake, service, case = comparison
    for update in (
        {"prompt": "different"},
        {"seed": 99},
        {"music_seconds": 60},
        {"lyrics": "changed"},
    ):
        request = {**payload(comparison_case=case["id"], seed=43), **update}
        with pytest.raises(ValueError):
            service.submit(request)
    assert not fake.sent
    service.submit(payload(comparison_case=case["id"], seed=43))
    with pytest.raises(ValueError, match="引用"):
        service.delete_upload(case["reference_file"]["id"])


def test_deleted_reference_match_is_not_exposed_and_can_be_rebuilt(comparison, monkeypatch):
    import importlib.util
    from pathlib import Path
    from types import SimpleNamespace

    config, _, service, case = comparison
    source = service.roots["input"] / "matched-reference.wav"
    write_audio(source)
    case["reference_matched_file"] = service._register(
        "input", source.name, 0, 0, "audio/wav", 30, 48000, 2
    )
    case["reference_analysis"] = {"gain_db": -3}
    import hashlib

    case["source_audio_sha256"] = hashlib.sha256(
        service.file_path(case["reference_file"]["id"]).read_bytes()
    ).hexdigest()
    path = config.data_dir / "music-comparison/case.json"
    path.write_text(json.dumps(case))
    service.delete_upload(case["reference_matched_file"]["id"])
    assert "reference_matched_file" not in MusicComparison(service).status()["case"]
    script = Path(__file__).resolve().parents[1] / "scripts/prepare_music_comparison.py"
    spec = importlib.util.spec_from_file_location("prepare_case", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(
        module,
        "MobileLauncher",
        lambda *args: SimpleNamespace(configuration=lambda: (config, None, None)),
    )
    monkeypatch.setattr(module, "MobileService", lambda config: service)
    with monkeypatch.context() as patch:
        patch.setattr(service, "close", lambda: None)
        patch.setattr(
            "sys.argv",
            [
                str(script),
                "--data-dir",
                str(config.data_dir),
                "--html",
                "unused.html",
                "--match-reference",
            ],
        )
        module.main()
    fresh = json.loads(path.read_text())["reference_matched_file"]
    assert fresh["id"] != case["reference_matched_file"]["id"]
    assert service.file_path(fresh["id"]).is_file()


def test_comparison_api_auth_analysis_rating_recovery_and_deletion(comparison):
    config, fake, service, case = comparison
    identifier = complete(comparison)
    original = service.file_path(service.get_job(identifier)["outputs"][0]["id"]).read_bytes()
    with TestClient(create_app(config, fake, poll=False)) as client:
        assert client.get("/api/music/comparison").status_code == 401
        token = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        headers = {"X-CSRF-Token": token}
        assert client.get("/api/music/comparison").json()["case"]["id"] == case["id"]
        assert client.post(f"/api/music/comparison/{identifier}/analyze").status_code == 403
        response = client.post(f"/api/music/comparison/{identifier}/analyze", headers=headers)
        assert response.status_code == 200, response.text
        metrics = response.json()
        assert metrics["sample_rate"] == 48000
        assert metrics["integrated_lufs"] + metrics["gain_db"] <= -17.99
        assert client.get(f"/api/files/{metrics['matched_id']}").status_code == 200
        assert (
            client.get(f"/api/files/{metrics['spectrum_id']}").headers["content-type"]
            == "image/png"
        )
        assert (
            client.post(f"/api/music/comparison/{identifier}/analyze", headers=headers).json()
            == metrics
        )
        bad = client.put(
            f"/api/music/comparison/{identifier}/rating", headers=headers, json={"overall": True}
        )
        assert bad.status_code == 409
        scores = dict.fromkeys(("clarity", "bass", "treble", "separation", "overall"), 4)
        assert (
            client.put(
                f"/api/music/comparison/{identifier}/rating", headers=headers, json=scores
            ).status_code
            == 200
        )
        refreshed = client.get("/api/music/comparison").json()["jobs"][0]
        assert refreshed["music_rating"] == scores
        assert "graph" not in refreshed
        assert service.file_path(metrics["source_id"]).read_bytes() == original
        assert client.delete(f"/api/jobs/{identifier}", headers=headers).status_code == 200
        assert client.get(f"/api/files/{metrics['matched_id']}").status_code == 404
        assert client.get(f"/api/files/{metrics['spectrum_id']}").status_code == 404


def test_deleted_during_analysis_does_not_publish_derived_files(comparison, monkeypatch):
    import minimax.music_comparison as module

    _, _, service, _ = comparison
    identifier = complete(comparison)
    measure = module.measure

    def remove_source(snapshot):
        result = measure(snapshot)
        service.delete_jobs([identifier])
        return result

    monkeypatch.setattr(module, "measure", remove_source)
    with pytest.raises((KeyError, ValueError)):
        MusicComparison(service).analyze(identifier)
    folder = service.roots["output"] / identifier
    assert not list(folder.glob("matched-*.wav"))
    assert not list(folder.glob("spectrum-*.png"))
    assert not list(service.config.data_dir.glob("tmp*.wav"))


def test_optional_melody_keeps_saved_scores_and_legacy_requests(comparison):
    config, fake, service, _ = comparison
    identifier = complete(comparison)
    legacy = {"clarity": 2, "bass": 5, "treble": 3, "separation": 4, "overall": 5}
    with TestClient(create_app(config, fake, poll=False)) as client:
        csrf = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        headers = {"X-CSRF-Token": csrf}
        route = f"/api/music/comparison/{identifier}/rating"
        assert client.put(route, headers=headers, json=legacy).json() == legacy
        assert service.get_job(identifier)["music_rating"] == legacy
        enriched = {**legacy, "melody": 4}
        response = client.put(route, headers=headers, json=enriched)
        assert response.status_code == 200, response.text
        assert response.json() == enriched
        assert client.put(route, headers=headers, json=legacy).json() == enriched
        assert service.get_job(identifier)["music_rating"] == enriched
        for invalid in (0, 6, True, "3", 1.5):
            response = client.put(route, headers=headers, json={**legacy, "melody": invalid})
            assert response.status_code == 409
            assert service.get_job(identifier)["music_rating"] == enriched
        response = client.put(route, headers=headers, json={**legacy, "melody": None})
        assert response.status_code == 200
        assert response.json() == legacy
        refreshed = client.get("/api/music/comparison").json()["jobs"][0]
        assert refreshed["music_rating"] == legacy


def test_recheck_only_recovers_validated_output_after_backend_success(comparison):
    _, fake, service, _ = comparison
    identifier = complete(comparison)
    job = service.get_job(identifier)
    job.update(status="failed", error="生成结果无法读取：旧的格式约束")
    service._save(job)
    saved = MusicComparison(service).recover(identifier)
    assert saved["status"] == "completed"
    assert saved["music_validation_history"] == ["生成结果无法读取：旧的格式约束"]
    assert len(fake.sent) == 1
    job = service.get_job(identifier)
    job.update(status="failed", error="生成结果无法读取：旧的格式约束")
    service._save(job)
    fake.records[identifier]["status"]["completed"] = False
    with pytest.raises(ValueError):
        MusicComparison(service).recover(identifier)

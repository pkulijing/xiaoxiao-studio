"""结果命名的持久化、历史补齐、下载与后台生命周期契约。"""

import json
import threading
from pathlib import Path
from urllib.parse import unquote
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from minimax.mobile_service import MobileConfig, MobileService
from minimax.result_names import ResultNames


class TitleSource:
    available = True

    def __init__(self):
        self.calls = []
        self.title = "雨夜街景"

    def result_title(self, prompt, *, check=lambda: None):
        check()
        self.calls.append(prompt)
        if isinstance(self.title, Exception):
            raise self.title
        return self.title


@pytest.fixture
def naming(tmp_path, monkeypatch):
    source = TitleSource()
    monkeypatch.setattr("minimax.result_names.LlmTextSource", lambda values: source)
    config = MobileConfig(
        tmp_path / "repo",
        tmp_path / "comfy",
        tmp_path / "data",
        "test-password",
        allowed_hosts=("testserver",),
    )
    config.repo_root.mkdir()
    service = MobileService(config)
    yield service, source
    service.close()


def job(service, workflow="h3_image", prompt="下雨的夜晚，霓虹灯照亮街道", **extra):
    value = {
        "id": str(uuid4()),
        "workflow": workflow,
        "prompt": prompt,
        "status": "completed",
        **extra,
    }
    service.db.execute(
        "INSERT INTO jobs(id,body,status) VALUES(?,?,?)",
        (value["id"], json.dumps(value, ensure_ascii=False), value["status"]),
    )
    service.db.commit()
    return value


def output(service, task=None, leaf="result_00001_.png", media_type="image/png"):
    relative = f"{task['id']}/{leaf}" if task else leaf
    path = service.roots["output"] / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"fixture-media")
    result = service._register("output", relative, 32, 24, media_type)
    if task:
        service.db.execute(
            "INSERT OR IGNORE INTO refs VALUES(?,?,?)", (task["id"], result["id"], "outputs")
        )
        service.db.commit()
    return result


@pytest.mark.parametrize(
    ("workflow", "extra", "media", "prefix"),
    [
        ("h3_image", {}, "image/png", "图片_H3生图_"),
        ("moss", {}, "image/png", "图片_MOSS生图_"),
        ("qwen", {}, "image/png", "图片_千问换头_"),
        ("qwen", {"edit_model": "moss"}, "image/png", "图片_MOSS图片换头_"),
        ("qwen", {"edit_model": "h3_image"}, "image/png", "图片_H3图片换头_"),
        ("i2i", {"edit_model": "h3_image"}, "image/png", "图片_H3编辑_"),
        ("i2i", {"edit_model": "moss"}, "image/png", "图片_MOSS编辑_"),
        ("i2i", {}, "image/png", "图片_千问编辑_"),
        ("i2v", {}, "video/mp4", "视频_H3图生视频_"),
        ("video_head_swap", {}, "video/mp4", "视频_H3换头_"),
        ("lip_sync", {"lip_sync_model": "h3"}, "video/mp4", "视频_H3口播_"),
        ("lip_sync", {}, "video/mp4", "视频_SoulX口播_"),
        ("tts", {"audio_model": "breeze2"}, "audio/wav", "音频_Breeze2语音合成_"),
        ("tts", {"audio_model": "voxcpm2"}, "audio/wav", "音频_VoxCPM2语音合成_"),
        ("voice_convert", {"audio_model": "meanvc2"}, "audio/wav", "音频_MeanVC2换声_"),
        ("music", {}, "audio/wav", "音频_ACE-Step音乐_"),
        ("music", {"music_engine": "minimax3"}, "audio/wav", "音频_MiniMaxMusic3音乐_"),
        ("music", {"music_engine": "yue2"}, "audio/wav", "音频_YuE2音乐_"),
        ("music", {"music_engine": "heartmula3"}, "audio/wav", "音频_HeartMuLa音乐_"),
        ("voice_chat", {}, "audio/wav", "音频_Breeze2语音通话_"),
        ("future", {}, "image/png", "图片_生成_"),
    ],
)
def test_rule_names_use_actual_task_metadata(naming, workflow, extra, media, prefix):
    service, _ = naming
    suffix = {"image/png": ".png", "video/mp4": ".mp4", "audio/wav": ".wav"}[media]
    file = output(service, job(service, workflow, **extra), "result_00001_" + suffix, media)
    assert file["name"] == prefix + "001" + suffix


def test_titles_persist_share_requests_and_do_not_change_paths_or_uploads(naming):
    service, source = naming
    task = job(service)
    first = output(service, task)
    assert first["name_pending"]
    second = output(service, task, "result_00002_.png")
    orphan = output(service, leaf="orphan.png")
    assert orphan["name"] == "图片_生成_001.png"
    before = [tuple(row) for row in service.db.execute("SELECT id,path FROM files ORDER BY id")]
    assert service.result_names.process_one()
    assert not service.result_names.process_one()
    assert source.calls == [task["prompt"]]
    assert service._file(first["id"])["name"] == "图片_H3生图_雨夜街景_001.png"
    assert service._file(second["id"])["name"] == "图片_H3生图_雨夜街景_002.png"
    duplicate = service._register("output", f"{task['id']}/result_00001_.png", 32, 24)
    assert duplicate["id"] == first["id"]
    assert duplicate["name"] == "图片_H3生图_雨夜街景_001.png"
    assert before == [
        tuple(row) for row in service.db.execute("SELECT id,path FROM files ORDER BY id")
    ]
    assert service.assets_page(query="雨夜街景")["total"] == 2
    assert service.get_job(task["id"])["outputs"][0]["name"] == duplicate["name"]
    assert not service.get_job(task["id"])["outputs"][0]["name_pending"]
    upload = service._register("input", "original.png", 32, 24, display_name="我的照片.png")
    assert upload["name"] == "我的照片.png"


def test_history_backfill_is_idempotent_and_restarts_keep_numbers(naming):
    service, source = naming
    file = output(service, job(service))
    service.db.execute("DELETE FROM result_names")
    service.db.execute("DELETE FROM result_titles")
    service.db.execute("UPDATE files SET name='result_00001_.png' WHERE id=?", (file["id"],))
    service.db.commit()
    config = service.config
    service.close()
    restored = MobileService(config)
    try:
        assert restored._file(file["id"])["name"].startswith("图片_H3生图_")
        assert restored.result_names.process_one()
        name = restored._file(file["id"])["name"]
        restored.result_names.backfill()
        assert not restored.result_names.process_one()
        assert restored._file(file["id"])["name"] == name
        assert len(source.calls) == 1
    finally:
        restored.close()
    # fixture 的 finally 再次 close 是可重入的。


@pytest.mark.parametrize("bad", ["", "标题\n另一行", "字" * 50, ValueError("private-token")])
def test_bad_titles_fall_back_without_repeating_requests_and_can_retry(naming, bad):
    service, source = naming
    file = output(service, job(service))
    source.title = bad
    assert service.result_names.process_one()
    assert service._file(file["id"])["name"] == "图片_H3生图_001.png"
    assert not service.result_names.process_one()
    assert service.result_names.status()["fallback"] == 1
    source.title = "雨夜街景"
    service.result_names.retry()
    assert service.result_names.process_one()
    assert service._file(file["id"])["name"] == "图片_H3生图_雨夜街景_001.png"


def test_missing_config_and_prompt_have_clear_stable_fallback(naming):
    service, source = naming
    source.available = False
    first = output(service, job(service))
    second = output(service, job(service, prompt=""))
    assert service.result_names.process_one()
    assert source.calls == []
    status = service.result_names.status()
    assert not status["available"]
    assert status["fallback"] == status["without_prompt"] == 1
    assert service._file(first["id"])["name"] == "图片_H3生图_001.png"
    assert service._file(second["id"])["name"] == "图片_H3生图_002.png"


def test_stage_and_individual_image_task_context(naming):
    service, source = naming
    task = job(service, "long_video", prompt="完整旅程", segments=[{"prompt": "出发"}])
    part = output(service, task, "result_s0_a0_00001_.mp4", "video/mp4")
    final = output(service, task, "result_final_x.mp4", "video/mp4")
    assert "分段01" in part["name"] and "成片" in final["name"]
    assert service.result_names.process_one()
    assert service.result_names.process_one()
    assert set(source.calls) == {"出发", "完整旅程"}
    image_id = str(uuid4())
    agent = job(
        service,
        "voice_chat",
        prompt="语音图片Agent",
        image_agent=True,
        image_tasks=[{"id": image_id, "prompt": "穿红毛衣的女孩"}],
    )
    image = output(service, agent, f"result_image_{image_id}.png")
    assert image["name"].startswith("图片_千问角色编辑_")
    assert service.result_names.process_one()
    assert source.calls[-1] == "穿红毛衣的女孩"


def test_sanitization_numbers_and_in_flight_deletion(naming):
    service, source = naming
    file = output(service, job(service))
    source.title = "  “雨夜/街景:灯光”  "
    service.result_names.process_one()
    assert service._file(file["id"])["name"] == "图片_H3生图_雨夜街景灯光_001.png"
    assert ResultNames.clean_title("../../.png") == ""
    service.db.execute("UPDATE result_name_counters SET value=999")
    service.db.commit()
    next_file = output(service, job(service), "result_00002_.png")
    assert next_file["name"].endswith("_1000.png")
    old_name = next_file["name"]

    def remove(prompt, *, check):
        service.db.execute("UPDATE files SET deleted=1 WHERE id=?", (next_file["id"],))
        service.db.commit()
        return "不应应用"

    source.result_title = remove
    service.result_names.process_one()
    assert service._file(next_file["id"])["deleted"]
    assert service._file(next_file["id"])["name"] == old_name


def test_background_call_releases_service_lock_and_stops_cleanly(naming):
    service, source = naming
    output(service, job(service))
    entered, release = threading.Event(), threading.Event()

    def blocked(prompt, *, check):
        entered.set()
        assert release.wait(3)
        check()
        return "雨夜街景"

    source.result_title = blocked
    service.result_names.start()
    try:
        assert entered.wait(3)
        assert service.lock.acquire(timeout=0.5)
        service.lock.release()
        assert service.assets_page()["total"] == 1
    finally:
        release.set()
        service.result_names.close()
    assert not service.result_names.thread.is_alive()


def test_download_names_range_and_retry_authentication(naming):
    original, _ = naming
    app = create_app(original.config, poll=False)
    with TestClient(app) as client:
        assert client.get("/api/result-names").status_code == 401
        csrf = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        service = app.state.service
        item = output(service, job(service))
        assert client.post("/api/result-names/retry").status_code == 403
        service.result_names.process_one()
        response = client.get(f"/api/files/{item['id']}?download=true")
        assert "图片_H3生图_雨夜街景_001.png" in unquote(response.headers["content-disposition"])
        assert response.content == b"fixture-media"
        assert (
            client.get(f"/api/files/{item['id']}", headers={"Range": "bytes=0-2"}).status_code
            == 206
        )
        status = client.get("/api/result-names").json()
        assert status["titled"] == status["total"] == 1
        assert (
            client.post("/api/result-names/retry", headers={"X-CSRF-Token": csrf}).status_code
            == 200
        )


def test_generation_entry_registers_named_outputs(naming):
    from tests.test_mobile_service import FakeComfy, complete, job_payload

    original, source = naming
    config = original.config
    config.repo_root = Path(__file__).resolve().parents[1]
    gateway = FakeComfy()
    service = MobileService(config, gateway)
    try:
        task = service.submit(job_payload())
        result = complete(config, gateway, service, task)
        assert result["status"] == "completed"
        assert result["outputs"][0]["name"] == "图片_MOSS生图_001.png"
        service.result_names.process_one()
        assert source.calls == ["红色小狐狸"]
        assert service.get_job(task["id"])["outputs"][0]["name"] == "图片_MOSS生图_雨夜街景_001.png"
    finally:
        service.close()


def test_interrupted_names_resume_after_restart(naming):
    service, source = naming
    item = output(service, job(service))
    source.title = InterruptedError("stopping")
    assert not service.result_names.process_one()
    assert service.result_names.status()["pending"] == 1
    service.db.execute("UPDATE result_titles SET state='running'")
    service.db.commit()
    service.close()
    restored = MobileService(service.config)
    try:
        source.title = "雨夜街景"
        assert restored.result_names.process_one()
        assert restored._file(item["id"])["name"] == "图片_H3生图_雨夜街景_001.png"
    finally:
        restored.close()


def test_morpheus_output_never_enters_remote_title_queue(naming):
    service, source = naming
    task = job(service, "tts", prompt="Private local speech test.", audio_model="morpheus")
    result = output(service, task, "result_00001_.wav", "audio/wav")
    assert result["name"] == "音频_mOrpheus语音合成_001.wav"
    assert service.db.execute("SELECT COUNT(*) FROM result_titles").fetchone()[0] == 0
    assert not service.result_names.process_one()
    assert source.calls == []


def test_background_thread_sleeps_when_only_orphaned_pending_exists_and_wakes_on_new_output(
    naming,
):
    import time

    service, source = naming
    service.db.execute(
        "INSERT INTO result_titles(id, prompt, state, title) VALUES('orphan', 'deleted file', 'pending', '')"
    )
    service.db.commit()

    calls = 0
    done = threading.Event()
    orig_process_one = service.result_names.process_one

    def counted_process_one():
        nonlocal calls
        calls += 1
        result = orig_process_one()
        if result:
            done.set()
        return result

    service.result_names.process_one = counted_process_one
    service.result_names.start()
    time.sleep(0.4)
    assert calls == 1

    # Adding a real live output wakes the thread promptly without waiting for a poll timer.
    source.title = "晨光茶杯"
    item = output(service, job(service))
    assert done.wait(2.0)
    assert calls >= 2
    assert service._file(item["id"])["name"] == "图片_H3生图_晨光茶杯_001.png"

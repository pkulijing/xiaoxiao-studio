"""图片编辑引擎的请求、装配和旧任务兼容契约。"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from minimax.mobile_service import MobileRejected, MobileService
from minimax.mobile_workflows import MobileWorkflows
from tests.test_mobile_service import complete, image_bytes, job_payload
from tests.test_mobile_service import setup as setup

ROOT = Path(__file__).resolve().parents[1]


def test_old_i2i_request_still_builds_qwen_graph():
    options = {
        "prompt": "只改变衣服颜色",
        "target": "mobile/a.png",
        "target_size": (64, 48),
        "prefix": "mobile/out",
    }
    workflows = MobileWorkflows(ROOT)
    assert workflows.build("i2i", **options) == workflows.build("i2i", edit_model="qwen", **options)


@pytest.mark.parametrize("fast", [True, False])
def test_moss_branch_passes_original_size_and_ignores_qwen_speed(monkeypatch, fast):
    arguments = []

    class FakeMossEdit:
        def __init__(self, **options):
            arguments.append(options)

        def build(self):
            return {"fixture": "moss"}

    monkeypatch.setitem(sys.modules, "minimax.moss_edit", SimpleNamespace(MossEdit=FakeMossEdit))
    graph = MobileWorkflows(ROOT).build(
        "i2i",
        edit_model="moss",
        prompt="  换成红色上衣  ",
        target="mobile/input.png [output]",
        target_size=(1600, 900),
        seed=73,
        fast=fast,
        prefix="mobile/out",
    )
    assert graph == {"fixture": "moss"}
    assert arguments == [
        {
            "image": "mobile/input.png [output]",
            "prompt": "换成红色上衣",
            "width": 1600,
            "height": 900,
            "seed": 73,
            "filename_prefix": "mobile/out",
        }
    ]


@pytest.mark.parametrize("edit_model", ["unknown", "", None, True, 1, [], {}])
def test_builder_rejects_invalid_edit_model(edit_model):
    with pytest.raises(ValueError, match="编辑模型"):
        MobileWorkflows(ROOT).build(
            "i2i",
            edit_model=edit_model,
            prompt="猫",
            target="a.png",
            target_size=(64, 48),
            prefix="mobile/out",
        )


@pytest.mark.parametrize("workflow", ["moss", "qwen", "i2v", "video_head_swap", "tts"])
def test_builder_rejects_moss_edit_model_for_other_workflows(workflow):
    with pytest.raises(ValueError, match="图片编辑|图片换头"):
        MobileWorkflows(ROOT).build(workflow, edit_model="moss", prompt="猫", prefix="mobile/out")


def test_service_builds_real_moss_graph_persists_engine_reuses_output_and_restores(setup):
    config, fake, service = setup
    photo = service.upload(image_bytes((64, 48)), "input.png")
    first = service.submit(job_payload(workflow="i2i", target_id=photo["id"]))
    assert first["edit_model"] == "qwen"
    first = complete(config, fake, service, first)
    payload = job_payload(
        workflow="i2i", edit_model="moss", target_id=first["outputs"][0]["id"], seed=73
    )
    job = service.submit(payload)
    assert job["status"] == "queued"
    assert job["edit_model"] == "moss"
    assert job["fast"] is False
    graph = fake.sent[-1]["prompt"]
    assert any(n["class_type"] == "TextEncodeMOSSImageEdit" for n in graph.values())
    loads = [n for n in graph.values() if n["class_type"] == "LoadImage"]
    assert len(loads) == 1
    assert loads[0]["inputs"]["image"].endswith(" [output]")
    assert all(n["class_type"] != "TextEncodeQwenImageEditPlus" for n in graph.values())
    assert service.submit(payload)["id"] == job["id"]
    assert len(fake.sent) == 2
    restored = MobileService(config, fake)
    assert restored.get_job(job["id"])["edit_model"] == "moss"
    restored.close()


def test_old_i2i_history_defaults_to_qwen_without_changing_other_jobs(setup):
    _, _, service = setup
    photo = service.upload(image_bytes(), "input.png")
    job = service.submit(job_payload(workflow="i2i", target_id=photo["id"]))
    job.pop("edit_model", None)
    service.db.execute("UPDATE jobs SET body=? WHERE id=?", (json.dumps(job), job["id"]))
    service.db.commit()
    assert service.get_job(job["id"])["edit_model"] == "qwen"
    assert "edit_model" not in service.submit(job_payload())


@pytest.mark.parametrize(
    "workflow,edit_model",
    [("i2i", "other"), ("moss", "moss"), ("tts", "moss"), ("live_avatar", "moss")],
)
def test_service_rejects_invalid_engine_before_dispatch(setup, workflow, edit_model):
    _, fake, service = setup
    with pytest.raises(ValueError, match="编辑模型|图片编辑"):
        service.submit(job_payload(workflow=workflow, edit_model=edit_model))
    assert fake.sent == []
    assert service.list_jobs() == []


def test_moss_missing_nodes_are_reported_without_qwen_fallback(setup, monkeypatch):
    _, fake, service = setup
    photo = service.upload(image_bytes(), "input.png")
    original = fake.request
    graphs = []

    def reject_moss(method, path, payload=None):
        if path == "/prompt":
            graphs.append(payload["prompt"])
            raise MobileRejected("ComfyUI 拒绝请求：缺少 TextEncodeMOSSImageEdit")
        return original(method, path, payload)

    monkeypatch.setattr(fake, "request", reject_moss)
    job = service.submit(job_payload(workflow="i2i", edit_model="moss", target_id=photo["id"]))
    assert job["status"] == "failed"
    assert job["edit_model"] == "moss"
    assert "TextEncodeMOSSImageEdit" in job["error"]
    assert len(graphs) == 1


def test_api_preserves_moss_engine_and_rejects_bad_value_and_csrf(setup):
    config, fake, _ = setup
    with TestClient(create_app(config, fake, poll=False)) as client:
        login = client.post("/api/login", json={"password": "test-password"})
        headers = {"X-CSRF-Token": login.json()["csrf_token"]}
        photo = client.post(
            "/api/files", files={"file": ("input.png", image_bytes())}, headers=headers
        ).json()
        payload = job_payload(workflow="i2i", edit_model="moss", target_id=photo["id"])
        assert client.post("/api/jobs", json=payload).status_code == 403
        response = client.post("/api/jobs", json=payload, headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["edit_model"] == "moss"
        assert "graph" not in response.json()
        assert (
            client.post(
                "/api/jobs", json={**payload, "edit_model": "other"}, headers=headers
            ).status_code
            == 422
        )

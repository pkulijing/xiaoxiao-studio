"""真值取自现有ComfyUI前端对官方模板的graphToPrompt导出。"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from minimax.h3_image_workflow import H3ImageWorkflow
from minimax.mobile_app import create_app
from tests.test_mobile_service import complete, image_bytes, job_payload
from tests.test_mobile_service import setup as setup

ROOT = Path(__file__).resolve().parents[1]
OFFICIAL = json.loads(
    (ROOT / "docs/35-H3官方工作流对齐复核/assets/official-edit-api.json").read_text()
)


def test_primary_reference_and_output_geometry_follow_official_native_nodes():
    graph = H3ImageWorkflow(
        ROOT, prompt="换蓝毛衣", image="a.png", reference="b.png", seed=73
    ).build()
    for ours, theirs in (("15", "56"), ("16", "48")):
        assert graph[ours]["class_type"] == OFFICIAL[theirs]["class_type"]
        for name, value in OFFICIAL[theirs]["inputs"].items():
            if name != "input":
                assert graph[ours]["inputs"][name] == value
    assert graph["15"]["inputs"]["input"] == ["9", 0]
    assert graph["16"]["inputs"]["input"] == ["15", 0]
    assert graph["4"]["inputs"]["images.image_1"] == ["16", 0]
    assert graph["17"] == {"class_type": "GetImageSize", "inputs": {"image": ["16", 0]}}
    assert graph["4"]["inputs"]["width"] == ["17", 0]
    assert graph["4"]["inputs"]["height"] == ["17", 1]
    assert graph["4"]["inputs"]["images.image_2"] == ["10", 0]
    assert graph["6"]["inputs"]["seed"] == 73
    for name in ("steps", "cfg", "sampler_name", "scheduler", "denoise"):
        assert graph["6"]["inputs"][name] == OFFICIAL["38"]["inputs"][name]


@pytest.mark.parametrize("image", [None, "a.png"])
def test_h3_uses_caption_directly_without_local_expander(image):
    graph = H3ImageWorkflow(ROOT, prompt="A blue sweater.", image=image).build()
    assert graph["4"]["inputs"]["prompt"] == "A blue sweater."
    assert not any(n["class_type"] == "TextGenerateV2" for n in graph.values())


@pytest.mark.parametrize("workflow", ["h3_image", "i2i"])
def test_legacy_http_expansion_flag_cannot_reenable_removed_model(setup, workflow):
    config, fake, _ = setup
    with TestClient(create_app(config, fake, poll=False)) as client:
        login = client.post("/api/login", json={"password": "test-password"})
        headers = {"X-CSRF-Token": login.json()["csrf_token"]}
        payload = job_payload(workflow=workflow, enhance=True)
        if workflow == "i2i":
            image = client.post(
                "/api/files", files={"file": ("a.png", image_bytes())}, headers=headers
            ).json()
            payload.update(target_id=image["id"], edit_model="h3_image")
        response = client.post("/api/jobs", json=payload, headers=headers)
        assert response.status_code == 200, response.text
        graph = fake.sent[-1]["prompt"]
        assert graph["4"]["inputs"]["prompt"] == payload["prompt"]
        assert not any(n["class_type"] == "TextGenerateV2" for n in graph.values())
        assert "enhance" not in response.json()


def test_raw_caption_mode_can_complete_without_expansion_preview(setup):
    config, fake, service = setup
    job = service.submit(job_payload(workflow="h3_image"))
    assert complete(config, fake, service, job)["status"] == "completed"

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
    assert graph["12"]["inputs"]["images.image1"] == ["16", 0]
    assert graph["17"] == {"class_type": "GetImageSize", "inputs": {"image": ["16", 0]}}
    assert graph["4"]["inputs"]["width"] == ["17", 0]
    assert graph["4"]["inputs"]["height"] == ["17", 1]
    assert (
        graph["4"]["inputs"]["images.image_2"]
        == graph["12"]["inputs"]["images.image2"]
        == ["10", 0]
    )
    for name in ("max_length", "sampling_mode", "sampling_mode.seed", "thinking", "mtp"):
        assert graph["12"]["inputs"][name] == OFFICIAL["34"]["inputs"][name]
    assert graph["12"]["inputs"]["system_prompt"] == OFFICIAL["36"]["inputs"]["value"]
    assert graph["6"]["inputs"]["seed"] == 73
    for name in ("steps", "cfg", "sampler_name", "scheduler", "denoise"):
        assert graph["6"]["inputs"][name] == OFFICIAL["38"]["inputs"][name]


@pytest.mark.parametrize(
    "image,enhance,expected",
    [(None, None, False), ("a.png", None, True), (None, True, True), ("a.png", False, False)],
)
def test_native_expansion_defaults_and_explicit_overrides(image, enhance, expected):
    graph = H3ImageWorkflow(ROOT, prompt="猫", image=image, enhance=enhance).build()
    assert any(n["class_type"] == "TextGenerateV2" for n in graph.values()) is expected


@pytest.mark.parametrize(
    "workflow,enhance", [("h3_image", False), ("h3_image", True), ("i2i", False), ("i2i", True)]
)
def test_http_expansion_option_is_persisted_and_reaches_graph(setup, workflow, enhance):
    config, fake, _ = setup
    with TestClient(create_app(config, fake, poll=False)) as client:
        login = client.post("/api/login", json={"password": "test-password"})
        headers = {"X-CSRF-Token": login.json()["csrf_token"]}
        payload = job_payload(workflow=workflow, enhance=enhance)
        if workflow == "i2i":
            image = client.post(
                "/api/files", files={"file": ("a.png", image_bytes())}, headers=headers
            ).json()
            payload.update(target_id=image["id"], edit_model="h3_image")
        response = client.post("/api/jobs", json=payload, headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["enhance"] is enhance
        assert ("12" in fake.sent[-1]["prompt"]) is enhance
        assert client.get("/api/jobs/" + payload["id"]).json()["enhance"] is enhance
        assert (
            client.post(
                "/api/jobs", json={**payload, "enhance": "false"}, headers=headers
            ).status_code
            == 422
        )


def test_raw_caption_mode_can_complete_without_expansion_preview(setup):
    config, fake, service = setup
    job = service.submit(job_payload(workflow="h3_image", enhance=False))
    assert complete(config, fake, service, job)["status"] == "completed"

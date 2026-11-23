"""聚合生图与双模型换头的主入口契约。"""

import pytest

from tests.test_mobile_h3_image import complete_h3
from tests.test_mobile_service import image_bytes, job_payload
from tests.test_mobile_service import setup as setup


def test_h3_head_swap_uses_fixed_instruction_and_retains_model(setup):
    config, fake, service = setup
    target = service.upload(image_bytes(), "target.png")
    reference = service.upload(image_bytes(), "reference.png")
    job = service.submit(
        job_payload(
            workflow="qwen",
            edit_model="h3_image",
            prompt="",
            target_id=target["id"],
            reference_id=reference["id"],
        )
    )
    graph = fake.sent[-1]["prompt"]
    assert graph["4"]["class_type"] == "MiniMaxH3ImageConditioning"
    assert "Picture 1" in graph["4"]["inputs"]["prompt"]
    assert "Picture 2" in graph["4"]["inputs"]["prompt"]
    assert graph["9"]["inputs"]["image"] == "minimax-mobile/" + service._file(target["id"])["path"]
    assert (
        graph["10"]["inputs"]["image"] == "minimax-mobile/" + service._file(reference["id"])["path"]
    )
    assert graph["4"]["inputs"]["images.image_2"] == ["10", 0]
    assert job["edit_model"] == "h3_image"
    assert job["fast"] is False
    assert len(job["inputs"]) == 2
    assert complete_h3(config, fake, service, job)["edit_model"] == "h3_image"


@pytest.mark.parametrize("missing", ["target_id", "reference_id"])
def test_h3_head_swap_requires_both_images(setup, missing):
    _, fake, service = setup
    photo = service.upload(image_bytes(), "input.png")
    payload = job_payload(
        workflow="qwen", edit_model="h3_image", target_id=photo["id"], reference_id=photo["id"]
    )
    payload[missing] = None
    with pytest.raises(ValueError):
        service.submit(payload)
    assert not fake.sent


def test_z_image_generation_and_aggregate_history_before_pagination(setup):
    _, fake, service = setup
    for model in ("moss", "h3_image", "z_image"):
        service.submit(job_payload(workflow=model))
    graph = fake.sent[-1]["prompt"]
    assert graph["2"]["inputs"]["type"] == "lumina2"
    assert graph["6"]["inputs"]["steps"] == 8
    assert graph["4"]["inputs"]["text"] == "红色小狐狸"
    page = service.jobs_page(workflow="image_generation", page_size=2)
    assert page["total"] == 3
    assert [j["workflow"] for j in page["jobs"]] == ["z_image", "h3_image"]


def test_http_aggregate_history_and_h3_head_swap(setup):
    from fastapi.testclient import TestClient

    from minimax.mobile_app import create_app

    config, fake, _ = setup
    with TestClient(create_app(config, fake, poll=False)) as client:
        token = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        headers = {"X-CSRF-Token": token, "X-MiniMax-Origin": "development"}
        photo = client.post(
            "/api/files", files={"file": ("a.png", image_bytes())}, headers=headers
        ).json()
        for model in ("moss", "h3_image", "z_image"):
            response = client.post("/api/jobs", json=job_payload(workflow=model), headers=headers)
            assert response.status_code == 200, response.text
            assert response.json()["origin"] == "development"
        response = client.get("/api/jobs?workflow=image_generation&origin=development&page_size=2")
        assert response.status_code == 200, response.text
        assert response.json()["total"] == 3
        response = client.post(
            "/api/jobs",
            json=job_payload(
                workflow="qwen",
                edit_model="h3_image",
                target_id=photo["id"],
                reference_id=photo["id"],
                prompt="",
            ),
            headers=headers,
        )
        assert response.status_code == 200, response.text
        assert response.json()["edit_model"] == "h3_image"
        assert len(response.json()["inputs"]) == 1  # 同一图片只保存一份引用。


def test_moss_head_swap_and_two_image_edit_share_native_edit_graph(setup):
    _, fake, service = setup
    a = service.upload(image_bytes((512, 768)), "base.png")
    b = service.upload(image_bytes((320, 640)), "identity.png")
    for workflow, prompt in (("i2i", "Use Picture 2 as identity"), ("qwen", "")):
        result = service.submit(
            job_payload(
                workflow=workflow,
                edit_model="moss",
                prompt=prompt,
                target_id=a["id"],
                reference_id=b["id"],
            )
        )
        graph = fake.sent[-1]["prompt"]
        assert result["edit_model"] == "moss"
        assert result["fast"] is False
        assert {f["id"] for f in result["inputs"]} == {a["id"], b["id"]}
        for key in ("6", "7"):
            assert graph[key]["class_type"] == "TextEncodeMOSSImageEdit"
            assert graph[key]["inputs"]["images.image_1"] == ["15", 0]
        assert graph["15"]["inputs"]["height"] == 640
        assert graph["15"]["inputs"]["width"] == 320
        if workflow == "qwen":
            assert "head" in graph["6"]["inputs"]["prompt"].lower()


@pytest.mark.parametrize("model", ["moss", "qwen", "h3_image"])
def test_optional_edit_reference_is_validated_before_yielding_gpu(setup, monkeypatch, model):
    _, _, service = setup
    a = service.upload(image_bytes(), "base.png")
    monkeypatch.setattr(service.voice_calls, "yield_for_task", lambda validate: validate())
    with pytest.raises(KeyError):
        service.prepare_gpu_task(
            job_payload(workflow="i2i", edit_model=model, target_id=a["id"], reference_id="missing")
        )


@pytest.mark.parametrize("model", ["qwen", "moss", "h3_image"])
def test_identity_scene_http_submission_and_recovery(setup, model):
    from fastapi.testclient import TestClient

    from minimax.mobile_app import create_app

    config, fake, _ = setup
    with TestClient(create_app(config, fake, poll=False)) as client:
        token = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        headers = {"X-CSRF-Token": token, "X-MiniMax-Origin": "development"}
        photo = client.post(
            "/api/files", files={"file": ("person.png", image_bytes((512, 768)))}, headers=headers
        ).json()
        response = client.post(
            "/api/jobs",
            json=job_payload(
                workflow="i2i",
                edit_model=model,
                edit_task="identity",
                aspect="landscape",
                target_id=photo["id"],
                prompt="A person in a snowy forest.",
            ),
            headers=headers,
        )
        assert response.status_code == 200, response.text
        job = response.json()
        assert job["edit_task"] == "identity"
        assert job["origin"] == "development"
        graph = fake.sent[-1]["prompt"]
        prompt_nodes = [n["inputs"].get("prompt", "") for n in graph.values()]
        assert any("facial identity" in text and "snowy forest" in text for text in prompt_nodes)
        assert not any("BFS" in str(n) for n in graph.values())
        dimensions = [
            n["inputs"]
            for n in graph.values()
            if "width" in n["inputs"]
            and isinstance(n["inputs"].get("width"), int)
            and isinstance(n["inputs"].get("height"), int)
        ]
        assert any(n["width"] / n["height"] > 1.7 for n in dimensions)
        assert client.get("/api/jobs/" + job["id"]).json()["edit_task"] == "identity"


@pytest.mark.parametrize(
    "changes",
    [
        {"prompt": " "},
        {"reference_id": "unexpected"},
        {"workflow": "moss"},
        {"edit_task": "unknown"},
    ],
)
def test_identity_scene_rejects_invalid_requests_before_gpu(setup, monkeypatch, changes):
    _, fake, service = setup
    photo = service.upload(image_bytes(), "person.png")
    yielded = []
    monkeypatch.setattr(service, "prepare_gpu_task", lambda payload: yielded.append(payload))
    with pytest.raises(ValueError):
        service.submit(
            job_payload(workflow="i2i", target_id=photo["id"], edit_task="identity") | changes
        )
    assert not yielded
    assert not fake.sent


@pytest.mark.parametrize("model", ["qwen", "moss"])
def test_identity_preserves_reference_geometry_when_canvas_changes(model):
    from pathlib import Path

    from minimax.mobile_workflows import MobileWorkflows

    graph = MobileWorkflows(Path(__file__).resolve().parents[1]).build(
        "i2i",
        edit_model=model,
        edit_task="identity",
        prompt="A person in a cafe",
        target="person.png",
        target_size=(512, 768),
        aspect="landscape",
        prefix="test/result",
    )
    if model == "qwen":
        assert graph["positive"]["inputs"]["image1"] == ["load", 0]
        assert graph["latent"]["class_type"] == "EmptySD3LatentImage"
        assert graph["latent"]["inputs"]["width"] > graph["latent"]["inputs"]["height"]
    else:
        assert graph["5"]["inputs"]["width"] == 512
        assert graph["5"]["inputs"]["height"] == 768
        assert graph["10"]["inputs"]["width"] > graph["10"]["inputs"]["height"]

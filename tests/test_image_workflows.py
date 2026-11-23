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

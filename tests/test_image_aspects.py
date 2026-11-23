"""图片画幅在生成、身份参考和提示优化之间的契约。"""

import json
import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from minimax.mobile_app import create_app
from minimax.mobile_workflows import MobileWorkflows
from minimax.prompt_optimizer import OptimizationRequest
from tests.test_mobile_service import image_bytes, job_payload
from tests.test_mobile_service import setup as setup
from tests.test_prompt_optimizer import optimizer

ROOT = Path(__file__).resolve().parents[1]
ASPECTS = [
    ("square", "1:1", (1024, 1024)),
    ("portrait", "3:4", (768, 1024)),
    ("4:3", "4:3", (1024, 768)),
    ("2:3", "2:3", (672, 1008)),
    ("3:2", "3:2", (1008, 672)),
    ("9:16", "9:16", (576, 1024)),
    ("landscape", "16:9", (1024, 576)),
    ("9:21", "9:21", (432, 1008)),
    ("21:9", "21:9", (1008, 432)),
]
MODELS = [
    ("moss", "qwen"),
    ("z_image", "qwen"),
    ("h3_image", "qwen"),
    ("i2i", "qwen"),
    ("i2i", "moss"),
    ("i2i", "h3_image"),
]


@pytest.mark.parametrize("aspect,label,size", ASPECTS)
@pytest.mark.parametrize("workflow,model", MODELS)
def test_all_image_aspects_build_correct_canvas(workflow, model, aspect, label, size):
    graph = MobileWorkflows(ROOT).build(
        workflow,
        edit_model=model,
        edit_task="identity" if workflow == "i2i" else "edit",
        prompt="A person in a cafe",
        aspect=aspect,
        target="person.png",
        target_size=(512, 768),
        prefix="test/aspect",
    )
    if workflow == "h3_image" or (workflow == "i2i" and model == "h3_image"):
        dimensions = graph["4"]["inputs"]
    elif workflow == "moss":
        dimensions = graph["6"]["inputs"]
    elif workflow == "i2i" and model == "moss":
        dimensions = graph["10"]["inputs"]
        assert graph["5"]["inputs"]["width"] == 512
        assert graph["5"]["inputs"]["height"] == 768
    else:
        dimensions = graph["latent"]["inputs"]
    width, height = dimensions["width"], dimensions["height"]
    expected_w, expected_h = map(int, label.split(":"))
    assert math.isclose(width / height, expected_w / expected_h, rel_tol=0.015)
    assert width % 8 == height % 8 == 0
    if workflow in {"moss", "z_image"} or model == "moss":
        assert (width, height) == size


@pytest.mark.parametrize("workflow,model", MODELS)
def test_new_aspect_http_submission_and_history(setup, workflow, model):
    config, fake, _ = setup
    with TestClient(create_app(config, fake, poll=False)) as client:
        token = client.post("/api/login", json={"password": "test-password"}).json()["csrf_token"]
        headers = {"X-CSRF-Token": token, "X-MiniMax-Origin": "development"}
        photo = client.post(
            "/api/files", files={"file": ("person.png", image_bytes((512, 768)))}, headers=headers
        ).json()
        response = client.post(
            "/api/jobs",
            headers=headers,
            json=job_payload(
                workflow=workflow,
                edit_model=model,
                edit_task="identity" if workflow == "i2i" else "edit",
                prompt="A person in a cafe",
                aspect="9:16",
                target_id=photo["id"] if workflow == "i2i" else None,
            ),
        )
        assert response.status_code == 200, response.text
        job = response.json()
        assert job["aspect"] == "9:16"
        assert job["origin"] == "development"
        assert client.get("/api/jobs/" + job["id"]).json()["aspect"] == "9:16"


@pytest.mark.parametrize("aspect", ["4:5", "5:4", "unknown", ""])
def test_unavailable_aspect_rejected_before_gpu(setup, monkeypatch, aspect):
    _, fake, service = setup
    yielded = []
    monkeypatch.setattr(
        service.voice_calls, "yield_for_task", lambda validate: (validate(), yielded.append(True))
    )
    with pytest.raises(ValueError):
        service.submit(job_payload(aspect=aspect))
    assert not fake.sent
    assert not yielded


@pytest.mark.parametrize("aspect,label,size", ASPECTS)
@pytest.mark.parametrize("edit", [False, True])
def test_h3_prompt_optimizer_uses_selected_aspect_even_with_portrait(
    setup, aspect, label, size, edit
):
    service = setup[2]
    photo = service.upload(image_bytes((512, 768)), "portrait.png")
    opt, llm = optimizer(service)
    opt.optimize(
        OptimizationRequest(
            task="edit" if edit else "image",
            model="h3_image",
            text="A person in a cafe",
            parameters={"aspect": aspect},
            image_ids=[photo["id"]] if edit else [],
        )
    )
    data = json.loads(llm.calls[-1][-1]["content"][0]["text"])
    assert data["User Aspect Ratio Selection"] == label


def test_h3_generation_template_ratio_choices_match_website_presets(setup):
    import re

    opt, llm = optimizer(setup[2])
    opt.optimize(
        OptimizationRequest(
            task="image", model="h3_image", text="A lighthouse", parameters={"aspect": "9:21"}
        )
    )
    system = llm.calls[-1][0]["content"]
    policy = re.search(
        r"Choose exactly one of these allowed ratios: (.*?)\. Decide", system, re.DOTALL
    )
    assert policy is not None, "检查实际发送给LLM的比例决策规则"
    assert set(re.findall(r"\d+:\d+", policy.group(1))) == {
        "1:1",
        "3:4",
        "4:3",
        "2:3",
        "3:2",
        "9:16",
        "16:9",
        "9:21",
        "21:9",
    }

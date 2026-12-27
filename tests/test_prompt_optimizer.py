"""统一优化的字段边界、素材、外部响应与受保护 API 契约。"""

import json
import threading

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import OpenAI
from pydantic import ValidationError

from minimax.mobile_app import create_app
from minimax.prompt_optimizer import OptimizationRequest, PromptLlm, PromptOptimizer
from tests.test_mobile_service import image_bytes
from tests.test_mobile_service import setup as setup


class FakeLlm:
    available = True
    vision_available = True
    model = "fixture-model"

    def __init__(self, result=None):
        self.result = result or {"text": "保留红色狐狸，清晰描述主体与动作。"}
        self.calls = []

    def complete(self, messages, *, max_tokens):
        self.calls.append(messages)
        if "以下是目标模型的描述规则" in messages[0]["content"] and "text" in self.result:
            data = json.loads(messages[-1]["content"][0]["text"])
            return json.dumps(
                {
                    "expanded_caption": self.result["text"],
                    "aspect_ratio": data["User Aspect Ratio Selection"],
                },
                ensure_ascii=False,
            )
        return json.dumps(self.result, ensure_ascii=False)


def optimizer(service, llm=None):
    llm = llm or FakeLlm()
    return PromptOptimizer(service, values=lambda: {}, llm_factory=lambda values: llm), llm


def body(**changes):
    return OptimizationRequest(task="image", model="moss", text="红色狐狸", **changes)


@pytest.mark.parametrize(
    "task,model,limit,parameters",
    [
        ("image", "moss", 8000, {}),
        ("image", "h3_image", 8000, {}),
        ("music", "heartmula3", 2000, {"music_mode": "instrumental", "seconds": 60}),
        ("music", "yue2", 2000, {"music_mode": "instrumental", "seconds": 60}),
        ("music", "minimax3", 2000, {"music_mode": "instrumental", "seconds": 60}),
        ("voice_design", "ming3", 1000, {"voice_mode": "description"}),
        ("voice_design", "voxcpm2", 1000, {"voice_mode": "description"}),
        ("voice_expression", "breeze2", 1000, {"voice_mode": "reference"}),
        ("voice_expression", "voxcpm2", 1000, {"voice_mode": "reference"}),
        ("live_topic", "llm", 8000, {}),
        ("persona", "llm", 4000, {}),
    ],
)
def test_profiles_and_precise_length_limits(setup, task, model, limit, parameters):
    service = setup[2]
    opt, llm = optimizer(service)
    request = OptimizationRequest(task=task, model=model, text="字" * limit, parameters=parameters)
    assert opt.optimize(request)["text"] == llm.result["text"]
    assert llm.calls
    if task == "music":
        assert f"目标模型：{model}" in llm.calls[0][0]["content"]
        assert "ACE-Step" not in llm.calls[0][0]["content"]
    with pytest.raises(ValueError):
        opt.optimize(request.model_copy(update={"text": "字" * (limit + 1)}))


@pytest.mark.parametrize(
    "task,model",
    [
        ("lyrics", "ace_step"),
        ("music", "ace_step"),
        ("text", "breeze2"),
        ("image", "unknown"),
        ("lip_sync", "soulx"),
        ("voice_design", "meanvc2"),
    ],
)
def test_unsupported_fields_and_models_never_call_llm(setup, task, model):
    opt, llm = optimizer(setup[2])
    with pytest.raises(ValueError):
        opt.optimize(OptimizationRequest(task=task, model=model, text="原文"))
    assert llm.calls == []


@pytest.mark.parametrize("text", ["", "   "])
def test_empty_input_rejected(setup, text):
    opt, _ = optimizer(setup[2])
    with pytest.raises(ValueError):
        opt.optimize(OptimizationRequest(task="image", model="moss", text=text))


def test_unknown_input_and_parameters_rejected():
    with pytest.raises(ValidationError):
        body(system="任意覆盖")
    with pytest.raises(ValidationError):
        body(parameters={"arbitrary_prompt": "覆盖"})


def test_worktree_partial_config_preserves_main_llm_values(setup, tmp_path, monkeypatch):
    main, tree = tmp_path / "main", tmp_path / "tree"
    main.mkdir()
    tree.mkdir()
    (main / ".env.local").write_text(
        "LIVE_LLM_BASE_URL=https://provider.invalid/v1\nLIVE_LLM_MODEL=fixture-model\nLIVE_LLM_API_KEY=fixture-key\n"
    )
    (tree / ".env.local").write_text("PROMPT_LLM_VISION=true\n")
    monkeypatch.setattr("minimax.chat_history.main_checkout", lambda root: main)
    service = setup[2]
    service.config.repo_root = tree
    capabilities = PromptOptimizer(service).capabilities()
    assert capabilities["available"] is True
    assert capabilities["vision_available"] is True


@pytest.mark.parametrize(
    "vision,expected", [(None, True), ("", True), ("true", True), ("false", False)]
)
def test_vision_configuration_handles_absent_empty_and_explicit_values(vision, expected):
    values = {
        "LIVE_LLM_BASE_URL": "https://api.deepseek.com",
        "LIVE_LLM_MODEL": "deepseek-flash",
        "LIVE_LLM_API_KEY": "fixture-key",
        "PROMPT_LLM_VISION": vision,
    }
    assert PromptLlm(values).vision_available is expected
    values["LIVE_LLM_BASE_URL"] = "https://provider.invalid/v1"
    assert PromptLlm(values).vision_available is (vision == "true")
    values["PROMPT_LLM_VISION"] = "yes"
    with pytest.raises(ValueError):
        PromptLlm(values)


def test_openrouter_vision_uses_current_selection_instead_of_old_provider_override():
    values = {"OPENROUTER_API_KEY": "fixture", "PROMPT_LLM_VISION": "false"}
    assert PromptLlm(values).vision_available is True
    assert not PromptLlm({**values, "OPENROUTER_MODEL": "vendor/text:free"}).vision_available


def test_invalid_json_contract_falls_back_before_returning_to_optimizer(setup):
    from minimax.llm_policy import PAID_MODEL
    from tests.test_openrouter_llm import event, fixture

    source, calls = fixture(
        [
            (200, [event('{"unexpected":"wrong"}'), event(reason="stop")]),
            (
                200,
                [
                    event('{"text":"保留狐狸"}', model=PAID_MODEL),
                    event(reason="stop", model=PAID_MODEL),
                ],
            ),
        ]
    )
    llm = PromptLlm({"OPENROUTER_API_KEY": "fixture"})
    llm.source = source
    opt = PromptOptimizer(setup[2], values=lambda: {}, llm_factory=lambda values: llm)
    result = opt.optimize(body())
    assert result["text"] == "保留狐狸"
    assert result["model"] == PAID_MODEL
    assert result["usage"]["fallback"] is True
    assert len(calls) == 2


def test_unrelated_parameters_are_not_sent_to_other_fields(setup):
    opt, llm = optimizer(setup[2])
    with pytest.raises(ValueError, match="参数"):
        opt.optimize(body(parameters={"voice_mode": "reference"}))
    assert llm.calls == []


def test_h3_uses_selected_canvas_and_real_edit_image_ratio(setup):
    service = setup[2]
    opt, llm = optimizer(service)
    opt.optimize(
        OptimizationRequest(
            task="image", model="h3_image", text="狐狸", parameters={"aspect": "portrait"}
        )
    )
    data = json.loads(llm.calls[-1][-1]["content"][0]["text"])
    assert data["User Aspect Ratio Selection"] == "3:4"
    picture = service.upload(image_bytes((128, 64)), "wide.png")
    opt.optimize(
        OptimizationRequest(task="edit", model="h3_image", text="换红衣", image_ids=[picture["id"]])
    )
    data = json.loads(llm.calls[-1][-1]["content"][0]["text"])
    assert data["User Aspect Ratio Selection"] == "2:1"


@pytest.mark.parametrize("ratio_key", ["aspect_ratio", "target_aspect_ratio"])
def test_h3_native_schema_adapted_and_wrong_canvas_rejected(setup, ratio_key):
    opt, llm = optimizer(setup[2])
    request = OptimizationRequest(
        task="image", model="h3_image", text="一只狐狸", parameters={"aspect": "landscape"}
    )
    llm.result = {"expanded_caption": "A single red fox.", ratio_key: "16:9"}
    assert opt.optimize(request)["text"] == "A single red fox."
    llm.result[ratio_key] = "1:1"
    with pytest.raises(ValueError, match="画幅"):
        opt.optimize(request)


def test_reference_order_and_no_service_lock_during_network(setup):
    service = setup[2]
    a = service.upload(image_bytes(), "主图.png")
    b = service.upload(image_bytes(), "参考图.png")
    opt, llm = optimizer(service)
    original = llm.complete

    def complete(messages, **kwargs):
        acquired = []

        def try_lock():
            with service.lock:
                acquired.append(True)

        worker = threading.Thread(target=try_lock)
        worker.start()
        worker.join(timeout=1)
        assert acquired == [True], "外部调用不能持有网站全局锁"
        return original(messages, **kwargs)

    llm.complete = complete
    result = opt.optimize(
        OptimizationRequest(
            task="edit", model="h3_image", text="图1换上图2的外套", image_ids=[a["id"], b["id"]]
        )
    )
    assert result["text"]
    assert "disable_native_expansion" not in result
    content = llm.calls[0][-1]["content"]
    assert [part["text"] for part in content if part["type"] == "text"][-2:] == [
        "图1：主图",
        "图2：参考图",
    ]
    assert len([part for part in content if part["type"] == "image_url"]) == 2


def test_missing_deleted_wrong_media_and_excess_references_fail(setup):
    service = setup[2]
    image = service.upload(image_bytes(), "a.png")
    opt, llm = optimizer(service)
    for ids in (["missing"], [image["id"], image["id"]]):
        with pytest.raises((KeyError, ValueError)):
            opt.optimize(
                OptimizationRequest(task="video", model="h3", text="缓慢推进", image_ids=ids)
            )
    service.db.execute("UPDATE files SET media_type='audio/wav' WHERE id=?", (image["id"],))
    with pytest.raises(ValueError):
        opt.optimize(
            OptimizationRequest(task="video", model="h3", text="推进", image_ids=[image["id"]])
        )
    service.db.execute("UPDATE files SET deleted=1 WHERE id=?", (image["id"],))
    with pytest.raises((KeyError, ValueError)):
        opt.optimize(
            OptimizationRequest(task="video", model="h3", text="推进", image_ids=[image["id"]])
        )
    assert llm.calls == []


def test_vision_unavailable_is_not_silent_text_fallback(setup):
    service = setup[2]
    image = service.upload(image_bytes(), "a.png")
    opt, llm = optimizer(service)
    llm.vision_available = False
    with pytest.raises(ValueError, match="视觉"):
        opt.optimize(
            OptimizationRequest(task="edit", model="qwen", text="换成红衣", image_ids=[image["id"]])
        )
    assert llm.calls == []


@pytest.mark.parametrize(
    "result",
    [{}, {"text": " "}, {"text": 123}, {"text": "字" * 2001}, {"text": "ok", "unknown": "x"}],
)
def test_invalid_output_is_not_success(setup, result):
    opt, llm = optimizer(setup[2])
    llm.result = result
    with pytest.raises(ValueError):
        opt.optimize(OptimizationRequest(task="music", model="heartmula3", text="轻快的钢琴"))
    assert llm.calls


def test_storyboard_segments_are_structural_and_count_preserved(setup):
    service = setup[2]
    image = service.upload(image_bytes(), "a.png")
    opt, llm = optimizer(service)
    request = OptimizationRequest(
        task="storyboard",
        model="h3",
        text="挥手\n点头",
        image_ids=[image["id"]],
        parameters={"segment_count": 2, "seconds": 5, "total_seconds": 10},
    )
    llm.result = {"segments": ["先挥手。", "再点头。"]}
    assert opt.optimize(request)["text"] == "先挥手。\n再点头。"
    for result in (
        {"segments": ["仅一段"]},
        {"segments": ["第一段\n额外一段", "第二段"]},
        {"segments": ["第一段", ""]},
    ):
        llm.result = result
        with pytest.raises(ValueError):
            opt.optimize(request)


def test_busy_and_missing_configuration_fail_explicitly(setup):
    opt, llm = optimizer(setup[2])
    llm.available = False
    with pytest.raises(ValueError, match="配置"):
        opt.optimize(body())
    llm.available = True
    assert opt.slots.acquire(blocking=False)
    assert opt.slots.acquire(blocking=False)
    try:
        with pytest.raises(ValueError, match="繁忙"):
            opt.optimize(body())
    finally:
        opt.slots.release()
        opt.slots.release()


def test_sdk_contract_end_reason_and_no_retry_or_key_leak():
    calls = []

    def handle(request):
        calls.append(json.loads(request.content))
        event = {
            "id": "fixture",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "fixture",
            "choices": [
                {
                    "index": 0,
                    "delta": {"content": '{"text":"清晰的狐狸"}'},
                    "finish_reason": "length",
                }
            ],
        }
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content="data: " + json.dumps(event) + "\n\ndata: [DONE]\n\n",
        )

    def client(**kwargs):
        return OpenAI(**kwargs, http_client=httpx.Client(transport=httpx.MockTransport(handle)))

    llm = PromptLlm(
        {
            "LIVE_LLM_BASE_URL": "https://api.deepseek.com",
            "LIVE_LLM_MODEL": "deepseek-flash",
            "LIVE_LLM_API_KEY": "fixture-key",
        },
        client=client,
    )
    with pytest.raises(ValueError) as error:
        llm.complete([{"role": "user", "content": "狐狸"}], max_tokens=2048)
    assert "fixture-key" not in str(error.value)
    assert len(calls) == 1
    assert calls[0]["response_format"] == {"type": "json_object"}
    assert calls[0]["thinking"] == {"type": "disabled"}


def test_authenticated_api_entry_runs_optimizer_and_keeps_csrf(setup):
    config, gateway, _ = setup
    app = create_app(config, gateway, poll=False)
    opt, llm = optimizer(app.state.service)
    app.state.service.prompt_optimizer = opt
    with TestClient(app) as client:
        assert client.post("/api/prompts/optimize", json=body().model_dump()).status_code == 401
        login = client.post("/api/login", json={"password": "test-password"})
        assert client.post("/api/prompts/optimize", json=body().model_dump()).status_code == 403
        response = client.post(
            "/api/prompts/optimize",
            json=body().model_dump(),
            headers={"X-CSRF-Token": login.json()["csrf_token"]},
        )
        assert response.status_code == 200
        assert response.json()["text"] == llm.result["text"]
        assert client.get("/api/prompts/capabilities").json()["vision_available"] is True


@pytest.mark.parametrize(
    "task,model,parameters",
    [
        ("edit", "qwen", {}),
        ("edit", "moss", {}),
        ("edit", "h3_image", {}),
        ("video", "h3", {"seconds": 5}),
        ("long_video", "h3", {"seconds": 5, "total_seconds": 10}),
        ("storyboard", "h3", {"seconds": 5, "total_seconds": 10, "segment_count": 2}),
        ("lip_sync", "h3", {}),
    ],
)
def test_image_tasks_accept_text_only_without_vision(setup, task, model, parameters):
    llm = FakeLlm({"segments": ["挥手", "点头"]} if task == "storyboard" else None)
    llm.vision_available = False
    routes = []
    opt = PromptOptimizer(
        setup[2],
        values=lambda: {},
        llm_factory=lambda values: routes.append(values["_LLM_ROUTE"]) or llm,
    )
    result = opt.optimize(
        OptimizationRequest(
            task=task,
            model=model,
            text="挥手\n点头" if task == "storyboard" else "只换红衣，其他不变",
            parameters=parameters,
        )
    )
    assert result["text"]
    assert routes == ["language"]
    assert not any(part["type"] == "image_url" for part in llm.calls[0][-1]["content"])
    assert "未提供图片" in llm.calls[0][0]["content"]
    if model == "h3_image":
        assert "英文" in llm.calls[0][0]["content"]
        assert "target_aspect_ratio" not in llm.calls[0][0]["content"]

import pytest
from dotenv import dotenv_values

from minimax.llm_policy import FREE_MODEL, resolve_llm
from minimax.llm_settings import LlmSettings
from minimax.prompt_optimizer import OptimizationRequest, PromptLlm, PromptOptimizer
from tests.test_mobile_service import image_bytes
from tests.test_mobile_service import setup as setup
from tests.test_prompt_optimizer import FakeLlm

SPLIT = {
    "OPENROUTER_API_KEY": "role-fixture",
    "OPENROUTER_VISION_MODEL": "vendor/eyes:free",
    "OPENROUTER_LANGUAGE_MODEL": "vendor/words:free",
}


def test_language_and_vision_resolve_independently():
    assert resolve_llm(SPLIT)["model"] == "vendor/words:free"
    assert resolve_llm(SPLIT)["vision"] is False
    assert resolve_llm(SPLIT, route="vision")["model"] == "vendor/eyes:free"
    assert resolve_llm(SPLIT, route="vision")["vision"] is True
    assert resolve_llm({**SPLIT, "OPENROUTER_LANGUAGE_MODEL": ""})["model"] == "vendor/eyes:free"
    with pytest.raises(ValueError):
        resolve_llm(SPLIT, route="unknown")


def test_old_single_model_migration_preserves_selection_without_losing_vision():
    words = {
        "OPENROUTER_API_KEY": "fixture",
        "OPENROUTER_MODEL": "vendor/words:free",
        "OPENROUTER_MODEL_VISION": "false",
    }
    assert resolve_llm(words)["model"] == "vendor/words:free"
    assert resolve_llm(words, route="vision")["model"] == FREE_MODEL
    eyes = {**words, "OPENROUTER_MODEL": "vendor/eyes:free", "OPENROUTER_MODEL_VISION": "true"}
    assert resolve_llm(eyes)["model"] == "vendor/eyes:free"
    assert resolve_llm(eyes, route="vision")["model"] == "vendor/eyes:free"


def test_settings_require_vision_and_allow_language_inheritance(tmp_path):
    settings = LlmSettings(tmp_path, main_root=tmp_path)
    with pytest.raises(ValueError):
        settings.save(api_key="fixture", vision_model="", language_model="")
    public = settings.save(
        api_key="fixture", vision_model="vendor/eyes:free", language_model="vendor/words:free"
    )
    assert public["vision_model"] == "vendor/eyes:free"
    assert public["language_model"] == "vendor/words:free"
    assert public["language_effective_model"] == "vendor/words:free"
    public = settings.save(vision_model="vendor/eyes:free", language_model="")
    assert public["language_model"] is None
    assert public["language_effective_model"] == "vendor/eyes:free"
    assert dotenv_values(settings.path)["OPENROUTER_LANGUAGE_MODEL"] == ""


def test_prompt_capability_remains_visual_with_language_override():
    assert not PromptLlm(SPLIT).vision_available
    capability = PromptOptimizer(None, values=lambda: dict(SPLIT)).capabilities()
    assert capability["available"] is True and capability["vision_available"] is True
    assert capability["model"] == "vendor/words:free"
    assert capability["vision_model"] == "vendor/eyes:free"


def test_prompt_requests_with_and_without_images_choose_distinct_routes(setup):
    selected = []

    def factory(values):
        route = values.get("_LLM_ROUTE", "language")
        selected.append(route)
        llm = FakeLlm()
        llm.model = route
        return llm

    service = setup[2]
    opt = PromptOptimizer(service, values=lambda: dict(SPLIT), llm_factory=factory)
    text = opt.optimize(OptimizationRequest(task="image", model="moss", text="红色狐狸"))
    picture = service.upload(image_bytes(), "reference.png")
    visual = opt.optimize(
        OptimizationRequest(task="edit", model="qwen", text="换红衣", image_ids=[picture["id"]])
    )
    assert selected == ["language", "vision"]
    assert text["model"] == "language" and visual["model"] == "vision"


def test_text_route_never_sends_images_to_the_language_model():
    from tests.test_openrouter_llm import fixture

    source, calls = fixture([], **SPLIT)
    with pytest.raises(ValueError, match="视觉"):
        list(
            source._stream(
                [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image_url",
                                "image_url": {"url": "data:image/png;base64,fixture"},
                            }
                        ],
                    }
                ],
                10,
                lambda: None,
            )
        )
    assert not calls


def test_actual_sdk_requests_keep_image_on_visual_route(setup):
    import json

    import httpx
    from openai import OpenAI

    from tests.test_openrouter_llm import event

    calls = []

    def handle(request):
        body = json.loads(request.content)
        calls.append(body)
        events = [
            event('{"text":"红色狐狸"}', model=body["model"]),
            event(reason="stop", model=body["model"]),
        ]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text="".join("data: " + json.dumps(item) + "\n\n" for item in events)
            + "data: [DONE]\n\n",
        )

    def client(**kwargs):
        return OpenAI(**kwargs, http_client=httpx.Client(transport=httpx.MockTransport(handle)))

    optimizer = PromptOptimizer(
        setup[2],
        values=lambda: dict(SPLIT),
        llm_factory=lambda values: PromptLlm(values, client=client),
    )
    optimizer.optimize(OptimizationRequest(task="image", model="moss", text="红色狐狸"))
    picture = setup[2].upload(image_bytes(), "reference.png")
    optimizer.optimize(
        OptimizationRequest(task="edit", model="qwen", text="换红衣", image_ids=[picture["id"]])
    )
    assert [call["model"] for call in calls] == ["vendor/words:free", "vendor/eyes:free"]
    assert not any(part["type"] == "image_url" for part in calls[0]["messages"][-1]["content"])
    assert any(part["type"] == "image_url" for part in calls[1]["messages"][-1]["content"])

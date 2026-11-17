"""所有 LLM 入口共用的渠道与回退策略，不读取凭据环境。"""

import json
import re

OPENROUTER_URL = "https://openrouter.ai/api/v1"
FREE_MODEL = "openrouter/free"
PAID_MODEL = "deepseek/deepseek-v4.1-flash-1017"
MODEL_ID = re.compile(r"^[A-Za-z0-9_~./:-]{1,200}$")


def openrouter_models(values):
    old = values.get("OPENROUTER_MODEL") or FREE_MODEL
    old_vision = old in {FREE_MODEL, PAID_MODEL} or values.get("OPENROUTER_MODEL_VISION") == "true"
    visual = values.get("OPENROUTER_VISION_MODEL", old if old_vision else FREE_MODEL)
    language = values.get("OPENROUTER_LANGUAGE_MODEL", None if old_vision else old)
    if language == "":
        language = None
    if not isinstance(visual, str) or not MODEL_ID.fullmatch(visual):
        raise ValueError("视觉多模态模型为必选项，模型 ID 无效")
    if language is not None and (not isinstance(language, str) or not MODEL_ID.fullmatch(language)):
        raise ValueError("纯语言模型 ID 无效")
    return {"vision_model": visual, "language_model": language}


def resolve_llm(values, *, route=None):
    route = route if route is not None else values.get("_LLM_ROUTE", "language")
    if not isinstance(route, str) or route not in {"language", "vision"}:
        raise ValueError("LLM 用途须为 language 或 vision")
    provider = values.get("LIVE_LLM_PROVIDER") or (
        "openrouter"
        if values.get("OPENROUTER_API_KEY") or not values.get("LIVE_LLM_BASE_URL")
        else "legacy"
    )
    if provider not in {"openrouter", "legacy"}:
        raise ValueError("LLM 渠道须为 openrouter 或 legacy")
    extra = json.loads(values.get("LIVE_LLM_EXTRA_BODY") or "{}")
    if not isinstance(extra, dict) or extra.keys() & {
        "model",
        "messages",
        "stream",
        "n",
        "stream_options",
    }:
        raise ValueError("LLM附加参数不能覆盖模型、消息或流式契约")
    if provider == "legacy":
        return {
            "provider": provider,
            "url": values.get("LIVE_LLM_BASE_URL") or "",
            "model": values.get("LIVE_LLM_MODEL") or "",
            "key": values.get("LIVE_LLM_API_KEY") or "",
            "extra": extra,
            "fallback": None,
            "policy": "legacy",
            "vision": None,
            "route": route,
        }
    policy = values.get("OPENROUTER_POLICY") or "free_first"
    if policy not in {"free_first", "free_only"}:
        raise ValueError("OpenRouter 策略须为 free_first 或 free_only")
    models = openrouter_models(values)
    model = (
        models["vision_model"]
        if route == "vision"
        else models["language_model"] or models["vision_model"]
    )
    extra = {
        key: value
        for key, value in extra.items()
        if key
        not in {
            "thinking",
            "reasoning_effort",
            "reasoning",
            "models",
            "provider",
            "plugins",
            "route",
            "response_format",
        }
    }
    extra["reasoning"] = {"exclude": True}
    extra["provider"] = {"require_parameters": True}
    fallback = PAID_MODEL if policy == "free_first" and model != PAID_MODEL else None
    if fallback:
        extra["models"] = [fallback]
    return {
        "provider": provider,
        "url": OPENROUTER_URL,
        "model": model,
        "key": values.get("OPENROUTER_API_KEY") or "",
        "extra": extra,
        "fallback": fallback,
        "policy": policy,
        "vision": model == models["vision_model"],
        "route": route,
    }

import json

import httpx
import pytest
from openai import OpenAI

from minimax.llm_policy import PAID_MODEL
from minimax.llm_text import LlmTextSource


def event(text=None, reason=None, model="vendor/free:free", **extra):
    return {
        "id": "fixture",
        "created": 1,
        "object": "chat.completion.chunk",
        "model": model,
        "choices": [
            {
                "index": 0,
                "delta": {"content": text, "reasoning": "private thought"},
                "finish_reason": reason,
            }
        ],
        **extra,
    }


def fixture(responses, *, done=True, **values):
    calls = []

    def handle(request):
        calls.append(json.loads(request.content))
        status, events = responses[len(calls) - 1]
        data = "".join("data: " + json.dumps(e) + "\n\n" for e in events) + (
            "data: [DONE]\n\n" if done else ""
        )
        return httpx.Response(status, headers={"content-type": "text/event-stream"}, text=data)

    def client(**kwargs):
        return OpenAI(**kwargs, http_client=httpx.Client(transport=httpx.MockTransport(handle)))

    return LlmTextSource({"OPENROUTER_API_KEY": "secret-fixture", **values}, client=client), calls


def test_free_success_routes_natively_and_records_actual_usage_without_reasoning():
    llm, calls = fixture(
        [
            (
                200,
                [
                    event("你好"),
                    event(
                        reason="stop",
                        usage={
                            "prompt_tokens": 12,
                            "completion_tokens": 2,
                            "total_tokens": 14,
                            "cost": 0,
                        },
                    ),
                ],
            )
        ]
    )
    usage = []
    assert list(llm.chat([{"role": "user", "content": "你好"}], on_usage=usage.append)) == ["你好"]
    assert calls[0]["model"] == "openrouter/free"
    assert calls[0]["models"] == [PAID_MODEL]
    assert calls[0]["reasoning"] == {"exclude": True}
    assert usage[0]["model"] == "vendor/free:free"
    assert usage[0]["cost_usd"] == 0
    assert usage[0]["fallback"] is False
    assert "private thought" not in json.dumps(usage)


def test_native_paid_success_is_not_repeated():
    llm, calls = fixture(
        [(200, [event("付费回答", model=PAID_MODEL), event(reason="stop", model=PAID_MODEL)])]
    )
    assert list(llm.fragments("主题")) == ["付费回答"]
    assert len(calls) == 1
    assert llm.last_usage["fallback"] is True


def test_empty_known_free_output_gets_exactly_one_paid_attempt():
    llm, calls = fixture(
        [
            (200, [event("  "), event(reason="stop")]),
            (200, [event("回答", model=PAID_MODEL), event(reason="stop", model=PAID_MODEL)]),
        ]
    )
    assert list(llm.fragments("主题")) == ["回答"]
    assert len(calls) == 2
    assert calls[1]["model"] == PAID_MODEL
    assert "models" not in calls[1]


@pytest.mark.parametrize(
    "events",
    [
        [event("片段"), event(reason="length")],
        [event(reason="stop", model=PAID_MODEL)],
        [event(reason="stop", model="openrouter/free")],
        [event(error={"code": 502, "message": "secret-fixture"}, reason="error")],
    ],
)
def test_no_replay_after_body_or_paid_or_unknown_or_ambiguous_error(events):
    llm, calls = fixture([(200, events)])
    with pytest.raises(ValueError) as error:
        list(llm.fragments("主题"))
    assert len(calls) == 1
    assert "secret-fixture" not in str(error.value)


def test_free_only_never_attempts_paid_even_for_empty_output():
    llm, calls = fixture([(200, [event(reason="stop")])], OPENROUTER_POLICY="free_only")
    with pytest.raises(ValueError):
        list(llm.fragments("主题"))
    assert len(calls) == 1 and "models" not in calls[0]


def test_buffered_json_validator_can_fallback_before_exposing_invalid_output():
    llm, calls = fixture(
        [
            (200, [event("invalid json"), event(reason="stop")]),
            (
                200,
                [event('{"text":"ok"}', model=PAID_MODEL), event(reason="stop", model=PAID_MODEL)],
            ),
        ]
    )
    assert list(llm._stream([], 2048, lambda: None, validator=json.loads)) == ['{"text":"ok"}']
    assert len(calls) == 2


def test_fallback_shares_wait_budget():
    llm, calls = fixture(
        [
            (200, [event(reason="stop")]),
            (200, [event("回答", model=PAID_MODEL), event(reason="stop", model=PAID_MODEL)]),
        ]
    )
    ticks = iter([0, 0, 0, 4, 4, 4, 4, 4, 4, 7])
    llm.clock = lambda: next(ticks)
    with pytest.raises(ValueError, match="6秒"):
        list(llm._stream([], 2048, lambda: None, wait_budget=6))
    assert len(calls) == 2


def test_unfinished_free_stream_eof_is_ambiguous_and_never_replayed():
    llm, calls = fixture([(200, [event()])], done=False)
    with pytest.raises(ValueError):
        list(llm.fragments("主题"))
    assert len(calls) == 1

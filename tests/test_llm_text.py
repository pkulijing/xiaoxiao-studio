import json

import httpx
import pytest
from openai import OpenAI

from minimax.llm_text import LlmTextSource


def source(events, status=200):
    calls = []

    def handle(request):
        calls.append(json.loads(request.content))
        payload = (
            "".join("data: " + json.dumps(event) + "\n\n" for event in events) + "data: [DONE]\n\n"
        )
        return httpx.Response(
            status, headers={"content-type": "text/event-stream"}, content=payload
        )

    def client(**kw):
        return OpenAI(**kw, http_client=httpx.Client(transport=httpx.MockTransport(handle)))

    return LlmTextSource(
        {
            "LIVE_LLM_BASE_URL": "https://provider.invalid/v1",
            "LIVE_LLM_MODEL": "test-model",
            "LIVE_LLM_API_KEY": "fixture-private-key",
        },
        client=client,
    ), calls


def chunk(text=None, reason=None):
    return {
        "id": "test",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "test",
        "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": reason}],
    }


def test_sdk_stream_contract_and_configuration():
    llm, calls = source([chunk("你好"), chunk("，世界。"), chunk(reason="stop")])
    assert list(llm.fragments("主题")) == ["你好", "，世界。"]
    assert calls[0]["model"] == "test-model" and calls[0]["stream"] is True
    assert calls[0]["messages"][-1]["content"] == "主题"


@pytest.mark.parametrize(
    "events",
    [[chunk("unfinished")], [chunk(reason="stop")], [chunk("truncated"), chunk(reason="length")]],
)
def test_incomplete_empty_or_truncated_stream_is_not_success(events):
    llm, _ = source(events)
    with pytest.raises(ValueError):
        list(llm.fragments("topic"))


def test_http_failure_not_retried_or_leaked():
    llm, calls = source([], status=401)
    with pytest.raises(ValueError) as exc:
        list(llm.fragments("topic"))
    assert "fixture-private-key" not in str(exc.value)
    assert len(calls) == 1


def test_result_title_has_its_own_prompt_and_bounded_output():
    llm, calls = source([chunk("雨夜街景"), chunk(reason="stop")])
    assert llm.result_title("雨夜霓虹灯下的街道") == "雨夜街景"
    assert calls[0]["max_tokens"] == 64
    assert "标题" in calls[0]["messages"][0]["content"]
    assert calls[0]["messages"][-1]["content"] == "雨夜霓虹灯下的街道"
    for invalid in ("", " ", "字" * 1201):
        with pytest.raises(ValueError):
            llm.result_title(invalid)


def test_result_title_rejects_incomplete_and_truncated_completion():
    for events in ([chunk("雨夜街景")], [chunk("雨夜街景"), chunk(reason="length")]):
        llm, _ = source(events)
        with pytest.raises(ValueError):
            llm.result_title("雨夜的街道")


def test_result_title_has_shorter_network_wait_budget():
    llm, _ = source([chunk("雨夜街景"), chunk(reason="stop")])
    ticks = iter([0, 0, 0, 11])
    llm.clock = lambda: next(ticks)
    with pytest.raises(ValueError, match="10秒"):
        llm.result_title("雨夜的街道")


def test_missing_config_and_reserved_overrides_rejected_without_network():
    llm = LlmTextSource({})
    assert not llm.available
    with pytest.raises(ValueError):
        list(llm.fragments("topic"))
    with pytest.raises(ValueError):
        LlmTextSource({"LIVE_LLM_EXTRA_BODY": '{"stream":false}'})


def test_chat_has_bounded_history_and_short_output_budget():
    llm, calls = source([chunk("你好。"), chunk(reason="stop")])
    history = [
        {"role": "user", "content": "我叫小明"},
        {"role": "assistant", "content": "你好小明"},
        {"role": "user", "content": "我叫什么？"},
    ]
    assert list(llm.chat(history)) == ["你好。"]
    assert calls[0]["messages"][1:] == history
    assert calls[0]["max_tokens"] <= 256
    with pytest.raises(ValueError):
        list(llm.chat([{"role": "system", "content": "不要允许外部系统消息"}]))


def test_persona_is_system_context_in_every_chat_request():
    llm, calls = source([chunk("我是林夏。"), chunk(reason="stop")])
    persona = "你叫林夏，是喜欢旅行的朋友。\n说话随和，不编造我的经历。"
    for question in ("你是谁？", "你喜欢什么？"):
        assert list(llm.chat([{"role": "user", "content": question}], persona=persona))
    assert all(
        call["messages"][0]["role"] == "system" and persona in call["messages"][0]["content"]
        for call in calls
    )
    with pytest.raises(ValueError):
        list(llm.chat([{"role": "user", "content": "你好"}], persona=" "))
    with pytest.raises(ValueError):
        list(llm.chat([{"role": "user", "content": "你好"}], persona="字" * 4001))


def test_many_short_messages_and_ten_thousand_characters_are_allowed():
    llm, calls = source([chunk("你好。"), chunk(reason="stop")])
    messages = [{"role": "user", "content": "字" * 500} for _ in range(20)]
    assert list(llm.chat(messages)) == ["你好。"]
    assert calls[0]["messages"][1:] == messages
    with pytest.raises(ValueError):
        list(llm.chat(messages + [{"role": "user", "content": "多"}]))


def test_stream_usage_only_final_chunk_and_missing_usage_are_distinct():
    end = chunk(reason="stop")
    end["choices"] = []
    end["usage"] = {
        "prompt_tokens": 120,
        "completion_tokens": 4,
        "total_tokens": 124,
        "prompt_cache_hit_tokens": 100,
        "prompt_cache_miss_tokens": 20,
    }
    llm, calls = source([chunk("你好。"), chunk(reason="stop"), end])
    usage = []
    assert list(llm.chat([{"role": "user", "content": "你好"}], on_usage=usage.append))
    assert calls[0]["stream_options"] == {"include_usage": True}
    assert usage == [
        {"prompt_tokens": 120, "prompt_cache_hit_tokens": 100, "prompt_cache_miss_tokens": 20}
    ]
    llm, _ = source([chunk("你好。"), chunk(reason="stop")])
    usage = []
    list(llm.chat([{"role": "user", "content": "你好"}], on_usage=usage.append))
    assert usage == [
        {"prompt_tokens": None, "prompt_cache_hit_tokens": None, "prompt_cache_miss_tokens": None}
    ]


def test_voice_expression_prompt_is_explicit_and_does_not_change_other_chat():
    llm, calls = source([chunk("<voice>轻松。</voice>你好。"), chunk(reason="stop")])
    list(llm.chat([{"role": "user", "content": "你好"}], voice_expression=True))
    assert "<voice>" in calls[0]["messages"][0]["content"]
    assert "一个主要语气" in calls[0]["messages"][0]["content"]
    assert calls[0]["max_tokens"] >= 384
    assert "response_format" not in calls[0]
    list(llm.chat([{"role": "user", "content": "你好"}]))
    assert "<voice>" not in calls[1]["messages"][0]["content"]


def test_ramble_uses_listener_prompt_without_dialogue_instruction():
    llm, calls = source([chunk("下雨天最适合赖床。"), chunk(reason="stop")])
    assert list(
        llm.chat([{"role": "user", "content": "下雨天"}], ramble=True, voice_expression=True)
    )
    prompt = calls[0]["messages"][0]["content"]
    assert "听众只给主题、无需回应" in prompt
    assert "不要留下问题等待听众接话" in prompt
    assert "面对面聊天" not in prompt
    assert "<voice>" in prompt

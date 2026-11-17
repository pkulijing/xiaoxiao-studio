import json

import httpx
import pytest
from openai import OpenAI

from minimax.voice_agent_text import VoiceAgentText


def chunk(content=None, tools=None, finish=None):
    return {
        "id": "test",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "test",
        "choices": [
            {
                "index": 0,
                "delta": {"content": content, "tool_calls": tools},
                "finish_reason": finish,
            }
        ],
    }


def tool(arguments, **kw):
    return {
        "index": 0,
        "id": "call-1",
        "type": "function",
        "function": {"name": "edit_character_image", "arguments": arguments},
        **kw,
    }


def source(responses, submit, **values):
    calls = []

    def handle(request):
        calls.append(json.loads(request.content))
        events = responses[len(calls) - 1]
        data = "".join("data: " + json.dumps(e) + "\n\n" for e in events) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=data)

    def client(**kw):
        return OpenAI(**kw, http_client=httpx.Client(transport=httpx.MockTransport(handle)))

    return VoiceAgentText(
        {
            "LIVE_LLM_BASE_URL": "https://fixture.invalid",
            "LIVE_LLM_MODEL": "test",
            "LIVE_LLM_API_KEY": "fixture-key",
            **values,
        },
        submit=submit,
        context=lambda: "无图片任务",
        client=client,
    ), calls


def test_fragmented_tool_is_executed_once_then_receipt_returned_to_model():
    submitted = []
    llm, calls = source(
        [
            [
                chunk(tools=[tool('{"prompt":"蓝')]),
                chunk(tools=[{"index": 0, "function": {"arguments": '毛衣"}'}}]),
                chunk(finish="tool_calls"),
            ],
            [chunk("正在为你准备照片。"), chunk(finish="stop")],
        ],
        lambda p: submitted.append(p) or {"status": "queued", "task_id": "task-1"},
    )
    assert list(llm.chat([{"role": "user", "content": "发一张蓝毛衣照片"}], persona="朋友")) == [
        "正在为你准备照片。"
    ]
    assert submitted == ["蓝毛衣"]
    assert calls[1]["messages"][-1]["role"] == "tool"
    assert json.loads(calls[1]["messages"][-1]["content"])["status"] == "queued"
    assert calls[1]["tool_choice"] == "none"
    assert all(c["stream"] for c in calls)


@pytest.mark.parametrize(
    "events",
    [
        [chunk(tools=[tool("{bad")]), chunk(finish="tool_calls")],
        [chunk(tools=[tool('{"prompt":"blue"}')])],
        [chunk(tools=[tool('{"prompt":"blue","path":"/tmp/x"}')]), chunk(finish="tool_calls")],
        [
            chunk(
                tools=[tool('{"prompt":"blue"}'), tool('{"prompt":"red"}', index=1, id="call-2")]
            ),
            chunk(finish="tool_calls"),
        ],
    ],
)
def test_invalid_incomplete_or_multiple_tools_have_no_side_effect(events):
    submitted = []
    llm, _ = source([events], lambda p: submitted.append(p))
    with pytest.raises(ValueError):
        list(llm.chat([{"role": "user", "content": "照片"}], persona="朋友"))
    assert submitted == []


def test_normal_chat_does_not_start_image_task():
    llm, calls = source(
        [[chunk("你好。"), chunk(finish="stop")]], lambda _: pytest.fail("unexpected tool")
    )
    assert list(llm.chat([{"role": "user", "content": "你好"}], persona="朋友")) == ["你好。"]
    assert len(calls) == 1


def test_agent_instructions_do_not_promise_automatic_queue_or_answer_old_questions():
    llm, calls = source(
        [[chunk("你好。"), chunk(finish="stop")]], lambda _: pytest.fail("unexpected tool")
    )
    list(llm.chat([{"role": "user", "content": "你好"}], persona="朋友"))
    system = calls[0]["messages"][0]["content"]
    assert "没有自动排队" in system
    assert "只回答最新问题" in system


def test_dynamic_context_does_not_change_system_and_tool_requests_report_usage():
    first = chunk(finish="tool_calls")
    first["usage"] = {
        "prompt_tokens": 100,
        "completion_tokens": 2,
        "total_tokens": 102,
        "prompt_cache_hit_tokens": 80,
        "prompt_cache_miss_tokens": 20,
    }
    last = chunk(finish="stop")
    last["usage"] = {
        "prompt_tokens": 140,
        "completion_tokens": 2,
        "total_tokens": 142,
        "prompt_cache_hit_tokens": 100,
        "prompt_cache_miss_tokens": 40,
    }
    llm, calls = source(
        [[chunk(tools=[tool('{"prompt":"白衣"}')]), first], [chunk("正在准备。"), last]],
        lambda _: {"status": "queued"},
    )
    llm.context = lambda: pytest.fail("dynamic context must be captured by controller")
    usage = []
    assert list(llm.chat([{"role": "user", "content": "照片"}], on_usage=usage.append))
    assert calls[0]["messages"][0] == calls[1]["messages"][0]
    assert [u["prompt_cache_hit_tokens"] for u in usage] == [80, 100]
    assert all(c["stream_options"]["include_usage"] for c in calls)


def test_closed_agent_stream_reports_unknown_usage_once():
    llm, _ = source([[chunk("你好。"), chunk(finish="stop")]], lambda _: None)
    usage = []
    stream = llm.chat([{"role": "user", "content": "你好"}], on_usage=usage.append)
    assert next(stream) == "你好。"
    stream.close()
    assert usage == [
        {"prompt_tokens": None, "prompt_cache_hit_tokens": None, "prompt_cache_miss_tokens": None}
    ]


def test_openrouter_agent_exposes_paid_route_and_cost_without_replaying_tools():
    from minimax.llm_policy import PAID_MODEL

    first, end = chunk("你好。"), chunk(finish="stop")
    first["model"] = end["model"] = PAID_MODEL
    end["usage"] = {"prompt_tokens": 12, "completion_tokens": 2, "total_tokens": 14, "cost": 0.001}
    llm, calls = source(
        [[first, end]], lambda _: pytest.fail("unexpected tool"), OPENROUTER_API_KEY="fixture"
    )
    usage = []
    assert list(llm.chat([{"role": "user", "content": "你好"}], on_usage=usage.append)) == [
        "你好。"
    ]
    assert usage[0]["model"] == PAID_MODEL
    assert usage[0]["cost_usd"] == 0.001
    assert usage[0]["fallback"] is True
    assert llm.last_usage == usage[0]
    assert calls[0]["models"] == [PAID_MODEL] and len(calls) == 1

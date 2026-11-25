import pytest

from tests.test_voice_agent_text import chunk, source, tool


def test_agent_records_actual_requests_chunks_tool_receipt_and_finish():
    events = []
    llm, calls = source(
        [
            [chunk(tools=[tool('{"prompt":"blue"}')]), chunk(finish="tool_calls")],
            [chunk("正在准备。"), chunk(finish="stop")],
        ],
        lambda _: {"status": "queued", "task_id": "image-one"},
    )
    assert list(llm.chat([{"role": "user", "content": "照片"}], on_diagnostic=events.append))
    requests = [e for e in events if e["kind"] == "request"]
    assert len(requests) == 2
    assert requests[0]["request"] == calls[0]
    assert requests[0]["request_id"] != requests[1]["request_id"]
    assert [e["status"] for e in events if e["kind"] == "end"] == ["completed", "completed"]
    assert [e["receipt"]["task_id"] for e in events if e["kind"] == "tool_result"] == ["image-one"]
    assert any(
        e["kind"] == "chunk" and e["chunk"]["choices"][0].get("finish_reason") == "tool_calls"
        for e in events
    )


def test_agent_closed_stream_retains_received_content_and_marks_incomplete():
    events = []
    llm, _ = source([[chunk("你好。"), chunk(finish="stop")]], lambda _: None)
    stream = llm.chat([{"role": "user", "content": "你好"}], on_diagnostic=events.append)
    assert next(stream) == "你好。"
    stream.close()
    assert events[-1]["kind"] == "end"
    assert events[-1]["status"] == "closed"
    assert any(e["kind"] == "chunk" for e in events)


def test_agent_invalid_tool_records_error_without_executing():
    events = []
    llm, _ = source(
        [[chunk(tools=[tool("{bad")]), chunk(finish="tool_calls")]],
        lambda _: pytest.fail("unexpected tool"),
    )
    with pytest.raises(ValueError):
        list(llm.chat([{"role": "user", "content": "照片"}], on_diagnostic=events.append))
    assert events[-1]["status"] == "error"


def test_diagnostic_failure_does_not_break_answer():
    def fail(_):
        raise OSError("disk full")

    llm, _ = source([[chunk("你好。"), chunk(finish="stop")]], lambda _: None)
    assert list(llm.chat([{"role": "user", "content": "你好"}], on_diagnostic=fail)) == ["你好。"]


def test_plain_voice_records_response_refusal_finish_and_usage_without_reasoning_or_key():
    from tests.test_llm_text import chunk as text_chunk
    from tests.test_llm_text import source as text_source

    first = text_chunk("fixture-private-key")
    first["choices"][0]["delta"].update(
        refusal="provider refusal", reasoning_content="private thought"
    )
    last = text_chunk(reason="stop")
    last["usage"] = {"prompt_tokens": 20, "completion_tokens": 3, "total_tokens": 23}
    llm, calls = text_source([first, last])
    events = []
    assert list(llm.chat([{"role": "user", "content": "hello"}], on_diagnostic=events.append))
    assert events[0]["request"] == calls[0]
    assert events[-1]["status"] == "completed"
    import json

    text = json.dumps(events)
    assert "fixture-private-key" not in text
    assert "private thought" not in text
    assert "provider refusal" in text
    assert any(e.get("chunk", {}).get("usage", {}).get("total_tokens") == 23 for e in events)


def test_http_error_records_safe_error_metadata_and_request():
    from tests.test_llm_text import source as text_source

    llm, _ = text_source([], status=401)
    events = []
    with pytest.raises(ValueError):
        list(llm.chat([{"role": "user", "content": "hello"}], on_diagnostic=events.append))
    assert events[0]["kind"] == "request"
    assert events[-1]["status"] == "error"
    assert events[-1]["error"]["type"] == "AuthenticationError"
    assert events[-1]["error"]["status_code"] == 401
    assert events[-1]["error"]["body"] == "data: [DONE]"


def test_plain_truncated_response_records_finish_reason_and_error():
    from tests.test_llm_text import chunk as text_chunk
    from tests.test_llm_text import source as text_source

    llm, _ = text_source([text_chunk("partial"), text_chunk(reason="length")])
    events = []
    with pytest.raises(ValueError):
        list(llm.chat([{"role": "user", "content": "hello"}], on_diagnostic=events.append))
    assert events[-1]["status"] == "error"
    assert events[-2]["chunk"]["choices"][0]["finish_reason"] == "length"


def test_stream_provider_error_body_is_preserved_with_credentials_scrubbed():
    from tests.test_llm_text import chunk as text_chunk
    from tests.test_llm_text import source as text_source

    error = {
        "error": {
            "message": "provider failure fixture-private-key",
            "type": "provider_error",
            "code": "content_filter",
            "api_key": "fixture-private-key",
        }
    }
    llm, _ = text_source([text_chunk("partial"), error])
    events = []
    with pytest.raises(ValueError):
        list(llm.chat([{"role": "user", "content": "hello"}], on_diagnostic=events.append))
    body = events[-1]["error"]["body"]
    assert body["code"] == "content_filter"
    assert body["message"] == "provider failure [REDACTED]"
    assert "api_key" not in body

from tests.test_mobile_service import setup as setup
from tests.test_voice_calls import call as call
from tests.test_voice_calls import speak, until


def test_controller_wires_request_events_to_independent_store(call):
    connection, runner, service = call
    original = runner.answer

    def answer(messages, emit, check, alive):
        for event in (
            {"kind": "request", "request_id": "integration", "request": {"messages": messages}},
            {"kind": "end", "request_id": "integration", "status": "completed"},
        ):
            emit({"event": "llm_diagnostic", "diagnostic": event})
        original(messages, emit, check, alive)

    runner.answer = answer
    speak(connection)
    event, _ = until(connection, "turn_end")
    assert event["status"] == "completed"
    turns = service.voice_diagnostics.read(connection.job_id)["turns"]
    assert turns[0]["turn_id"] == event["turn_id"]
    assert [e["kind"] for e in turns[0]["requests"][0]["events"]] == ["request", "end"]
    assert "messages" not in service.get_job(connection.job_id)["chat_turns"][0]


def test_failed_diagnostic_write_does_not_stop_voice_and_reports_error(call, monkeypatch):
    connection, runner, service = call
    original = runner.answer
    monkeypatch.setattr(service.voice_diagnostics, "record", lambda *args: False)

    def answer(messages, emit, check, alive):
        emit({"event": "llm_diagnostic", "diagnostic": {"kind": "request", "request_id": "bad"}})
        original(messages, emit, check, alive)

    runner.answer = answer
    speak(connection)
    event, _ = until(connection, "turn_end")
    assert event["status"] == "completed"
    assert service.get_job(connection.job_id)["chat_turns"][0]["llm_diagnostic_error"]


def test_repeated_storage_failure_does_not_fill_notification_queue_or_stop_call(call, monkeypatch):
    import threading

    connection, runner, service = call
    original = runner.answer
    produced, release = threading.Event(), threading.Event()
    monkeypatch.setattr(service.voice_diagnostics, "record", lambda *args: False)

    def answer(messages, emit, check, alive):
        try:
            for _ in range(257):
                emit(
                    {
                        "event": "llm_diagnostic",
                        "diagnostic": {"kind": "chunk", "request_id": "bad"},
                    }
                )
        finally:
            produced.set()
        assert release.wait(2)
        original(messages, emit, check, alive)

    runner.answer = answer
    speak(connection)
    assert produced.wait(2)
    release.set()
    assert not connection.stop.is_set()
    assert connection.events.qsize() < 20
    event, events = until(connection, "turn_end")
    assert event["status"] == "completed"
    assert len([e for e in events if e["type"] == "diagnostic_error"]) == 1

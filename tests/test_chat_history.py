import copy

import pytest

from minimax.chat_history import ChatHistory, context_limit, llm_values


def turn(index, user="问" * 5, reply="答" * 5, **kw):
    return {"id": str(index), "user": user, "reply": reply, "status": "completed", **kw}


def test_no_turn_limit_and_append_only_prefix():
    job = {"chat_turns": [turn(i) for i in range(9)]}
    history = ChatHistory(10000)
    first = history.select(job, job["chat_turns"][7])
    second = history.select(job, job["chat_turns"][8])
    assert len(first) == 15 and len(second) == 17
    assert second[: len(first)] == first
    assert job["llm_context_start"] == 0


def test_exact_budget_then_batch_trim_and_restore_does_not_slide_or_resurrect():
    job = {"chat_turns": [turn(i) for i in range(6)]}
    history = ChatHistory(55)
    assert len(history.select(job, job["chat_turns"][-1])) == 11
    job["chat_turns"].append(turn(6))
    messages = history.select(job, job["chat_turns"][-1])
    assert job["llm_context_start"] == 3
    assert sum(len(m["content"]) for m in messages) == 35
    restored = copy.deepcopy(job)
    restored["chat_turns"].append(turn(7))
    following = history.select(restored, restored["chat_turns"][-1])
    assert restored["llm_context_start"] == 3
    assert following[: len(messages)] == messages
    assert len(restored["chat_turns"]) == 8


def test_oversize_current_question_is_not_truncated_or_committed():
    current = turn(1, user="字" * 11)
    job = {"chat_turns": [current]}
    with pytest.raises(ValueError, match="当前问题"):
        ChatHistory(10).select(job, current)
    assert "llm_context_start" not in job
    assert current["user"] == "字" * 11


def test_voice_keeps_users_and_only_heard_answers_and_excludes_future_turns():
    job = {
        "chat_turns": [
            turn(0, status="interrupted"),
            turn(1, heard_complete=False),
            turn(2, heard_complete=True),
            turn(3),
            turn(4, user="未来问题"),
        ]
    }
    messages = ChatHistory(100).select(job, job["chat_turns"][3], voice=True)
    assert [m["role"] for m in messages] == ["user", "user", "user", "assistant", "user"]
    assert "未来问题" not in str(messages)
    avatar = ChatHistory(100).select(job, job["chat_turns"][3])
    assert [m["role"] for m in avatar] == ["user", "assistant", "user", "assistant", "user"]


def test_image_snapshot_is_frozen_per_turn_and_counts_towards_budget():
    current = turn(0, user="照片")
    job = {"chat_turns": [current]}
    history = ChatHistory(200)
    first = history.select(job, current, voice=True, image_context='[{"status":"generating"}]')
    second = history.select(job, current, voice=True, image_context='[{"status":"completed"}]')
    assert first == second
    assert "generating" in first[0]["content"]
    with pytest.raises(ValueError, match="当前问题"):
        ChatHistory(5).select(job, current, voice=True)


@pytest.mark.parametrize("value", ["0", "-1", "1.5", "wrong", "", None])
def test_invalid_budget_is_rejected(value):
    with pytest.raises(ValueError, match="LIVE_LLM_CONTEXT_MAX_CHARS"):
        context_limit({"LIVE_LLM_CONTEXT_MAX_CHARS": value})


def test_default_and_custom_budget():
    assert context_limit({}) == 10000
    assert context_limit({"LIVE_LLM_CONTEXT_MAX_CHARS": "20000"}) == 20000


def test_worktree_configuration_overrides_main_and_missing_file_falls_back(tmp_path, monkeypatch):
    main, work = tmp_path / "main", tmp_path / "work"
    main.mkdir()
    work.mkdir()
    monkeypatch.setattr("minimax.chat_history.main_checkout", lambda _: main)
    (main / ".env.local").write_text(
        "LIVE_LLM_CONTEXT_MAX_CHARS=2000\nLIVE_LLM_MODEL=fixture-model\n"
    )
    assert context_limit(llm_values(work)) == 2000
    (work / ".env.local").write_text("LIVE_LLM_CONTEXT_MAX_CHARS=10000\n")
    assert context_limit(llm_values(work)) == 10000
    assert llm_values(work)["LIVE_LLM_MODEL"] == "fixture-model"


def test_non_git_configuration_root_uses_local_file(tmp_path, monkeypatch):
    def missing(_):
        raise RuntimeError("fixture is not a repository")

    monkeypatch.setattr("minimax.chat_history.main_checkout", missing)
    (tmp_path / ".env.local").write_text("LIVE_LLM_CONTEXT_MAX_CHARS=1500\n")
    assert context_limit(llm_values(tmp_path)) == 1500

import json

import pytest
from dotenv import dotenv_values

from minimax.llm_policy import resolve_llm
from minimax.llm_settings import LlmSettings


def test_default_is_openrouter_free_first_with_one_paid_fallback():
    policy = resolve_llm({"OPENROUTER_API_KEY": "fixture-key"})
    assert policy["provider"] == "openrouter"
    assert policy["url"] == "https://openrouter.ai/api/v1"
    assert policy["model"] == "openrouter/free"
    assert policy["fallback"] == "deepseek/deepseek-v4.1-flash-1017"
    assert policy["key"] == "fixture-key"
    assert policy["extra"]["models"] == [policy["fallback"]]
    assert "thinking" not in policy["extra"]


def test_legacy_config_is_available_until_migration_and_can_be_selected_explicitly():
    legacy = {
        "LIVE_LLM_BASE_URL": "https://api.deepseek.com",
        "LIVE_LLM_MODEL": "deepseek-flash",
        "LIVE_LLM_API_KEY": "old-fixture",
    }
    assert resolve_llm(legacy)["provider"] == "legacy"
    assert resolve_llm({**legacy, "OPENROUTER_API_KEY": "fixture-new"})["provider"] == "openrouter"
    assert (
        resolve_llm({**legacy, "OPENROUTER_API_KEY": "fixture-new", "LIVE_LLM_PROVIDER": "legacy"})[
            "key"
        ]
        == "old-fixture"
    )
    missing = resolve_llm({**legacy, "LIVE_LLM_PROVIDER": "openrouter"})
    assert missing["key"] == ""
    assert missing["provider"] == "openrouter"


def test_free_only_and_reserved_routing_cannot_be_overridden_by_legacy_extras():
    policy = resolve_llm(
        {
            "OPENROUTER_API_KEY": "fixture",
            "OPENROUTER_POLICY": "free_only",
            "LIVE_LLM_EXTRA_BODY": '{"thinking":{"type":"disabled"},"models":["expensive/model"]}',
        }
    )
    assert policy["fallback"] is None
    assert "models" not in policy["extra"]
    assert "thinking" not in policy["extra"]
    with pytest.raises(ValueError):
        resolve_llm({"LIVE_LLM_PROVIDER": "invalid"})


def test_save_preserves_old_settings_and_never_returns_key(tmp_path):
    path = tmp_path / ".env.local"
    path.write_text(
        "# keep this comment\nMOBILE_PASSWORD='fixture-password'\nLIVE_LLM_API_KEY='legacy-fixture'\n"
    )
    settings = LlmSettings(tmp_path, main_root=tmp_path)
    result = settings.save(
        api_key="new-fixture",
        provider="openrouter",
        policy="free_first",
        model="openrouter/free",
        vision=True,
    )
    values = dotenv_values(path, interpolate=False)
    assert values["OPENROUTER_API_KEY"] == "new-fixture"
    assert values["LIVE_LLM_API_KEY"] == "legacy-fixture"
    assert values["MOBILE_PASSWORD"] == "fixture-password"
    assert "keep this comment" in path.read_text()
    assert path.stat().st_mode & 0o777 == 0o600
    assert result["key_configured"] is True
    assert "new-fixture" not in json.dumps(result)
    settings.save(
        api_key="", provider="openrouter", policy="free_only", model="openrouter/free", vision=True
    )
    assert dotenv_values(path)["OPENROUTER_API_KEY"] == "new-fixture"


@pytest.mark.parametrize("key", ["bad\nvalue", " bad", "bad value", "bad\x00value"])
def test_reject_invalid_key_without_writing(tmp_path, key):
    path = tmp_path / ".env.local"
    path.write_text("OTHER=value\n")
    with pytest.raises(ValueError):
        LlmSettings(tmp_path, main_root=tmp_path).save(
            api_key=key,
            provider="openrouter",
            policy="free_first",
            model="openrouter/free",
            vision=True,
        )
    assert path.read_text() == "OTHER=value\n"


def test_failed_save_is_atomic(tmp_path, monkeypatch):
    path = tmp_path / ".env.local"
    path.write_text("OTHER=value\n")
    before = path.read_bytes()

    def fail(*args):
        raise OSError("fixture failure")

    monkeypatch.setattr("minimax.llm_settings.os.replace", fail)
    with pytest.raises(ValueError):
        LlmSettings(tmp_path, main_root=tmp_path).save(
            api_key="fixture",
            provider="openrouter",
            policy="free_first",
            model="openrouter/free",
            vision=True,
        )
    assert path.read_bytes() == before


def test_worktree_writes_shared_main_config_and_refuses_local_override(tmp_path):
    main, tree = tmp_path / "main", tmp_path / "tree"
    main.mkdir()
    tree.mkdir()
    settings = LlmSettings(tree, main_root=main)
    settings.save(
        api_key="fixture",
        provider="openrouter",
        policy="free_first",
        model="openrouter/free",
        vision=True,
    )
    assert (main / ".env.local").exists()
    assert not (tree / ".env.local").exists()
    (tree / ".env.local").write_text("OPENROUTER_API_KEY=local-fixture\n")
    with pytest.raises(ValueError, match="覆盖"):
        settings.save(
            api_key="different",
            provider="openrouter",
            policy="free_first",
            model="openrouter/free",
            vision=True,
        )


def test_symlink_config_is_not_overwritten(tmp_path):
    target = tmp_path / "target"
    target.write_text("OTHER=value\n")
    (tmp_path / ".env.local").symlink_to(target)
    with pytest.raises(ValueError):
        LlmSettings(tmp_path, main_root=tmp_path).save(
            api_key="fixture",
            provider="openrouter",
            policy="free_first",
            model="openrouter/free",
            vision=True,
        )
    assert target.read_text() == "OTHER=value\n"

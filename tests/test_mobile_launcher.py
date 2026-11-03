"""启动配置不能继承宿主凭据或猜测远程入口。"""

import pytest

from minimax.mobile_launcher import MobileLauncher


@pytest.fixture(autouse=True)
def clean_launcher_environment(monkeypatch):
    for key in MobileLauncher.KEYS:
        monkeypatch.delenv(key, raising=False)


def test_init_preserves_existing_env_and_creates_private_password(tmp_path, monkeypatch):
    monkeypatch.delenv("MOBILE_PASSWORD", raising=False)
    monkeypatch.delenv("MOBILE_HOST", raising=False)
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".env.local").write_text("EXISTING=value\n")
    launcher = MobileLauncher(root, root)
    launcher.initialize()
    first = (root / ".env.local").read_text()
    launcher.initialize()
    assert (root / ".env.local").read_text() == first
    assert "EXISTING=value" in first
    assert "MOBILE_PASSWORD=" in first
    assert (root / ".env.local").stat().st_mode & 0o777 == 0o600
    config, host, port = launcher.configuration()
    assert config.password
    assert host == "127.0.0.1"
    assert port == 8189


def test_worktree_falls_back_to_main_env(tmp_path, monkeypatch):
    for key in (
        "MOBILE_PASSWORD",
        "MOBILE_HOST",
        "MOBILE_ALLOWED_HOSTS",
        "MOBILE_PORT",
        "COMFY_URL",
    ):
        monkeypatch.delenv(key, raising=False)
    root, main = tmp_path / "wt", tmp_path / "main"
    root.mkdir()
    main.mkdir()
    (main / ".env.local").write_text("MOBILE_PASSWORD=secret\nMOBILE_HOST=100.64.0.2\n")
    config, host, _ = MobileLauncher(root, main).configuration()
    assert host == "100.64.0.2"
    assert "100.64.0.2" in config.allowed_hosts
    assert config.comfy_dir == main / "third_party" / "ComfyUI"
    assert config.data_dir == main / ".mobile-data"


def test_public_bind_requires_explicit_hosts(tmp_path, monkeypatch):
    monkeypatch.setenv("MOBILE_PASSWORD", "secret")
    monkeypatch.setenv("MOBILE_HOST", "0.0.0.0")
    monkeypatch.delenv("MOBILE_ALLOWED_HOSTS", raising=False)
    with pytest.raises(ValueError, match="MOBILE_ALLOWED_HOSTS"):
        MobileLauncher(tmp_path, tmp_path).configuration()


def test_password_with_dollar_and_quotes_survives_restart(tmp_path, monkeypatch):
    from minimax.mobile_service import MobileConfig, MobileService

    monkeypatch.setenv("HOME", "/fixed-test-home")
    path = tmp_path / ".env.local"
    path.write_text("MOBILE_PASSWORD=before-change\n")
    config = MobileConfig(
        tmp_path, tmp_path / "comfy", tmp_path / "data", "before-change", password_file=path
    )
    service = MobileService(config)
    password = "画室${HOME}'\\秘密"
    service.change_password(password)
    assert MobileLauncher(tmp_path, tmp_path).configuration()[0].password == password
    service.close()

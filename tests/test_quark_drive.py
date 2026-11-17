"""夸克 CLI 协议、资料来源与网站编排契约；不使用真实账号或网络。"""

import json
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from minimax.quark_drive import QuarkCLI, QuarkError, QuarkLibrary, file_items, share_url


def result(data=None, **values):
    return {"type": "result", "code": 0, "msg": "成功", "data": data or {}, **values}


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.test/s/abc",
        "http://pan.quark.cn/s/abc",
        "https://pan.quark.cn.evil.test/s/abc",
        "https://user@pan.quark.cn/s/abc",
        "https://pan.quark.cn:444/s/abc",
    ],
)
def test_reject_untrusted_share_url(url):
    with pytest.raises(ValueError):
        share_url(url)


def test_share_url_keeps_only_explicit_passcode():
    assert (
        share_url("https://pan.quark.cn/s/abc?pwd=old&tracking=1", "abcd")
        == "https://pan.quark.cn/s/abc?pwd=abcd"
    )


def test_native_composite_fid_is_preserved():
    value = file_items(
        [{"fid": "~1encoded-v2|cloud-file", "filename": "说明.md", "file_type": "1", "size": 10}]
    )
    assert value[0]["fid"] == "~1encoded-v2|cloud-file"


def test_cli_protocol_and_argv(tmp_path):
    script = tmp_path / "cli.py"
    script.write_text(
        "import json,sys\nprint(json.dumps({'type':'progress','data':{'percent':20}}))\nprint(json.dumps({'type':'result','code':0,'msg':'成功','data':{'argv':sys.argv[1:]}}))\n"
    )
    cli = QuarkCLI(script, sys.executable)
    value = cli.run(
        ["share-detail", "--url", "https://pan.quark.cn/s/abc?pwd=x"], tmp_path, threading.Event()
    )
    assert value["data"]["argv"] == ["share-detail", "--url", "https://pan.quark.cn/s/abc?pwd=x"]


def test_cli_uses_same_authorized_channel_in_standalone_server(tmp_path, monkeypatch):
    monkeypatch.delenv("CODEX_ENV", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("LIVE_LLM_API_KEY", "private-test-key")
    script = tmp_path / "cli.py"
    script.write_text(
        "import os,json\nprint(json.dumps({'type':'result','code':0,'data':{k:os.environ.get(k) for k in ['CODEX_ENV','CLAUDECODE','LIVE_LLM_API_KEY']}}))\n"
    )
    value = QuarkCLI(script, sys.executable).run(["get-user-info"], tmp_path, threading.Event())
    assert value["data"] == {"CODEX_ENV": "1", "CLAUDECODE": None, "LIVE_LLM_API_KEY": None}


@pytest.mark.parametrize(
    "stdout,exitcode",
    [
        ("not json", 0),
        ('{"type":"result","code":-103,"msg":"未登录","data":{}}', 0),
        ('{"type":"progress","data":{}}', 0),
        ('{"type":"result","code":0,"data":{}}', 1),
    ],
)
def test_exit_zero_is_not_business_success(tmp_path, stdout, exitcode):
    script = tmp_path / "cli.py"
    script.write_text(f"import sys\nprint({stdout!r})\nsys.exit({exitcode})\n")
    with pytest.raises(QuarkError):
        QuarkCLI(script, sys.executable).run(["get-user-info"], tmp_path, threading.Event())


def test_timeout_reaps_process(tmp_path):
    script = tmp_path / "cli.py"
    script.write_text("import time\ntime.sleep(30)\n")
    start = time.monotonic()
    with pytest.raises(QuarkError, match="超时"):
        QuarkCLI(script, sys.executable).run(
            ["get-user-info"], tmp_path, threading.Event(), timeout=0.15
        )
    assert time.monotonic() - start < 4


def test_cancelled_before_start_has_no_side_effect(tmp_path, monkeypatch):
    script = tmp_path / "cli.py"
    marker = tmp_path / "started"
    script.write_text(f"from pathlib import Path\nPath({str(marker)!r}).touch()\n")
    event = threading.Event()
    event.set()
    monkeypatch.setattr(
        "minimax.quark_drive.subprocess.Popen",
        lambda *args, **kwargs: pytest.fail("已取消任务不应启动进程"),
    )
    with pytest.raises(QuarkError, match="停止"):
        QuarkCLI(script, sys.executable).run(["saveas"], tmp_path, event)
    assert not marker.exists()


def test_task_directory_failure_does_not_block_following_tasks(tmp_path, monkeypatch):
    library = QuarkLibrary(tmp_path, FakeCLI())
    original = Path.mkdir

    def mkdir(path, *args, **kwargs):
        if path.parent == tmp_path / "tasks":
            raise OSError("disk full")
        return original(path, *args, **kwargs)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(Path, "mkdir", mkdir)
            task = wait(library, library.submit("account"))
            assert task["status"] == "failed"
        assert wait(library, library.submit("account"))["status"] == "completed"
    finally:
        library.close()


class FakeCLI:
    installed = True

    def __init__(self):
        self.calls = []

    def run(self, args, cwd, cancel, **kwargs):
        self.calls.append(args)
        if args[0] == "share-detail":
            return result(
                {
                    "token_info": {"title": "像素幻想Lab"},
                    "files": [
                        {"fid": "share1", "filename": "工作流.json", "size": 2, "file_type": "1"}
                    ],
                }
            )
        if args[0] == "saveas":
            return result(
                {"status": 2, "save_as": {"to_pdir_fid": "saved"}, "save_path": "夸克网盘/分享"}
            )
        if args[0] == "browse":
            artifact = cwd / "browse.jsonl"
            artifact.write_text(
                json.dumps(
                    {"fid": "owned1", "filename": "工作流.json", "size": 2, "file_type": "1"}
                )
                + "\n"
            )
            return result({"hasMore": False, "file_list": []}, artifacts=[str(artifact)])
        if args[0] == "download":
            out = Path(args[args.index("--output-dir") + 1]) / "工作流.json"
            out.write_text("{}")
            return result({"filePath": str(out), "fileName": out.name})
        if args[0] == "get-user-info":
            return result({"nickname": "测试", "access_token": "must-not-leak"})
        raise AssertionError(args)


def wait(library, job):
    for _ in range(200):
        current = library.task(job["id"])
        if current["status"] not in {"queued", "running"}:
            return current
        time.sleep(0.01)
    pytest.fail("任务未结束")


def test_share_save_browse_download_and_restart(tmp_path):
    fake = FakeCLI()
    library = QuarkLibrary(tmp_path, fake)
    try:
        shared = wait(library, library.submit("share", url="https://pan.quark.cn/s/abc"))
        assert shared["status"] == "completed"
        source = shared["result"]["source_id"]
        saved = wait(library, library.submit("save", source_id=source, fids=["share1"]))
        assert saved["result"]["parent_fid"] == "saved"
        assert "--fid-list" in fake.calls[-1]
        browsed = wait(library, library.submit("browse", parent_fid="saved", source_id=source))
        assert browsed["result"]["items"][0]["fid"] == "owned1"
        downloaded = wait(library, library.submit("download", fids=["owned1"], source_id=source))
        assert downloaded["status"] == "completed"
        entry = downloaded["result"]["files"][0]
        path, name = library.file(entry["id"])
        assert path.read_text() == "{}" and name == "工作流.json"
        account = wait(library, library.submit("account"))
        assert "must-not-leak" not in json.dumps(library.snapshot())
        assert account["result"]["connected"] is True
    finally:
        library.close()
    reopened = QuarkLibrary(tmp_path, fake)
    try:
        assert reopened.file(entry["id"])[0].is_file()
        assert reopened.snapshot()["sources"][0]["title"] == "像素幻想Lab"
    finally:
        reopened.close()


def test_download_cannot_escape_output_directory(tmp_path):
    fake = FakeCLI()
    original = fake.run
    outside = tmp_path / "private.txt"
    outside.write_text("private")

    def run(args, cwd, cancel, **kwargs):
        if args[0] == "download":
            return result({"filePath": str(outside), "fileName": outside.name, "fileSize": 7})
        return original(args, cwd, cancel, **kwargs)

    fake.run = run
    library = QuarkLibrary(tmp_path / "library", fake)
    try:
        wait(library, library.submit("browse", parent_fid="saved"))
        job = wait(library, library.submit("download", fids=["owned1"]))
        assert job["status"] == "failed"
        assert not library.snapshot()["files"]
    finally:
        library.close()


def test_already_authorized_is_not_reported_as_login_failure(tmp_path):
    cli = FakeCLI()

    def run(*args, **kwargs):
        raise QuarkError("当前账号仍有授权", code=-118)

    cli.run = run
    library = QuarkLibrary(tmp_path, cli)
    try:
        task = wait(library, library.submit("login"))
        assert task["status"] == "completed"
        assert task["result"]["connected"] is True
    finally:
        library.close()


def test_http_auth_and_facade(tmp_path, monkeypatch):
    from minimax.mobile_app import create_app
    from minimax.mobile_service import MobileConfig

    monkeypatch.setattr("minimax.quark_drive.QuarkCLI.run", FakeCLI().run)
    config = MobileConfig(
        Path(__file__).resolve().parents[1],
        tmp_path / "comfy",
        tmp_path / "data",
        "test-password",
        allowed_hosts=("testserver",),
    )
    with TestClient(create_app(config, poll=False)) as client:
        assert client.get("/api/quark").status_code == 401
        login = client.post("/api/login", json={"password": "test-password"})
        assert client.post("/api/quark/tasks", json={"kind": "account"}).status_code == 403
        client.headers["X-CSRF-Token"] = login.json()["csrf_token"]
        response = client.post(
            "/api/quark/tasks", json={"kind": "share", "url": "https://pan.quark.cn/s/abc"}
        )
        assert response.status_code == 200
        task_id = response.json()["id"]
        for _ in range(100):
            value = client.get("/api/quark").json()
            task = next(item for item in value["tasks"] if item["id"] == task_id)
            if task["status"] == "completed":
                break
            time.sleep(0.01)
        assert task["result"]["items"][0]["name"] == "工作流.json"

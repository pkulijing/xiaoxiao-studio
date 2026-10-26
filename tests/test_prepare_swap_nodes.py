"""节点安装脚本只在沙盘执行，所有 git / uv 调用都由本地桩接管。"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "prepare_swap_nodes.sh"
COMMIT = "0763f707e3f791323f2e7450d100a25860df546c"


@pytest.fixture
def sandbox(tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    # 复制被测脚本，但替换定位库；绝不 source 真实项目里的安装脚本。
    shutil.copyfile(SCRIPT, scripts / SCRIPT.name)
    comfy = tmp_path / "main" / "third_party" / "ComfyUI"
    python = comfy / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.touch(mode=0o755)
    (scripts / "_paths.sh").write_text(f'REPO_ROOT="{tmp_path}"\nCOMFY_DIR="{comfy}"\n')
    configs = tmp_path / "configs"
    configs.mkdir()
    (configs / "reactor-requirements.txt").write_text("new-package==1.0\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
name = Path(sys.argv[0]).name
with open(os.environ["CALL_LOG"], "a") as log:
    log.write(json.dumps([name, *args]) + "\\n")
if name == "git":
    if args[0] == "clone":
        target = Path(args[-1])
        target.mkdir(parents=True)
        (target / ".git").mkdir()
    else:
        target = Path(args[1])
        command = args[2]
        if command == "checkout":
            (target / "head").write_text(args[-1])
        elif command == "rev-parse":
            print((target / "head").read_text())
        elif command == "status":
            print(os.environ.get("DIRTY", ""), end="")
elif args[1] == "freeze":
    print("torch==2.7.0")
    sys.exit(int(os.environ.get("FREEZE_EXIT", "0")))
elif args[1] == "install":
    constraint = Path(args[args.index("-c") + 1])
    assert constraint.read_text() == "torch==2.7.0\\n"
    Path(os.environ["CONSTRAINT_PATH"]).write_text(str(constraint))
    sys.exit(int(os.environ.get("INSTALL_EXIT", "0")))
"""
    for name in ("git", "uv"):
        executable = bin_dir / name
        executable.write_text(stub)
        executable.chmod(0o755)
    temp = tmp_path / "temp"
    temp.mkdir()
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "HOME": str(tmp_path / "home"),
        "TMPDIR": str(temp),
        "CALL_LOG": str(tmp_path / "calls"),
        "CONSTRAINT_PATH": str(tmp_path / "constraint"),
        "LC_ALL": "C",
    }
    return tmp_path, comfy, scripts / SCRIPT.name, env


def run(sandbox, **overrides):
    root, comfy, script, env = sandbox
    result = subprocess.run(
        ["/bin/bash", str(script)],
        env={**env, **overrides},
        capture_output=True,
        text=True,
        check=False,
    )
    calls = [json.loads(line) for line in (root / "calls").read_text().splitlines()]
    return result, calls


def existing(sandbox, commit=COMMIT):
    target = sandbox[1] / "custom_nodes" / "ComfyUI-ReActor"
    (target / ".git").mkdir(parents=True)
    (target / "head").write_text(commit)
    return target


def test_new_install_and_constraint_cleanup(sandbox):
    result, calls = run(sandbox)
    assert result.returncode == 0, result.stderr
    assert any(call[0:2] == ["git", "clone"] for call in calls)
    assert any("checkout" in call and call[-1] == COMMIT for call in calls)
    install = next(call for call in calls if call[:3] == ["uv", "pip", "install"])
    assert install[install.index("--python") + 1] == str(sandbox[1] / ".venv/bin/python")
    assert install[install.index("-r") + 1] == str(sandbox[0] / "configs/reactor-requirements.txt")
    assert not list((sandbox[0] / "temp").iterdir())
    assert not Path((sandbox[0] / "constraint").read_text()).exists()


def test_existing_correct_version_does_not_checkout(sandbox):
    existing(sandbox)
    result, calls = run(sandbox)
    assert result.returncode == 0, result.stderr
    assert not any("checkout" in call or "clone" in call for call in calls)
    assert any(call[:3] == ["uv", "pip", "install"] for call in calls)


@pytest.mark.parametrize("commit,dirty", [("other", ""), (COMMIT, " M nodes.py\n")])
def test_version_or_dirty_refuses_install(sandbox, commit, dirty):
    target = existing(sandbox, commit)
    result, calls = run(sandbox, DIRTY=dirty)
    assert result.returncode != 0
    assert not any(call[0] == "uv" for call in calls)
    assert (target / "head").read_text() == commit
    assert not any("checkout" in call or "reset" in call for call in calls)


@pytest.mark.parametrize("stage,code", [("INSTALL_EXIT", "17"), ("FREEZE_EXIT", "19")])
def test_uv_failure_propagates_and_cleans_temp(sandbox, stage, code):
    existing(sandbox)
    result, calls = run(sandbox, **{stage: code})
    assert result.returncode == int(code)
    assert not list((sandbox[0] / "temp").iterdir())
    if stage == "FREEZE_EXIT":
        assert not any(call[:3] == ["uv", "pip", "install"] for call in calls)

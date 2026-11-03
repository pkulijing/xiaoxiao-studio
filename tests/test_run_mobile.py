"""启动脚本在临时目录里验证构建失败的传播与参数透传。"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("fail_build", [False, True])
def test_runner_uses_current_tree_and_stops_on_build_failure(tmp_path, fail_build):
    repo = Path(__file__).resolve().parents[1]
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (tmp_path / "frontend").mkdir()
    shutil.copyfile(repo / "scripts/run_mobile.sh", scripts / "run_mobile.sh")
    (scripts / "_paths.sh").write_text('REPO_ROOT="' + str(tmp_path) + '"\n')
    binaries = tmp_path / "bin"
    binaries.mkdir()
    log = tmp_path / "calls"
    (binaries / "npm").write_text(
        '#!/bin/sh\nprintf "npm %s\\n" "$*" >> "$CALL_LOG"\nif [ "$FAIL_BUILD" = 1 ] && [ "$1" = run ]; then exit 23; fi\n'
    )
    (binaries / "uv").write_text('#!/bin/sh\nprintf "uv %s\\n" "$*" >> "$CALL_LOG"\n')
    for binary in binaries.iterdir():
        binary.chmod(0o755)
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", str(scripts / "run_mobile.sh"), "--init"],
        env={
            **os.environ,
            "HOME": str(tmp_path),
            "PATH": str(binaries) + os.pathsep + "/usr/bin:/bin",
            "CALL_LOG": str(log),
            "FAIL_BUILD": str(int(fail_build)),
        },
        capture_output=True,
        timeout=10,
    )
    calls = log.read_text()
    assert "npm ci" in calls and "npm run build" in calls
    if fail_build:
        assert result.returncode == 23
        assert "uv " not in calls
    else:
        assert result.returncode == 0
        assert "uv run python -m minimax.mobile_launcher --init" in calls

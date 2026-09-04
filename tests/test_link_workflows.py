"""`scripts/link_workflows.sh` 的行为测试。

这个脚本把当前树的 `configs/workflows/` 接进 ComfyUI 的用户工作流目录，
让仓库里的工作流出现在界面侧栏（ComfyUI 只列 `user/<user>/workflows/` 下的内容，
见 `third_party/ComfyUI/app/user_manager.py` 的 `get_request_user_filepath()`）。

**为什么值得单独测**：`ln -sfn` 在「目标已是一个真实目录」时不报错，而是静默地
在那个目录**内部**建链接，退出码 0。实测：

    $ mkdir -p dst/realdir && ln -sfn /some/src dst/realdir; echo $?
    0
    $ ls dst/realdir/
    src -> /some/src        # ← 建到里面去了

用户目录里本来就可能有同名真实目录，靠退出码判断成功等于裸奔，故第三个用例
专门钉这一条。
"""

import os
import subprocess
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "link_workflows.sh"


def _run(src: Path, link: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(_SCRIPT), str(src), str(link)],
        capture_output=True,
        text=True,
    )


@pytest.fixture
def src(tmp_path: Path) -> Path:
    d = tmp_path / "configs" / "workflows"
    d.mkdir(parents=True)
    (d / "z_image_t2i.json").write_text("{}")
    return d


def test_创建软链(src: Path, tmp_path: Path):
    link = tmp_path / "user" / "default" / "workflows" / "minimax"
    link.parent.mkdir(parents=True)

    r = _run(src, link)

    assert r.returncode == 0, r.stderr
    assert link.is_symlink()
    assert os.readlink(link) == str(src)
    assert (link / "z_image_t2i.json").exists()


def test_父目录不存在时自动创建(src: Path, tmp_path: Path):
    """新装的 ComfyUI 还没有 user/<user>/workflows/，不能因此失败。"""
    link = tmp_path / "user" / "default" / "workflows" / "minimax"

    r = _run(src, link)

    assert r.returncode == 0, r.stderr
    assert link.is_symlink()


def test_刷新已有软链的指向(src: Path, tmp_path: Path):
    """从另一棵 worktree 起服务时，链接要改指到当前树，且重复跑不报错。"""
    link = tmp_path / "user" / "default" / "workflows" / "minimax"
    link.parent.mkdir(parents=True)
    stale = tmp_path / "另一棵树" / "configs" / "workflows"
    stale.mkdir(parents=True)
    link.symlink_to(stale)

    r = _run(src, link)

    assert r.returncode == 0, r.stderr
    assert os.readlink(link) == str(src)

    r2 = _run(src, link)  # 幂等
    assert r2.returncode == 0, r2.stderr
    assert os.readlink(link) == str(src)


def test_目标是真实目录时拒绝且不动它(src: Path, tmp_path: Path):
    """这是 `ln -sfn` 会静默做错的那一格：绝不能在目标目录内部建链接。"""
    link = tmp_path / "user" / "default" / "workflows" / "minimax"
    link.mkdir(parents=True)
    (link / "用户自己的.json").write_text("{}")

    r = _run(src, link)

    assert r.returncode != 0
    assert not link.is_symlink()
    assert sorted(p.name for p in link.iterdir()) == ["用户自己的.json"]


def test_目标是普通文件时拒绝(src: Path, tmp_path: Path):
    link = tmp_path / "user" / "default" / "workflows" / "minimax"
    link.parent.mkdir(parents=True)
    link.write_text("不是目录")

    r = _run(src, link)

    assert r.returncode != 0
    assert link.read_text() == "不是目录"


def test_源目录不存在时拒绝(tmp_path: Path):
    """建一条指向空气的链接只会让侧栏里多一个打不开的分组。"""
    link = tmp_path / "user" / "default" / "workflows" / "minimax"
    link.parent.mkdir(parents=True)

    r = _run(tmp_path / "根本没有", link)

    assert r.returncode != 0
    assert not link.exists()

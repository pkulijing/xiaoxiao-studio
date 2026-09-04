"""`main_checkout()` 的行为测试。

**它解决的问题**：本项目按轮次在独立 git worktree 里开发，而 `third_party/`（ComfyUI）
与 `models/`（权重）都在 gitignore 里——`git worktree add` 只 checkout tracked 文件，
所以在 worktree 里这两个目录**是空的**。任何要读 ComfyUI 产物或权重的 Python 脚本，
都必须解析回主 checkout，与 `scripts/_paths.sh` 的分野保持一致。

用真 git 仓做沙盘，不打桩——被测的正是「git 在两种树形态下的行为」，打桩等于把要
验证的东西假设掉了。
"""

import subprocess

import pytest

from minimax.repo_paths import main_checkout


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    """一个有 1 次提交的主 checkout。"""
    root = tmp_path / "main"
    root.mkdir()
    _git("init", "-b", "master", cwd=root)
    _git("config", "user.email", "t@t", cwd=root)
    _git("config", "user.name", "t", cwd=root)
    (root / "f.txt").write_text("x")
    _git("add", "f.txt", cwd=root)
    _git("commit", "-m", "init", cwd=root)
    return root


def test_主树里返回自身(repo):
    assert main_checkout(repo) == repo.resolve()


def test_worktree里返回主树而非自身(repo, tmp_path):
    """这是本函数存在的唯一理由——返回自身就会去空目录里找 ComfyUI。"""
    wt = tmp_path / "wt"
    _git("worktree", "add", str(wt), "-b", "side", cwd=repo)
    assert main_checkout(wt) == repo.resolve()
    assert main_checkout(wt) != wt.resolve()


def test_子目录里也解析得到(repo):
    sub = repo / "a" / "b"
    sub.mkdir(parents=True)
    assert main_checkout(sub) == repo.resolve()


def test_非git目录抛错(tmp_path):
    """静默回退到某个猜测路径，会让「找不到 ComfyUI」以更奇怪的形态出现。"""
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(RuntimeError):
        main_checkout(plain)

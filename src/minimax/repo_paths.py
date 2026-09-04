"""解析仓库路径，区分「主 checkout」与「当前树」。

本项目按轮次在独立 git worktree 里开发，而 `third_party/`（ComfyUI）与 `models/`（权重）
都在 gitignore 里——`git worktree add` 只 checkout tracked 文件，于是在 worktree 里这两个
目录是空的。要读 ComfyUI 产物或权重就必须解析回主 checkout。

这与 `scripts/_paths.sh` 是同一套分野的两侧实现：**应用与权重取主 checkout、配置取当前
树**。改一侧时记得对齐另一侧。
"""

import subprocess
from pathlib import Path

__all__ = ["comfy_output_dir", "main_checkout"]


def main_checkout(start: Path | str | None = None) -> Path:
    """返回主 checkout 的根目录；在 linked worktree 里也返回主树而非自身。

    Args:
        start: 从哪个目录开始查，默认当前工作目录。

    Raises:
        RuntimeError: `start` 不在任何 git 仓库里。
    """
    cwd = Path(start) if start is not None else Path.cwd()
    try:
        # git-common-dir 在主树是相对的 `.git`、在 worktree 里是主树 `.git` 的绝对路径，
        # 两种形态都取其父目录得到主 checkout——与 _paths.sh 的做法一致。
        out = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=cwd,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        raise RuntimeError(f"{cwd} 不在 git 仓库里，无法解析主 checkout") from e

    common = Path(out)
    if not common.is_absolute():
        common = (cwd / common).resolve()
    return common.parent.resolve()


def comfy_output_dir(start: Path | str | None = None) -> Path:
    """ComfyUI 的产物目录，永远落在主 checkout。"""
    return main_checkout(start) / "third_party" / "ComfyUI" / "output"

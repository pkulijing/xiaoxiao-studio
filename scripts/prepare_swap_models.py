#!/usr/bin/env python3
"""准备换脸 / 换头权重：校验后原子落盘，已有损坏文件拒绝覆盖。

在仓库任意 worktree 执行：uv run python scripts/prepare_swap_models.py
只准备模型；ComfyUI 节点与外部应用依赖按 README 安装。
"""

import argparse
import hashlib
import json
import shutil
import stat
import tempfile
import urllib.request
import zipfile
import zlib
from pathlib import Path, PurePosixPath

from minimax.repo_paths import main_checkout


class ModelPreparer:
    """权重永远落主 checkout；下载 / 解压失败不留下半成品目标。"""

    def __init__(self, root: Path):
        self.root = root.resolve()

    def _path(self, relative: str) -> Path:
        target = (self.root / relative).resolve()
        if not target.is_relative_to(self.root):
            raise ValueError(f"路径越界：{relative}")
        return target

    @staticmethod
    def _verify(target: Path, item: dict) -> None:
        digest = hashlib.sha256()
        with target.open("rb") as source:
            while chunk := source.read(1024 * 1024):
                digest.update(chunk)
        if target.stat().st_size != item["size"] or digest.hexdigest() != item["sha256"]:
            raise ValueError(f"校验失败，请人工检查并移走损坏文件：{target}")

    def prepare(self, item: dict) -> None:
        target = self._path(item["path"])
        if target.exists():
            self._verify(target, item)
            print(f"已校验，跳过下载：{target}")
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            partial = target.with_name(target.name + ".part")
            # 排他创建，避免覆盖其它进程正在下载的文件。
            with partial.open("xb") as destination:
                try:
                    with urllib.request.urlopen(item["url"], timeout=60) as source:
                        shutil.copyfileobj(source, destination)
                    destination.flush()
                    self._verify(partial, item)
                    if target.exists():
                        raise FileExistsError(f"目标在下载期间出现，拒绝覆盖：{target}")
                    partial.replace(target)
                except BaseException:
                    partial.unlink(missing_ok=True)
                    raise
            print(f"下载并校验完成：{target}")
        if "extract_to" in item:
            self._extract(target, self._path(item["extract_to"]))

    @staticmethod
    def _extract(source: Path, target: Path) -> None:
        with zipfile.ZipFile(source) as archive:
            members = archive.infolist()
            for member in members:
                name = PurePosixPath(member.filename)
                if (
                    name.is_absolute()
                    or ".." in name.parts
                    or "\\" in member.filename
                    or stat.S_ISLNK(member.external_attr >> 16)
                ):
                    raise ValueError(f"ZIP 路径非法：{member.filename}")
            files = [member for member in members if not member.is_dir()]
            if not files:
                raise ValueError(f"ZIP 没有模型文件：{source}")
            if target.exists():
                for member in files:
                    path = target / member.filename
                    if not path.resolve().is_relative_to(target.resolve()):
                        raise ValueError(f"解压路径越界：{path}")
                    if not path.is_file() or path.stat().st_size != member.file_size:
                        raise ValueError(f"解压文件校验失败：{path}")
                    crc = 0
                    with path.open("rb") as handle:
                        while chunk := handle.read(1024 * 1024):
                            crc = zlib.crc32(chunk, crc)
                    if crc != member.CRC:
                        raise ValueError(f"解压文件校验失败：{path}")
                print(f"已校验，跳过解压：{target}")
                return
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="swap-extract-", dir=target.parent) as temp:
                staging = Path(temp) / "content"
                staging.mkdir()
                archive.extractall(staging)
                if target.exists():
                    raise FileExistsError(f"解压目标已出现，拒绝覆盖：{target}")
                staging.replace(target)
            print(f"解压完成，保留原 ZIP：{target}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "configs" / "swap_models.json",
        help="模型清单，默认取当前工作树配置",
    )
    args = parser.parse_args(argv)
    try:
        preparer = ModelPreparer(main_checkout(Path(__file__).resolve().parent))
        for item in json.loads(args.manifest.read_text()):
            preparer.prepare(item)
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        parser.exit(1, f"模型准备失败：{error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

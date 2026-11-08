#!/usr/bin/env python3
"""按明确大小和 SHA256 分段下载模型，验证 Range 后原子落盘，可断点恢复。"""

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def validate_range(status, header, start, end, size):
    if status != 206 or header != f"bytes {start}-{end}/{size}":
        raise ValueError("下载服务返回了错误的字节范围，拒绝拼接")


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            value.update(block)
    return value.hexdigest()


def download(url, output: Path, size: int, sha256: str, *, workers=4, chunk=4 * 1024 * 1024):
    if size <= 0 or chunk <= 0 or not 1 <= workers <= 8:
        raise ValueError("下载大小、分段或线程数无效")
    output.parent.mkdir(parents=True, exist_ok=True)
    # 锁文件在分段目录外持久保留；删除锁文件会让后来的进程锁住另一 inode。
    lock = output.with_name(output.name + ".download.lock")
    with lock.open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError(f"同一目标正在下载，请完成后再试：{output}") from exc
        _download(url, output, size, sha256, workers=workers, chunk=chunk)


def _download(url, output, size, sha256, *, workers, chunk):
    if output.exists():
        if output.stat().st_size == size and digest(output) == sha256:
            return
        raise FileExistsError(f"已有文件校验失败，拒绝覆盖：{output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = output.with_name(output.name + ".chunks")
    staging.mkdir(exist_ok=True)
    manifest = staging / "manifest.json"
    identity = {"size": size, "sha256": sha256, "chunk": chunk}
    if manifest.exists() and json.loads(manifest.read_text()) != identity:
        raise ValueError("已有分段属于另一版本，请人工检查")
    manifest.write_text(json.dumps(identity))

    def part(index):
        start, end = index * chunk, min(size, (index + 1) * chunk) - 1
        destination = staging / f"{index:06}.part"
        if destination.exists() and destination.stat().st_size == end - start + 1:
            return destination
        last = None
        for attempt in range(4):
            try:
                request = urllib.request.Request(
                    url, headers={"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"}
                )
                with urllib.request.urlopen(request, timeout=45) as source:
                    validate_range(
                        source.status, source.headers.get("Content-Range"), start, end, size
                    )
                    data = source.read(end - start + 2)
                if len(data) != end - start + 1:
                    raise ValueError("下载分段不完整")
                temporary = destination.with_suffix(".tmp")
                temporary.write_bytes(data)
                temporary.replace(destination)
                if index % 25 == 0:
                    print(
                        f"{output.name}: 分段 {index + 1}/{(size + chunk - 1) // chunk}", flush=True
                    )
                return destination
            except (OSError, ValueError) as exc:
                last = exc
                time.sleep(attempt + 1)
        raise RuntimeError(f"分段 {index} 下载失败") from last

    with ThreadPoolExecutor(max_workers=workers) as pool:
        pieces = list(pool.map(part, range((size + chunk - 1) // chunk)))
    assembled = staging / "complete"
    with assembled.open("wb") as destination:
        for piece in pieces:
            with piece.open("rb") as source:
                shutil.copyfileobj(source, destination)
    if assembled.stat().st_size != size or digest(assembled) != sha256:
        raise ValueError("下载 SHA256 校验失败，保留分段供检查")
    # 同一文件系统硬链接原子发布，目标在下载期间出现也不会覆盖。
    os.link(assembled, output)
    shutil.rmtree(staging)
    print(f"已下载并校验：{output.name}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("output", type=Path)
    parser.add_argument("--size", type=int, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    download(args.url, args.output, args.size, args.sha256, workers=args.workers)


if __name__ == "__main__":
    main()

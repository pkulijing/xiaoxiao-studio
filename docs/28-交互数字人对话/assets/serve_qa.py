"""仅回环地址的隔离网站：使用独立数据库与媒体目录，模型复用主checkout。"""

import argparse
from dataclasses import replace
from pathlib import Path

import uvicorn

from minimax.mobile_app import create_app
from minimax.mobile_launcher import MobileLauncher
from minimax.repo_paths import main_checkout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8194)
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[3]
    base, _, _ = MobileLauncher(repo, main_checkout(repo)).configuration()
    runtime = Path(__file__).parent / "results/qa-runtime"
    config = replace(
        base,
        comfy_dir=runtime / "comfy",
        data_dir=runtime / "data",
        password="avatar-qa-fixture",
        password_file=None,
        allowed_hosts=("127.0.0.1", "localhost"),
    )
    uvicorn.run(
        create_app(config), host="127.0.0.1", port=args.port, proxy_headers=False, access_log=False
    )


if __name__ == "__main__":
    main()

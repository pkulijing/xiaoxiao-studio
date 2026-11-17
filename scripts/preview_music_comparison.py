"""用隔离任务库验证本轮网站，不改动并行开发中的正式网站。"""

import argparse
import fcntl
import json
import socket
from pathlib import Path

import uvicorn

from minimax.mobile_app import create_app
from minimax.mobile_launcher import MobileLauncher
from minimax.repo_paths import main_checkout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument("--address-file", required=True, type=Path)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--allowed-host", action="append", default=[])
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("--port 必须在0至65535之间，0表示自动选择")
    code = Path(__file__).resolve().parents[1]
    root = main_checkout(code)
    config, _, _ = MobileLauncher(code, root).configuration()
    config.data_dir = args.data_dir.resolve()
    if config.data_dir == (root / ".mobile-data").resolve():
        raise ValueError("预览不能使用正式任务库")
    config.allowed_hosts = tuple(
        dict.fromkeys(("localhost", "127.0.0.1", args.host, *args.allowed_host))
    )
    config.password_file = None
    config.data_dir.mkdir(parents=True, exist_ok=True)
    with (config.data_dir / "server.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((args.host, args.port))
            sock.listen(128)
            url_host = "127.0.0.1" if args.host == "0.0.0.0" else args.host
            address = f"http://{url_host}:{sock.getsockname()[1]}"
            args.address_file.write_text(
                json.dumps(
                    {"url": address, "bind_host": args.host, "data_dir": str(config.data_dir)}
                )
            )
            print(address, flush=True)
            server = uvicorn.Server(
                uvicorn.Config(create_app(config), access_log=False, timeout_graceful_shutdown=5)
            )
            server.run(sockets=[sock])


if __name__ == "__main__":
    main()

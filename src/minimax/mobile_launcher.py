"""本地配置、单实例锁与手机网页启动入口。"""

import argparse
import fcntl
import os
import secrets
from pathlib import Path

import uvicorn
from dotenv import dotenv_values

from minimax.mobile_app import create_app
from minimax.mobile_service import MobileConfig
from minimax.repo_paths import main_checkout


class MobileLauncher:
    KEYS = (
        "MOBILE_PASSWORD",
        "MOBILE_HOST",
        "MOBILE_PORT",
        "MOBILE_ALLOWED_HOSTS",
        "COMFY_URL",
        "QUARK_CLI_PATH",
        "QUARK_NODE",
    )

    def __init__(self, root, main):
        self.root, self.main = Path(root), Path(main)

    def values(self):
        values = {}
        for root in (self.main, self.root):
            values.update(
                {
                    key: value
                    for key, value in dotenv_values(root / ".env.local", interpolate=False).items()
                    if value is not None
                }
            )
        values.update({key: os.environ[key] for key in self.KEYS if key in os.environ})
        return values

    def initialize(self):
        if self.values().get("MOBILE_PASSWORD"):
            return
        path = self.root / ".env.local"
        if path.is_symlink():
            raise ValueError(".env.local 不能是符号链接")
        with path.open("a") as stream:
            stream.write("\nMOBILE_PASSWORD=" + secrets.token_urlsafe(24) + "\n")
        path.chmod(0o600)

    def configuration(self):
        values = self.values()
        password = values.get("MOBILE_PASSWORD", "")
        if not password:
            raise ValueError("请先运行启动脚本生成 .env.local 访问口令")
        host = values.get("MOBILE_HOST", "127.0.0.1").strip()
        explicit = [
            item.strip()
            for item in values.get("MOBILE_ALLOWED_HOSTS", "").split(",")
            if item.strip()
        ]
        if host in {"0.0.0.0", "::"} and not explicit:
            raise ValueError("监听所有地址时必须明确设置 MOBILE_ALLOWED_HOSTS")
        if any("*" in item or "/" in item for item in explicit):
            raise ValueError("MOBILE_ALLOWED_HOSTS 只接受明确的 IP 或主机名")
        allowed = ["localhost", "127.0.0.1", "[::1]", *explicit]
        if host not in {"0.0.0.0", "::"}:
            allowed.append(host)
        port = int(values.get("MOBILE_PORT", "8189"))
        if not 1 <= port <= 65535:
            raise ValueError("网页端口必须在 1 到 65535 之间")
        url = values.get("COMFY_URL", "http://127.0.0.1:8188")
        config = MobileConfig(
            self.root,
            self.main / "third_party" / "ComfyUI",
            self.main / ".mobile-data",
            password,
            comfy_url=url,
            allowed_hosts=tuple(allowed),
            quark_cli=Path(
                values.get("QUARK_CLI_PATH")
                or self.main / "third_party/quarkclouddrive-1.0.25/scripts/quark-drive.cjs"
            ).expanduser(),
            quark_node=values.get("QUARK_NODE") or "node",
            password_file=None
            if "MOBILE_PASSWORD" in os.environ
            else (
                self.root / ".env.local"
                if dotenv_values(self.root / ".env.local", interpolate=False).get("MOBILE_PASSWORD")
                else self.main / ".env.local"
            ),
        )
        return config, host, port

    def run(self):
        parser = argparse.ArgumentParser(description="启动手机生图网页")
        parser.add_argument("--init", action="store_true", help="仅准备本地口令配置，不启动服务")
        args = parser.parse_args()
        self.initialize()
        if args.init:
            print("本地口令配置已就绪（.env.local），未输出口令。")
            return
        config, host, port = self.configuration()
        if not (self.root / "frontend" / "dist" / "index.html").is_file():
            raise ValueError("缺少前端构建，请使用 scripts/run_mobile.sh 启动")
        config.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        # 同一个 ComfyUI 与任务库只允许一个网页进程，防止跨进程清理与提交交错。
        with (config.data_dir / "server.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("手机网页已运行，请使用现有实例") from exc
            print(f">> 手机网页：http://{host}:{port}")
            print(
                ">> 访问口令：见项目 .env.local 的 MOBILE_PASSWORD；VPN 地址通过 MOBILE_HOST 配置。"
            )
            print(f">> 任务数据：{config.data_dir}")
            uvicorn.run(
                create_app(config),
                host=host,
                port=port,
                proxy_headers=False,
                access_log=False,
                timeout_graceful_shutdown=5,
                ws_max_size=65536,
                ws_max_queue=16,
            )


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2]
    MobileLauncher(root, main_checkout(root)).run()

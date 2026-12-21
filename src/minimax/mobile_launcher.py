"""本地配置、单实例锁与手机网页启动入口。"""

import argparse
import fcntl
import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit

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
        "MINIMAX_DATA_DIR",
        "MINIMAX_ASSETS_DIR",
        "MINIMAX_ENV_FILE",
        "GPU_AGENT_URL",
        "GPU_AGENT_TOKEN",
        "MOBILE_PROXY_HEADERS",
        "MOBILE_FORWARDED_ALLOW_IPS",
    )

    def __init__(self, root, main):
        self.root, self.main = Path(root), Path(main)

    def _explicit_env_file(self) -> Path | None:
        raw = os.environ.get("MINIMAX_ENV_FILE", "").strip()
        if raw:
            return Path(raw).expanduser()
        return None

    def values(self):
        values = {}
        explicit = self._explicit_env_file()
        if explicit is not None:
            values.update(
                {
                    key: value
                    for key, value in dotenv_values(explicit, interpolate=False).items()
                    if value is not None
                }
            )
        else:
            for root in (self.main, self.root):
                values.update(
                    {
                        key: value
                        for key, value in dotenv_values(
                            root / ".env.local", interpolate=False
                        ).items()
                        if value is not None
                    }
                )
        values.update({key: os.environ[key] for key in self.KEYS if key in os.environ})
        return values

    def initialize(self):
        if self.values().get("MOBILE_PASSWORD"):
            return
        path = self._explicit_env_file() or (self.root / ".env.local")
        if path.is_symlink():
            raise ValueError(".env.local 不能是符号链接")
        path.parent.mkdir(parents=True, exist_ok=True)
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
        env_file = self._explicit_env_file()
        data_dir = (
            Path(values["MINIMAX_DATA_DIR"]).expanduser()
            if values.get("MINIMAX_DATA_DIR", "").strip()
            else self.main / ".mobile-data"
        )
        agent_url = values.get("GPU_AGENT_URL", "").strip() or None
        agent_token = values.get("GPU_AGENT_TOKEN", "").strip() or None
        if agent_url is not None:
            parsed = urlsplit(agent_url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise ValueError("GPU_AGENT_URL 必须是有效的 http:// 或 https:// 地址")
            if not agent_token:
                raise ValueError("配置 GPU_AGENT_URL 时必须同时设置 GPU_AGENT_TOKEN")
        assets_dir = (
            Path(values["MINIMAX_ASSETS_DIR"]).expanduser()
            if values.get("MINIMAX_ASSETS_DIR", "").strip()
            else (data_dir / "assets" if agent_url is not None else None)
        )
        proxy_raw = values.get("MOBILE_PROXY_HEADERS", "").strip().lower()
        proxy_headers = proxy_raw in {"1", "true", "yes", "on"}
        forwarded_allow_ips = values.get("MOBILE_FORWARDED_ALLOW_IPS", "127.0.0.1").strip() or (
            "127.0.0.1"
        )
        password_file = (
            None
            if "MOBILE_PASSWORD" in os.environ
            else (
                env_file
                if env_file is not None
                else (
                    self.root / ".env.local"
                    if dotenv_values(self.root / ".env.local", interpolate=False).get(
                        "MOBILE_PASSWORD"
                    )
                    else self.main / ".env.local"
                )
            )
        )
        config = MobileConfig(
            self.root,
            self.main / "third_party" / "ComfyUI",
            data_dir,
            password,
            comfy_url=url,
            allowed_hosts=tuple(allowed),
            quark_cli=Path(
                values.get("QUARK_CLI_PATH")
                or self.main / "third_party/quarkclouddrive-1.0.25/scripts/quark-drive.cjs"
            ).expanduser(),
            quark_node=values.get("QUARK_NODE") or "node",
            password_file=password_file,
            assets_dir=assets_dir,
            env_file=env_file,
            gpu_agent_url=agent_url,
            gpu_agent_token=agent_token,
            proxy_headers=proxy_headers,
            forwarded_allow_ips=forwarded_allow_ips,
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
            if config.gpu_agent_url:
                print(f">> 算力节点：{config.gpu_agent_url}")
            print(
                ">> 访问口令：见项目 .env.local 的 MOBILE_PASSWORD；VPN 地址通过 MOBILE_HOST 配置。"
            )
            print(f">> 任务数据：{config.data_dir}")
            uvicorn.run(
                create_app(config),
                host=host,
                port=port,
                proxy_headers=config.proxy_headers,
                forwarded_allow_ips=config.forwarded_allow_ips,
                access_log=False,
                timeout_graceful_shutdown=5,
                ws_max_size=65536,
                ws_max_queue=16,
            )


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2]
    try:
        main = main_checkout(root)
    except RuntimeError:
        main = root
    MobileLauncher(root, main).run()

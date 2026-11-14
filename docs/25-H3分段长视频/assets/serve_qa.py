"""启动独立数据目录的本地验收站，复用当前 ComfyUI；不改生产配置。"""

import json
import secrets
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from minimax.mobile_app import create_app  # noqa: E402
from minimax.mobile_launcher import MobileLauncher  # noqa: E402
from minimax.mobile_service import MobileConfig  # noqa: E402
from minimax.repo_paths import main_checkout  # noqa: E402


def main():
    main_root = main_checkout(ROOT)
    production, _, _ = MobileLauncher(ROOT, main_root).configuration()
    data = Path(__file__).parent / "results/qa-runtime"
    config = MobileConfig(
        repo_root=main_root,
        comfy_dir=production.comfy_dir,
        data_dir=data,
        password=secrets.token_urlsafe(32),
        comfy_url=production.comfy_url,
        frontend_dir=ROOT / "frontend/dist",
    )
    app = create_app(config)
    token, _ = app.state.service.new_session()
    session = data / "browser-session.json"
    session.touch(mode=0o600, exist_ok=True)
    session.write_text(
        json.dumps(
            [
                {
                    "name": "mobile_session",
                    "value": token,
                    "domain": "127.0.0.1",
                    "path": "/",
                    "httpOnly": True,
                    "secure": False,
                    "sameSite": "Strict",
                }
            ]
        )
    )
    state = data / "browser-state.json"
    state.touch(mode=0o600, exist_ok=True)
    state.write_text(json.dumps({"cookies": json.loads(session.read_text()), "origins": []}))
    uvicorn.run(app, host="127.0.0.1", port=8192, access_log=False)


if __name__ == "__main__":
    main()

"""本轮隔离验收站：使用当前树代码、主checkout模型和现有ComfyUI。"""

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
    production, _, _ = MobileLauncher(ROOT, main_checkout(ROOT)).configuration()
    data = Path(__file__).parent / "results/qa-runtime"
    data.mkdir(parents=True, exist_ok=True, mode=0o700)
    config = MobileConfig(
        repo_root=ROOT,
        comfy_dir=production.comfy_dir,
        data_dir=data,
        password=secrets.token_urlsafe(32),
        comfy_url=production.comfy_url,
        frontend_dir=ROOT / "frontend/dist",
    )
    app = create_app(config)
    token, _ = app.state.service.new_session()
    state = data / "browser-state.json"
    state.touch(mode=0o600, exist_ok=True)
    state.write_text(
        json.dumps(
            {
                "cookies": [
                    {
                        "name": "mobile_session",
                        "value": token,
                        "domain": "127.0.0.1",
                        "path": "/",
                        "httpOnly": True,
                        "secure": False,
                        "sameSite": "Strict",
                    }
                ],
                "origins": [],
            }
        )
    )
    uvicorn.run(app, host="127.0.0.1", port=8192, access_log=False, timeout_graceful_shutdown=5)


if __name__ == "__main__":
    main()

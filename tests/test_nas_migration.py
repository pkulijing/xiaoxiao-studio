"""Tests for NAS /data snapshot export, env sanitization, and SHA256 verification."""

import os
import sqlite3

from minimax.nas_migration import export_nas_data, verify_export


def test_export_and_verify_roundtrip(tmp_path):
    main = tmp_path / "main"
    data_dir = main / ".mobile-data"
    (data_dir / "models").mkdir(parents=True)
    (data_dir / "productions" / "bipartisan").mkdir(parents=True)
    (main / "third_party" / "ComfyUI" / "input" / "minimax-mobile").mkdir(parents=True)
    (main / "third_party" / "ComfyUI" / "output" / "minimax-mobile" / "job-1").mkdir(parents=True)

    db = data_dir / "mobile.sqlite3"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE files (id TEXT PRIMARY KEY, name TEXT)")
        conn.execute("INSERT INTO files VALUES ('f1', 'cat.png')")
        conn.commit()

    (main / "third_party" / "ComfyUI" / "input" / "minimax-mobile" / "in.png").write_bytes(b"in")
    (
        main / "third_party" / "ComfyUI" / "output" / "minimax-mobile" / "job-1" / "out.png"
    ).write_bytes(b"out")
    (data_dir / "models" / "catalogue.json").write_text("{}", encoding="utf-8")
    (data_dir / "productions" / "bipartisan" / "poster.jpg").write_bytes(b"jpg")
    (main / ".env.local").write_text(
        "\n".join(
            [
                "MOBILE_PASSWORD=my-secret",
                "OPENROUTER_API_KEY=sk-or-test",
                "COMFY_URL=http://127.0.0.1:8188",
                "GPU_AGENT_TOKEN=homepc-only-token",
                "VOICE_ASR_PYTHON=/home/user/.local/bin/python3",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    dest = tmp_path / "export"
    manifest = export_nas_data(main, dest)
    assert manifest["file_count"] == 6

    env_text = (dest / ".env.local").read_text(encoding="utf-8")
    assert "MOBILE_PASSWORD=my-secret" in env_text
    assert "OPENROUTER_API_KEY=sk-or-test" in env_text
    assert "COMFY_URL" not in env_text
    assert "GPU_AGENT_TOKEN" not in env_text
    assert "VOICE_ASR_PYTHON" not in env_text
    assert oct(os.stat(dest / ".env.local").st_mode & 0o777) == "0o600"

    assert (dest / "assets" / "input" / "in.png").read_bytes() == b"in"
    assert (dest / "assets" / "output" / "job-1" / "out.png").read_bytes() == b"out"

    result = verify_export(dest)
    assert result["ok"] is True
    assert result["sqlite_ok"] is True
    assert result["errors"] == []

    # Tampering must fail verification.
    (dest / "assets" / "input" / "in.png").write_bytes(b"corrupted")
    bad = verify_export(dest)
    assert bad["ok"] is False
    assert any("in.png" in err for err in bad["errors"])

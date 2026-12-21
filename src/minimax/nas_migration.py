"""Safe snapshot exporter and integrity verifier for migrating data to NAS /data."""

import hashlib
import json
import os
import shutil
import sqlite3
from pathlib import Path

from dotenv import dotenv_values

# Preserve user-facing site credentials and external LLM config on NAS; strip HomePC-only settings.
_NAS_ENV_KEYS = (
    "MOBILE_PASSWORD",
    "LIVE_LLM_PROVIDER",
    "OPENROUTER_API_KEY",
    "OPENROUTER_VISION_MODEL",
    "OPENROUTER_LANGUAGE_MODEL",
    "OPENROUTER_POLICY",
    "LIVE_LLM_BASE_URL",
    "LIVE_LLM_MODEL",
    "LIVE_LLM_CONTEXT_MAX_CHARS",
    "LIVE_LLM_API_KEY",
    "LIVE_LLM_EXTRA_BODY",
    "PROMPT_LLM_VISION",
)


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _copy_tree(src: Path, dst: Path) -> int:
    if not src.is_dir():
        return 0
    count = 0
    for root, dirs, files in os.walk(src):
        rel = Path(root).relative_to(src)
        target_dir = dst / rel
        target_dir.mkdir(parents=True, exist_ok=True)
        dirs[:] = [d for d in dirs if not (Path(root) / d).is_symlink()]
        for name in files:
            source_file = Path(root) / name
            if source_file.is_symlink() or not source_file.is_file():
                continue
            target_file = target_dir / name
            shutil.copy2(source_file, target_file)
            count += 1
    return count


def _sanitize_env(src_env: Path, dst_env: Path) -> None:
    if not src_env.is_file():
        return
    values = dotenv_values(src_env, interpolate=False)
    lines = []
    for key in _NAS_ENV_KEYS:
        value = values.get(key)
        if value is not None:
            escaped = value.replace("\\", "\\\\").replace("'", "'\\''")
            if any(ch in value for ch in (" ", "\t", "#", "'", '"', "$", "`", "\n")):
                lines.append(f"{key}='{escaped}'")
            else:
                lines.append(f"{key}={value}")
    dst_env.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    dst_env.chmod(0o600)


def _backup_sqlite(src_db: Path, dst_db: Path) -> None:
    dst_db.parent.mkdir(parents=True, exist_ok=True)
    with (
        sqlite3.connect(f"file:{src_db}?mode=ro", uri=True) as source,
        sqlite3.connect(dst_db) as target,
    ):
        source.backup(target)
    dst_db.chmod(0o600)


def build_manifest(dest: Path) -> dict:
    entries: dict[str, dict] = {}
    for path in sorted(dest.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        rel = path.relative_to(dest).as_posix()
        if rel == "manifest.sha256.json":
            continue
        entries[rel] = {"sha256": _sha256(path), "size": path.stat().st_size}
    return {"files": entries, "file_count": len(entries)}


def export_nas_data(main_root: Path, dest: Path) -> dict:
    main_root = Path(main_root).resolve()
    dest = Path(dest).resolve()
    if dest.exists() and any(dest.iterdir()):
        raise ValueError(f"目标目录非空，请指定空目录：{dest}")
    dest.mkdir(parents=True, exist_ok=True, mode=0o700)

    data_src = main_root / ".mobile-data"
    comfy_src = main_root / "third_party" / "ComfyUI"

    src_db = data_src / "mobile.sqlite3"
    if not src_db.is_file():
        raise FileNotFoundError(f"找不到主数据库：{src_db}")
    _backup_sqlite(src_db, dest / "mobile.sqlite3")

    _copy_tree(comfy_src / "input" / "minimax-mobile", dest / "assets" / "input")
    _copy_tree(comfy_src / "output" / "minimax-mobile", dest / "assets" / "output")
    (dest / "assets" / "input").mkdir(parents=True, exist_ok=True, mode=0o700)
    (dest / "assets" / "output").mkdir(parents=True, exist_ok=True, mode=0o700)

    for optional_dir in ("productions", "models"):
        src_opt = data_src / optional_dir
        if src_opt.is_dir():
            _copy_tree(src_opt, dest / optional_dir)

    _sanitize_env(main_root / ".env.local", dest / ".env.local")

    manifest = build_manifest(dest)
    (dest / "manifest.sha256.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def verify_export(dest: Path) -> dict:
    dest = Path(dest).resolve()
    manifest_path = dest / "manifest.sha256.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"找不到校验清单：{manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = manifest.get("files")
    if not isinstance(files, dict):
        raise ValueError("校验清单格式无效")

    errors: list[str] = []
    for rel, meta in files.items():
        path = dest / rel
        if not path.is_file() or path.is_symlink():
            errors.append(f"缺失文件：{rel}")
            continue
        actual_size = path.stat().st_size
        if actual_size != meta.get("size"):
            errors.append(f"大小不一致：{rel} ({actual_size} != {meta.get('size')})")
            continue
        actual_sha = _sha256(path)
        if actual_sha != meta.get("sha256"):
            errors.append(f"SHA256 不一致：{rel}")

    db_path = dest / "mobile.sqlite3"
    db_ok = False
    if db_path.is_file():
        with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
            row = conn.execute("PRAGMA integrity_check").fetchone()
            db_ok = bool(row and row[0] == "ok")
            if not db_ok:
                errors.append(f"SQLite 完整性校验失败：{row}")
    else:
        errors.append("缺失文件：mobile.sqlite3")

    return {"ok": not errors, "file_count": len(files), "sqlite_ok": db_ok, "errors": errors}

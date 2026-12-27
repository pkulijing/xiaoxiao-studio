#!/usr/bin/env python3
"""Register existing local audio environments and the ComfyUI bridge; download nothing."""

from __future__ import annotations

import argparse
import json
import math
import os
import tempfile
import wave
from pathlib import Path

OWNER = "minimax-local-audio"
LAYOUT = {
    "ming3": ("ComfyUI", "ming"),
    "breeze2": ("audio-breeze", "breeze"),
    "voxcpm2": ("audio-voxcpm", "voxcpm"),
    "meanvc2": ("MeanVC2", "meanvc"),
}


def read_existing(path: Path, expected: dict) -> dict:
    if path.is_symlink():
        raise FileExistsError(f"Refusing to replace a runtime symlink: {path}")
    if not path.exists():
        return {}
    try:
        existing = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise FileExistsError(f"Refusing to replace unreadable/invalid runtime: {path}") from exc
    if not isinstance(existing, dict) or set(existing) - set(LAYOUT) - {
        "_managed_by",
        "_bridge_source",
    }:
        raise FileExistsError(f"Refusing to replace unrelated runtime: {path}")
    owner = existing.get("_managed_by")
    if owner is not None and owner != OWNER:
        raise FileExistsError(f"Refusing to replace unrelated runtime: {path}")
    for name in LAYOUT:
        if name not in existing:
            continue
        item = existing[name]
        if not isinstance(item, dict) or not isinstance(item.get("worker"), str):
            raise FileExistsError(f"Refusing to replace unrelated runtime entry: {name}")
        # The initially hand-registered configuration has no marker. Adopt it
        # only when the actual worker files belong to this bridge checkout.
        if owner is None and not Path(item["worker"]).samefile(expected[name]["worker"]):
            raise FileExistsError(f"Refusing to replace unrelated worker: {item['worker']}")
    return existing


def valid_smoke(metadata_path: Path, model: str) -> bool:
    try:
        data = json.loads(metadata_path.read_text())
        if not isinstance(data, dict) or str(data.get("model", "")).casefold() != model.casefold():
            return False
        duration = next(
            (data[key] for key in ("duration_seconds", "duration", "seconds") if key in data), None
        )
        if (
            isinstance(duration, bool)
            or not isinstance(duration, (int, float))
            or not math.isfinite(duration)
            or duration <= 0
        ):
            return False
        candidates = [metadata_path.with_suffix(".wav")]
        if metadata_path.stem.endswith(".metadata"):
            candidates.append(
                metadata_path.with_name(metadata_path.stem.removesuffix(".metadata") + ".wav")
            )
        if metadata_path.stem.endswith("-metadata"):
            candidates.append(
                metadata_path.with_name(metadata_path.stem.removesuffix("-metadata") + ".wav")
            )
        if isinstance(data.get("output"), str):
            candidates.append(Path(data["output"]))
        for output in candidates:
            if not output.is_file():
                continue
            try:
                with wave.open(str(output), "rb") as audio:
                    channels, width, rate, frames, compression, _ = audio.getparams()
                    if (
                        width != 2
                        or channels < 1
                        or rate != data.get("sample_rate")
                        or frames <= 0
                        or compression != "NONE"
                    ):
                        continue
                    if abs(frames / rate - duration) > 0.02:
                        continue
                    samples = audio.readframes(frames)
                    if len(samples) == frames * channels * width and any(samples):
                        return True
            except (OSError, EOFError, wave.Error):
                continue
    except (OSError, ValueError, TypeError):
        return False
    return False


def completed_smoke(code_root: Path, model: str) -> Path | None:
    for result_root in sorted((code_root / "docs").glob("*/assets/results")):
        for metadata in sorted((result_root / model).glob("*.json")):
            if not metadata.name.endswith(".request.json") and valid_smoke(metadata, model):
                return metadata
    return None


def register(project_root: Path, code_root: Path) -> dict:
    project_root, code_root = project_root.resolve(strict=True), code_root.resolve(strict=True)
    bridge_source = code_root / "configs/comfy_nodes/minimax_audio/__init__.py"
    if not bridge_source.is_file():
        raise FileNotFoundError(f"Missing bridge source: {bridge_source}")
    expected = {}
    for model, (environment, worker_name) in LAYOUT.items():
        environment_root = project_root / "third_party" / environment
        item = {
            "python": str(environment_root / ".venv/bin/python"),
            "worker": str(code_root / f"scripts/audio_{worker_name}_worker.py"),
            "model_root": str(project_root / "models/audio" / model),
            "cwd": str(environment_root),
        }
        for key in ("python", "worker"):
            if not Path(item[key]).is_file():
                raise FileNotFoundError(f"Missing {model} {key}: {item[key]}")
        if not os.access(item["python"], os.X_OK):
            raise PermissionError(f"Python is not executable: {item['python']}")
        if not Path(item["model_root"]).is_dir():
            raise FileNotFoundError(f"Missing {model} model directory: {item['model_root']}")
        expected[model] = item
    runtime_path = project_root / "third_party/audio/runtime.json"
    existing = read_existing(runtime_path, expected)
    bridge_directory = project_root / "third_party/ComfyUI/custom_nodes/MinimaxLocalAudio"
    if bridge_directory.is_symlink():
        raise FileExistsError(f"Refusing to modify a linked node directory: {bridge_directory}")
    node = bridge_directory / "__init__.py"
    node_exists = node.exists() or node.is_symlink()
    if node_exists:
        if not node.is_symlink():
            raise FileExistsError(f"Refusing to replace an unrelated node: {node}")
        previous_source = (
            existing.get("_bridge_source") if existing.get("_managed_by") == OWNER else None
        )
        allowed = [bridge_source] + (
            [Path(previous_source)] if isinstance(previous_source, str) else []
        )
        # A previously managed absolute link may outlive its worktree. Its
        # recorded link target identifies the bridge even when the file is gone.
        recorded_link = isinstance(previous_source, str) and os.readlink(node) == previous_source
        if not recorded_link and not any(
            target.is_file() and node.samefile(target) for target in allowed
        ):
            raise FileExistsError(f"Refusing to replace an unrelated node symlink: {node}")
    runtime = {"_managed_by": OWNER, "_bridge_source": str(bridge_source)}
    for model, item in expected.items():
        smoke = completed_smoke(code_root, model)
        runtime[model] = {**existing.get(model, {}), **item, "ready": smoke is not None}
        if smoke:
            runtime[model]["smoke_metadata"] = str(smoke)
        else:
            runtime[model].pop("smoke_metadata", None)
    runtime_path.parent.mkdir(parents=True, exist_ok=True)
    bridge_directory.mkdir(parents=True, exist_ok=True)
    temporary_name = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", dir=runtime_path.parent, delete=False, suffix=".json"
        ) as stream:
            temporary_name = Path(stream.name)
            json.dump(runtime, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        if not node_exists:
            # An unexpected file created concurrently is protected by symlink's
            # exclusive creation semantics.
            node.symlink_to(bridge_source)
        elif not node.exists() or not node.samefile(bridge_source):
            with tempfile.TemporaryDirectory(dir=bridge_directory) as directory:
                temporary_link = Path(directory) / "__init__.py"
                temporary_link.symlink_to(bridge_source)
                temporary_link.replace(node)
        temporary_name.replace(runtime_path)
    finally:
        if temporary_name:
            temporary_name.unlink(missing_ok=True)
    return runtime


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--code-root", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(register(args.project_root, args.code_root), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

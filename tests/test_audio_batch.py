import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "audio_batch", Path(__file__).parents[1] / "scripts/audio_batch.py"
)
batch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(batch)


class Runner:
    def run(self, model, request, folder):
        assert model == "ming3"
        assert request["text"] == "你好"
        (folder / "output.wav").write_bytes(b"validated by runner")
        (folder / "metadata.json").write_text('{"seconds": 1}')


def test_batch_calls_runtime_and_keeps_per_sample_metadata(tmp_path):
    output = tmp_path / "results"
    batch.run_samples(Runner(), "ming3", [{"id": "voice-a", "text": "你好"}], output)
    assert (output / "voice-a/output.wav").is_file()
    assert json.loads((output / "index.json").read_text())[0]["id"] == "voice-a"
    with pytest.raises(FileExistsError):
        batch.run_samples(Runner(), "ming3", [{"id": "voice-a", "text": "你好"}], output)


@pytest.mark.parametrize("ids", [["../escape"], ["a", "a"], [""], ["ok", "/absolute"]])
def test_batch_rejects_bad_ids_before_creating_output(tmp_path, ids):
    output = tmp_path / "results"
    with pytest.raises(ValueError):
        batch.run_samples(Runner(), "ming3", [{"id": key} for key in ids], output)
    assert not output.exists()

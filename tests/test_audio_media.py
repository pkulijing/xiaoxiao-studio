import struct
import wave

import pytest

from minimax.audio_media import AudioMedia


def recording(path, *, silent=False):
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(b"\0\0" * 16000 if silent else struct.pack("<h", 2000) * 16000)


def test_prepare_real_audio(tmp_path):
    source, output = tmp_path / "source.wav", tmp_path / "output.wav"
    recording(source)
    info = AudioMedia.prepare(source, output)
    assert info.duration == pytest.approx(1, abs=0.01)
    assert (info.sample_rate, info.channels) == (24000, 1)
    assert source.read_bytes() != output.read_bytes()
    with pytest.raises(FileExistsError):
        AudioMedia.prepare(source, output)


def test_invalid_and_silent_audio_are_rejected(tmp_path):
    source, output = tmp_path / "source.wav", tmp_path / "output.wav"
    recording(source, silent=True)
    with pytest.raises(ValueError, match="静音"):
        AudioMedia.prepare(source, output)
    assert not output.exists()
    source.write_bytes(b"invalid")
    with pytest.raises(ValueError):
        AudioMedia.prepare(source, output)
    assert not output.exists()


def test_input_output_same_file_protected(tmp_path):
    source = tmp_path / "source.wav"
    recording(source)
    before = source.read_bytes()
    with pytest.raises(FileExistsError):
        AudioMedia.prepare(source, source)
    assert source.read_bytes() == before

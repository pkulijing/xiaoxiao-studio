"""生成、换声及通话使用独立编码后的交付文件。"""

import math
import struct
import wave
from uuid import uuid4

import pytest

from minimax.mobile_app import JobRequest
from minimax.voice_calls import VoiceCalls
from tests.test_mobile_service import setup as setup
from tests.test_voice_calls import Runner, speak, until


def tone(path, seconds=1, rate=24000):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        stream.writeframes(
            b"".join(
                struct.pack("<h", int(8000 * math.sin(i * 440 * 2 * math.pi / rate)))
                for i in range(int(seconds * rate))
            )
        )


@pytest.mark.parametrize("format", ["mp3", "wav"])
def test_tts_output_format_persists_and_collects_one_playable_result(setup, format):
    _, _, service = setup
    job = service.submit(
        {
            "id": str(uuid4()),
            "workflow": "tts",
            "prompt": "你好",
            "instruct": "自然",
            "audio_format": format,
        }
    )
    assert job["audio_format"] == format
    relative = f"{job['id']}/result_00001_.wav"
    path = service.roots["output"] / relative
    tone(path)
    service._output_file(job, relative)
    service._output_file(job, relative)  # 后端历史会重复报告原来的WAV名称。
    service._collect_disk_outputs(job)
    result = service.get_job(job["id"])["outputs"]
    assert len(result) == 1
    assert result[0]["media_type"] == ("audio/mpeg" if format == "mp3" else "audio/wav")
    assert result[0]["duration"] == pytest.approx(1, abs=0.15)
    assert service.file_path(result[0]["id"]).suffix == "." + format
    if format == "mp3":
        assert not path.exists()


def test_api_defaults_to_mp3_and_rejects_unknown_format():
    assert JobRequest(id=str(uuid4()), workflow="tts").audio_format == "mp3"
    with pytest.raises(ValueError):
        JobRequest(id=str(uuid4()), workflow="tts", audio_format="aac")


def test_queue_rejects_invalid_audio_format_before_registration(setup):
    _, _, service = setup
    with pytest.raises(ValueError, match="格式"):
        service.submit(
            {
                "id": str(uuid4()),
                "workflow": "tts",
                "prompt": "你好",
                "instruct": "自然",
                "audio_format": "aac",
            }
        )
    assert service.db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0


def test_voice_call_mp3_preserves_realtime_pcm_and_saved_chunk(setup):
    _, _, service = setup
    runner = Runner()
    manager = VoiceCalls(service, runner_factory=lambda _: runner)
    service.voice_calls = manager
    try:
        call = manager.start(
            {"id": str(uuid4()), "persona": "朋友", "instruct": "自然女声", "audio_format": "mp3"}
        )
        until(call, "phase")
        speak(call)
        end, events = until(call, "turn_end")
        assert end["status"] == "completed"
        assert any(event["type"] == "audio" for event in events)
        job = service.get_job(call.job_id)
        assert job["audio_format"] == "mp3"
        assert len(job["outputs"]) == 1
        assert job["outputs"][0]["media_type"] == "audio/mpeg"
        assert job["chat_turns"][0]["chunks"][0]["file_id"] == job["outputs"][0]["id"]
    finally:
        manager.close()
        service.close()


def test_failed_mp3_encoding_keeps_source_and_cleans_temporary_files(tmp_path, monkeypatch):
    import subprocess

    from minimax.speech_delivery import prepare_speech_output

    source = tmp_path / "result.wav"
    tone(source)
    original = subprocess.run

    def fail_encoder(arguments, **kwargs):
        if "libmp3lame" in arguments:
            raise subprocess.CalledProcessError(1, arguments)
        return original(arguments, **kwargs)

    monkeypatch.setattr("minimax.speech_delivery.subprocess.run", fail_encoder)
    with pytest.raises(ValueError, match="编码失败"):
        prepare_speech_output({"workflow": "tts", "audio_format": "mp3"}, source)
    assert source.exists()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["result.wav"]


def test_voice_call_encoding_failure_still_ends_turn(setup, monkeypatch):
    _, _, service = setup
    runner = Runner()
    manager = VoiceCalls(service, runner_factory=lambda _: runner)
    service.voice_calls = manager

    def fail(*args):
        raise ValueError("语音 MP3 编码失败")

    monkeypatch.setattr("minimax.speech_delivery.prepare_speech_output", fail)
    try:
        call = manager.start(
            {"id": str(uuid4()), "persona": "朋友", "instruct": "自然", "audio_format": "mp3"}
        )
        until(call, "phase")
        speak(call)
        end, _ = until(call, "turn_end")
        assert end["status"] == "failed"
        job = service.get_job(call.job_id)
        assert job["chat_turns"][0]["status"] == "failed"
        assert "编码失败" in job["chat_turns"][0]["error"]
    finally:
        manager.close()
        service.close()


def test_voice_convert_mp3_boundary_duration_passes_after_encoding(setup):
    _, _, service = setup
    source_path = service.roots["input"] / "target.wav"
    tone(source_path, seconds=2.0)
    target = service._register("input", "target.wav", 0, 0, "audio/wav")
    job = service.submit(
        {
            "id": str(uuid4()),
            "workflow": "voice_convert",
            "target_id": target["id"],
            "reference_id": target["id"],
            "audio_format": "mp3",
        }
    )
    # 源 WAV 在 0.25s 容差内（+0.23s），LAME 编码帧填充后 MP3 略超 0.25s，不应在删源后复检失败。
    relative = f"{job['id']}/result_00001_.wav"
    output_path = service.roots["output"] / relative
    tone(output_path, seconds=2.23)
    service._output_file(job, relative)
    outputs = service.get_job(job["id"])["outputs"]
    assert len(outputs) == 1
    assert outputs[0]["media_type"] == "audio/mpeg"
    assert not output_path.exists()


def test_voice_call_mp3_encoding_runs_outside_locks(setup, monkeypatch):
    import threading

    from minimax import speech_delivery

    _, _, service = setup
    runner = Runner()
    manager = VoiceCalls(service, runner_factory=lambda _: runner)
    service.voice_calls = manager
    original = speech_delivery.prepare_speech_output
    lock_states = []

    def spy_prepare(job, source, *args, **kwargs):
        result = []

        def probe():
            call_free = call.lock.acquire(blocking=False)
            if call_free:
                call.lock.release()
            service_free = service.lock.acquire(blocking=False)
            if service_free:
                service.lock.release()
            result.append((call_free, service_free))

        t = threading.Thread(target=probe)
        t.start()
        t.join(5)
        lock_states.extend(result)
        return original(job, source, *args, **kwargs)

    monkeypatch.setattr("minimax.speech_delivery.prepare_speech_output", spy_prepare)
    try:
        call = manager.start(
            {"id": str(uuid4()), "persona": "朋友", "instruct": "自然女声", "audio_format": "mp3"}
        )
        until(call, "phase")
        speak(call)
        end, _ = until(call, "turn_end")
        assert end["status"] == "completed"
        assert lock_states == [(True, True)]
    finally:
        manager.close()
        service.close()


def test_audio_media_inspect_min_duration_zero_error_message(tmp_path):
    from minimax.audio_media import AudioMedia

    path = tmp_path / "long.wav"
    tone(path, seconds=1.5)
    with pytest.raises(ValueError, match="不超过 1 秒") as exc_info:
        AudioMedia.inspect(path, max_duration=1, min_duration=0)
    assert "0.3" not in str(exc_info.value)


def test_voice_convert_mp3_rejects_mismatched_wav_before_deleting_source(setup):
    _, _, service = setup
    source_path = service.roots["input"] / "target.wav"
    tone(source_path, seconds=2.0)
    target = service._register("input", "target.wav", 0, 0, "audio/wav")
    job = service.submit(
        {
            "id": str(uuid4()),
            "workflow": "voice_convert",
            "target_id": target["id"],
            "reference_id": target["id"],
            "audio_format": "mp3",
        }
    )
    relative = f"{job['id']}/result_00001_.wav"
    output_path = service.roots["output"] / relative
    tone(output_path, seconds=2.5)
    with pytest.raises(ValueError, match="换声输出时长"):
        service._output_file(job, relative)
    assert output_path.exists()

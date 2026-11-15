import array

import pytest

from minimax.voice_activity import VoiceActivity


def pcm(seconds, level=0):
    return array.array("h", [level] * int(16000 * seconds)).tobytes()


def feed(vad, data, block=1280):
    return [
        event
        for start in range(0, len(data), block)
        for event in vad.feed(data[start : start + block])
    ]


def test_silence_and_brief_noise_do_not_submit():
    vad = VoiceActivity()
    assert not feed(vad, pcm(1))
    events = feed(vad, pcm(0.04, 2000) + pcm(1))
    assert not events


def test_speech_keeps_preroll_waits_for_pause_and_emits_one_utterance():
    vad = VoiceActivity()
    events = feed(vad, pcm(0.3) + pcm(0.3, 2000) + pcm(0.2) + pcm(0.3, 2000))
    assert [e["type"] for e in events] == ["speech_start"]
    end = feed(vad, pcm(0.7))
    assert [e["type"] for e in end] == ["utterance"]
    assert end[0]["pcm"].count(b"\xd0\x07") == 9600
    assert len(end[0]["pcm"]) <= 16000 * 2 * 2


def test_chunk_boundaries_do_not_change_detection():
    data = pcm(0.3) + pcm(0.4, 2000) + pcm(0.8)
    first, second = VoiceActivity(), VoiceActivity()
    a, b = feed(first, data, 640), feed(second, data, 222)
    assert [e["type"] for e in a] == [e["type"] for e in b]
    assert a[-1]["pcm"] == b[-1]["pcm"]


def test_long_utterance_is_bounded_and_requires_silence_to_rearm():
    vad = VoiceActivity(max_seconds=1)
    events = feed(vad, pcm(3, 2000))
    assert [e["type"] for e in events] == ["speech_start", "too_long"]
    assert not feed(vad, pcm(0.8))
    assert [e["type"] for e in feed(vad, pcm(0.3, 2000) + pcm(0.7))] == [
        "speech_start",
        "utterance",
    ]


def test_reset_discards_muted_pending_speech_and_invalid_pcm_rejected():
    vad = VoiceActivity()
    feed(vad, pcm(0.3, 2000))
    vad.reset()
    assert not feed(vad, pcm(1))
    with pytest.raises(ValueError):
        vad.feed(b"1")
    with pytest.raises(ValueError):
        vad.feed(b"\0" * 65538)


@pytest.mark.parametrize("prefix,speech", [(0, 0.16), (0.3, 19.8)])
def test_emitted_utterances_fit_asr_contract(prefix, speech):
    events = feed(VoiceActivity(), pcm(prefix) + pcm(speech, 2000) + pcm(0.7))
    utterance = next(event for event in events if event["type"] == "utterance")
    assert 9600 <= len(utterance["pcm"]) <= 640000

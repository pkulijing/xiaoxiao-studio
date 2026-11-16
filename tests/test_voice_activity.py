import array

import pytest

from minimax.voice_activity import VoiceActivity


def pcm(seconds, level=0):
    return array.array("h", [level] * int(16000 * seconds)).tobytes()


def feed(vad, data, block=1280, *, interrupting=False):
    return [
        event
        for start in range(0, len(data), block)
        for event in vad.feed(data[start : start + block], interrupting=interrupting)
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


def test_interrupt_requires_a_full_second_and_preserves_the_first_words():
    vad = VoiceActivity()
    assert not feed(vad, pcm(0.3) + pcm(0.98, 2000), interrupting=True)
    assert [event["type"] for event in feed(vad, pcm(0.02, 2000), interrupting=True)] == [
        "speech_start"
    ]
    events = feed(vad, pcm(0.2, 2200) + pcm(0.7), interrupting=True)
    utterance = next(event for event in events if event["type"] == "utterance")
    assert utterance["pcm"].count(b"\xd0\x07") == 16000
    assert utterance["pcm"].count(b"\x98\x08") == 3200


def test_playback_noise_under_higher_threshold_and_short_bursts_do_not_interrupt():
    assert not feed(VoiceActivity(), pcm(3, 600), interrupting=True)
    assert not feed(VoiceActivity(), pcm(0.4, 3000) + pcm(0.7), interrupting=True)
    assert not feed(VoiceActivity(), (pcm(0.2, 3000) + pcm(0.16)) * 6, interrupting=True)


def test_interrupt_allows_brief_syllable_gaps_and_has_no_frame_size_dependency():
    data = pcm(0.3) + (pcm(0.18, 2000) + pcm(0.02)) * 5 + pcm(0.1, 2000) + pcm(0.7)
    first = feed(VoiceActivity(), data, block=640, interrupting=True)
    second = feed(VoiceActivity(), data, block=222, interrupting=True)
    assert [e["type"] for e in first] == ["speech_start", "utterance"]
    assert first == second


def test_starting_playback_does_not_reuse_a_listening_candidate():
    vad = VoiceActivity()
    assert not feed(vad, pcm(0.04, 2000))
    assert not feed(vad, pcm(0.98, 2000), interrupting=True)


def test_finishing_playback_mid_candidate_keeps_the_first_second():
    vad = VoiceActivity()
    assert not feed(vad, pcm(0.98, 2000), interrupting=True)
    events = feed(vad, pcm(0.2, 2000) + pcm(0.7), interrupting=False)
    assert [event["type"] for event in events] == ["speech_start", "utterance"]
    assert events[-1]["pcm"].count(b"\xd0\x07") == 18880


def test_segmented_long_speech_keeps_every_voiced_sample():
    vad = VoiceActivity(max_seconds=1, segment_long=True)
    events = feed(vad, pcm(3.4, 2000) + pcm(0.7))
    pieces = [e for e in events if e["type"] == "utterance"]
    assert len(pieces) >= 4
    assert sum(e["pcm"].count(b"\xd0\x07") for e in pieces) == 54400
    assert all(len(e["pcm"]) <= 32000 for e in pieces)
    assert pieces[-1]["final"]
    assert not any(e["type"] == "too_long" for e in events)


def test_finish_trims_only_silence_to_fit_asr_limit():
    vad = VoiceActivity(segment_long=True)
    feed(vad, pcm(19.9, 2000) + pcm(0.2))
    pieces = [e for e in vad.finish() if e["type"] == "utterance"]
    assert sum(e["pcm"].count(b"\xd0\x07") for e in pieces) == 318400
    assert all(len(e["pcm"]) <= 640000 for e in pieces)


def test_finish_preserves_short_tail_after_long_segment():
    vad = VoiceActivity(segment_long=True)
    events = feed(vad, pcm(20.1, 2000)) + vad.finish()
    pieces = [e for e in events if e["type"] == "utterance"]
    assert sum(e["pcm"].count(b"\xd0\x07") for e in pieces) == 321600
    assert pieces[-1]["final"]


def test_finish_does_not_trim_new_partial_frame_after_pause():
    vad = VoiceActivity(segment_long=True)
    feed(vad, pcm(0.5, 2000) + pcm(0.2) + pcm(0.01, 2000))
    pieces = [e for e in vad.finish() if e["type"] == "utterance"]
    assert sum(e["pcm"].count(b"\xd0\x07") for e in pieces) == 8160

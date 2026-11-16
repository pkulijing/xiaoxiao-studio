from uuid import uuid4

import pytest

from minimax.voice_input_journal import VoiceInputJournal
from tests.test_mobile_service import setup as setup


def test_saved_packets_survive_reopen_and_duplicate_is_not_appended(setup):
    _, _, service = setup
    journal = VoiceInputJournal(service)
    job, stream = str(uuid4()), str(uuid4())
    assert journal.append(job, stream, 0, b"\x01\x00" * 1280, 0)
    assert not journal.append(job, stream, 0, b"\x01\x00" * 1280, 0)
    again = VoiceInputJournal(service)
    assert again.state(job, stream) == {"sequence": 0, "samples": 1280}
    assert b"".join(again.audio(job)) == b"\x01\x00" * 1280
    with pytest.raises(ValueError, match="序号|内容"):
        again.append(job, stream, 0, b"\x02\x00" * 1280, 0)
    with pytest.raises(ValueError, match="序号"):
        again.append(job, stream, 2, b"\x01\x00" * 1280, 0)


def test_boundaries_dont_add_audio_and_jobs_are_isolated(setup):
    _, _, service = setup
    journal = VoiceInputJournal(service)
    job, stream = str(uuid4()), str(uuid4())
    journal.append(job, stream, 0, bytes(2560), 0)
    journal.append(job, stream, 1, b"", 1)
    assert journal.state(job, stream) == {"sequence": 1, "samples": 1280}
    assert journal.state(str(uuid4()), stream) == {"sequence": -1, "samples": 0}
    journal.delete(job)
    assert list(journal.audio(job)) == []

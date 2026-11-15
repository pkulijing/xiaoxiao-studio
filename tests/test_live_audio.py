import pytest

from minimax.live_audio import PcmChunks


def test_sentence_boundaries_do_not_insert_silence_or_drop_samples():
    stream = PcmChunks(frames=24)
    assert list(stream.feed(b"\x01\x00" * 4000)) == []
    chunks = list(stream.feed(b"\x02\x00" * 12000))
    assert len(chunks) == 1 and chunks[0][1] == 15360
    final = list(stream.feed(b"", final=True))
    assert final[0][1] == 640
    reconstructed = chunks[0][0] + final[0][0][:1280]
    assert reconstructed == b"\x01\x00" * 4000 + b"\x02\x00" * 12000


def test_final_chunk_padding_and_closed_input():
    stream = PcmChunks(frames=24)
    [(data, valid)] = list(stream.feed(b"\x01\x00" * 641, final=True))
    assert valid == 641 and len(data) == 30720
    assert data[:1282] == b"\x01\x00" * 641
    assert set(data[1282:]) == {0}
    with pytest.raises(ValueError):
        list(stream.feed(b"\0\0"))


def test_invalid_pcm_and_empty_final():
    with pytest.raises(ValueError):
        list(PcmChunks(frames=24).feed(b"x"))
    assert list(PcmChunks(frames=24).feed(b"", final=True)) == []

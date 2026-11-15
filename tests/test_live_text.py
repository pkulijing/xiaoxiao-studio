import pytest

from minimax.live_text import sentences


def test_fragments_preserve_chinese_sentences_and_tail():
    assert list(sentences(["你好。今天", "天气不错！明", "天再聊"], minimum=5, maximum=20)) == [
        "你好。今天天气不错！",
        "明天再聊",
    ]


def test_english_words_are_not_split_at_budget():
    parts = list(
        sentences(["one two extraordinary words without punctuation"], minimum=4, maximum=18)
    )
    assert parts == ["one two", "extraordinary", "words without", "punctuation"]


def test_decimal_period_is_not_a_sentence_boundary():
    assert list(sentences(["The value is 3.", "14. Next sentence."], minimum=1, maximum=60)) == [
        "The value is 3.14.",
        "Next sentence.",
    ]


def test_long_chinese_has_bounded_sentences():
    assert list(sentences(["甲" * 25], minimum=3, maximum=10)) == ["甲" * 10, "甲" * 10, "甲" * 5]


def test_empty_non_string_and_total_limit():
    assert list(sentences(["", "  "])) == []
    with pytest.raises(ValueError):
        list(sentences([None]))
    with pytest.raises(ValueError):
        list(sentences(["甲" * 8001]))
    with pytest.raises(ValueError):
        list(sentences(["a" * 130], maximum=120))


def test_stream_is_consumed_lazily():
    seen = []

    def stream():
        for text in ("你好，今天很高兴见到你。", "我们开始讲故事吧。", "最后一句。"):
            seen.append(text)
            yield text

    chunks = sentences(stream(), minimum=5)
    assert next(chunks) == "你好，今天很高兴见到你。"
    assert len(seen) == 1


def test_chat_can_flush_short_clauses_without_changing_narration_defaults():
    text = "太好了，心情好就去公园走走，让这份好心情跟着阳光一起放大。"
    assert (
        next(sentences([text], minimum=8, maximum=24, clauses=True))
        == "太好了，心情好就去公园走走，"
    )
    assert list(sentences([text], minimum=8, maximum=40)) == [text]

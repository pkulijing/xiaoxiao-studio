import pytest

from minimax.voice_expression import DEFAULT_DELIVERY, VOCAL_TAGS, VoiceExpression


def parse(text, *, by_character=False):
    expression = VoiceExpression()
    output = "".join(expression.fragments(iter(text) if by_character else [text]))
    return expression.delivery, output


@pytest.mark.parametrize("by_character", [False, True])
def test_delivery_is_separate_and_body_streams_before_response_ends(by_character):
    expression = VoiceExpression()

    def source():
        head = "  <voice>轻声，略显失落。</voice>"
        yield from head if by_character else [head]
        yield "好吧，下次再聊。"
        assert expression.delivery == "轻声，略显失落。"
        assert received == ["好吧，下次再聊。"]
        yield "晚安。"

    received = []
    for fragment in expression.fragments(source()):
        received.append(fragment)
    assert "".join(received) == "好吧，下次再聊。晚安。"


@pytest.mark.parametrize("by_character", [False, True])
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("（低头，心里有些失落）好吧。", "好吧。"),
        ("(looks away)你好（轻声（心里高兴）说）。", "你好。"),
        ("*低下头*好吧。**心里难过**晚安。", "好吧。晚安。"),
        ("[笑]你好呀。", "[笑]你好呀。"),
        ("（叹气）好吧。", "[叹气]好吧。"),
        ("(sigh)好吧。", "[叹气]好吧。"),
        ("[清嗓子]我们开始吧。[笑]你好。", "[清嗓子]我们开始吧。你好。"),
        ("[悲伤]我知道了。[转身]再见。", "我知道了。再见。"),
        ("<think>心里想的东西</think>你好。", "你好。"),
        ("你好。<voice>兴奋地大喊。</voice>再见。", "你好。再见。"),
        ("你好（未闭合描写", "你好"),
        ("你好[未闭合描写", "你好"),
        ("你好*未闭合描写", "你好"),
        ("你好<think>未闭合描写", "你好"),
    ],
)
def test_streaming_filter_keeps_only_speech_and_one_known_event(text, expected, by_character):
    delivery, output = parse(text, by_character=by_character)
    assert delivery == DEFAULT_DELIVERY
    assert output == expected


def test_first_delivery_wins_and_later_headers_do_not_change_it():
    delivery, output = parse(
        "<voice>平静。</voice>你好。<voice>大喊。</voice>今天怎么样？", by_character=True
    )
    assert delivery == "平静。" and output == "你好。今天怎么样？"


@pytest.mark.parametrize("text", ["<voice>" + "字" * 121, "<voice>轻声", "<voice></voice>你好"])
def test_invalid_or_incomplete_header_never_becomes_spoken_text(text):
    expression = VoiceExpression()
    received = []
    with pytest.raises(ValueError, match="语气"):
        for fragment in expression.fragments(iter(text)):
            received.append(fragment)
    assert not received


def test_raw_output_is_bounded_even_when_everything_is_hidden():
    with pytest.raises(ValueError, match="长度"):
        list(VoiceExpression().fragments(["（" + "字" * 2000]))


def test_closing_parser_closes_upstream_generator():
    closed = []

    def source():
        try:
            yield "<voice>平静。</voice>你好。"
            yield "再见。"
        finally:
            closed.append(True)

    output = VoiceExpression().fragments(source())
    assert next(output) == "你好。"
    output.close()
    assert closed == [True]


def test_only_directions_does_not_invent_dialogue():
    assert parse("<voice>平静。</voice>（转身离开）")[1] == ""


def test_each_expression_instance_starts_with_fresh_voice_event_budget():
    for _ in range(2):
        assert parse("<voice>愉快。</voice>[笑]你好。[叹气]再见。") == (
            "愉快。",
            "[笑]你好。再见。",
        )
    assert VOCAL_TAGS == ("[笑]", "[叹气]", "[咳嗽]", "[清嗓子]")

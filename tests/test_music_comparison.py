import pytest

from minimax.music_comparison import parse_public_case, safe_gain


def test_case_parser_keeps_common_input_and_verifies_audio_in_same_row():
    html = """<table><tr><td>acoustic,hope</td><td><details><summary>Lyrics</summary>
    [Verse]<br>一首原创测试歌<br>[Chorus]<br>一起向前走</details></td><td>
    <source src="static/audios/suno45/chinese/13.mp3"></td></tr></table>"""
    value = parse_public_case(html, "13")
    assert value["prompt"] == "acoustic,hope"
    assert value["lyrics"] == "[Verse]\n一首原创测试歌\n[Chorus]\n一起向前走"
    assert value["suno_version"] == "v4.5"
    with pytest.raises(ValueError):
        parse_public_case(html.replace("[Verse]", "not-a-section"), "13")
    with pytest.raises(ValueError):
        parse_public_case(html, "19")


def test_loudness_gain_does_not_create_clipping_or_apply_compression():
    assert safe_gain(-24, -10) == 6
    assert safe_gain(-24, -2) == 0.5
    assert safe_gain(-12, -1) == -6
    with pytest.raises(ValueError):
        safe_gain(float("-inf"), -30)

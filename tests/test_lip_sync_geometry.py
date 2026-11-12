"""对口型画幅、完整构图和模型对齐的独立契约。"""

import pytest
from PIL import Image

from minimax.lip_sync_geometry import LipSyncGeometry


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ((1920, 1080), (1024, 576)),
        ((1080, 1920), (576, 1024)),
        ((1024, 1024), (512, 512)),
        ((800, 600), (768, 576)),
        ((600, 800), (576, 768)),
    ],
)
def test_common_aspects_are_native_rectangles(source, expected):
    geometry = LipSyncGeometry.from_size(*source)
    assert geometry.output_size == expected
    assert geometry.canvas_size == expected
    assert geometry.crop_box == (0, 0, *expected)


@pytest.mark.parametrize("source", [(1001, 703), (703, 1001), (128, 129), (1672, 941), (941, 1672)])
def test_non_aligned_inputs_keep_ratio_and_even_codec_dimensions(source):
    geometry = LipSyncGeometry.from_size(*source)
    width, height = geometry.output_size
    canvas_width, canvas_height = geometry.canvas_size
    assert abs(width / height - source[0] / source[1]) <= 2 / height
    assert width % 2 == height % 2 == 0
    assert canvas_width % 16 == canvas_height % 16 == 0
    assert max(canvas_width, canvas_height) <= 1024
    assert 0 <= canvas_width - width < 16 and 0 <= canvas_height - height < 16
    left, top, right, bottom = geometry.crop_box
    assert left % 2 == top % 2 == 0
    assert (right - left, bottom - top) == (width, height)


def test_prepare_keeps_all_four_colored_edges_and_removes_only_alignment_padding():
    source = Image.new("RGB", (1001, 703), "white")
    source.paste("red", (0, 0, 30, 703))
    source.paste("blue", (971, 0, 1001, 703))
    source.paste("green", (30, 0, 971, 30))
    source.paste("yellow", (30, 673, 971, 703))
    geometry = LipSyncGeometry.from_size(*source.size)
    prepared = geometry.prepare(source)
    assert prepared.size == geometry.canvas_size
    content = prepared.crop(geometry.crop_box)
    width, height = content.size
    assert content.getpixel((0, height // 2)) == (255, 0, 0)
    assert content.getpixel((width - 1, height // 2)) == (0, 0, 255)
    assert content.getpixel((width // 2, 0)) == (0, 128, 0)
    assert content.getpixel((width // 2, height - 1)) == (255, 255, 0)


@pytest.mark.parametrize("source", [(0, 512), (63, 512), (512, 4097), (64, 4096)])
def test_invalid_or_unusable_extreme_aspects_fail_explicitly(source):
    with pytest.raises(ValueError):
        LipSyncGeometry.from_size(*source)

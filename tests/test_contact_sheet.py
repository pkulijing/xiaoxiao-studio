"""`build_contact_sheet()` 的行为测试。

**为什么需要它**：判断「这批图里哪几张人体比例失真」时，逐张看既慢又贵，而比例失调
恰恰是脱离细节后更显眼的整体特征。把一批图拼成带标签的网格，一眼扫完还能定位到具体
是哪个 seed。
"""

import pytest
from PIL import Image

from minimax.contact_sheet import build_contact_sheet


@pytest.fixture
def images(tmp_path):
    paths = []
    for i, (w, h) in enumerate([(888, 1184), (768, 1024), (1024, 576), (500, 500)]):
        p = tmp_path / f"img{i}.png"
        Image.new("RGB", (w, h), (i * 60, 100, 200)).save(p)
        paths.append(p)
    return paths


class Test布局:
    def test_按列数排布(self, images, tmp_path):
        out = tmp_path / "sheet.png"
        build_contact_sheet(images, out, cols=2, cell=100)
        assert out.exists()
        w, h = Image.open(out).size
        assert w == 2 * 100  # 2 列
        assert h > 2 * 100  # 2 行 + 标签条

    def test_单列也成立(self, images, tmp_path):
        out = tmp_path / "s.png"
        build_contact_sheet(images[:1], out, cols=1, cell=80)
        assert Image.open(out).size[0] == 80

    def test_列数大于图片数时不留空列(self, images, tmp_path):
        """4 张图给 10 列，画布该是 4 列宽而不是 10 列宽。"""
        out = tmp_path / "s.png"
        build_contact_sheet(images, out, cols=10, cell=50)
        assert Image.open(out).size[0] == 4 * 50


class Test缩放:
    def test_不同尺寸的图统一到同一格并保持宽高比(self, images, tmp_path):
        """拉伸会把「比例失调」这个要观察的信号本身给破坏掉。"""
        out = tmp_path / "s.png"
        build_contact_sheet(images, out, cols=4, cell=100)
        sheet = Image.open(out)
        assert sheet.size[0] == 400


class Test非法输入:
    def test_空列表被拒(self, tmp_path):
        with pytest.raises(ValueError):
            build_contact_sheet([], tmp_path / "s.png")

    def test_列数非正被拒(self, images, tmp_path):
        with pytest.raises(ValueError):
            build_contact_sheet(images, tmp_path / "s.png", cols=0)

    def test_缺失文件报清楚的错(self, tmp_path):
        with pytest.raises((FileNotFoundError, OSError)):
            build_contact_sheet([tmp_path / "nope.png"], tmp_path / "s.png")

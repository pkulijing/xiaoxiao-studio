"""把一批图拼成带标签的网格，供一眼比对。

判断「这批里哪几张人体比例失真」时，逐张看既慢又贵；而比例失调恰恰是**脱离细节后
更显眼**的整体特征，缩略图足够看出来。标签保留文件名，看出问题后能直接定位到是哪个
seed / 哪一档。

**每格保持原图宽高比**（letterbox 而非拉伸）：要观察的信号就是比例，拉伸会把它抹掉。
"""

from pathlib import Path

from PIL import Image, ImageDraw

__all__ = ["build_contact_sheet"]

_LABEL_H = 16
_BG = (24, 24, 24)
_FG = (230, 230, 230)


def build_contact_sheet(
    paths: list[Path] | list[str],
    out_path: Path | str,
    cols: int = 5,
    cell: int = 260,
    label: bool = True,
) -> Path:
    """把 `paths` 拼成 `cols` 列的网格写到 `out_path`。

    Args:
        paths: 图片路径，按给定顺序从左到右、从上到下排布。
        out_path: 输出文件路径。
        cols: 每行几张；多于图片数时按图片数收窄，不留空列。
        cell: 每格的边长（像素），图按最长边缩到这个尺寸。
        label: 是否在每格下方标注文件名（不含扩展名）。

    Returns:
        `out_path`。

    Raises:
        ValueError: `paths` 为空，或 `cols` / `cell` 非正。
    """
    if not paths:
        raise ValueError("paths 不能为空")
    if cols <= 0:
        raise ValueError(f"cols 须为正数，收到 {cols!r}")
    if cell <= 0:
        raise ValueError(f"cell 须为正数，收到 {cell!r}")

    cols = min(cols, len(paths))
    rows = (len(paths) + cols - 1) // cols
    band = _LABEL_H if label else 0

    sheet = Image.new("RGB", (cols * cell, rows * (cell + band)), _BG)
    draw = ImageDraw.Draw(sheet)

    for i, path in enumerate(paths):
        with Image.open(path) as im:
            im = im.convert("RGB")
            im.thumbnail((cell, cell), Image.Resampling.LANCZOS)
            x0 = (i % cols) * cell
            y0 = (i // cols) * (cell + band)
            # 居中贴入，四周留底色——letterbox 保比例
            sheet.paste(im, (x0 + (cell - im.width) // 2, y0 + (cell - im.height) // 2))
        if label:
            draw.text((x0 + 3, y0 + cell + 2), Path(path).stem[-30:], fill=_FG)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)
    return out_path

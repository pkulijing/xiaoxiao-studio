"""用真实国界与确定文字绘制本片地图、新闻包装和对称否决画面。"""

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
CJK = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"


def font(size, bold=False):
    return ImageFont.truetype(BOLD if bold else FONT, size)


def draw_graphics(directory):
    directory = Path(directory)
    output = directory / "assets"
    for name, proposal, stamp in [
        ("veto", "OFFSHORE DATA CENTER PLAN", "VETOED"),
        ("rejected", "DOMESTIC DATA CENTER PLAN", "BILL REJECTED"),
    ]:
        image = Image.new("RGB", (1024, 576), "#19212b")
        draw = ImageDraw.Draw(image)
        draw.rectangle((180, 60, 844, 530), fill="#ece9df")
        draw.text(
            (512, 110), "INFRASTRUCTURE PROPOSAL", font=font(22, True), fill="#303842", anchor="mm"
        )
        draw.text((512, 164), proposal, font=font(21), fill="#303842", anchor="mm")
        for y, width in [(220, 460), (246, 400), (272, 450), (298, 330), (324, 440), (350, 410)]:
            draw.rectangle((260, y, 260 + width, y + 5), fill="#b4b1a9")
        draw.rounded_rectangle((240, 385, 784, 475), radius=4, outline="#ac252b", width=7)
        draw.text((512, 430), stamp, font=font(44, True), fill="#ac252b", anchor="mm")
        image.save(output / f"graphic_{name}.png")
    image = Image.new("RGB", (1024, 576), "#0d1420")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 1024, 92), fill="#182333")
    draw.line((512, 92, 512, 576), fill="#a1a7af", width=2)
    headings = [
        (256, "DEMOCRATS KEEP DATA", "CENTERS OUT OF AMERICA"),
        (768, "TRUMP BRINGS AMERICA'S", "AI INFRASTRUCTURE HOME"),
    ]
    for x, first, second in headings:
        draw.text((x, 38), first, font=font(19, True), fill="white", anchor="mm")
        draw.text((x, 66), second, font=font(19, True), fill="white", anchor="mm")
    data = json.loads((output / "countries.geojson").read_text())
    features = {f["properties"]["ADMIN"]: f for f in data["features"]}
    markers = []
    for side in (0, 1):
        offset = side * 512

        def point(lon, lat, offset=offset):
            return (offset + 26 + (lon + 171) / 124 * 460, 122 + (84 - lat) / 66 * 328)

        for country in ("United States of America", "Canada"):
            geometry = features[country]["geometry"]
            polygons = (
                geometry["coordinates"]
                if geometry["type"] == "MultiPolygon"
                else [geometry["coordinates"]]
            )
            color = (
                "#8e4144"
                if side
                else ("#466b96" if country == "United States of America" else "#858e99")
            )
            for polygon in polygons:
                coords = polygon[0]
                if all(-179 <= lon <= -47 and 18 <= lat <= 85 for lon, lat in coords):
                    draw.polygon(
                        [point(lon, lat) for lon, lat in coords], fill=color, outline="#c4ccd5"
                    )
        x, y = point(-85, 51)
        markers.append((round(x - offset, 3), round(y, 3)))
        draw.ellipse((x - 8, y - 8, x + 8, y + 8), fill="#e9bb60", outline="#fff0b1", width=2)
        draw.text(
            (x + 14, y + 2), "AI DATA CENTER", font=font(12, True), fill="#ffe7aa", anchor="lm"
        )
        draw.text(
            (offset + 256, 458),
            "OFFSHORE INFRASTRUCTURE" if not side else "DOMESTIC INFRASTRUCTURE",
            font=font(17, True),
            fill="white",
            anchor="mm",
        )
        draw.text(
            (offset + 256, 490),
            "INTERNATIONAL BORDERS" if not side else "TRUMP'S IMAGINED MAP",
            font=font(14),
            fill="#d5b98a" if side else "#a9b5c5",
            anchor="mm",
        )
    assert markers[0] == markers[1]
    draw.text(
        (512, 111), "SAME PROJECT. TWO VICTORIES.", font=font(14, True), fill="#d5b98a", anchor="mm"
    )
    image.save(output / "graphic_news.png")
    (output / "map_source.json").write_text(
        json.dumps(
            {
                "source": "https://github.com/nvkelso/natural-earth-vector/blob/master/geojson/ne_110m_admin_0_countries.geojson",
                "marker_lon_lat": [-85, 51],
                "relative_marker_pixels": markers,
                "note": "The right panel is a fictional imagined political classification; geography and project coordinates are identical.",
            },
            indent=2,
        )
        + "\n"
    )
    image = Image.new("RGB", (1024, 576), "#080b10")
    draw = ImageDraw.Draw(image)
    draw.text((512, 218), "A HISTORIC BIPARTISAN", font=font(35, True), fill="#ece9df", anchor="mm")
    draw.text((512, 274), "AGREEMENT", font=font(52, True), fill="#d5b98a", anchor="mm")
    draw.text(
        (512, 354),
        "历史性的两党共识",
        font=ImageFont.truetype(CJK, 28),
        fill="#c3cbd5",
        anchor="mm",
    )
    image.save(output / "graphic_end.png")


if __name__ == "__main__":
    draw_graphics(Path(__file__).resolve().parent)

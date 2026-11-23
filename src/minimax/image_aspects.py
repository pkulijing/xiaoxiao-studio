"""图片生成与参考编辑共享的画幅，保留旧任务的三种比例键。"""

from typing import Literal

ImageAspect = Literal[
    "square", "portrait", "4:3", "2:3", "3:2", "9:16", "landscape", "9:21", "21:9"
]

# 基础尺寸均按16像素对齐且最长边不超过1024；各模型沿用自己的生成面积与网格。
IMAGE_ASPECT_SIZES: dict[ImageAspect, tuple[int, int]] = {
    "square": (1024, 1024),
    "portrait": (768, 1024),
    "4:3": (1024, 768),
    "2:3": (672, 1008),
    "3:2": (1008, 672),
    "9:16": (576, 1024),
    "landscape": (1024, 576),
    "9:21": (432, 1008),
    "21:9": (1008, 432),
}
IMAGE_ASPECT_LABELS = {
    key: {"square": "1:1", "portrait": "3:4", "landscape": "16:9"}.get(key, key)
    for key in IMAGE_ASPECT_SIZES
}

"""对口型的源画幅、推理画布与最终可见区域。"""

from dataclasses import dataclass

from PIL import Image


@dataclass(frozen=True)
class LipSyncGeometry:
    source_size: tuple[int, int]
    output_size: tuple[int, int]
    canvas_size: tuple[int, int]
    crop_box: tuple[int, int, int, int]

    @classmethod
    def from_size(cls, width: int, height: int):
        if any(isinstance(value, bool) or not isinstance(value, int) for value in (width, height)):
            raise ValueError("图片尺寸无效")
        if min(width, height) < 64 or max(width, height) > 4096:
            raise ValueError("图片边长须为 64–4096 像素")
        if width == height:
            output_width, output_height = 512, 512
        else:
            scale = min(576 / min(width, height), 1024 / max(width, height))
            output_width = round(width * scale / 2) * 2
            output_height = round(height * scale / 2) * 2
        if min(output_width, output_height) < 64:
            raise ValueError("图片画幅过于狭长，等比例输出的短边须至少 64 像素")
        canvas_width = (output_width + 15) // 16 * 16
        canvas_height = (output_height + 15) // 16 * 16
        # YUV420 的裁切起点也取偶数；只移除模型对齐所需的少量补边。
        left = (canvas_width - output_width) // 4 * 2
        top = (canvas_height - output_height) // 4 * 2
        return cls(
            (width, height),
            (output_width, output_height),
            (canvas_width, canvas_height),
            (left, top, left + output_width, top + output_height),
        )

    @property
    def needs_crop(self):
        return self.crop_box != (0, 0, *self.canvas_size)

    @staticmethod
    def required_memory(width: int, height: int):
        if (
            any(isinstance(value, bool) or not isinstance(value, int) for value in (width, height))
            or min(width, height) < 64
            or max(width, height) > 1024
            or width % 16
            or height % 16
            or width * height > 1024 * 576
        ):
            raise ValueError("对口型推理画布尺寸无效或超过已验证的分辨率预算")
        # 就绪门槛指新增可用显存；大画布按本机实测提高门槛，最终仍校验实际推理结果。
        return (12 if width * height <= 512 * 512 else 21) * 1024**3

    def prepare(self, picture: Image.Image):
        if picture.size != self.source_size:
            raise ValueError("图片尺寸与推理布局不符")
        resized = picture.convert("RGB").resize(self.output_size, Image.Resampling.LANCZOS)
        if not self.needs_crop:
            return resized
        canvas = Image.new("RGB", self.canvas_size, (127, 127, 127))
        canvas.paste(resized, self.crop_box[:2])
        return canvas

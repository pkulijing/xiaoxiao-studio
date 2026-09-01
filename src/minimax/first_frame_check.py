"""比对「喂给 I2V 的那张图」与「产出视频的首帧」，判断首帧约束是不是真的生效了。

针对的是一种**不报错的失败**：I2V 工作流一旦丢了 first_frame 连线，就会安静地退化成
T2V —— 不报错、正常跑完、产物看起来也正常。两条路用的是同一段 prompt，所以产物本来
就该长得像，肉眼分不清「像是因为约束生效」还是「像是因为 prompt 相同」。唯一可靠的
破绽是首帧与输入图的相似度，故这里给出一个数而不是一句判断。

SSIM 用 scikit-image 的标准实现，不自造公式：自造的话「实现写错了」与「图确实不像」
会一起绿，而这个模块存在的全部意义就是不被这种同源错误骗过。
"""

import hashlib
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image
from skimage.metrics import structural_similarity


class FirstFrameCheck:
    """首帧一致性判据。

    `threshold` 默认 0.9：首帧要过一次 VAE 编解码往返再加视频压缩，到不了 1.0，
    而约束失效时会掉到 0.3 上下——两者相距极远，阈值放在中间很宽松也够用。
    """

    def __init__(self, threshold: float = 0.9, ffmpeg: str = "ffmpeg"):
        self._threshold = threshold
        self._ffmpeg = ffmpeg

    def _run(self, args: list[str]) -> None:
        """跑一条 ffmpeg。失败时把它的 stderr 原样带出来——ffmpeg 的报错本身就是诊断。"""
        try:
            proc = subprocess.run(
                [self._ffmpeg, "-y", "-loglevel", "error", *args],
                capture_output=True,
                text=True,
            )
        except OSError as exc:
            raise RuntimeError(f"起不来 {self._ffmpeg}：{exc}") from exc
        if proc.returncode != 0:
            raise RuntimeError(f"{self._ffmpeg} 退出码 {proc.returncode}：{proc.stderr.strip()}")

    def extract_first_frame(self, video: Path | str, out_png: Path | str) -> Path:
        out_png = Path(out_png)
        self._run(["-i", str(video), "-frames:v", "1", str(out_png)])
        return out_png

    @staticmethod
    def _load_gray(path: Path | str) -> np.ndarray:
        """读成灰度。SSIM 比的是结构，转灰度可避免让色彩差异淹没结构差异。"""
        with Image.open(path) as im:
            return np.asarray(im.convert("L"), dtype=np.uint8)

    def score(self, image_a: Path | str, image_b: Path | str) -> float:
        """两张图的 SSIM，取值 [-1, 1]，完全相同为 1.0。

        尺寸不一致直接炸而不是悄悄缩放：那多半意味着链路上某处接错了分辨率，
        缩放会把这个真问题磨平成一个「还行」的分数。
        """
        gray_a = self._load_gray(image_a)
        gray_b = self._load_gray(image_b)
        if gray_a.shape != gray_b.shape:
            size_a = f"{gray_a.shape[1]}×{gray_a.shape[0]}"
            size_b = f"{gray_b.shape[1]}×{gray_b.shape[0]}"
            raise ValueError(f"尺寸不一致，无法比较：{image_a} 是 {size_a}，{image_b} 是 {size_b}")
        return float(structural_similarity(gray_a, gray_b, data_range=255))

    def is_honored(self, score: float) -> bool:
        return score >= self._threshold

    def check_video_frame(self, video: Path | str, work_dir: Path | str) -> Path:
        """把视频首帧抽到 work_dir，返回落点。

        落点由**视频的绝对路径**派生，同一个 work_dir 里比多段视频不会互相覆盖——
        覆盖了会让「比的是哪一帧」取决于调用顺序，而且悄无声息。这个模块存在的
        意义就是抓静默失败，自己不能有一个。

        只用文件名不够：`run_a/clip.mp4` 与 `run_b/clip.mp4`、`clip.mp4` 与 `clip.mov`
        都会撞到同一个落点。故文件名里保留可读的 stem 便于人工回捞，唯一性交给
        绝对路径的摘要。
        """
        video = Path(video)
        digest = hashlib.sha256(str(video.resolve()).encode("utf-8")).hexdigest()[:12]
        frame = Path(work_dir) / f"{video.stem}_{digest}_first_frame.png"
        self.extract_first_frame(video, frame)
        return frame

    def check_video(
        self, source_image: Path | str, video: Path | str, work_dir: Path | str
    ) -> float:
        """抽首帧再比，返回 SSIM。串链验证的入口。"""
        return self.score(source_image, self.check_video_frame(video, work_dir))

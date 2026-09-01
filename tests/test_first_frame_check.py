"""首帧一致性校验的测试。

这条校验针对的是一种**不报错的失败**：I2V 工作流若丢了 first_frame 连线，会安静地
退化成 T2V —— 不报错、正常跑完、产物看起来也正常，唯一的破绽是首帧与输入图不再相似。
肉眼分辨不了「像是因为约束生效」还是「像是因为 prompt 相同」，所以要有个数。

fixture 里的图一律用 PIL 现造，不复用被测代码的任何解析路径；判据用的是
scikit-image 的标准 SSIM 实现，不是本仓自造的公式——自造公式会让「实现错了」和
「图确实不像」一起绿。
"""

import shutil
import subprocess

import numpy as np
import pytest
from PIL import Image

from minimax.first_frame_check import FirstFrameCheck

# ── 现造的图，各自来源独立 ────────────────────────────────────────────


def _write_solid(path, value, size=(64, 48)):
    Image.new("RGB", size, (value, value, value)).save(path)
    return path


def _write_noise(path, seed, size=(64, 48)):
    """固定 seed 的噪声图 —— 有纹理，才测得出 SSIM 的结构项。"""
    rng = np.random.default_rng(seed)
    arr = rng.integers(0, 256, size=(size[1], size[0], 3), dtype=np.uint8)
    Image.fromarray(arr).save(path)
    return path


@pytest.fixture
def checker():
    return FirstFrameCheck()


class TestScore:
    def test_identical_images_score_one(self, checker, tmp_path):
        a = _write_noise(tmp_path / "a.png", seed=1)
        b = _write_noise(tmp_path / "b.png", seed=1)
        assert checker.score(a, b) == pytest.approx(1.0)

    def test_unrelated_images_score_low(self, checker, tmp_path):
        """两张互不相干的噪声图必须落在很低的分上，否则这个判据区分不了任何东西。"""
        a = _write_noise(tmp_path / "a.png", seed=1)
        b = _write_noise(tmp_path / "b.png", seed=2)
        assert checker.score(a, b) < 0.2

    def test_black_vs_white_scores_near_zero(self, checker, tmp_path):
        a = _write_solid(tmp_path / "black.png", 0)
        b = _write_solid(tmp_path / "white.png", 255)
        assert checker.score(a, b) < 0.05

    def test_symmetric(self, checker, tmp_path):
        a = _write_noise(tmp_path / "a.png", seed=3)
        b = _write_noise(tmp_path / "b.png", seed=4)
        assert checker.score(a, b) == pytest.approx(checker.score(b, a))

    def test_size_mismatch_raises_with_both_sizes(self, checker, tmp_path):
        """尺寸不一致时必须炸，且把两个尺寸都写进报错。

        悄悄缩放再比会把「接错了分辨率」这个真问题磨平成一个还行的分数。
        """
        a = _write_noise(tmp_path / "a.png", seed=1, size=(64, 48))
        b = _write_noise(tmp_path / "b.png", seed=1, size=(32, 24))
        with pytest.raises(ValueError) as exc:
            checker.score(a, b)
        assert "64" in str(exc.value)
        assert "32" in str(exc.value)


class TestVerdict:
    """阈值判定。默认 0.9 —— 首帧要过 VAE 编解码往返再加视频压缩，到不了 1.0。"""

    def test_at_threshold_passes(self, checker):
        assert checker.is_honored(0.90) is True

    def test_above_threshold_passes(self, checker):
        assert checker.is_honored(0.94) is True

    def test_below_threshold_fails(self, checker):
        """0.28 是首帧连线丢失时的实测量级，必须判失败。"""
        assert checker.is_honored(0.28) is False

    def test_threshold_is_configurable(self):
        assert FirstFrameCheck(threshold=0.5).is_honored(0.6) is True


class TestFrameExtraction:
    def test_missing_ffmpeg_raises_clear_error(self, tmp_path):
        """ffmpeg 缺失这条分支在任何机器上都要测到，不能靠宿主恰好没装。

        故意喂一个不存在的可执行名，与宿主装没装 ffmpeg 无关。
        """
        checker = FirstFrameCheck(ffmpeg="ffmpeg-does-not-exist")
        with pytest.raises(RuntimeError) as exc:
            checker.extract_first_frame(tmp_path / "any.mp4", tmp_path / "out.png")
        assert "ffmpeg-does-not-exist" in str(exc.value)

    @pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="本机没装 ffmpeg，素材无从合成")
    def test_extracts_first_frame_at_source_size(self, checker, tmp_path):
        """真跑一遍抽帧。素材由 lavfi 现场合成，不依赖任何外部文件。

        合成这步直接调 subprocess 而不借被测对象的私有方法——用被测代码造自己的
        fixture，等于让「实现错了」和「素材造错了」互相背书。
        """
        video = tmp_path / "clip.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=red:s=64x48:d=1:r=10",
                "-pix_fmt",
                "yuv420p",
                str(video),
            ],
            check=True,
        )
        out = checker.extract_first_frame(video, tmp_path / "frame.png")
        assert out.exists()
        with Image.open(out) as im:
            assert im.size == (64, 48)

    @pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="本机没装 ffmpeg，素材无从合成")
    def test_two_videos_in_one_work_dir_do_not_collide(self, checker, tmp_path):
        """同一个 work_dir 里比两段视频，各自的首帧不能互相覆盖。

        抽帧落点若是固定文件名，第二次会盖掉第一次，于是「比的是哪一帧」变成
        看调用顺序——而且是静默的。这个模块存在的意义就是抓静默失败，自己不能有。
        """

        def make(path, color):
            path.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    f"color=c={color}:s=64x48:d=1:r=10",
                    "-pix_fmt",
                    "yuv420p",
                    str(path),
                ],
                check=True,
            )
            return path

        # 三种都必须互不覆盖：文件名不同、**同名不同目录**、**同名不同扩展名**。
        # 只用「文件名不同」测，等于只覆盖了最容易的那一类。
        videos = [
            make(tmp_path / "a.mp4", "red"),
            make(tmp_path / "b.mp4", "blue"),
            make(tmp_path / "run_a" / "clip.mp4", "green"),
            make(tmp_path / "run_b" / "clip.mp4", "yellow"),
            make(tmp_path / "clip.mov", "white"),
        ]
        work = tmp_path / "work"
        work.mkdir()
        frames = [checker.check_video_frame(v, work) for v in videos]
        assert len(set(frames)) == len(videos), f"落点有碰撞：{[f.name for f in frames]}"
        assert all(f.exists() for f in frames)

    @pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="本机没装 ffmpeg")
    def test_extraction_of_missing_video_raises(self, checker, tmp_path):
        """ffmpeg 在、输入文件不在——与「ffmpeg 不在」是两条不同的失败路径。"""
        with pytest.raises(RuntimeError):
            checker.extract_first_frame(tmp_path / "no_such.mp4", tmp_path / "out.png")

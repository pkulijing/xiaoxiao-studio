"""对口型长度范围不能继承图生视频的 2–8 秒限制。"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from minimax.media_probe import MediaProbe


@pytest.mark.parametrize("seconds", [0.5, 12, 60])
def test_lip_sync_video_duration_range(monkeypatch, seconds):
    data = {
        "streams": [
            {
                "codec_type": "video",
                "codec_name": "h264",
                "width": 512,
                "height": 512,
                "duration": seconds,
            },
            {"codec_type": "audio", "duration": seconds},
        ]
    }
    monkeypatch.setattr(
        "minimax.media_probe.subprocess.run",
        lambda *a, **k: SimpleNamespace(stdout=json.dumps(data)),
    )
    assert MediaProbe.video(Path("result.mp4"), min_duration=0.001, max_duration=60.05) == (
        512,
        512,
        seconds,
    )
    with pytest.raises(ValueError):
        MediaProbe.video(Path("result.mp4"))

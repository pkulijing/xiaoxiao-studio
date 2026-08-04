"""ComfyClient 的输出解析测试。

fixture 用的是真实跑一次 H3 后从 /history 取回的原样结构（node 92 的输出），
不是照着实现反推的 —— 正是这个结构暴露了 subfolder 被漏读的 bug。
"""

from minimax.comfy_client import ComfyClient


class TestCollectVideos:
    def test_includes_subfolder(self):
        """SaveVideo 的 filename_prefix 含目录时，产物落在子目录下，
        history 把它拆成 subfolder + filename 两个字段。只读 filename
        会拼出一个不存在的路径。
        """
        record = {
            "outputs": {
                "92": {
                    "images": [
                        {
                            "filename": "MiniMax_H3_00001_.mp4",
                            "subfolder": "video",
                            "type": "output",
                        }
                    ],
                    "animated": [True],
                }
            }
        }
        assert ComfyClient.collect_videos(record) == ["video/MiniMax_H3_00001_.mp4"]

    def test_handles_empty_subfolder(self):
        """filename_prefix 不含目录时 subfolder 是空串，不能拼出前导斜杠。"""
        record = {
            "outputs": {
                "92": {"images": [{"filename": "out.mp4", "subfolder": "", "type": "output"}]}
            }
        }
        assert ComfyClient.collect_videos(record) == ["out.mp4"]

    def test_handles_missing_subfolder_key(self):
        """subfolder 字段整个缺失也不能炸。"""
        record = {"outputs": {"92": {"images": [{"filename": "out.mp4"}]}}}
        assert ComfyClient.collect_videos(record) == ["out.mp4"]

    def test_returns_empty_when_no_outputs(self):
        assert ComfyClient.collect_videos({}) == []
        assert ComfyClient.collect_videos({"outputs": {}}) == []

    def test_collects_from_multiple_output_keys(self):
        """视频产物在不同 ComfyUI 版本 / 节点下可能挂在 videos 或 images 键上。"""
        record = {
            "outputs": {
                "1": {"videos": [{"filename": "a.mp4", "subfolder": "video"}]},
                "2": {"images": [{"filename": "b.mp4", "subfolder": ""}]},
            }
        }
        assert sorted(ComfyClient.collect_videos(record)) == ["b.mp4", "video/a.mp4"]

    def test_ignores_malformed_entries(self):
        """没有 filename 的条目直接跳过，不能塞个 None 进结果。"""
        record = {"outputs": {"1": {"images": [{"subfolder": "video"}, "not-a-dict"]}}}
        assert ComfyClient.collect_videos(record) == []

"""静态音频的 Range 解析（iPhone Safari 播放/拖进度要 206）。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import web_static  # noqa: E402


class ByteRangeTests(unittest.TestCase):
    def test_closed(self):
        self.assertEqual(web_static._byte_range("bytes=0-1", 10), (0, 1))

    def test_open_end(self):
        self.assertEqual(web_static._byte_range("bytes=4-", 10), (4, 9))

    def test_suffix(self):
        self.assertEqual(web_static._byte_range("bytes=-3", 10), (7, 9))

    def test_end_clamped(self):
        self.assertEqual(web_static._byte_range("bytes=5-99", 10), (5, 9))

    def test_invalid(self):
        for h in ("bytes=10-", "bytes=5-2", "bytes=a-b", "items=0-1", "bytes=0-1,3-4", "bytes=-0"):
            self.assertIsNone(web_static._byte_range(h, 10), h)

    def test_audio_mime(self):
        self.assertEqual(web_static.MIME[".mp3"], "audio/mpeg")
        self.assertIn(".mp3", web_static.MEDIA)


if __name__ == "__main__":
    unittest.main()

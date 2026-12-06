# 纸书模式的两张纸纹图是 tools/make_paper_grain.py 用纯标准库、固定种子算出来的：
# 重新生成一遍，产物必须和仓库里的 app/web/assets/ 两张图逐字节一致（素材来源可复现、可审计）。
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SCRIPT = os.path.join(ROOT, "tools", "make_paper_grain.py")
ASSETS = os.path.join(ROOT, "app", "web", "assets")


def sha256(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


class PaperGrainTests(unittest.TestCase):
    def test_regenerated_grain_matches_committed_assets(self):
        with tempfile.TemporaryDirectory(prefix="rn-grain-") as tmp:
            run = subprocess.run([sys.executable, SCRIPT], cwd=tmp, capture_output=True, text=True, timeout=60)
            self.assertEqual(run.returncode, 0, run.stderr)
            for name in ("paper-day-grain.png", "paper-night-grain.png"):
                with self.subTest(name=name):
                    self.assertEqual(sha256(os.path.join(tmp, name)), sha256(os.path.join(ASSETS, name)))

    def test_no_audio_file_is_shipped(self):
        # 翻页声由 WebAudio 现场合成（app/web/js/flip-sound.js），仓库里不带任何音频文件
        self.assertEqual(sorted(os.listdir(ASSETS)), ["paper-day-grain.png", "paper-night-grain.png"])


if __name__ == "__main__":
    unittest.main()

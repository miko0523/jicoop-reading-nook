# 敏感信息扫描闸门：整棵工作树必须扫得干净（退出码 0）；各类检测器对合成样本要报、对白名单要放；
# 输出只有位置与类别，绝不回显命中的值。样本都在运行时拼出来，本文件自身不含任何命中串。
import contextlib
import importlib.util
import io
import os
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
_spec = importlib.util.spec_from_file_location("scan_private", os.path.join(ROOT, "tools", "scan_private.py"))
scan = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(scan)

DOT = "."
AT = "@"
SLASH = "/"


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = scan.main(argv)
    return code, out.getvalue(), err.getvalue()


class ScanGateTests(unittest.TestCase):
    def test_working_tree_is_clean(self):
        code, out, err = run([ROOT, "--terms-file", ""])
        self.assertEqual(code, 0, f"敏感信息扫描有命中：\n{out}{err}")

    def test_detectors_flag_synthetic_samples(self):
        samples = {
            "ip": "host = " + DOT.join(["10", "1", "2", "3"]),
            "domain": "see https:" + SLASH * 2 + "private-host" + DOT + "xyz/path",
            "email": "mail someone" + AT + "private-mail" + DOT + "com",
            "abs-path": "open " + SLASH + "home" + SLASH + "someone/notes.txt",
            "key-path": "key at ~" + SLASH + DOT + "ssh" + SLASH + "id" + "_rsa",
            "secret": "api_key = '" + "Zq8" + "Lm2Vx9Rt4Kp7Wb3Nc6Hy1Fd5Gs0Ja" + "'",
        }
        for kind, line in samples.items():
            with self.subTest(kind=kind):
                self.assertIn(kind, scan.scan_line(line, []))

    def test_whitelist_lets_documented_values_through(self):
        for line in ("http:" + SLASH * 2 + "127.0.0.1:8123/x", "https:" + SLASH * 2 + "reader.example.com/",
                     "client " + DOT.join(["203", "0", "113", "7"]), "token = 'test-alder-writer-token-0001'",
                     "https:" + SLASH * 2 + "github.com/zzyyksl/reading-nook",
                     "https:" + SLASH * 2 + "github.com/meowmana/coread", "ReadWritePaths=/var/lib/reading-nook"):
            with self.subTest(line=line):
                self.assertEqual(scan.scan_line(line, []), [])
        other = "https:" + SLASH * 2 + "github" + DOT + "com/someone-else/repo"
        self.assertIn("domain", scan.scan_line(other, []))
        self.assertIn("domain", scan.scan_line("https:" + SLASH * 2 + "github" + DOT + "com/zzyyksl/reading-nook-fork", []))

    def test_private_terms_come_from_an_outside_file_and_values_are_never_printed(self):
        secret_word = "Zx" + "qwvk" + "Term"
        with tempfile.TemporaryDirectory() as tmp:
            terms = os.path.join(tmp, "terms.txt")
            with open(terms, "w", encoding="utf-8") as f:
                f.write("# 注释行\n" + secret_word.lower() + "\n")
            tree = os.path.join(tmp, "tree")
            os.makedirs(tree)
            with open(os.path.join(tree, "a.txt"), "w", encoding="utf-8") as f:
                f.write("hello " + secret_word + "\nmail x" + AT + "private-mail" + DOT + "com\n")
            code, out, err = run([tree, "--terms-file", terms])
            self.assertEqual(code, 1)
            self.assertIn("a.txt:1  term", out)
            self.assertIn("a.txt:2  email", out)
            self.assertNotIn(secret_word, out + err)
            self.assertNotIn("private-mail", out + err)
            code, out, _ = run([tree, "--terms-file", ""])
            self.assertEqual((code, "term" in out), (1, False), "没给词表时不查 term，其余照查")


if __name__ == "__main__":
    unittest.main()

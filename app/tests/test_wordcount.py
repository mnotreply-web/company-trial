import io
import os
import subprocess
import sys
import tempfile
import unittest

from wordcount import count

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run_cli(*args, stdin=b""):
    return subprocess.run(
        [sys.executable, "-m", "wordcount", *args],
        cwd=APP_DIR, input=stdin, capture_output=True,
    )


class CountTest(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(count(""), (0, 0, 0))

    def test_counts_like_wc(self):
        self.assertEqual(count("hello world\nfoo\n"), (2, 3, 16))

    def test_no_trailing_newline(self):
        self.assertEqual(count("one two"), (0, 2, 7))

    def test_whitespace_runs(self):
        self.assertEqual(count("  a\t\tb  \n\n c\n"), (3, 3, 13))

    def test_chars_not_bytes(self):
        self.assertEqual(count("héllo\n"), (1, 1, 6))


class CliTest(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp()
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("hello world\nfoo\n")

    def tearDown(self):
        os.unlink(self.path)

    def test_file(self):
        r = run_cli(self.path)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.decode(), "2 3 16\n")

    def test_stdin_dash(self):
        r = run_cli("-", stdin=b"a b c\n")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.decode(), "1 3 6\n")

    def test_stdin_no_arg(self):
        r = run_cli(stdin=b"x\ny\n")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.decode(), "2 2 4\n")

    def test_missing_file(self):
        r = run_cli(os.path.join(tempfile.gettempdir(), "no-such-file-wc-test"))
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, b"")
        err = r.stderr.decode()
        self.assertEqual(err.count("\n"), 1)
        self.assertIn("no-such-file-wc-test", err)

    def test_too_many_args(self):
        r = run_cli(self.path, self.path)
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()

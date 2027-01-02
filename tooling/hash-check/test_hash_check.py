"""Tests for hash_check.py. Every list, name and file here is made up."""

import hashlib
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "hash_check.py"
FINE, USAGE, CANT_TELL, PROBLEM, SHORT = 0, 2, 3, 4, 5


def sha(data):
    return hashlib.sha256(data.encode()).hexdigest()


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.top = Path(temp.name).resolve()
        self.dir = self.top / "work"
        self.dir.mkdir()

    def put(self, name, content, where=None):
        path = (where or self.dir) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return path

    def call(self, *args):
        done = subprocess.run([sys.executable, str(SCRIPT), *map(os.fspath, args)],
                              capture_output=True, timeout=60, cwd=self.dir)
        self.assertNotIn(b"Traceback", done.stderr)
        self.out = done.stdout.decode()
        self.err = done.stderr.decode()
        return done.returncode

    def list(self, text):
        return self.call("list", self.put("SUMS", text, self.top))

    def assertLine(self, *parts):
        """One output line holds every part."""
        if not any(all(part in line for part in parts) for line in self.out.splitlines()):
            self.fail(f"no line with {parts} in:\n{self.out}")


class Pair(Case):
    def test_same_and_upper_case(self):
        f = self.put("my file.txt", "one")
        for given in (sha("one"), sha("one").upper()):
            self.assertEqual(self.call("pair", f, given), FINE)
            self.assertTrue(self.out.startswith("same: "))

    def test_changed(self):
        self.assertEqual(self.call("pair", self.put("a.txt", "two"), sha("one")), PROBLEM)
        self.assertTrue(self.out.startswith("changed: "))

    def test_missing(self):
        (self.dir / "dangling").symlink_to("gone")
        for path in (self.dir / "gone", self.dir / "dangling", self.put("a.txt", "one") / "x", ""):
            self.assertEqual(self.call("pair", path, sha("one")), PROBLEM)
            self.assertTrue(self.out.startswith("missing: "), self.out)

    def test_special_files_are_unreadable_and_do_not_block(self):
        os.mkfifo(self.dir / "pipe")
        (self.dir / "loop").symlink_to("loop")
        for path in (self.dir / "pipe", self.dir, "/dev/zero", self.dir / "loop"):
            self.assertEqual(self.call("pair", path, sha("")), PROBLEM)
            self.assertTrue(self.out.startswith("unreadable: "), self.out)

    @unittest.skipIf(os.geteuid() == 0, "root reads everything")
    def test_no_permission(self):
        f = self.put("a.txt", "one")
        f.chmod(0)
        self.assertEqual(self.call("pair", f, sha("one")), PROBLEM)
        self.assertTrue(self.out.startswith("unreadable: "))

    def test_shortened_forms(self):
        f, h = self.put("a.txt", "one"), sha("one")
        for given, digits in ((h[:12] + "…", 12), (h[:12] + "...", 12), (h[:12].upper() + "…", 12),
                              (h[:8] + "…" + h[-4:], 12), (h[:20] + "..." + h[-8:], 28),
                              (h[:63] + "…", 63)):
            self.assertEqual(self.call("pair", f, given), SHORT, given)
            self.assertTrue(self.out.startswith(f"matches, shortened ({digits} digits): "))

    def test_shortened_that_does_not_fit(self):
        f, h, other = self.put("a.txt", "one"), sha("one"), sha("two")
        for given in (other[:12] + "…", h[:12] + "…" + other[-4:], other[:12] + "…" + h[-4:]):
            self.assertEqual(self.call("pair", f, given), PROBLEM)
            self.assertTrue(self.out.startswith("changed: "))

    def test_too_short_is_cant_tell_whether_it_fits_or_not(self):
        f = self.put("a.txt", "one")
        for h in (sha("one"), sha("two")):
            for given in (h[:11] + "…", h[:7] + "…" + h[-4:], h[:1] + "..."):
                self.assertEqual(self.call("pair", f, given), CANT_TELL)
                self.assertTrue(self.out.startswith("can't tell: "))

    def test_wrong_use(self):
        f, h = self.put("a.txt", "one"), sha("one")
        for given in ("", "xyz", h[:12], h[:63], h + "0", h + "…", "…", "…" + h[-12:],
                      h[:40] + "…" + h[-24:], h[:12] + "…\n", h + "\n", " " + h, h[:12] + "…."):
            self.assertEqual(self.call("pair", f, given), USAGE, given)
            self.assertEqual(self.out, "")
        for args in ((), ("pair", f), ("pair", f, h, "--update"), ("list",), ("list", f, self.dir),
                     ("note", f), ("--help",)):
            self.assertEqual(self.call(*args), USAGE, args)
            self.assertIn("usage", self.err)

    def test_name_that_starts_with_a_dash(self):
        self.put("-h", "one")
        self.assertEqual(self.call("pair", "-h", sha("one")), FINE)
        self.assertEqual(self.call("pair", "-h", sha("two")), PROBLEM)

    def test_large_sparse_file(self):
        f = self.dir / "big"
        with f.open("wb") as handle:
            handle.truncate(300 * 2**20)
        digest = hashlib.sha256()
        for _ in range(300):
            digest.update(bytes(2**20))
        self.assertEqual(self.call("pair", f, digest.hexdigest()), FINE)


class SumList(Case):
    def test_all_same(self):
        self.put("a.txt", "one")
        other = self.put("sub/my file.txt", "two", self.top)
        self.assertEqual(self.list(
            f"{sha('one')}  a.txt\n{sha('two')} *../sub/my file.txt\n\n \t\n"
            f"SHA256 (a.txt) = {sha('one')}\n{sha('two')}  {other}"), FINE)
        self.assertLine("line 2: same", "my file.txt")
        self.assertLine("line 5: same", "a.txt")
        self.assertLine("line 6: same", "my file.txt")

    def test_each_line_gets_its_answer(self):
        self.put("a.txt", "new")
        self.put("b.txt", "old")
        self.assertEqual(self.list(f"{sha('old')}  a.txt\n{sha('old')}  b.txt\n"
                                   f"{sha('x')}  gone.txt\n{sha('x')}  .\n"), PROBLEM)
        self.assertLine("line 1: changed", "a.txt")
        self.assertLine("line 2: same", "b.txt")
        self.assertLine("line 3: missing", "gone.txt")
        self.assertLine("line 4: unreadable")

    def test_real_sha256sum_output(self):
        names = ["a.txt", "my file.txt", "new\nline\\x\r", "(b) = c", " lead", "été"]
        for name in names:
            self.put(name, name)
        for option in ("--text", "--binary", "--tag"):
            try:
                made = subprocess.run(["sha256sum", option, *names], cwd=self.dir, capture_output=True)
            except FileNotFoundError:
                self.skipTest("no sha256sum here")
            if made.returncode:
                self.skipTest(f"this sha256sum has no {option}")
            self.assertEqual(self.list(made.stdout), FINE, self.out)
            self.assertEqual(self.out.count(": same: "), len(names))

    def test_escaped_names(self):
        self.put("new\nline\\x\r", "one")
        self.assertEqual(self.list(f"\\{sha('one')}  new\\nline\\\\x\\r\n"
                                   f"\\SHA256 (new\\nline\\\\x\\r) = {sha('one')}\n"), FINE)
        self.assertEqual(len(self.out.splitlines()), 2)

    def test_a_line_that_does_not_fit_makes_the_whole_answer_cant_tell(self):
        self.put("a.txt", "one")
        self.put("b.txt", "new")
        h = sha("one")
        for bad in ("just words", f"{h} a.txt", f"{h}  ", h, f" {h}  a.txt", f"- {h}  a.txt",
                    f"{h[:63]}  a.txt", f"{h}0  a.txt", f"{h.upper()}  a.txt", f"\\{h}  a\\qb",
                    f"{h[:16]}…  a.txt", f"{h[:16]}...  a.txt", f"SHA256 (a.txt) = {h} ok",
                    f"SHA512 (a.txt) = {h}", f"a.txt: {h}", f"\ufeff{h}  a.txt", "# a comment"):
            for text in (f"{h}  a.txt\n{bad}\n", f"{sha('old')}  b.txt\n{bad}\n"):
                self.assertEqual(self.list(text), CANT_TELL, bad)
                self.assertLine("line 2", "can't tell", bad.replace("\\", "\\\\").replace("\ufeff", "\\ufeff"))
                self.assertNotIn("same", self.out)

    def test_every_line_that_does_not_fit_is_printed(self):
        self.assertEqual(self.list("first\n\nsecond\n"), CANT_TELL)
        self.assertLine("line 1", '"first"')
        self.assertLine("line 3", '"second"')

    def test_note_passed_as_a_list(self):
        self.put("a.txt", "one")
        self.assertEqual(self.list(f"# Made-up note\n\nThe file `a.txt` has the hash\n{sha('one')}  a.txt\n"),
                         CANT_TELL)
        self.assertLine("line 3", "The file `a.txt` has the hash")

    def test_windows_line_ends_and_zero_bytes_do_not_fit(self):
        self.put("a.txt", "one")
        for end in ("\r\n", "\0"):
            self.assertEqual(self.list(f"{sha('one')}  a.txt{end}"), CANT_TELL)
        self.assertEqual(self.list(f"{sha('one')}  a.txt\n".encode("utf-16")), CANT_TELL)

    def test_empty_list_is_never_fine(self):
        for text in ("", "\n", " \n\t\n\r\n"):
            self.assertEqual(self.list(text), PROBLEM)
            self.assertLine("nothing to check")

    def test_standard_input_names_no_file(self):
        self.put("-", "one")
        self.put("a.txt", "one")
        self.assertEqual(self.list(f"{sha('one')}  a.txt\n{sha('one')}  -\n"), CANT_TELL)
        self.assertLine("line 2: can't tell", "standard input")
        self.assertEqual(self.list(f"{sha('two')}  a.txt\n{sha('one')}  -\n"), PROBLEM)
        self.assertEqual(self.list(f"{sha('one')}  ./-\n"), FINE)

    def test_name_that_is_not_utf8(self):
        raw = os.fsdecode(b"caf\xe9.txt")
        try:
            self.put(raw, "one")
        except OSError:
            self.skipTest("this file system takes only UTF-8 names")
        self.assertEqual(self.list(sha("one").encode() + b"  caf\xe9.txt\n"), FINE)

    def test_list_that_cannot_be_read_is_wrong_use(self):
        os.mkfifo(self.dir / "pipe")
        for path in (self.dir / "gone", self.dir, self.dir / "pipe"):
            self.assertEqual(self.call("list", path), USAGE)
            self.assertEqual(self.out, "")

    def test_list_too_large(self):
        self.assertEqual(self.list("\n" * (16 * 2**20 + 1)), CANT_TELL)


class Output(Case):
    def test_control_characters_are_made_visible(self):
        name = "a\x1b[31m\u202e\x9b.txt"
        h = sha("one")
        self.put(name, "one")
        self.assertEqual(self.list(f"{h}  {name}\n{h}  gone\x07\n"), PROBLEM)
        self.assertLine("line 1: same", "a\\x1b[31m\\u202e\\x9b.txt")
        self.assertLine("line 2: missing", "gone\\x07")
        self.assertIsNone(re.search(r"[^\n -~]", self.out))
        self.assertEqual(self.list(f"note \x1b]0;title\x07 {name}\n"), CANT_TELL)
        self.assertLine("note \\x1b]0;title\\x07")
        self.assertIsNone(re.search(r"[^\n -~]", self.out))
        for args in (("pair", self.dir / name, h), ("pair", name, "bad\x1b[31m"), ("list", "no\x1b[31m")):
            self.call(*args)
            self.assertIsNone(re.search(r"[^\n -~…]", self.out + self.err))

    def test_name_cannot_fake_an_answer(self):
        self.put('x" is fine', "one")
        self.assertEqual(self.list(f"{sha('two')}  x\" is fine\n"), PROBLEM)
        self.assertLine('"x\\" is fine"')

    def test_nothing_is_written(self):
        self.put("a.txt", "one")
        sums = self.put("SUMS", f"{sha('one')}  a.txt\n", self.top)

        def state():
            return {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in self.top.rglob("*")}
        before = state()
        self.call("list", sums)
        self.call("pair", self.dir / "a.txt", sha("two"))
        self.assertEqual(state(), before)

    def test_lost_output_is_not_exit_0_or_1(self):
        f = self.put("a.txt", "one")
        full = [">/dev/full", ">/dev/full 2>/dev/full"] if os.path.exists("/dev/full") else []
        for where in (">&-", ">&- 2>&-", *full):
            done = subprocess.run(["sh", "-c", f'exec "$@" {where}', "sh", sys.executable, str(SCRIPT),
                                   "pair", str(f), sha("one")], stderr=subprocess.DEVNULL, timeout=60)
            self.assertNotIn(done.returncode, (0, 1), where)
        reader, writer = os.pipe()
        os.close(reader)
        done = subprocess.run([sys.executable, str(SCRIPT), "pair", str(f), sha("one")],
                              stdout=writer, stderr=subprocess.PIPE, timeout=60)
        os.close(writer)
        self.assertEqual(done.returncode, CANT_TELL, done.stderr)


if __name__ == "__main__":
    unittest.main()

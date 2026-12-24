import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import check_agent_autonomy_copy as checker

HERE = Path(__file__).resolve().parent
CANONICAL = HERE / "agent-autonomy.md"
REPOSITORY_COPY = HERE.parent / "AGENTS.md"

BODY = "## Agent-autonomy policy\n\nAgents push reviewed commits.\n"
EXCEPTIONS = "\n## Agent-autonomy exceptions\n\nNone.\n"


def document(body=BODY, version=1, after=EXCEPTIONS, before="# Repository instructions\n\n"):
    return (
        f"{before}<!-- agent-autonomy-policy:begin version={version} -->\n"
        f"{body}<!-- agent-autonomy-policy:end -->\n{after}"
    )


class CheckCopyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.canonical = self.write("canonical.md", document(after="\nTrailing notes.\n"))

    def write(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8", newline="")
        return path

    def run_check(self, canonical, copy):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = checker.main([str(canonical), str(copy)])
        return status, out.getvalue(), err.getvalue()

    def test_repository_copy_matches_canonical_policy(self):
        status, out, err = self.run_check(CANONICAL, REPOSITORY_COPY)
        self.assertEqual((status, err), (checker.MATCHES, ""), out)
        self.assertIn("matches agent-autonomy policy version", out)

    def test_identical_copy_matches(self):
        copy = self.write("AGENTS.md", document())
        status, out, _ = self.run_check(self.canonical, copy)
        self.assertEqual(status, checker.MATCHES)
        self.assertIn("version 1", out)

    def test_changed_line_is_reported_as_a_diff(self):
        copy = self.write("AGENTS.md", document(body=BODY.replace("push", "merge")))
        status, out, _ = self.run_check(self.canonical, copy)
        self.assertEqual(status, checker.DIFFERS)
        self.assertIn("-Agents push reviewed commits.\n", out)
        self.assertIn("+Agents merge reviewed commits.\n", out)

    def test_whitespace_and_line_ending_changes_count_as_differences(self):
        begin = "<!-- agent-autonomy-policy:begin version=1 -->\n"
        end = "<!-- agent-autonomy-policy:end -->\n"
        for name, text in (
            ("trailing space", document(body=BODY.replace("commits.\n", "commits. \n"))),
            ("carriage return", document(body=BODY.replace("commits.\n", "commits.\r\n"))),
            ("extra blank line", document(body=BODY + "\n")),
            ("begin marker line ending", document().replace(begin, begin[:-1] + "\r\n")),
            ("end marker line ending", document().replace(end, end[:-1] + "\r\n")),
        ):
            with self.subTest(name):
                copy = self.write("AGENTS.md", text)
                status, _, _ = self.run_check(self.canonical, copy)
                self.assertEqual(status, checker.DIFFERS)

    def test_copy_with_the_same_line_endings_as_the_canonical_matches(self):
        canonical = self.write("canonical.md", document().replace("\n", "\r\n"))
        copy = self.write("AGENTS.md", document().replace("\n", "\r\n"))
        status, _, _ = self.run_check(canonical, copy)
        self.assertEqual(status, checker.MATCHES)

    def test_other_version_is_reported_even_with_the_same_text(self):
        copy = self.write("AGENTS.md", document(version=2))
        status, out, _ = self.run_check(self.canonical, copy)
        self.assertEqual(status, checker.DIFFERS)
        self.assertIn("copy is version 2; canonical is version 1", out)

    def test_text_outside_the_block_is_not_compared(self):
        copy = self.write(
            "AGENTS.md",
            document(before="# Other title\n\nLocal notes.\n\n", after=EXCEPTIONS + "Exception.\n"),
        )
        status, _, _ = self.run_check(self.canonical, copy)
        self.assertEqual(status, checker.MATCHES)

    def test_missing_or_malformed_markers_cannot_be_checked(self):
        begin = "<!-- agent-autonomy-policy:begin version=1 -->\n"
        end = "<!-- agent-autonomy-policy:end -->\n"
        cases = {
            "no begin marker": document().replace(begin, ""),
            "no end marker": document().replace(end, ""),
            "two blocks": document() + document(before=""),
            "end before begin": f"{end}{BODY}{begin}{EXCEPTIONS}",
            "version not a number": document().replace("version=1", "version=one"),
            "unversioned begin marker": document().replace(" version=1", ""),
            "extra text on end marker": document().replace(end, end.rstrip("\n") + " x\n"),
        }
        for name, text in cases.items():
            with self.subTest(name):
                copy = self.write("AGENTS.md", text)
                status, out, err = self.run_check(self.canonical, copy)
                self.assertEqual(status, checker.UNCHECKABLE, out)
                self.assertIn("AGENTS.md", err)

    def test_copy_needs_the_exceptions_section_right_after_the_block(self):
        cases = {
            "missing": "\n",
            "another section first": "\n## Other\n" + EXCEPTIONS,
            "different heading level": EXCEPTIONS.replace("## ", "### "),
        }
        for name, after in cases.items():
            with self.subTest(name):
                copy = self.write("AGENTS.md", document(after=after))
                status, _, err = self.run_check(self.canonical, copy)
                self.assertEqual(status, checker.UNCHECKABLE)
                self.assertIn("Agent-autonomy exceptions", err)

    def test_canonical_file_needs_a_well_formed_block(self):
        canonical = self.write("canonical.md", "No markers here.\n")
        copy = self.write("AGENTS.md", document())
        status, _, err = self.run_check(canonical, copy)
        self.assertEqual(status, checker.UNCHECKABLE)
        self.assertIn("canonical.md", err)

    def test_unreadable_files_cannot_be_checked(self):
        not_utf8 = self.root / "latin1.md"
        not_utf8.write_bytes(b"\xff\xfe policy\n")
        cases = {"missing file": self.root / "absent.md", "not UTF-8": not_utf8}
        for name, path in cases.items():
            with self.subTest(name):
                status, _, err = self.run_check(self.canonical, path)
                self.assertEqual(status, checker.UNCHECKABLE)
                self.assertIn("cannot read", err)


if __name__ == "__main__":
    unittest.main()

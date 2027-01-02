"""Tests for the transcript reader. Every transcript here is made up.

Run: python3 -m unittest discover -s tooling/claude-transcript-reader/tests
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

MODULE_PATH = pathlib.Path(__file__).parents[1] / "claude-transcript-reader.py"
SPEC = importlib.util.spec_from_file_location("claude_transcript_reader", MODULE_PATH)
reader = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules[SPEC.name] = reader
SPEC.loader.exec_module(reader)

FOUND, WRONG_USE, CANT_TELL, NOTHING = 0, 2, 3, 4
SESSION = "session-a"


def stamp(minute: int) -> str:
    return f"2027-01-01T{10 + minute // 60:02d}:{minute % 60:02d}:00.000Z"


def row(kind: str, uuid: str, minute: int | None = 0, **fields) -> dict:
    result = {"type": kind, "uuid": uuid, "sessionId": SESSION, **fields}
    if minute is not None:
        result["timestamp"] = stamp(minute)
    return result


def user(uuid, content, minute=0, origin="human", **fields):
    if origin is not None:
        fields["origin"] = {"kind": origin}
    return row("user", uuid, minute, message={"role": "user", "content": content}, **fields)


def queued(uuid, prompt, minute=0, origin="human"):
    attachment = {"type": "queued_command", "prompt": prompt}
    if origin is not None:
        attachment["origin"] = {"kind": origin}
    return row("attachment", uuid, minute, attachment=attachment)


def call(uuid, call_id, name, minute=0):
    block = {"type": "tool_use", "id": call_id, "name": name, "input": {}}
    return row("assistant", uuid, minute, message={"role": "assistant", "content": [block]})


def result(uuid, call_id, text, minute=0, outcome=None, error=False):
    block = {"type": "tool_result", "tool_use_id": call_id, "content": text}
    if error:
        block["is_error"] = True
    fields = {} if outcome is None else {"toolUseResult": outcome}
    return row("user", uuid, minute, message={"role": "user", "content": [block]}, **fields)


def card(answers=None, **extra):
    question = {"question": "Which colour?", "header": "Colour", "options": []}
    answers = {"Which colour?": "Green"} if answers is None else answers
    return {"questions": [question], "answers": answers, **extra}


def answered(uuid="answer-1", call_id="call-1", minute=0, outcome=None, **kwargs):
    return result(uuid, call_id, "Your questions have been answered: ...", minute,
                  card() if outcome is None else outcome, **kwargs)


def filler(first: int, count: int, minute: int) -> list[dict]:
    return [call(f"filler-{n}", f"filler-call-{n}", "Bash", minute)
            for n in range(first, first + count)]


class Case(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = pathlib.Path(scratch.name)

    def write(self, rows, name="session-a.jsonl", tail="") -> pathlib.Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        data = "".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows) + tail
        path.write_bytes(data.encode("utf-8", "surrogatepass"))
        return path

    def run_reader(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = reader.main([str(a) for a in args])
        return code, out.getvalue() + err.getvalue()

    def messages(self, output: str) -> list[list[str]]:
        return [line.split("\t") for line in output.splitlines() if "\t" in line]

    def kinds(self, output: str) -> list[str]:
        return [fields[2] for fields in self.messages(output)]

    def check(self, rows, code, kinds, *args):
        got, output = self.run_reader(*args, self.write(rows))
        self.assertEqual((got, self.kinds(output)), (code, kinds), output)
        return output


class Kinds(Case):
    def test_typed_message_line_names_time_session_kind_length_and_record(self):
        output = self.check([user("typed-1", "made-up words", 5)], FOUND, ["typed"])
        self.assertEqual(self.messages(output),
                         [["2027-01-01T10:05:00Z", SESSION, "typed", "13", "typed-1"]])
        self.assertNotIn("made-up words", output)
        self.assertIn("result: found", output)

    def test_text_is_shown_only_on_request(self):
        output = self.check([user("typed-1", "made-up words")], FOUND, ["typed"], "--show-text")
        self.assertEqual(self.messages(output)[0][5], "made-up words")

    def test_text_blocks_are_joined(self):
        blocks = [{"type": "text", "text": "one"}, {"type": "image"}, {"type": "text", "text": "two"}]
        output = self.check([user("typed-1", blocks)], FOUND, ["typed"], "--show-text")
        self.assertEqual(self.messages(output)[0][3:], ["7", "typed-1", "one\\x0atwo"])

    def test_typed_during_a_turn(self):
        self.check([queued("queued-1", "while you work")], FOUND, ["queued"])

    def test_answer_on_a_question_card(self):
        rows = [call("call-row", "call-1", "AskUserQuestion"), answered()]
        output = self.check(rows, FOUND, ["answer"], "--show-text")
        self.assertEqual(self.messages(output)[0][3:], ["5", "answer-1", "Which colour? => Green"])

    def test_free_reply_and_notes_on_a_card_are_the_persons_words(self):
        outcome = card({}, response="none of those",
                       annotations={"Which colour?": {"notes": "ask later"}})
        rows = [call("call-row", "call-1", "AskUserQuestion"), answered(outcome=outcome)]
        output = self.check(rows, FOUND, ["answer"], "--show-text")
        self.assertIn("none of those", output)
        self.assertIn("ask later", output)

    def test_card_that_closed_by_itself_is_not_an_answer(self):
        rows = [call("call-row", "call-1", "AskUserQuestion"),
                answered(outcome=card(afkTimeoutMs=60000))]
        output = self.check(rows, CANT_TELL, [])
        self.assertIn("closed by itself", output)

    def test_card_without_an_answer_record_is_not_guessed(self):
        for outcome, error in (("User rejected tool use", True), (card({}), False)):
            rows = [call("call-row", "call-1", "AskUserQuestion"),
                    answered(outcome=outcome, error=error)]
            self.check(rows, CANT_TELL, [])

    def test_card_that_was_skipped_holds_no_message(self):
        outcome = card({}, annotations={"Which colour?": {"unanswered": "dismissed"}})
        rows = [call("call-row", "call-1", "AskUserQuestion"), answered(outcome=outcome)]
        self.check(rows, NOTHING, [])

    def test_messages_from_another_session(self):
        rows = [user("peer-1", "from elsewhere", origin="peer", isMeta=True),
                queued("peer-2", "also elsewhere", origin="peer")]
        self.check(rows, FOUND, ["peer", "peer"])

    def test_messages_made_by_the_app(self):
        rows = [user("task-1", "done", origin="task-notification"),
                user("meta-1", "context", origin=None, isMeta=True),
                user("meta-2", "context", origin="human", isMeta=True),
                queued("task-2", "done", origin="task-notification")]
        self.check(rows, FOUND, ["app-task", "app-meta", "app-meta", "app-task"])
        self.check(rows, NOTHING, [], "--from", "person", "--from", "peer")

    def test_summary_after_compaction_is_never_a_message(self):
        rows = [user("sum-1", "summary words", origin="human", isCompactSummary=True)]
        self.check(rows, NOTHING, [])
        self.check(rows, FOUND, ["summary"], "--from", "summary")

    def test_from_selects_who(self):
        rows = [user("typed-1", "a"), user("peer-1", "b", origin="peer"),
                user("meta-1", "c", origin=None, isMeta=True)]
        self.check(rows, FOUND, ["typed"], "--from", "person")
        self.check(rows, FOUND, ["peer"], "--from", "peer")
        self.check(rows, FOUND, ["typed", "app-meta"], "--from", "person", "--from", "app")

    def test_assistant_and_bookkeeping_rows_are_not_messages(self):
        rows = [call("call-row", "call-1", "Bash"), result("out-1", "call-1", "fine"),
                row("system", "sys-1"), {"type": "file-history-snapshot"},
                {"type": "queue-operation", "operation": "enqueue", "content": "x"},
                {"type": "api-request-blob", "message": {"role": "user", "content": "x"}},
                row("attachment", "att-1", attachment={"type": "todo_reminder"})]
        self.check(rows, NOTHING, [])


class Traps(Case):
    def test_app_text_stored_as_human_has_its_own_label(self):
        text = ("Something went wrong while you were working. "
                "Please continue from where you left off.")
        for stored in (user("app-1", text), queued("app-1", text),
                       user("app-1", [{"type": "text", "text": text}])):
            self.check([stored], FOUND, ["app-text"])
            self.check([stored], NOTHING, [], "--from", "person")

    def test_interrupt_marker_is_app_text(self):
        marker = [{"type": "text", "text": "[Request interrupted by user]"}]
        self.check([user("stop-1", marker, origin=None)], FOUND, ["app-text"])

    def test_answer_phrase_in_another_tools_result_is_not_an_answer(self):
        phrase = "Your questions have been answered: yes"
        for outcome in (None, card()):
            rows = [call("call-row", "call-1", "Bash"), result("out-1", "call-1", phrase, 0, outcome)]
            self.check(rows, NOTHING, [])

    def test_answer_whose_call_is_missing_cannot_be_told(self):
        for outcome in (None, card()):
            rows = [result("out-1", "call-9", "Your questions have been answered: yes", 0, outcome)]
            output = self.check(rows, CANT_TELL, [])
            self.assertIn("call isn't in the file", output)
            self.assertIn("out-1", output)

    def test_unrelated_result_with_a_missing_call_is_ignored(self):
        self.check([result("out-1", "call-9", "plain output")], NOTHING, [])


class Windows(Case):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(reader, "TAIL_BYTES", 512)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_window_and_session_filters(self):
        rows = [user("early", "a", 0), user("middle", "b", 10), user("late", "c", 20)]
        output = self.check(rows, FOUND, ["typed"], "--since", stamp(5), "--until", stamp(15))
        self.assertEqual(self.messages(output)[0][4], "middle")
        self.check(rows, NOTHING, [], "--since", stamp(30))
        self.check(rows, FOUND, ["typed"] * 3, "--session", SESSION)

    def test_session_that_never_appears_cannot_be_told(self):
        self.check([user("typed-1", "a")], CANT_TELL, [], "--session", "session-zzz")

    def test_session_named_by_the_file_but_silent_in_the_window_is_nothing(self):
        self.check([user("typed-1", "a")], NOTHING, [], "--session", SESSION, "--since", stamp(30))

    def test_recent_window_starts_near_the_end(self):
        rows = [user("old", "a", 0)] + filler(0, 200, 1) + [user("new", "b", 60)]
        output = self.check(rows, FOUND, ["typed"], "--since", stamp(30))
        self.assertIn("1 from near the end", output)
        read = int(output.split("rows: ")[1].split(" read")[0])
        self.assertLess(read, len(rows))

    def test_covered_window_may_say_nothing_found(self):
        rows = ["{not json"] + filler(0, 200, 1) + [call("last", "c", "Bash", 60)]
        output = self.check(rows, NOTHING, [], "--since", stamp(30))
        self.assertIn("result: nothing found", output)

    def test_window_that_starts_before_the_file_reads_all_of_it(self):
        rows = [user("first", "a", 30)] + filler(0, 100, 40)
        output = self.check(rows, FOUND, ["typed"], "--since", stamp(0))
        self.assertIn("0 from near the end", output)
        self.assertIn(f"rows: {len(rows)} read", output)

    def test_row_slightly_out_of_order_is_still_found(self):
        behind = filler(200, 100, 28) + [call("last", "c", "Bash", 60)]
        rows = filler(0, 200, 0) + [user("ahead", "a", 31)] + behind
        # The first search span begins just after "ahead", among rows behind it.
        span = sum(len(json.dumps(r)) + 1 for r in behind)
        with mock.patch.object(reader, "TAIL_BYTES", span):
            self.check(rows, FOUND, ["typed"], "--since", stamp(30))

    def test_one_old_row_among_new_ones_does_not_stop_the_search(self):
        last = [call("straggler", "s", "Bash", 1)] + filler(203, 3, 47)
        rows = filler(0, 200, 0) + [user("wanted", "a", 45)] + filler(200, 3, 46) + last
        # Size the first search span so that it begins exactly at the straggler.
        span = sum(len(json.dumps(r)) + 1 for r in last)
        with mock.patch.object(reader, "TAIL_BYTES", span):
            self.check(rows, FOUND, ["typed"], "--since", stamp(30))

    def test_call_before_the_starting_point_is_still_followed(self):
        rows = ([call("call-row", "call-1", "AskUserQuestion", 0)] + filler(0, 200, 1)
                + [answered(minute=60)])
        self.check(rows, FOUND, ["answer"], "--since", stamp(30))

    def test_rejected_card_whose_call_is_before_the_starting_point(self):
        rows = ([call("call-row", "call-1", "AskUserQuestion", 0)] + filler(0, 200, 1)
                + [result("answer-1", "call-1", "declined", 60, "declined", error=True)])
        output = self.check(rows, CANT_TELL, [], "--since", stamp(30))
        self.assertIn("no answer record", output)

    def test_message_without_a_time_cannot_be_placed(self):
        rows = [user("typed-1", "a", None)]
        self.check(rows, FOUND, ["typed"])
        self.check(rows, CANT_TELL, [], "--since", stamp(0))


class Doubts(Case):
    def test_cut_off_last_line(self):
        path = self.write([user("typed-1", "a")], tail='{"type":"user","uuid":"cut')
        code, output = self.run_reader(path)
        self.assertEqual((code, self.kinds(output)), (CANT_TELL, ["typed"]), output)
        self.assertIn("1 couldn't be parsed", output)
        self.assertNotIn("nothing found", output)

    def test_unparsable_rows(self):
        for bad in ("{not json", "[1, 2]", "[" * 100000):
            self.check([bad], CANT_TELL, [])

    def test_unknown_kinds_that_may_hold_a_message(self):
        for unknown in (
            row("brand-new-type", "u-1"),
            user("u-1", "a", origin="brand-new-origin"),
            user("u-1", "a", origin=None),
            queued("u-1", "a", origin=None),
            row("attachment", "u-1", attachment={"type": "new-thing", "prompt": "a"}),
            row("system", "u-1", origin={"kind": "human"}),
        ):
            with self.subTest(unknown=unknown):
                output = self.check([unknown], CANT_TELL, [])
                self.assertIn("u-1", output)
                self.assertNotIn("nothing found", output)

    def test_unknown_kind_outside_the_window_does_not_count(self):
        rows = [row("brand-new-type", "u-1", 0), user("typed-1", "a", 30)]
        output = self.check(rows, FOUND, ["typed"], "--since", stamp(20))
        self.assertIn("1 of unknown kind", output)

    def test_unparsable_row_inside_the_window_counts(self):
        rows = [user("typed-1", "a", 10), "{not json", user("typed-2", "b", 30)]
        self.check(rows, CANT_TELL, ["typed"], "--since", stamp(20))

    def test_file_without_rows(self):
        self.check([], CANT_TELL, [])

    def test_unexpected_failure_is_not_an_answer(self):
        path = self.write([user("typed-1", "a")])
        with mock.patch.object(reader, "classify_user", side_effect=KeyError("made-up")):
            code, output = self.run_reader(path)
        self.assertEqual(code, CANT_TELL, output)
        self.assertNotIn("nothing found", output)


class Files(Case):
    @unittest.skipIf(reader.zstd is None, "this Python has no zstd")
    def test_compressed_file(self):
        plain = self.write([user("typed-1", "a")]).read_bytes()
        path = self.root / "packed.jsonl.zst"
        path.write_bytes(reader.zstd.compress(plain))
        code, output = self.run_reader(path)
        self.assertEqual((code, self.kinds(output)), (FOUND, ["typed"]), output)
        path.write_bytes(reader.zstd.compress(plain)[:-6])
        self.assertEqual(self.run_reader(path)[0], CANT_TELL)

    def test_compressed_file_on_a_python_without_zstd(self):
        path = self.root / "packed.jsonl.zst"
        path.write_bytes(b"irrelevant")
        with mock.patch.object(reader, "zstd", None):
            code, output = self.run_reader(path, self.write([user("typed-1", "a")]))
        self.assertEqual((code, self.kinds(output)), (CANT_TELL, ["typed"]), output)
        self.assertIn("3.14", output)

    def test_folder_and_leave_out(self):
        self.write([user("kept-1", "a")], "tree/one/session-a.jsonl")
        self.write([user("private-1", "b")], "tree/two/session-b.jsonl")
        self.write([user("private-2", "c")], "tree/two/deep/session-c.jsonl")
        self.write([{"type": "other"}], "tree/one/notes.txt")
        code, output = self.run_reader("--leave-out", self.root / "tree/two", self.root / "tree")
        self.assertEqual(code, FOUND, output)
        self.assertEqual([m[4] for m in self.messages(output)], ["kept-1"])
        self.assertIn("1 read", output)
        self.assertIn("2 left out", output)

    def test_leave_out_applies_through_links_and_to_named_files(self):
        private = self.write([user("private-1", "a")], "private/session-a.jsonl")
        link = self.root / "link.jsonl"
        link.symlink_to(private)
        for path in (private, link):
            code, output = self.run_reader("--leave-out", self.root / "private", path)
            self.assertEqual((code, self.messages(output)), (CANT_TELL, []), output)
            self.assertIn("1 left out", output)

    def test_linked_folder_is_not_followed_silently(self):
        self.write([user("typed-1", "a")], "elsewhere/session-a.jsonl")
        (self.root / "tree").mkdir()
        (self.root / "tree/linked").symlink_to(self.root / "elsewhere")
        self.write([call("c", "c", "Bash")], "tree/session-b.jsonl")
        self.assertEqual(self.run_reader(self.root / "tree")[0], CANT_TELL)

    def test_pipe_is_not_opened(self):
        os.mkfifo(self.root / "pipe.jsonl")
        self.assertEqual(self.run_reader(self.root / "pipe.jsonl")[0], CANT_TELL)

    def test_control_characters_are_made_visible(self):
        hostile = user("id\x1b[2J", "a\x1b]0;title\x07\r\u202eb\\")
        hostile["sessionId"] = "s\nresult: nothing found"
        unknown = row("new\x9btype", "u-1")
        code, output = self.run_reader("--show-text", self.write([hostile, unknown]))
        self.assertEqual(code, CANT_TELL)
        for raw in ("\x1b", "\x07", "\r", "\u202e", "\x9b", "\ns\nresult"):
            self.assertNotIn(raw, output)
        self.assertIn("\\x1b[2J", output)
        self.assertIn("\\u202e", output)
        self.assertIn("b\\\\", output)

    def test_closed_output_is_not_an_answer(self):
        path = self.write([user("typed-1", "a")])
        read_end, write_end = os.pipe()
        os.close(read_end)
        try:
            done = subprocess.run([sys.executable, str(MODULE_PATH), str(path)],
                                  stdout=write_end, stderr=subprocess.PIPE)
        finally:
            os.close(write_end)
        self.assertEqual(done.returncode, CANT_TELL, done.stderr)

    def test_lone_surrogate_can_be_printed(self):
        path = self.write([user("typed-1", "a\ud800b")])
        done = subprocess.run([sys.executable, str(MODULE_PATH), "--show-text", str(path)],
                              capture_output=True, env={**os.environ, "PYTHONIOENCODING": "ascii"})
        self.assertEqual(done.returncode, FOUND, done.stderr)
        self.assertIn(b"a\\ud800b", done.stdout)


class WrongUse(Case):
    def test_wrong_use(self):
        path = self.write([user("typed-1", "a")])
        for args in (
            [],
            [self.root / "missing.jsonl"],
            ["--since", "yesterday", path],
            ["--since", "2027-01-01T10:00:00", path],
            ["--since", stamp(5), "--until", stamp(1), path],
            ["--from", "nobody", path],
            ["--leave-out", self.root / "no-such-folder", path],
            ["--no-such-option", path],
        ):
            with self.subTest(args=args):
                self.assertEqual(self.run_reader(*args)[0], WRONG_USE)


if __name__ == "__main__":
    unittest.main()

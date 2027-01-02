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


def bare(uuid, content, minute=0, **fields):
    """A user row that records no origin."""
    return user(uuid, content, minute, origin=None, **fields)


def queue(operation, content=None, minute=0, **fields):
    if content is not None:
        fields["content"] = content
    return {"type": "queue-operation", "operation": operation, "sessionId": SESSION,
            "timestamp": stamp(minute), **fields}


def removal(content="made up", delivery="d-1", minute=0, **fields):
    if delivery is not None:
        fields["deliveryId"] = delivery
    return queue("remove", content, minute, **fields)


def delivered(uuid="sub-1", prompt="made up", delivery="d-1", minute=0, origin="human"):
    """The attachment row that a queued message arrives as."""
    stored = queued(uuid, prompt, minute, origin)
    stored["attachment"]["delivery_id"] = delivery
    return stored


SUBAGENT = "session-a/subagents/agent-1.jsonl"


def failed(text, outcome=None, **fields):
    """An error result, with the text both the model and the row record."""
    stored = result("out-1", "call-1", text, 0,
                    f"Error: {text}" if outcome is None else outcome, error=True)
    return {**stored, **fields}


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
                {"type": "queue-operation", "operation": "enqueue"},
                {"type": "queue-operation", "operation": "dequeue"},
                {"type": "api-request-blob", "message": {"role": "user", "content": "x"}},
                row("attachment", "att-1", attachment={"type": "hook_success"})]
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

    def test_covered_window_may_say_nothing_found(self):
        rows = ["{not json"] + filler(0, 200, 1) + [call("last", "c", "Bash", 60)]
        output = self.check(rows, NOTHING, [], "--since", stamp(30))
        self.assertIn("result: nothing found", output)

    def test_window_that_starts_before_the_file_reads_all_of_it(self):
        rows = [user("first", "a", 30)] + filler(0, 100, 40)
        output = self.check(rows, FOUND, ["typed"], "--since", stamp(0))
        self.assertIn(f"rows: {len(rows)} read", output)

    def test_row_slightly_out_of_order_is_still_found(self):
        behind = filler(200, 100, 28) + [call("last", "c", "Bash", 60)]
        rows = filler(0, 200, 0) + [user("ahead", "a", 31)] + behind
        self.check(rows, FOUND, ["typed"], "--since", stamp(30))

    def test_call_before_the_window_is_still_followed(self):
        rows = ([call("call-row", "call-1", "AskUserQuestion", 0)] + filler(0, 200, 1)
                + [answered(minute=60)])
        self.check(rows, FOUND, ["answer"], "--since", stamp(30))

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
        good = self.write([user("good-1", "b")], "session-b.jsonl")
        code, output = self.run_reader(path, good)
        self.assertEqual(code, CANT_TELL, output)
        self.assertIn("good-1", [m[4] for m in self.messages(output)])
        self.assertIn("couldn't be read to the end", output)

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


class RowsWithoutOrigin(Case):
    def test_rows_the_app_marks_with_turn_origin(self):
        for mark in ("host_synthetic", "auto_continuation"):
            rows = [bare("app-1", "made up", turnOrigin=mark)]
            output = self.check(rows, FOUND, ["app-turnOrigin"])
            self.assertIn("app-turnOrigin 1", output)
            self.check(rows, NOTHING, [], "--from", "person")

    def test_local_command_output_is_from_the_app(self):
        rows = [bare("app-1", "<local-command-stdout>made up</local-command-stdout>")]
        self.check(rows, FOUND, ["app-text"])

    def test_other_rows_without_origin_cannot_be_told(self):
        for stored in (bare("u-1", "<command-name>/made-up</command-name>"),
                       bare("u-1", "made up", turnOrigin="sdk"),
                       bare("u-1", "made up", turnOrigin={"kind": "host_synthetic"}),
                       bare("u-1", "made up", hostSaysNotTyped=True, textNotTyped=True),
                       bare("u-1", "made up")):
            with self.subTest(stored=stored):
                self.check([stored], CANT_TELL, [])

    def test_task_given_to_a_subagent(self):
        root = row("attachment", "root-1", attachment={"type": "date"}, parentUuid=None)
        task = bare("task-1", "made up", isSidechain=True, agentId="agent-a", brief="other",
                    parentUuid="root-1")
        self.check([root, task], FOUND, ["agent-task"])
        self.check([root, task], FOUND, ["agent-task"], "--from", "peer")
        self.check([root, task], NOTHING, [], "--from", "person", "--from", "app")
        self.check([{**task, "parentUuid": None}], FOUND, ["agent-task"])
        for missing in ("isSidechain", "agentId", "brief", "parentUuid"):
            with self.subTest(missing=missing):
                partial = {k: v for k, v in task.items() if k != missing}
                self.check([root, partial], CANT_TELL, [])
        self.check([root, {**task, "isCompactSummary": True}], NOTHING, [])

    def test_only_a_user_row_is_the_task(self):
        marks = {"isSidechain": True, "agentId": "agent-a", "brief": "other", "parentUuid": None}
        attached = queued("task-1", "made up", origin=None)
        command = row("system", "task-1", subtype="local_command", content="made up")
        for stored in (attached, command):
            self.check([{**stored, **marks}], CANT_TELL, [])

    def test_only_the_child_of_the_first_root_is_the_task(self):
        first = row("attachment", "root-1", attachment={"type": "date"}, parentUuid=None)
        second = row("system", "root-2", parentUuid=None)
        marks = {"isSidechain": True, "agentId": "agent-a", "brief": "other"}
        for parent in ("root-2", "elsewhere", {"a": 1}):
            later = bare("task-1", "made up", parentUuid=parent, **marks)
            with self.subTest(parent=parent):
                self.check([first, second, later], CANT_TELL, [])

    def test_message_from_the_starting_agent(self):
        for stored in (user("c-1", "a", origin="coordinator"),
                       user("c-1", "a", origin="coordinator", isMeta=True),
                       queued("c-1", "a", origin="coordinator")):
            self.check([stored], FOUND, ["coordinator"])
            self.check([stored], FOUND, ["coordinator"], "--from", "peer")
            self.check([stored], NOTHING, [], "--from", "person", "--from", "app")

    def test_unclassified_origin_cannot_be_told(self):
        output = self.check([user("u-1", "a", origin="unclassified")], CANT_TELL, [])
        self.assertIn("unknown origin", output)

    def test_local_command_in_a_system_row(self):
        def command(content, **fields):
            return row("system", "s-1", subtype="local_command", content=content, **fields)

        self.check([command("<local-command-stdout>made up</local-command-stdout>")],
                   FOUND, ["app-text"])
        for stored in (command("<command-name>/made-up</command-name>"), command(None),
                       command("made up", origin={"kind": "brand-new-origin"})):
            with self.subTest(stored=stored):
                self.check([stored], CANT_TELL, [])
        self.check([row("system", "s-1", subtype="informational", content="made up")],
                   NOTHING, [])

    def test_app_wording_counts_only_as_the_whole_message(self):
        app = {"type": "text", "text": "[Request interrupted by user]"}
        more = {"type": "text", "text": "made up"}
        for other in (more, {"type": "image"}):
            self.check([user("u-1", [app, other])], FOUND, ["typed"])
        stdout = {"type": "text", "text": "<local-command-stdout>made up"}
        self.check([bare("u-1", [stdout])], FOUND, ["app-text"])
        self.check([bare("u-1", [stdout, more])], CANT_TELL, [])

    def test_attachment_with_a_null_origin_uses_the_rows(self):
        stored = queued("q-1", "a", origin=None)
        stored["attachment"]["origin"] = None
        stored["origin"] = {"kind": "human"}
        self.check([stored], FOUND, ["queued"])

    def test_unknown_origin_is_doubted_even_on_a_meta_row(self):
        for stored in (user("u-1", "a", origin="brand-new-origin", isMeta=True),
                       queued("u-1", "a", origin="another-new-origin")):
            output = self.check([stored], CANT_TELL, [])
            self.assertIn("unknown origin", output)

    def test_known_row_that_names_a_sender(self):
        for origin in ("human", "peer", "brand-new-origin"):
            stored = row("system", "u-1", origin={"kind": origin})
            output = self.check([stored], CANT_TELL, [])
            self.assertIn("a system row that names a sender", output)
            self.assertNotIn("unknown type", output)
        self.check([row("system", "u-1", origin={"kind": "task-notification"})], NOTHING, [])

    def test_result_row_that_names_a_sender(self):
        for origin, code in (("human", CANT_TELL), ("brand-new-origin", CANT_TELL),
                             ("task-notification", NOTHING)):
            rows = [call("call-row", "call-1", "Bash"),
                    {**result("out-1", "call-1", "fine"), "origin": {"kind": origin}}]
            with self.subTest(origin=origin):
                self.check(rows, code, [])


REJECTED = ("The user doesn't want to proceed with this tool use. The tool use was rejected. ")
REPLIED = REJECTED + "To tell you how to proceed, the user said:\nuse the other one"
SILENT = REJECTED + "STOP what you are doing and wait for the user to tell you how to proceed."


class Declined(Case):
    def with_call(self, stored, name="Bash"):
        return [call("call-row", "call-1", name), stored]

    def assert_doubted(self, stored, name="Bash"):
        output = self.check(self.with_call(stored, name), CANT_TELL, [])
        self.assertIn("declined", output)
        self.assertIn("out-1", output)

    def test_typed_reply_is_the_persons_message(self):
        rows = self.with_call(failed(REPLIED, toolDenialKind="user-rejected"))
        output = self.check(rows, FOUND, ["declined"], "--show-text", "--from", "person")
        self.assertEqual(self.messages(output)[0][3:], ["17", "out-1", "use the other one"])
        self.check(rows, NOTHING, [], "--from", "peer", "--from", "app")

    def test_reply_marker_in_any_case_or_only_in_the_record(self):
        for stored in (failed(REPLIED.replace("the user said:", "The User Said:"),
                              toolDenialKind="user-rejected"),
                       failed("made up", outcome=REPLIED, toolDenialKind="user-rejected")):
            output = self.check(self.with_call(stored), FOUND, ["declined"])
            self.assertEqual(self.messages(output)[0][3], "17")

    def test_declined_with_nothing_typed_is_still_listed(self):
        for stored in (failed(SILENT, toolDenialKind="user-rejected"),
                       failed("made up", outcome=SILENT, toolDenialKind="user-rejected")):
            output = self.check(self.with_call(stored), FOUND, ["declined"])
            self.assertEqual(self.messages(output)[0][3], "0")

    def test_declined_in_unknown_wording_is_listed_and_doubted(self):
        stored = failed("made up", toolDenialKind="user-rejected")
        output = self.check(self.with_call(stored), CANT_TELL, ["declined"])
        self.assertEqual(self.messages(output)[0][3], "0")
        self.assertIn("typed reply may be missed", output)

    def test_apps_own_denials_are_quiet_whatever_else_the_row_says(self):
        decision = {"decision": "reject", "source": "user_reject"}
        for kind in ("automode-blocked", "automode-parsing-error", "automode-unavailable",
                     "permission-rule"):
            stored = failed(REPLIED, toolDenialKind=kind, permissionDecision=decision)
            for name in ("Bash", "ExitPlanMode", "AskUserQuestion"):
                with self.subTest(kind=kind, name=name):
                    self.check(self.with_call(stored, name), NOTHING, [])
            with self.subTest(kind=kind, name="missing call"):
                self.check([stored], NOTHING, [])

    def test_any_other_kind_of_denial_cannot_be_told(self):
        for kind in ("cancelled", "interrupted", "brand-new-kind", None, 5, {"a": 1}):
            with self.subTest(kind=kind):
                rows = self.with_call(failed(SILENT, toolDenialKind=kind))
                output = self.check(rows, CANT_TELL, [])
                self.assertIn("cause the reader can't tell", output)

    def test_decision_recorded_as_the_persons(self):
        for source in ("user_reject", "user_abort", None):
            decision = {"decision": "reject", "source": source}
            self.assert_doubted(failed("made up", permissionDecision=decision))
            self.assert_doubted(result("out-1", "call-1", "made up")
                                | {"permissionDecision": decision})

    def test_any_failure_of_a_call_a_person_answers(self):
        for name in ("ExitPlanMode", "AskUserQuestion"):
            self.assert_doubted(failed("made up"), name)
        self.check([failed("made up")], CANT_TELL, [])  # the call is missing

    def test_rejection_wording_anywhere_in_an_error_result(self):
        for wording in ("the user said:", "The User Said:", "tool use was rejected",
                        "wait for the user to tell you how to proceed",
                        "plan that was rejected by the user",
                        "The user doesn't want to proceed with this tool use",
                        "The user doesn't want to take this action right now",
                        "User rejected tool use"):
            with self.subTest(wording=wording):
                self.assert_doubted(failed(f"Exit code 1: {wording} made up"))
                self.assert_doubted(failed(f"made up {wording}", outcome="made up"))
                self.assert_doubted(failed("made up", outcome=f"Error: x {wording}"))

    def test_reply_marker_counts_only_on_the_first_line(self):
        plan = ("The agent proposed a plan that was rejected by the user.\n\n"
                "Rejected plan:\nthe user said: made up")
        for text in (plan, REJECTED + "\nthe user said: made up",
                     REJECTED + "\nSTOP what you are doing and wait for the user "
                     "to tell you how to proceed."):
            with self.subTest(text=text):
                rows = self.with_call(failed(text, toolDenialKind="user-rejected"))
                output = self.check(rows, CANT_TELL, ["declined"])
                self.assertEqual(self.messages(output)[0][3], "0")
                self.assertIn("typed reply may be missed", output)

    def test_result_that_starts_with_a_decline_wording(self):
        for wording in ("The user doesn't want to proceed with this tool use",
                        "The user doesn't want to take this action right now",
                        "The agent proposed a plan that was rejected by the user",
                        "Permission for this tool use was denied. The tool use was rejected",
                        "User rejected tool use"):
            with self.subTest(wording=wording):
                self.assert_doubted(result("out-1", "call-1", f"{wording}. made up"))
                self.assert_doubted(result("out-1", "call-1", "made up", 0, wording))
                quoted = result("out-1", "call-1", f"made up {wording}")
                self.check(self.with_call(quoted), NOTHING, [])

    def test_one_denial_mark_over_several_results_is_doubted_once(self):
        stored = failed(REPLIED, toolDenialKind="user-rejected")
        content = stored["message"]["content"]
        content.append({**content[0], "tool_use_id": "call-2"})
        output = self.check(self.with_call(stored), CANT_TELL, [])
        self.assertIn("why: 1 x a row records a denied call and holds several results", output)

    def test_ordinary_failures_and_successes(self):
        ordinary = [
            failed("Exit code 1"),
            failed("Permission for this tool use was denied. made up"),
            failed("made up", permissionDecision={"decision": "reject", "source": "config"}),
            failed("made up", permissionDecision={"decision": "reject", "source": "hook"}),
            failed("made up", permissionDecision={"decision": "accept", "source": "user_temporary"}),
            result("out-1", "call-1", f"made up {REPLIED}"),
        ]
        for stored in ordinary:
            with self.subTest(stored=stored):
                self.check(self.with_call(stored), NOTHING, [])


NOTICE = "<task-notification>\nmade up\n</task-notification>"
ENVELOPE = "<made-up-message from=\"b\">\nplease look\n</made-up-message>"


class Removals(Case):
    def session(self, rows, side=None, *args, name=SUBAGENT):
        """Run on a main file, with rows in a subagent file beside it."""
        if side is not None:
            self.write(side, name)
        code, output = self.run_reader(*args, self.write(rows))
        return code, self.kinds(output), output

    def test_delivery_in_the_same_file(self):
        for rows in ([queue("enqueue", "made up"), removal(), delivered()],
                     [delivered(), removal()]):
            code, kinds, output = self.session(rows)
            self.assertEqual((code, kinds), (FOUND, ["queued"]), output)
            self.assertNotIn("subagent", output)

    def test_delivery_found_in_a_subagent_file(self):
        code, kinds, output = self.session(
            [removal()], [delivered(origin="task-notification")])
        self.assertEqual((code, kinds), (NOTHING, []), output)
        self.assertIn("subagent files searched for deliveries: 1", output)

    def test_subagent_files_are_opened_only_when_something_is_unmatched(self):
        os.makedirs(self.root / "session-a/subagents")
        os.mkfifo(self.root / SUBAGENT)
        code, kinds, output = self.session([removal(), delivered()])
        self.assertEqual((code, kinds), (FOUND, ["queued"]), output)

    def test_persons_message_delivered_to_a_subagent_is_listed_from_there(self):
        rows = [queue("enqueue"), removal("for the agent")]
        side = [delivered(prompt="for the agent")]
        code, kinds, output = self.session(rows, side, "--show-text")
        self.assertEqual((code, kinds), (FOUND, ["queued"]), output)
        self.assertEqual(self.messages(output)[0][1:],
                         [SESSION, "queued", "13", "sub-1 in agent-1.jsonl", "for the agent"])
        self.assertEqual(self.session(rows, side, "--from", "peer")[:2], (NOTHING, []))

    def test_other_senders_delivered_to_a_subagent(self):
        for origin, code in (("peer", NOTHING), ("coordinator", NOTHING),
                             ("unclassified", CANT_TELL), (None, CANT_TELL)):
            with self.subTest(origin=origin):
                got = self.session([removal()], [delivered(origin=origin)])
                self.assertEqual(got[:2], (code, []), got[2])

    def test_listed_delivery_obeys_the_window_by_its_own_time(self):
        rows = [removal(minute=30)]
        side = [delivered(minute=5)]
        self.assertEqual(self.session(rows, side, "--until", stamp(10))[:2], (FOUND, ["queued"]))
        self.assertEqual(self.session(rows, side, "--since", stamp(10))[:2], (NOTHING, []))

    def test_subagent_file_that_is_also_being_read_is_listed_once(self):
        self.write([delivered()], "tree/" + SUBAGENT)
        self.write([removal()], "tree/session-a.jsonl")
        code, output = self.run_reader(self.root / "tree")
        self.assertEqual((code, self.kinds(output)), (FOUND, ["queued"]), output)

    def test_delivery_that_is_not_found(self):
        code, kinds, output = self.session([removal()])
        self.assertEqual((code, kinds), (CANT_TELL, []), output)
        self.assertIn("subagent folder is missing", output)
        self.assertNotIn("made up", output)
        code, kinds, output = self.session([removal()], [delivered(delivery="d-2")])
        self.assertEqual((code, kinds), (CANT_TELL, []), output)
        self.assertIn("no file holds its id", output)

    def test_subagent_file_that_cannot_be_read(self):
        os.makedirs(self.root / "session-a/subagents")
        os.mkfifo(self.root / SUBAGENT)
        code, kinds, output = self.session([removal()])
        self.assertEqual((code, kinds), (CANT_TELL, []), output)
        self.assertIn("a subagent file couldn't be read", output)

    def test_linked_folder_among_the_subagent_files(self):
        self.write([delivered()], "elsewhere/agent-2.jsonl")
        os.makedirs(self.root / "session-a/subagents")
        (self.root / "session-a/subagents/linked").symlink_to(self.root / "elsewhere")
        code, kinds, output = self.session([removal()])
        self.assertEqual((code, kinds), (CANT_TELL, []), output)
        self.assertIn("a subagent file couldn't be read", output)

    def test_subagent_file_that_is_left_out(self):
        code, kinds, output = self.session(
            [removal()], [delivered()], "--leave-out", self.root / "session-a")
        self.assertEqual((code, kinds), (CANT_TELL, []), output)
        self.assertIn("a subagent file was left out", output)
        self.assertIn("1 left out", output)

    @unittest.skipIf(reader.zstd is None, "this Python has no zstd")
    def test_compressed_subagent_file(self):
        plain = self.write([delivered()], "plain.jsonl").read_bytes()
        packed = self.root / (SUBAGENT + ".zst")
        packed.parent.mkdir(parents=True)
        packed.write_bytes(reader.zstd.compress(plain))
        self.assertEqual(self.session([removal()])[:2], (FOUND, ["queued"]))
        with mock.patch.object(reader, "zstd", None):
            code, kinds, output = self.session([removal()])
        self.assertEqual((code, kinds), (CANT_TELL, []), output)
        self.assertIn("a subagent file couldn't be read", output)

    def test_removal_without_an_id_is_never_settled_by_its_reason_or_text(self):
        for reason in ("made_up_reason", "another_made_up_reason"):
            rows = [queue("enqueue", "made up"), removal(delivery=None, reason=reason),
                    user("u-1", "made up")]
            code, kinds, output = self.session(rows)
            self.assertEqual((code, kinds), (CANT_TELL, ["typed"]), output)
            self.assertIn("no delivery id", output)

    def test_person_who_pastes_a_task_notification(self):
        rows = [queue("enqueue", NOTICE), removal(NOTICE, delivery=None)]
        self.assertEqual(self.session(rows)[:2], (CANT_TELL, []))
        self.assertEqual(self.session([queue("enqueue", NOTICE)])[:2], (CANT_TELL, []))
        got = self.session([queue("enqueue", NOTICE), removal(NOTICE)],
                           [delivered(prompt=NOTICE)])
        self.assertEqual(got[:2], (FOUND, ["queued"]), got[2])

    def test_removal_with_no_entry_is_judged_by_its_id(self):
        self.assertEqual(self.session([removal(), delivered()])[:2], (FOUND, ["queued"]))
        self.assertEqual(self.session([removal()])[0], CANT_TELL)

    def test_unmatched_removal_and_the_window(self):
        def code(rows, *args):
            return self.session(rows, None, *args)[0]

        late = [removal(delivery=None, minute=30)]
        self.assertEqual(code(late, "--since", stamp(35)), CANT_TELL)
        self.assertEqual(code(late, "--since", stamp(36)), NOTHING)
        # When it was queued isn't known, so it may have been inside the window.
        self.assertEqual(code(late, "--until", stamp(10)), CANT_TELL)
        paired = [queue("enqueue", "made up", 10), removal(delivery=None, minute=30)]
        # It may date from a little before its entry up to its removal.
        self.assertEqual(code(paired, "--since", stamp(15)), CANT_TELL)
        self.assertEqual(code(paired, "--since", stamp(36)), NOTHING)
        self.assertEqual(code(paired, "--until", stamp(5)), CANT_TELL)
        self.assertEqual(code(paired, "--until", stamp(4)), NOTHING)

    def test_delivery_stamped_just_before_its_entry(self):
        rows = [queue("enqueue", "made up", timestamp="2027-01-01T10:10:00.004Z"),
                removal(minute=30)]
        side = [{**delivered(), "timestamp": "2027-01-01T10:09:59.995Z"}]
        until = ("--until", "2027-01-01T10:09:59.999Z")
        code, kinds, output = self.session(rows, None, *until)
        self.assertEqual((code, kinds), (CANT_TELL, []), output)
        code, kinds, output = self.session(rows, side, *until)
        self.assertEqual((code, kinds), (FOUND, ["queued"]), output)

    # Which of two equal entries a removal took isn't recorded.
    TWICE = [queue("enqueue", "made up", 0), queue("enqueue", "made up", 40),
             removal(delivery="d-2", minute=41), removal(delivery="d-1", minute=42)]

    def test_same_text_queued_twice_is_searched_from_its_first_entry(self):
        side = [delivered(), delivered("sub-2", delivery="d-2", minute=40)]
        code, kinds, output = self.session(self.TWICE, side, "--until", stamp(10))
        self.assertEqual((code, kinds), (FOUND, ["queued"]), output)
        self.assertEqual(self.messages(output)[0][4], "sub-1 in agent-1.jsonl")

    def test_same_text_queued_twice_with_one_delivery_missing(self):
        rows = self.TWICE + [delivered("main-2", delivery="d-2", minute=40)]
        code, kinds, output = self.session(rows, None, "--until", stamp(10))
        self.assertEqual((code, kinds), (CANT_TELL, []), output)
        self.assertIn("subagent folder is missing", output)

    def test_text_left_over_after_equal_entries_may_be_the_first(self):
        rows = [queue("enqueue", "made up", 0), queue("enqueue", "made up", 40),
                removal(delivery="d-2", minute=41), delivered(delivery="d-2", minute=40)]
        code, kinds, output = self.session(rows, None, "--until", stamp(10))
        self.assertEqual((code, kinds), (CANT_TELL, []), output)
        self.assertIn("queued text has no removal", output)

    def test_text_queued_again_with_an_earlier_time(self):
        rows = [queue("enqueue", "made up", 40), queue("enqueue", "made up", 0)]
        code, kinds, output = self.session(rows, None, "--until", stamp(10))
        self.assertEqual((code, kinds), (CANT_TELL, []), output)

    def test_removal_takes_only_an_entry_of_its_own_session(self):
        other = {"sessionId": "session-b"}
        rows = [queue("enqueue", "made up", 0), queue("enqueue", "made up", 40, **other),
                removal(delivery="d-2", minute=41, **other),
                {**delivered(delivery="d-2", minute=40), **other}]
        code, kinds, output = self.session(rows, None, "--session", SESSION)
        self.assertEqual((code, kinds), (CANT_TELL, []), output)
        self.assertIn("queued text has no removal", output)

    def test_message_settles_only_an_entry_of_its_own_session(self):
        other = {"sessionId": "session-b"}
        wrapped = f"Another session says:\n{ENVELOPE}\nmade-up advice"
        for entry, later in (("made up", user("u-1", "made up", 41, **other)),
                             (ENVELOPE, user("u-1", wrapped, 41, origin="peer", **other))):
            with self.subTest(entry=entry):
                rows = [queue("enqueue", entry, 0), queue("enqueue", entry, 40, **other), later]
                code, kinds, output = self.session(rows, None, "--session", SESSION)
                self.assertEqual((code, kinds), (CANT_TELL, []), output)

    def test_one_of_two_removals_is_found(self):
        rows = [removal(delivery="d-1"), removal(delivery="d-2")]
        code, kinds, output = self.session(rows, [delivered()])
        self.assertEqual((code, kinds), (CANT_TELL, ["queued"]), output)
        self.assertIn("why: 1 x a queued message's delivery wasn't found", output)
        # The search goes on past the first file until every id is found.
        self.write([delivered("sub-2", delivery="d-2")], "session-a/subagents/agent-2.jsonl")
        code, kinds, output = self.session(rows)
        self.assertEqual((code, kinds), (FOUND, ["queued"] * 2), output)

    def test_same_delivery_twice_is_listed_once(self):
        side = [delivered(), delivered("sub-2")]
        code, kinds, output = self.session([removal(), removal()], side)
        self.assertEqual((code, kinds), (FOUND, ["queued"]), output)

    def test_record_without_an_id_in_a_subagent_file_is_named_by_offset(self):
        other, message = call("c", "c", "Bash"), delivered()
        del message["uuid"]
        code, _, output = self.session([removal()], [other, message])
        offset = len(json.dumps(other)) + 1
        self.assertEqual(code, FOUND, output)
        self.assertEqual(self.messages(output)[0][4], f"byte:{offset} in agent-1.jsonl")

    def test_session_file_reached_through_a_link(self):
        self.write([delivered()], "tree/" + SUBAGENT)
        real = self.write([removal()], "tree/session-a.jsonl")
        link = self.root / "link.jsonl"
        link.symlink_to(real)
        code, output = self.run_reader(link)
        self.assertEqual((code, self.kinds(output)), (FOUND, ["queued"]), output)

    def test_unmatched_removal_of_another_session(self):
        rows = [removal(delivery=None), user("u-1", "a")]
        rows[0]["sessionId"] = "session-b"
        self.assertEqual(self.session(rows, None, "--session", SESSION)[:2], (FOUND, ["typed"]))


class Queue(Case):
    def test_entry_with_no_removal_and_no_later_message(self):
        output = self.check([queue("enqueue", "made up")], CANT_TELL, [])
        self.assertIn("queued text", output)
        self.assertNotIn("made up", output)
        self.check([queue("enqueue", "made up"), queue("dequeue")], CANT_TELL, [])

    def test_later_message_with_the_same_text_settles_it(self):
        two = [{"type": "text", "text": "else"}, {"type": "text", "text": "made up"}]
        for later, kinds in ((user("u-1", "made up"), ["typed"]),
                             (user("u-1", two), ["typed"]),
                             (queued("u-1", "made up"), ["queued"])):
            with self.subTest(later=later):
                self.check([queue("enqueue", " made up "), later], FOUND, kinds)

    def test_what_does_not_settle_it(self):
        self.check([user("u-1", "made up"), queue("enqueue", "made up")], CANT_TELL, ["typed"])
        for later in (user("u-1", "made", origin="peer"),
                      user("u-1", "first\nmade up\nlast", origin="peer"),
                      user("u-1", "made up", isCompactSummary=True),
                      delivered(delivery="d-9"),
                      call("c", "c", "Bash")):
            with self.subTest(later=later):
                code, output = self.run_reader(self.write([queue("enqueue", "made up"), later]))
                self.assertEqual(code, CANT_TELL, output)

    def test_one_message_settles_one_entry(self):
        twice = [queue("enqueue", "made up"), queue("enqueue", "made up")]
        output = self.check(twice + [user("u-1", "made up")], CANT_TELL, ["typed"])
        self.assertIn("why: 1 x", output)
        self.check(twice + [user("u-1", "made up"), user("u-2", "made up")], FOUND, ["typed"] * 2)

    def test_peer_row_that_wraps_a_tagged_entry(self):
        wrapped = f"Another session says:\n{ENVELOPE}\nmade-up advice"
        entry = queue("enqueue", ENVELOPE)
        self.check([entry, user("u-1", wrapped, origin="peer", isMeta=True)], FOUND, ["peer"])
        for later in (user("u-1", wrapped),
                      user("u-1", f"said: {ENVELOPE}", origin="peer")):
            with self.subTest(later=later):
                code, output = self.run_reader(self.write([entry, later]))
                self.assertEqual(code, CANT_TELL, output)
        self.check([entry, entry, user("u-1", ENVELOPE, origin="peer")], CANT_TELL, ["peer"])

    def test_message_outside_the_window_still_settles_it(self):
        rows = [queue("enqueue", "made up", 10), user("u-1", "made up", 30)]
        self.check(rows, NOTHING, [], "--until", stamp(20))

    def test_entry_without_text_is_quiet(self):
        for content in (None, "", "  ", [{"type": "image"}]):
            self.check([queue("enqueue", content)], NOTHING, [])
        self.check([queue("popAll")], NOTHING, [])

    def test_queue_operation_the_reader_cannot_follow(self):
        for stored in (queue("brand-new-operation"), queue("brand-new-operation", "made up"),
                       queue("dequeue", "made up"), queue("popAll", ["made up"]),
                       queue(None)):
            with self.subTest(stored=stored):
                output = self.check([stored], CANT_TELL, [])
                self.assertIn("queue operation", output)
                self.assertNotIn("made up", output)
        self.check([queue("dequeue", ""), queue("popAll", "")], NOTHING, [])

    def test_entry_the_reader_cannot_read(self):
        for content in (5, {"a": 1}, [{"type": "brand-new-block"}]):
            with self.subTest(content=content):
                self.check([queue("enqueue", content)], CANT_TELL, [])

    def test_entry_outside_the_window(self):
        rows = [queue("enqueue", "made up", 0), user("typed-1", "a", 30)]
        self.check(rows, FOUND, ["typed"], "--since", stamp(20))


class Content(Case):
    def test_listed_and_unlisted_attachment_types(self):
        listed = row("attachment", "a-1", attachment={"type": "date"})
        self.check([listed], NOTHING, [])
        for unlisted in ({"type": "brand-new-thing", "content": "a"}, {"type": ["date"]}, {}):
            output = self.check([row("attachment", "a-1", attachment=unlisted)], CANT_TELL, [])
            self.assertIn("attachment of unknown type", output)

    def test_content_that_cannot_be_read(self):
        unreadable = (None, 5, [], ["text"], [{"type": "brand-new-block"}],
                      [{"type": "text", "text": 5}],
                      [{"type": "text", "text": "a"}, {"type": "brand-new-block"}])
        for content in unreadable:
            for stored in (user("u-1", content), user("u-1", content, origin="peer"),
                           queued("u-1", content)):
                with self.subTest(stored=stored):
                    self.check([stored], CANT_TELL, [])

    def test_unreadable_content_the_app_marks_as_its_own(self):
        block = [{"type": "brand-new-block"}]
        for stored, kind in ((user("u-1", block, origin="task-notification"), "app-task"),
                             (bare("u-1", block, isMeta=True), "app-meta"),
                             (bare("u-1", block, turnOrigin="host_synthetic"), "app-turnOrigin")):
            self.check([stored], FOUND, [kind])

    def test_image_only_message(self):
        output = self.check([user("typed-1", [{"type": "image"}])], FOUND, ["typed"])
        self.assertEqual(self.messages(output)[0][3], "0")

    def card_rows(self, outcome):
        return [call("call-row", "call-1", "AskUserQuestion"), answered(outcome=outcome)]

    def test_card_holds_no_message_only_when_every_question_is_unanswered(self):
        two = card({}, annotations={"Which colour?": {"unanswered": "skipped"}})
        two["questions"] = two["questions"] + [{"question": "Which size?"}]
        skipped = {"Which colour?": {"unanswered": "skipped"}}
        for outcome in (two, {"questions": [], "answers": {}, "annotations": skipped},
                        {"questions": card()["questions"], "annotations": skipped},
                        card("made up", annotations=skipped), card({})):
            with self.subTest(outcome=outcome):
                self.check(self.card_rows(outcome), CANT_TELL, [])

    def test_false_and_zero_are_answers(self):
        for value in (0, False):
            self.check(self.card_rows(card({"Which colour?": value})), FOUND, ["answer"])

    def test_times_at_the_edge_of_the_calendar(self):
        self.assertIsNone(reader.parse_time("0001-01-01T00:00:00+14:00"))
        self.assertIsNone(reader.parse_time("9999-12-31T23:59:59-14:00"))
        rows = [user("typed-1", "a")]
        self.check(rows, FOUND, ["typed"], "--since", "0001-01-01T00:00:00Z",
                   "--until", "9999-12-31T23:59:59Z")


class Edges(Case):
    def test_both_window_ends_are_included(self):
        rows = [user("u-1", "a", 9), user("u-2", "b", 10), user("u-3", "c", 20),
                user("u-4", "d", 21)]
        output = self.check(rows, FOUND, ["typed"] * 2, "--since", stamp(10), "--until", stamp(20))
        self.assertEqual([m[4] for m in self.messages(output)], ["u-2", "u-3"])

    def between(self, first, bad_then, *args):
        rows = [call("a", "a", "Bash", first), "{not json"] + bad_then
        return self.run_reader(*args, self.write(rows))[0]

    def test_bad_row_is_ruled_out_only_when_all_its_possible_times_are_before(self):
        def between(first, second, *args):
            return self.between(first, [call("b", "b", "Bash", second)], *args)

        since, until = ("--since", stamp(30)), ("--until", stamp(30))
        self.assertEqual(between(0, 0, *since), NOTHING)
        self.assertEqual(between(40, 0, *since), CANT_TELL)
        self.assertEqual(between(0, 40, *since), CANT_TELL)
        # How early a bad row was written isn't known.
        self.assertEqual(between(50, 50, *until), CANT_TELL)

    def test_margin_allows_for_rows_out_of_order(self):
        after = [call("b", "b", "Bash", 0)]
        for since, code in ((4, CANT_TELL), (5, CANT_TELL), (6, NOTHING)):
            self.assertEqual(self.between(0, after, "--since", stamp(since)), code, since)

    def test_rows_stamped_early_do_not_bound_a_bad_row(self):
        late = call("c", "c", "Bash", 40)
        for early in (queued("q-1", "a", 0),
                      user("s-1", "made up", 0, isCompactSummary=True)):
            with self.subTest(early=early["uuid"]):
                self.assertEqual(self.between(0, [early, late], "--since", stamp(30),
                                              "--from", "app"), CANT_TELL)
                # With nothing else after it, there is no upper bound.
                self.assertEqual(self.between(0, [early], "--since", stamp(30),
                                              "--from", "app"), CANT_TELL)

    def test_cut_last_line_says_to_run_again(self):
        path = self.write([user("typed-1", "a")], tail='{"type":"user","uuid":"cut')
        self.assertIn("run the reader again", self.run_reader(path)[1])
        whole = self.write(["{not json"])
        self.assertNotIn("run the reader again", self.run_reader(whole)[1])

    def test_bad_row_after_a_late_stamped_row_is_still_placed_in_the_window(self):
        rows = [user("typed-1", "a", 30), call("late", "l", "Bash", 0), "{not json",
                call("later", "m", "Bash", 0)]
        self.check(rows, CANT_TELL, ["typed"], "--since", stamp(20))

    def test_record_without_an_id_is_named_by_offset_and_file(self):
        stored = user("x", "a")
        del stored["uuid"]
        output = self.check([stored], FOUND, ["typed"])
        self.assertEqual(self.messages(output)[0][4], "byte:0 in session-a.jsonl")
        del stored["origin"]
        output = self.check([stored], CANT_TELL, [])
        self.assertIn("first: byte:0 in session-a.jsonl)", output)

    def test_why_lines_are_escaped(self):
        output = self.check([bare("id\x1b[2J", "a")], CANT_TELL, [])
        self.assertNotIn("\x1b", output)
        self.assertIn("first: id\\x1b[2J", output)

    def test_hostile_session_id_cannot_forge_a_line(self):
        stored = user("typed-1", "a")
        stored["sessionId"] = "s\nresult: nothing found"
        output = self.check([stored], FOUND, ["typed"])
        self.assertNotIn("\nresult: nothing found", output)
        self.assertIn("s\\x0aresult", output)

    def test_message_naming_no_session_under_a_session_filter(self):
        stored = user("typed-1", "a")
        del stored["sessionId"]
        output = self.check([stored], CANT_TELL, [], "--session", SESSION)
        self.assertIn("names no session", output)

    def test_command_mode_does_not_name_the_sender(self):
        stored = queued("task-1", "a", origin=None)
        stored["attachment"]["commandMode"] = "task-notification"
        output = self.check([stored], CANT_TELL, [])
        self.assertIn("no recorded origin", output)

    def test_same_file_named_twice_is_read_once(self):
        path = self.write([user("typed-1", "a")])
        code, output = self.run_reader(path, path, self.root)
        self.assertEqual((code, self.kinds(output)), (FOUND, ["typed"]), output)
        self.assertIn("1 read", output)

    @unittest.skipIf(os.geteuid() == 0, "root can list any folder")
    def test_folder_that_cannot_be_listed(self):
        self.write([user("typed-1", "a")], "tree/session-a.jsonl")
        shut = self.root / "tree/shut"
        shut.mkdir()
        shut.chmod(0)
        self.addCleanup(shut.chmod, 0o700)
        code, output = self.run_reader(self.root / "tree")
        self.assertEqual(code, CANT_TELL, output)
        self.assertIn("couldn't be listed", output)

    def test_missing_output_descriptor_is_not_an_answer(self):
        path = self.write([user("typed-1", "a")])
        done = subprocess.run([sys.executable, str(MODULE_PATH), str(path)],
                              preexec_fn=lambda: os.close(1), stderr=subprocess.PIPE)
        self.assertEqual(done.returncode, CANT_TELL, done.stderr)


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

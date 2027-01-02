#!/usr/bin/env python3
"""List the messages in Claude Code session transcripts and who sent each.

Read only. See README.md for the kinds, the exit codes, and the limits.
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import os
import stat
import sys
import unicodedata
from typing import NamedTuple

try:
    from compression import zstd  # Python 3.14 and later
except ImportError:
    zstd = None

# 1 is left unused: Python exits 1 when a script fails, which is not an answer.
FOUND, WRONG_USE, CANT_TELL, NOTHING = 0, 2, 3, 4

# A time window is read from near the end of a plain file. Rows aren't in strict
# time order, so one old row proves nothing: the search for a starting point goes
# back until TAIL_RUN rows in a row are older than the window's start by more
# than MARGIN. It assumes no row before such a run is inside the window.
TAIL_BYTES = 1 << 20
TAIL_RUN = 50
MARGIN = dt.timedelta(minutes=5)

# Texts the app writes itself but may record as typed. Not a complete list.
APP_TEXTS = frozenset({
    "Something went wrong while you were working. "
    "Please continue from where you left off.",
    "[Request interrupted by user]",
    "[Request interrupted by user for tool use]",
})

WHO = {
    "typed": "person", "queued": "person", "answer": "person",
    "peer": "peer",
    "app-task": "app", "app-meta": "app", "app-text": "app",
    "summary": "summary",
}

# Row types that never record a delivered message. Some hold text, such as a
# copy of what was sent to the model, but none says who sent anything. Any type
# not listed here counts as unknown.
BOOKKEEPING = frozenset({
    "agent-name", "ai-title", "api-request", "api-request-blob",
    "api-request-route", "api-request-shape", "atis-latch", "call-started",
    "cost-state", "custom-title", "data-flow-incomplete", "data-flow-records",
    "denial-counts", "derived-from", "file-history-delta",
    "file-history-snapshot", "last-prompt", "mode", "permission-mode",
    "pr-link", "progress", "queue-operation", "summary", "system",
    "tools-used",
})

ANSWER_PHRASE = "Your questions have been answered:"
MISSING_CALL = "a result looks like an answer but its call isn't in the file"


class Said(NamedTuple):
    kind: str
    text: str
    length: int


class Doubt(NamedTuple):
    reason: str
    unknown_kind: bool = True


def said(kind: str, text: str) -> Said:
    return Said(kind, text, len(text))


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(
        block["text"] for block in content
        if isinstance(block, dict) and block.get("type") == "text"
        and isinstance(block.get("text"), str))


def origin_kind(origin) -> str | None:
    if origin is None:
        return None
    kind = origin.get("kind") if isinstance(origin, dict) else None
    return kind if isinstance(kind, str) else "(unreadable)"


def classify_sender(origin: str | None, meta, text: str) -> Said | Doubt:
    """Say who sent a text, from what the app recorded beside it."""
    if origin == "peer":
        return said("peer", text)
    if origin == "task-notification":
        return said("app-task", text)
    if meta:
        return said("app-meta", text)
    if origin in (None, "human") and text.strip() in APP_TEXTS:
        return said("app-text", text)
    if origin == "human":
        return said("typed", text)
    if origin is None:
        return Doubt("a message with no recorded origin")
    return Doubt(f"a message of unknown origin {origin!r:.60}")


def card_answer(outcome: dict) -> list[Said | Doubt]:
    """Read the person's part of an answered question card."""
    parts = []
    answers = outcome.get("answers")
    if isinstance(answers, dict):
        for question, answer in answers.items():
            if isinstance(answer, list):
                answer = ", ".join(map(str, answer))
            if answer:
                parts.append((question, str(answer)))
    if outcome.get("response"):
        parts.append(("free reply", str(outcome["response"])))
    annotations = outcome.get("annotations")
    annotations = annotations if isinstance(annotations, dict) else {}
    notes = [note for note in annotations.values() if isinstance(note, dict)]
    for question, note in annotations.items():
        if isinstance(note, dict) and note.get("notes"):
            parts.append((f"note on {question}", str(note["notes"])))
    if parts:
        shown = "; ".join(f"{label} => {words}" for label, words in parts)
        return [Said("answer", shown, sum(len(words) for _, words in parts))]
    if notes and all(note.get("unanswered") for note in notes):
        return []
    return [Doubt("a question card result holds no answer", False)]


def classify_result(row: dict, block: dict, calls: dict) -> list[Said | Doubt]:
    """A tool result is a message only if it answers an AskUserQuestion call."""
    outcome = row.get("toolUseResult")
    card = isinstance(outcome, dict) and ("questions" in outcome or "answers" in outcome)
    call_id = block.get("tool_use_id")
    name = calls.get(call_id) if isinstance(call_id, str) else None
    if name is None:
        if card or ANSWER_PHRASE in text_of(block.get("content")):
            return [Doubt(MISSING_CALL, False)]
        return []
    if name != "AskUserQuestion":
        return []
    if block.get("is_error") or not card:
        return [Doubt("a question card ended with no answer record", False)]
    if outcome.get("afkTimeoutMs") is not None:
        return [Doubt("a question card closed by itself, so who chose isn't recorded", False)]
    return card_answer(outcome)


def classify_user(row: dict, calls: dict) -> list[Said | Doubt]:
    message = row.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if row.get("isCompactSummary"):
        return [said("summary", text_of(content))]
    origin = origin_kind(row.get("origin"))
    if isinstance(content, str):
        return [classify_sender(origin, row.get("isMeta"), content)]
    if not isinstance(content, list) or not all(isinstance(b, dict) for b in content):
        return [Doubt("a user row without readable content")]
    results = [b for b in content if b.get("type") == "tool_result"]
    found = [item for b in results for item in classify_result(row, b, calls)]
    rest = [b for b in content if b.get("type") != "tool_result"]
    if rest or not results:
        found.append(classify_sender(origin, row.get("isMeta"), text_of(rest)))
    return found


def classify_attachment(row: dict) -> list[Said | Doubt]:
    attachment = row.get("attachment")
    if not isinstance(attachment, dict):
        return [Doubt("an attachment row with no attachment")]
    origin = attachment.get("origin", row.get("origin"))
    if attachment.get("type") != "queued_command":
        if origin is not None or "prompt" in attachment:
            return [Doubt(f"a message in an attachment of type {attachment.get('type')!r:.60}")]
        return []
    origin = origin_kind(origin)
    if origin is None and attachment.get("commandMode") == "task-notification":
        origin = "task-notification"
    meta = row.get("isMeta") or attachment.get("isMeta")
    item = classify_sender(origin, meta, text_of(attachment.get("prompt")))
    if isinstance(item, Said) and item.kind == "typed":
        item = item._replace(kind="queued")
    return [item]


def has_result_without_call(row: dict, calls: dict) -> bool:
    message = row.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return row.get("type") == "user" and isinstance(content, list) and any(
        isinstance(b, dict) and b.get("type") == "tool_result"
        and str(b.get("tool_use_id")) not in calls
        for b in content)


def classify(row: dict, calls: dict) -> list[Said | Doubt]:
    """Return the messages and doubts in one row, and note any tool calls."""
    kind = row.get("type")
    if kind == "user":
        return classify_user(row, calls)
    if kind == "attachment":
        return classify_attachment(row)
    if kind == "assistant":
        message = row.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                if isinstance(block.get("id"), str):
                    calls[block["id"]] = block.get("name")
    known = kind == "assistant" or (isinstance(kind, str) and kind in BOOKKEEPING)
    if known and origin_kind(row.get("origin")) not in ("human", "peer"):
        return []
    return [Doubt(f"a row of unknown type {kind!r:.60}")]


def parse_time(value) -> dt.datetime | None:
    if not isinstance(value, str):
        return None
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        when = dt.datetime.fromisoformat(value)
    except ValueError:
        return None
    return when if when.tzinfo else None


def parse_row(line: bytes) -> dict | None:
    try:
        row = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return row if isinstance(row, dict) else None


class Scan:
    """What one pass over one file's rows found."""

    def __init__(self, query: argparse.Namespace, name: str):
        self.query = query
        self.name = name
        self.messages = []  # (time, session, Said, record)
        self.doubts = {}  # reason -> [count, where first seen]
        self.calls = {}
        self.sessions = set()
        self.rows = self.unparsed = self.unknown = 0
        self.from_near_end = self.failed = self.orphaned = False
        self.previous = None  # time of the last row that had one
        self.unplaced = []  # doubts from rows that have no time

    def doubt(self, reason: str, record: str | None = None) -> None:
        where = f"{record} in {self.name}" if record else self.name
        self.doubts.setdefault(reason, [0, where])[0] += 1

    def place(self, upcoming: dt.datetime | None) -> None:
        """Keep the doubts from timeless rows unless both neighbours rule them out."""
        since, until, previous = self.query.since, self.query.until, self.previous
        before = (since and upcoming and upcoming < since - MARGIN
                  and (previous is None or previous < since - MARGIN))
        after = (until and previous and previous > until + MARGIN
                 and (upcoming is None or upcoming > until + MARGIN))
        if not (before or after):
            for reason, record in self.unplaced:
                self.doubt(reason, record)
        self.unplaced = []

    def take(self, line: bytes, offset: int) -> None:
        if not line.strip():
            return
        self.rows += 1
        windowed = self.query.since or self.query.until
        row = parse_row(line)
        if row is None:
            self.unparsed += 1
            self.unplaced.append(("a row couldn't be parsed", f"byte:{offset}"))
            if not windowed:
                self.place(None)
            return
        when = parse_time(row.get("timestamp"))
        if when:
            self.place(when)
            self.previous = when
        session = row.get("sessionId")
        session = session if isinstance(session, str) else None
        self.sessions.add(session)
        record = row.get("uuid")
        record = record if isinstance(record, str) and record else f"byte:{offset}"
        items = classify(row, self.calls)
        self.unknown += any(isinstance(i, Doubt) and i.unknown_kind for i in items)
        if self.query.session and session and session not in self.query.session:
            return
        if when and ((self.query.since and when < self.query.since)
                     or (self.query.until and when > self.query.until)):
            return
        self.orphaned |= has_result_without_call(row, self.calls)
        for item in items:
            reason = item.reason if isinstance(item, Doubt) else None
            if reason is None and WHO[item.kind] not in self.query.who:
                continue
            if reason is None and self.query.session and not session:
                reason = "a message names no session"
            if reason is None and windowed and not when:
                reason = "a message has no readable time"
            if reason is None:
                self.messages.append((when, session, item, record))
            elif windowed and not when:
                self.unplaced.append((reason, record))
            else:
                self.doubt(reason, record)

    def feed(self, handle, offset: int) -> None:
        self.from_near_end = offset > 0
        for line in handle:
            self.take(line, offset)
            offset += len(line)


def find_start(handle, size: int, cutoff: dt.datetime) -> int:
    """Find an offset after which every row that matters to the window lies."""
    span = TAIL_BYTES
    while span < size:
        handle.seek(size - span - 1)
        handle.readline()
        start = handle.tell()
        older = 0
        for line in iter(handle.readline, b""):
            when = parse_time((parse_row(line) or {}).get("timestamp"))
            if when is None:
                continue
            if when >= cutoff:
                break
            older += 1
            if older == TAIL_RUN:
                return start
        span *= 4
    return 0


def read_file(path: str, query: argparse.Namespace) -> Scan:
    name = os.path.basename(path)
    scan = Scan(query, name)
    errors = (OSError, EOFError) + ((zstd.ZstdError,) if zstd else ())
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            raise OSError("not a regular file")  # opening a pipe would hang
        if not path.endswith(".zst"):
            with open(path, "rb") as handle:
                start = 0
                if query.since:
                    size = os.fstat(handle.fileno()).st_size
                    start = find_start(handle, size, query.since - MARGIN)
                handle.seek(start)
                scan.feed(handle, start)
                if start and scan.orphaned:
                    scan = Scan(query, name)  # the call is earlier in the file
                    handle.seek(0)
                    scan.feed(handle, 0)
        elif zstd:
            with zstd.open(path, "rb") as handle:
                scan.feed(handle, 0)
        else:
            scan.failed = True
            scan.doubt("a .zst file can be read only with Python 3.14 or later")
    except errors as error:
        scan.failed = True
        scan.doubt(f"a file couldn't be read to the end ({type(error).__name__})")
    scan.place(None)
    if not scan.rows and not scan.failed:
        scan.doubt("a file holds no rows")
    return scan


def inside(path: str, folders: list[str]) -> bool:
    return any(os.path.commonpath([candidate, folder]) == folder
               for candidate in (os.path.abspath(path), os.path.realpath(path))
               for folder in folders)


def find_files(paths: list[str], leave_out: list[str]):
    """Return the transcripts to read, those left out, and listing problems."""
    folders = [form(f) for f in leave_out for form in (os.path.abspath, os.path.realpath)]
    found, problems = [], []

    def unlisted(error: OSError) -> None:
        if not inside(error.filename, folders):
            problems.append(("a folder couldn't be listed", error.filename))

    for path in paths:
        if not os.path.isdir(path):
            found.append(path)
            continue
        for folder, subfolders, names in os.walk(path, onerror=unlisted):
            subfolders.sort()
            for sub in (os.path.join(folder, s) for s in subfolders):
                if os.path.islink(sub) and not inside(sub, folders):
                    problems.append(("a linked folder wasn't followed", sub))
            found.extend(os.path.join(folder, n) for n in sorted(names)
                         if n.endswith((".jsonl", ".jsonl.zst")))
    unique = list({os.path.realpath(p): p for p in found}.values())
    left_out = [p for p in unique if inside(p, folders)]
    return [p for p in unique if p not in left_out], left_out, problems


def visible(text: str) -> str:
    """Escape anything that could change a terminal or forge a line."""
    shown = []
    for char in text:
        category = unicodedata.category(char)
        if char == "\\":
            shown.append("\\\\")
        elif category[0] != "C" and category not in ("Zl", "Zp"):
            shown.append(char)
        else:
            code = ord(char)
            shown.append(f"\\x{code:02x}" if code <= 0xFF
                         else f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}")
    return "".join(shown)


class Parser(argparse.ArgumentParser):
    def error(self, message: str):
        super().error(visible(message))


def time_argument(value: str) -> dt.datetime:
    when = parse_time(value)
    if when is None:
        raise argparse.ArgumentTypeError(
            f"not an ISO 8601 time with Z or an offset: {value!r}")
    return when


def parse_arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = Parser(
        description="List the messages in Claude Code transcripts and who sent each. "
                    "Transcripts can hold passwords.",
        epilog="Exit codes: 0 found, 2 wrong use, 3 can't tell, 4 nothing found.",
        allow_abbrev=False)
    parser.add_argument("paths", nargs="+", metavar="PATH",
                        help="a .jsonl or .jsonl.zst transcript, or a folder of them")
    parser.add_argument("--since", type=time_argument, help="earliest time, inclusive")
    parser.add_argument("--until", type=time_argument, help="latest time, inclusive")
    parser.add_argument("--session", action="append", help="session id; may be repeated")
    parser.add_argument("--from", dest="who", action="append",
                        choices=("person", "peer", "app", "summary"),
                        help="whose messages; may be repeated (default: person, peer, app)")
    parser.add_argument("--leave-out", action="append", default=[], metavar="FOLDER",
                        help="don't read transcripts under this folder; may be repeated")
    parser.add_argument("--show-text", action="store_true",
                        help="print message text, which can hold passwords")
    query = parser.parse_args(argv)
    query.who = set(query.who or ("person", "peer", "app"))
    if query.since and query.until and query.since > query.until:
        parser.error("--since is later than --until")
    for folder in query.leave_out:
        if not os.path.isdir(folder):
            parser.error(f"--leave-out needs an existing folder: {folder}")
    for path in query.paths:
        try:
            os.stat(path)
        except FileNotFoundError:
            parser.error(f"no such file or folder: {path}")
        except OSError:
            pass  # reading it will fail, and that is "can't tell"
    return query


def run(argv: list[str] | None) -> int:
    query = parse_arguments(argv)
    files, left_out, problems = find_files(query.paths, query.leave_out)
    scans = [read_file(path, query) for path in files]

    doubts = {}
    for reason, path in problems:
        doubts.setdefault(reason, [0, path])[0] += 1
    for scan in scans:
        for reason, (count, where) in scan.doubts.items():
            doubts.setdefault(reason, [0, where])[0] += count
    if not scans:
        doubts["no transcript was read"] = [1, f"{len(left_out)} left out"]
    seen = {s for scan in scans for s in scan.sessions}
    seen.update(scan.name.split(".")[0] for scan in scans)
    for session in query.session or []:
        if session not in seen:
            doubts["no row of a named session was seen"] = [1, session]

    shown = collections.Counter()
    for scan in scans:
        for when, session, item, record in scan.messages:
            shown[item.kind] += 1
            fields = [
                when.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                if when else "?",
                visible(session or "?"), item.kind, str(item.length), visible(record)]
            if query.show_text:
                fields.append(visible(item.text))
            print("\t".join(fields))

    failed = sum(scan.failed for scan in scans)
    print(f"files: {len(scans) - failed} read "
          f"({sum(scan.from_near_end for scan in scans)} from near the end), "
          f"{len(left_out)} left out, {failed} not read in full")
    print(f"rows: {sum(scan.rows for scan in scans)} read, "
          f"{sum(scan.unparsed for scan in scans)} couldn't be parsed, "
          f"{sum(scan.unknown for scan in scans)} of unknown kind")
    kinds = ", ".join(f"{kind} {shown[kind]}" for kind in WHO if shown[kind])
    print(f"shown: {sum(shown.values())}" + (f" ({kinds})" if kinds else ""))
    if doubts:
        print("result: can't tell")
        for reason, (count, where) in doubts.items():
            print(f"why: {count} x {visible(reason)} (first: {visible(where)})")
        return CANT_TELL
    print("result: found" if shown else "result: nothing found")
    return FOUND if shown else NOTHING


def main(argv: list[str] | None = None) -> int:
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure:
        reconfigure(errors="backslashreplace")
    try:
        status = run(argv)
        sys.stdout.flush()
        return status
    except SystemExit as stop:  # argparse: --help or wrong use
        return stop.code
    except Exception as error:  # a failure must never read as an answer
        try:
            print(f"result: can't tell\nwhy: the reader failed ({type(error).__name__})",
                  file=sys.stderr)
        except OSError:
            pass
        return CANT_TELL


if __name__ == "__main__":
    status = main()
    try:
        sys.stdout.flush()
    except OSError:
        os._exit(CANT_TELL)  # the output never arrived
    sys.exit(status)

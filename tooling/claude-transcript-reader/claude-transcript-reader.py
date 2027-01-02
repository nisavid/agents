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
import re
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

# Rows aren't in strict time order, so a time that only bounds something else's
# allows this much beyond it.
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
    "declined": "person",
    "peer": "peer", "agent-task": "peer", "coordinator": "peer",
    "app-task": "app", "app-meta": "app", "app-text": "app",
    "app-turnOrigin": "app",
    "summary": "summary",
}
# The app's own marks on a row show that it sent these, whatever they contain.
APP_MARKED = ("app-task", "app-meta", "app-turnOrigin")

# turnOrigin values that mark a row with no origin as the app's.
APP_TURNS = ("host_synthetic", "auto_continuation")
MESSAGE_BLOCKS = ("text", "image")

# What the app records beside a denied tool call. These values and the wordings
# below were read from Claude Code 2.1.358 and never seen in a real row.
PERSON_DENIAL = "user-rejected"
APP_DENIALS = ("automode-blocked", "automode-parsing-error",
               "automode-unavailable", "permission-rule")
APP_DECISION_SOURCES = ("config", "hook")
# A typed reply follows this on the text's first line. Further down, the words
# are quoted text, such as part of a rejected plan.
TYPED_MARKER = re.compile(".*?user said:", re.IGNORECASE)
NO_REPLY = "STOP what you are doing and wait for the user to tell you how to proceed."
# On a row that doesn't say who denied the call, an error result holding any of
# these may be a person's decline.
DECLINE_MARKERS = (
    "user said:",
    "tool use was rejected",
    "wait for the user to tell you how to proceed",
    "plan that was rejected by the user",
    "The user doesn't want to proceed with this tool use",
    "The user doesn't want to take this action right now",
    "User rejected tool use",
)
# The app's decline wordings as a whole result starts with them. Such a result
# may be a decline even with no error mark.
DECLINE_STARTS = (
    "The user doesn't want to proceed with this tool use",
    "The user doesn't want to take this action right now",
    "The agent proposed a plan that was rejected by the user",
    "Permission for this tool use was denied. The tool use was rejected",
    "User rejected tool use",
)
# Calls a person answers, so that any failure of one may be a decline.
DECLINE_CALLS = ("ExitPlanMode", "AskUserQuestion")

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

# Attachment types that never hold a message. Any other type counts as unknown.
NO_MESSAGE_ATTACHMENTS = frozenset({
    "agent_listing_delta", "auto_mode", "auto_mode_rules", "command_permissions",
    "compact_file_reference", "credential_org", "critical_system_reminder",
    "date", "deferred_tools_delta", "deferred_tools_record", "diagnostics",
    "edited_text_file", "environment", "file", "hook_additional_context",
    "hook_cancelled", "hook_non_blocking_error", "hook_success",
    "hook_system_message", "instructions", "invoked_skills",
    "mcp_instructions_delta", "model", "prompt_snapshot",
    "remote_session_change", "session_context", "silent_turn_reminder",
    "skill_listing", "task_status", "thinking_drop",
})

# A queued entry that is one whole tagged element. A row from another session may
# hold it inside a wrapper.
TAGGED = re.compile(r"<([a-z][a-z0-9_-]*)[\s>].*</\1>", re.DOTALL)

ANSWER_PHRASE = "Your questions have been answered:"
MISSING_CALL = "a result looks like an answer but its call isn't in the file"


class Said(NamedTuple):
    kind: str
    text: str
    length: int


class Doubt(NamedTuple):
    reason: str
    unknown_kind: bool = True


class Entry(NamedTuple):
    """A text put into the message queue and not yet seen to leave it."""
    text: str
    when: dt.datetime | None
    session: str | None
    record: str


class Removal(NamedTuple):
    """An entry taken out of the message queue to be delivered."""
    delivery: str | None  # the id its message arrives under
    when: dt.datetime | None
    session: str | None
    record: str
    entry: Entry | None  # the one it took out, when that is known


def said(kind: str, text: str) -> Said:
    return Said(kind, text, len(text))


def text_parts(content) -> list[str]:
    """The text of a message, block by block."""
    if isinstance(content, str):
        return [content]
    if not isinstance(content, list):
        return []
    return [block["text"] for block in content
            if isinstance(block, dict) and block.get("type") == "text"
            and isinstance(block.get("text"), str)]


def text_of(content) -> str:
    return "\n".join(text_parts(content))


def origin_kind(origin) -> str | None:
    if origin is None:
        return None
    kind = origin.get("kind") if isinstance(origin, dict) else None
    return kind if isinstance(kind, str) else "(unreadable)"


def readable(content) -> bool:
    """Whether every part of a message's content is something the reader knows."""
    if isinstance(content, str):
        return True
    return isinstance(content, list) and bool(content) and all(
        isinstance(block, dict) and block.get("type") in MESSAGE_BLOCKS
        and (block["type"] != "text" or isinstance(block.get("text"), str))
        for block in content)


def classify_sender(origin: str | None, row: dict, content, meta,
                    root: str | None) -> Said | Doubt:
    """Say who sent a message, from what the app recorded beside it."""
    text = text_of(content)
    # The app's own wording names the sender only when it is the whole message.
    single = isinstance(content, str) or (isinstance(content, list) and len(content) == 1)
    if origin == "peer":
        item = said("peer", text)
    elif origin == "coordinator":
        item = said("coordinator", text)
    elif origin == "task-notification":
        item = said("app-task", text)
    elif origin not in (None, "human"):
        return Doubt(f"a message of unknown origin {origin!r:.60}")
    elif meta:
        item = said("app-meta", text)
    elif single and text.strip() in APP_TEXTS:
        item = said("app-text", text)
    elif origin == "human":
        item = said("typed", text)
    elif row.get("turnOrigin") in APP_TURNS:
        item = said("app-turnOrigin", text)
    elif single and text.startswith("<local-command-stdout>"):
        item = said("app-text", text)
    elif (row.get("type") == "user" and row.get("isSidechain") is True
          and isinstance(row.get("agentId"), str) and "brief" in row and "parentUuid" in row
          and row["parentUuid"] in (None, root)):
        item = said("agent-task", text)  # a subagent's opening instructions
    else:
        return Doubt("a message with no recorded origin")
    if item.kind in APP_MARKED or readable(content):
        return item
    return Doubt("a message with content the reader can't read")


def all_unanswered(questions, annotations: dict) -> bool:
    return isinstance(questions, list) and bool(questions) and all(
        isinstance(q, dict) and isinstance(q.get("question"), str)
        and isinstance(annotations.get(q["question"]), dict)
        and annotations[q["question"]].get("unanswered")
        for q in questions)


def card_answer(outcome: dict) -> list[Said | Doubt]:
    """Read the person's part of an answered question card."""
    parts = []
    answers = outcome.get("answers")
    if isinstance(answers, dict):
        for question, answer in answers.items():
            if isinstance(answer, list):
                answer = ", ".join(map(str, answer))
            if answer is not None and answer != "":
                parts.append((question, str(answer)))
    if outcome.get("response"):
        parts.append(("free reply", str(outcome["response"])))
    annotations = outcome.get("annotations")
    annotations = annotations if isinstance(annotations, dict) else {}
    for question, note in annotations.items():
        if isinstance(note, dict) and note.get("notes"):
            parts.append((f"note on {question}", str(note["notes"])))
    if parts:
        shown = "; ".join(f"{label} => {words}" for label, words in parts)
        return [Said("answer", shown, sum(len(words) for _, words in parts))]
    if isinstance(answers, dict) and all_unanswered(outcome.get("questions"), annotations):
        return []
    return [Doubt("a question card result holds no answer", False)]


def call_name(block: dict, calls: dict):
    """The name of the tool whose call a result belongs to, or None."""
    call_id = block.get("tool_use_id")
    return calls.get(call_id) if isinstance(call_id, str) else None


def result_texts(row: dict, block: dict) -> list[str]:
    """A result's text as the model saw it, and as the row recorded it."""
    outcome = row.get("toolUseResult")
    return [text_of(block.get("content")), outcome if isinstance(outcome, str) else ""]


def denied_call(row: dict, block: dict) -> list[Said | Doubt]:
    """Read a result on a row that says what denied the call."""
    kind = row["toolDenialKind"]
    if kind in APP_DENIALS:
        return []
    if kind != PERSON_DENIAL:
        return [Doubt("a tool call was denied for a cause the reader can't tell "
                      f"({kind!r:.60})", False)]
    texts = result_texts(row, block)
    for text in texts:
        if match := TYPED_MARKER.match(text):  # "." stops at the first line's end
            return [said("declined", text[match.end():].strip())]
    found = [said("declined", "")]
    if not any(NO_REPLY in text.partition("\n")[0] for text in texts):
        found.append(Doubt("a declined call has wording the reader doesn't know, "
                           "so a typed reply may be missed", False))
    return found


def looks_declined(row: dict, block: dict, name) -> bool:
    """Whether a person may have refused a call that no denial kind explains."""
    decision = row.get("permissionDecision")
    if (isinstance(decision, dict) and decision.get("decision") == "reject"
            and decision.get("source") not in APP_DECISION_SOURCES):
        return True
    texts = [text.lower() for text in result_texts(row, block)]
    if any(text.startswith(start.lower()) for text in texts for start in DECLINE_STARTS):
        return True
    if not block.get("is_error"):
        return False
    if name is None or name in DECLINE_CALLS:
        return True
    return any(marker.lower() in text for text in texts for marker in DECLINE_MARKERS)


def classify_result(row: dict, block: dict, calls: dict) -> list[Said | Doubt]:
    """A tool result is a message if it answers a question card or is declined."""
    if "toolDenialKind" in row:  # the app's own record decides
        return denied_call(row, block)
    name = call_name(block, calls)
    if looks_declined(row, block, name):
        return [Doubt("a tool call looks declined by a person, "
                      "and words typed then aren't read", False)]
    outcome = row.get("toolUseResult")
    card = isinstance(outcome, dict) and ("questions" in outcome or "answers" in outcome)
    if name is None:
        if card or ANSWER_PHRASE in text_of(block.get("content")):
            return [Doubt(MISSING_CALL, False)]
        return []
    if name != "AskUserQuestion":
        return []
    if not card:
        return [Doubt("a question card ended with no answer record", False)]
    if outcome.get("afkTimeoutMs") is not None:
        return [Doubt("a question card closed by itself, so who chose isn't recorded", False)]
    return card_answer(outcome)


def content_of(row: dict):
    message = row.get("message")
    return message.get("content") if isinstance(message, dict) else None


def result_blocks(content) -> tuple[list, list]:
    """Split a message's content blocks into tool results and the rest."""
    results, rest = [], []
    for block in content if isinstance(content, list) else []:
        is_result = isinstance(block, dict) and block.get("type") == "tool_result"
        (results if is_result else rest).append(block)
    return results, rest


def classify_user(row: dict, calls: dict, root: str | None) -> list[Said | Doubt]:
    content = content_of(row)
    if row.get("isCompactSummary"):
        return [said("summary", text_of(content))]
    origin = origin_kind(row.get("origin"))
    results, rest = result_blocks(content)
    if not results:
        return [classify_sender(origin, row, content, row.get("isMeta"), root)]
    if "toolDenialKind" in row and len(results) > 1:
        # The row's one mark can't say which of the results it is about.
        found = [Doubt("a row records a denied call and holds several results", False)]
    else:
        found = [item for b in results for item in classify_result(row, b, calls)]
    if rest:
        found.append(classify_sender(origin, row, rest, row.get("isMeta"), root))
    elif not found and origin not in (None, "task-notification"):
        found.append(Doubt(f"a tool result that names a sender, {origin!r:.60}"))
    return found


def classify_attachment(row: dict, root: str | None) -> list[Said | Doubt]:
    attachment = row.get("attachment")
    if not isinstance(attachment, dict):
        return [Doubt("an attachment row with no attachment")]
    origin = attachment.get("origin")
    if origin is None:
        origin = row.get("origin")
    kind = attachment.get("type")
    if kind != "queued_command":
        if origin is not None or "prompt" in attachment:
            return [Doubt(f"a message in an attachment of type {kind!r:.60}")]
        if isinstance(kind, str) and kind in NO_MESSAGE_ATTACHMENTS:
            return []
        return [Doubt(f"an attachment of unknown type {kind!r:.60}")]
    origin = origin_kind(origin)
    meta = row.get("isMeta") or attachment.get("isMeta")
    item = classify_sender(origin, row, attachment.get("prompt"), meta, root)
    if isinstance(item, Said) and item.kind == "typed":
        item = item._replace(kind="queued")
    return [item]


def classify(row: dict, calls: dict, root: str | None) -> list[Said | Doubt]:
    """Return the messages and doubts in one row, and note any tool calls."""
    kind = row.get("type")
    if kind == "user":
        return classify_user(row, calls, root)
    if kind == "attachment":
        return classify_attachment(row, root)
    if kind == "system" and row.get("subtype") == "local_command":
        origin = origin_kind(row.get("origin"))
        return [classify_sender(origin, row, row.get("content"), row.get("isMeta"), root)]
    if kind == "assistant":
        content = content_of(row)
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                if isinstance(block.get("id"), str):
                    calls[block["id"]] = block.get("name")
    elif not (isinstance(kind, str) and kind in BOOKKEEPING):
        return [Doubt(f"a row of unknown type {kind!r:.60}")]
    if origin_kind(row.get("origin")) in (None, "task-notification"):
        return []
    return [Doubt(f"a {kind} row that names a sender")]


def queued_command(row: dict) -> dict | None:
    """The attachment of a queued message's row, or None."""
    attachment = row.get("attachment")
    if (row.get("type") == "attachment" and isinstance(attachment, dict)
            and attachment.get("type") == "queued_command"):
        return attachment
    return None


def delivery_of(row: dict) -> str | None:
    """The delivery id of a queued message's attachment row, or None."""
    delivery = (queued_command(row) or {}).get("delivery_id")
    return delivery if isinstance(delivery, str) and delivery else None


def arriving_content(row: dict):
    """The content of a row that can show a queued text arrived, or None."""
    # A compaction summary can quote a message that never arrived.
    if row.get("type") == "user" and not row.get("isCompactSummary"):
        return content_of(row)
    # One with a delivery id accounts for a removal, not for a second entry.
    if not delivery_of(row):
        return (queued_command(row) or {}).get("prompt")
    return None


def parse_time(value) -> dt.datetime | None:
    if not isinstance(value, str):
        return None
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        when = dt.datetime.fromisoformat(value)
        return when.astimezone(dt.timezone.utc) if when.tzinfo else None
    except (ValueError, OverflowError):  # OverflowError: the ends of the calendar
        return None


def margin_after(when: dt.datetime | None) -> dt.datetime | None:
    """The latest time of something written by then, or None if that isn't known."""
    try:
        return when + MARGIN if when else None
    except OverflowError:  # the end of the calendar
        return None


def margin_before(when: dt.datetime | None) -> dt.datetime | None:
    """The earliest time of something noted then, or None if that isn't known."""
    try:
        return when - MARGIN if when else None
    except OverflowError:  # the start of the calendar
        return None


def parse_row(line: bytes) -> dict | None:
    try:
        row = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return row if isinstance(row, dict) else None


# What reading a transcript can raise.
READ_ERRORS = (OSError, EOFError) + ((zstd.ZstdError,) if zstd else ())


def open_transcript(path: str):
    """Open a transcript to read, or return None if this Python can't unpack it."""
    if not stat.S_ISREG(os.stat(path).st_mode):
        raise OSError("not a regular file")  # opening a pipe would hang
    if not path.endswith(".zst"):
        return open(path, "rb")
    return zstd.open(path, "rb") if zstd else None


def find_deliveries(folder: str, ids: set, leave_out: list[str]):
    """Look in a session's subagent transcripts for messages with these ids.

    Returns the rows found, by id; why others may have been missed; and the
    files opened and left out.
    """
    found, opened = {}, []
    if not os.path.isdir(folder):
        return found, "the session's subagent folder is missing", opened, []
    files, left_out, problems = find_files([folder], leave_out)
    unread = bool(problems)
    for path in files:
        if ids <= found.keys():
            break
        try:
            handle = open_transcript(path)
            if handle is None:
                unread = True
                continue
            with handle:
                opened.append(path)
                offset = 0
                for line in handle:
                    if b"delivery_id" in line:
                        row = parse_row(line) or {}
                        if delivery_of(row) in ids:
                            found.setdefault(delivery_of(row), []).append((row, path, offset))
                    offset += len(line)
        except READ_ERRORS:
            unread = True
    problem = ("a subagent file was left out" if left_out
               else "a subagent file couldn't be read" if unread else None)
    return found, problem, opened, left_out


class Scan:
    """What one pass over one file's rows found."""

    def __init__(self, query: argparse.Namespace, path: str, reading: set):
        self.query = query
        self.path = path
        self.name = os.path.basename(path)
        self.reading = reading  # real paths of all the files being read
        self.messages = []  # (time, session, Said, record)
        self.doubts = {}  # reason -> [count, where first seen]
        self.calls = {}
        self.sessions = set()
        self.rows = self.unparsed = self.unknown = 0
        self.failed = False
        self.root = None  # uuid of the first row that says it has no parent
        self.latest = None  # latest time seen
        self.unplaced = []  # doubts from rows that have no time
        self.entries = []  # queued texts not yet seen to leave the queue
        self.first = {}  # queued text -> earliest time queued, None if any is unknown
        self.removals = []
        self.delivered = set()  # delivery ids of this file's queued messages
        self.searched, self.skipped = [], []  # subagent files opened and left out

    def doubt(self, reason: str, record: str | None = None) -> None:
        self.doubt_at(reason, f"{record} in {self.name}" if record else self.name)

    def doubt_at(self, reason: str, where: str) -> None:
        self.doubts.setdefault(reason, [0, where])[0] += 1

    def outside(self, earliest: dt.datetime | None, latest: dt.datetime | None) -> bool:
        """Whether all of a possible time range is outside the window.

        An end of the range that isn't known may be inside it.
        """
        since, until = self.query.since, self.query.until
        return bool((since and latest and latest < since)
                    or (until and earliest and earliest > until))

    def place(self, upcoming: dt.datetime | None) -> None:
        """Keep the doubts from timeless rows unless they were all before the window.

        Such a row was written no later than the next row that is stamped as it
        is written, give or take MARGIN. How early it was written isn't known.
        """
        latest = upcoming and max(upcoming, self.latest or upcoming)
        if not self.outside(None, margin_after(latest)):
            for reason, record in self.unplaced:
                self.doubt(reason, record)
        self.unplaced = []

    def wanted(self, session: str | None, when: dt.datetime | None) -> bool:
        """Whether a row passes the session and time filters."""
        if self.query.session and session and session not in self.query.session:
            return False
        return not self.outside(when, when)

    def follow(self, row: dict, when: dt.datetime | None, session: str | None,
               record: str) -> None:
        """Note an entry into the message queue, or a removal from it."""
        operation, content = row.get("operation"), row.get("content")
        queued_text = text_of(content).strip()
        if operation == "enqueue":
            if content not in (None, "") and not readable(content):
                if self.wanted(session, when):
                    self.doubt("queued content the reader can't read", record)
            elif queued_text:
                self.entries.append(Entry(queued_text, when, session, record))
                first = self.first.get(queued_text, when)
                self.first[queued_text] = min(first, when) if first and when else None
        elif operation == "remove":
            entry = next((e for e in self.entries
                          if e.text == queued_text and e.session == session), None)
            if entry:
                self.entries.remove(entry)
                # Which of equal entries left isn't recorded, so allow for the first.
                entry = entry._replace(when=self.first[entry.text])
            delivery = row.get("deliveryId")
            delivery = delivery if isinstance(delivery, str) and delivery else None
            self.removals.append(Removal(delivery, when, session, record, entry))
        elif not (operation in ("dequeue", "popAll") and content in (None, "")):
            if self.wanted(session, when):
                self.doubt(f"a queue operation the reader can't follow ({operation!r:.60})",
                           record)

    def settle(self, row: dict, session: str | None) -> None:
        """Drop the queued entries that a later message shows to have arrived."""
        content = arriving_content(row) if self.entries else None
        if content is None:
            return
        parts = [part.strip() for part in text_parts(content)]
        same = set()
        for part in parts:  # each block accounts for one entry
            entry = next((e for e in self.entries
                          if e.text == part and e.session == session), None)
            if entry:
                self.entries.remove(entry)
                same.add(part)
        if origin_kind(row.get("origin")) != "peer":
            return
        lines = "\n" + "\n".join(parts) + "\n"
        wrapped = {e.text: e for e in reversed(self.entries)
                   if e.session == session and e.text not in same and f"\n{e.text}\n" in lines
                   and TAGGED.fullmatch(e.text)}
        for entry in wrapped.values():
            self.entries.remove(entry)

    def match_removals(self) -> None:
        """Find the message of each removal, here or in the subagent files."""
        # A removed message dates from about its text's first entry to about its
        # removal. Its attachment can be stamped a little before its entry.
        pending = [r for r in self.removals
                   if r.delivery not in self.delivered and self.wanted(r.session, None)
                   and not self.outside(margin_before(r.entry and r.entry.when),
                                        margin_after(r.when))]
        ids = {r.delivery for r in pending if r.delivery}
        found, problem = {}, None
        if ids:
            real = os.path.realpath(self.path)
            folder = os.path.join(real.removesuffix(".zst").removesuffix(".jsonl"), "subagents")
            found, problem, self.searched, self.skipped = find_deliveries(
                folder, ids, self.query.leave_out)
        for removal in pending:
            if removal.delivery in found:
                continue
            if removal.delivery:
                problem_text = problem or "no file holds its id"
                self.doubt(f"a queued message's delivery wasn't found: {problem_text}",
                           removal.record)
            else:
                self.doubt("a queued message was removed with no delivery id", removal.record)
        for rows in found.values():
            self.take_delivery(rows)

    def take_delivery(self, rows: list) -> None:
        """List a person's message that reached a subagent, from its file."""
        listed = False
        for row, path, offset in rows:
            if os.path.realpath(path) in self.reading:
                continue  # that file's own pass lists and doubts it
            uuid = row.get("uuid")
            record = uuid if isinstance(uuid, str) and uuid else f"byte:{offset}"
            shown = f"{record} in {os.path.basename(path)}"
            session = row.get("sessionId")
            session = session if isinstance(session, str) else None
            when = parse_time(row.get("timestamp"))
            if not self.wanted(session, when):
                continue
            for item in classify_attachment(row, None):
                if isinstance(item, Said) and (listed or WHO[item.kind] != "person"):
                    continue
                listed = listed or isinstance(item, Said)
                if reason := self.weigh(item, session, when, shown):
                    self.doubt_at(reason, shown)

    def weigh(self, item: Said | Doubt, session: str | None,
              when: dt.datetime | None, shown: str) -> str | None:
        """List a message that passes the filters, or say why there is doubt."""
        if isinstance(item, Doubt):
            return item.reason
        if WHO[item.kind] not in self.query.who:
            return None
        if self.query.session and not session:
            return "a message names no session"
        if (self.query.since or self.query.until) and not when:
            return "a message has no readable time"
        self.messages.append((when, session, item, shown))
        return None

    def finish(self) -> None:
        for entry in self.entries:
            # It may be any of the equal texts, from the first one on.
            if (self.wanted(entry.session, None)
                    and not self.outside(self.first[entry.text], entry.when)):
                self.doubt("queued text has no removal and no later message is the same",
                           entry.record)
        self.match_removals()
        self.place(None)

    def take(self, line: bytes, offset: int) -> None:
        if not line.strip():
            return
        self.rows += 1
        row = parse_row(line)
        if row is None:
            self.unparsed += 1
            reason = ("a row couldn't be parsed" if line.endswith(b"\n") else
                      "the last line is cut off; if the session is live, run the reader again")
            self.unplaced.append((reason, f"byte:{offset}"))
            return
        when = parse_time(row.get("timestamp"))
        if when:
            # These two kinds of row carry an earlier time than they are written at.
            if not (queued_command(row) or row.get("isCompactSummary")):
                self.place(when)
            self.latest = max(self.latest or when, when)
        session = row.get("sessionId")
        session = session if isinstance(session, str) else None
        self.sessions.add(session)
        uuid = row.get("uuid")
        uuid = uuid if isinstance(uuid, str) and uuid else None
        record = uuid or f"byte:{offset}"
        if self.root is None and "parentUuid" in row and row["parentUuid"] is None:
            self.root = uuid
        items = classify(row, self.calls, self.root)
        # Rows outside the filters take part in the queue too.
        if row.get("type") == "queue-operation":
            self.follow(row, when, session, record)
        else:
            self.settle(row, session)
        if delivery_of(row):
            self.delivered.add(delivery_of(row))
        self.unknown += any(isinstance(i, Doubt) and i.unknown_kind for i in items)
        if not self.wanted(session, when):
            return
        for item in items:
            shown = uuid or f"{record} in {self.name}"
            if reason := self.weigh(item, session, when, shown):
                if when:
                    self.doubt(reason, record)
                else:
                    self.unplaced.append((reason, record))

    def feed(self, handle) -> None:
        offset = 0
        for line in handle:
            self.take(line, offset)
            offset += len(line)


def read_file(path: str, query: argparse.Namespace, reading: set) -> Scan:
    scan = Scan(query, path, reading)
    try:
        handle = open_transcript(path)
        if handle is None:
            scan.failed = True
            scan.doubt("a .zst file can be read only with Python 3.14 or later")
        else:
            with handle:
                scan.feed(handle)
    except READ_ERRORS as error:
        scan.failed = True
        scan.doubt(f"a file couldn't be read to the end ({type(error).__name__})")
    scan.finish()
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
    reading = {os.path.realpath(path) for path in files}
    scans = [read_file(path, query, reading) for path in files]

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
                when.strftime("%Y-%m-%dT%H:%M:%SZ") if when else "?",
                visible(session or "?"), item.kind, str(item.length), visible(record)]
            if query.show_text:
                fields.append(visible(item.text))
            print("\t".join(fields))

    failed = sum(scan.failed for scan in scans)
    skipped = {os.path.realpath(p) for p in left_out}.union(
        *({os.path.realpath(p) for p in scan.skipped} for scan in scans))
    searched = {os.path.realpath(p) for scan in scans for p in scan.searched}
    print(f"files: {len(scans) - failed} read, {len(skipped)} left out, "
          f"{failed} not read in full")
    if searched:
        print(f"subagent files searched for deliveries: {len(searched)}")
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
    except (OSError, AttributeError):  # AttributeError: started with it closed
        os._exit(CANT_TELL)  # the output never arrived
    sys.exit(status)

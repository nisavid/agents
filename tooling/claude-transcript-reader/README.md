# claude-transcript-reader

Lists the messages in Claude Code session transcripts and says who sent each
one, so that "what was said in this session" is checked the same way every time.
When it can't tell, it says so.

**Transcripts can hold passwords and other secrets.** Without `--show-text`, the
reader prints no message text. With it, whatever was said is printed as it was,
apart from escaping. The reader only reads: it writes no file, opens no network
connection, and runs nothing it reads.

It needs Python 3 and only the standard library, and is tested on 3.11, 3.13,
3.14, and 3.15. Reading `.jsonl.zst` needs Python 3.14 or later; on an older
Python such a file counts as unreadable.

## Run

```bash
python3 tooling/claude-transcript-reader/claude-transcript-reader.py \
  --since 2027-01-01T10:00:00Z --from person path/to/transcripts
```

Each `PATH` is a `.jsonl` or `.jsonl.zst` transcript, or a folder that is
searched for them. Linked folders aren't followed.

| Option | Effect |
|---|---|
| `--since TIME`, `--until TIME` | Keep this time window, both ends included. ISO 8601 with `Z` or an offset. |
| `--session ID` | Keep this session. Repeatable. |
| `--from WHO` | `person`, `peer`, `app`, or `summary`. Repeatable. Default: all but `summary`. |
| `--leave-out FOLDER` | Don't read transcripts under this folder, even through a link. Repeatable. The folder must exist. |
| `--show-text` | Also print each message's text. |

## Output

One line per message, with tabs between the fields:

```text
TIME  SESSION  KIND  LENGTH  RECORD  [TEXT]
```

`TIME` is in UTC. `LENGTH` counts characters, so a message of only images is
listed with length 0. `RECORD` is the row's `uuid`. A row with none shows as
`byte:N in NAME`: its offset in the file, after decompression, and the file's
name without its folder, so files of the same name in different folders stay
ambiguous. Control and other invisible characters from a file are printed as
escapes such as `\x1b`, and a backslash is doubled.

After the messages come totals (files read and left out, rows read, rows that
couldn't be parsed or are of an unknown kind, messages shown) and one of
`result: found`, `result: nothing found`, or `result: can't tell`. Each `why:`
line under the last gives a reason, how often it came up, and where it was first
seen.

## Kinds

| `KIND` | `--from` | What the label rests on |
|---|---|---|
| `typed` | `person` | A `user` row with `origin.kind` `"human"`. |
| `queued` | `person` | A `queued_command` attachment with `origin.kind` `"human"`: typed during a turn. |
| `answer` | `person` | A tool result whose call was `AskUserQuestion`, holding answers, a free reply, or notes. |
| `peer` | `peer` | `origin.kind` `"peer"`: from another session. |
| `agent-task` | `peer` | In a subagent's transcript, the instructions from the agent that started it: a sidechain row with an `agentId` and a `brief` field, and no `origin`. |
| `app-task` | `app` | `origin.kind` `"task-notification"`. |
| `app-meta` | `app` | A row marked `isMeta`. |
| `app-turnOrigin` | `app` | No `origin`, and `turnOrigin` `"host_synthetic"` or `"auto_continuation"`. |
| `app-text` | `app` | A text the app is known to write itself, though it may record it as `"human"`, or a row with no `origin` that begins with `<local-command-stdout>`. |
| `summary` | `summary` | `isCompactSummary`: the summary after a compaction, never a message from anyone. |

For an `answer`, `LENGTH` counts only what the person chose or wrote, while
`TEXT` also shows each question.

**A row the app sent can quote a person.** An `app-turnOrigin` row, like other
`app` rows, may carry words that a person wrote earlier or elsewhere. The label
says who put the row there, not whose words are in it.

A row with no `origin` and none of the marks above stays unknown, including a
slash command (`<command-name>`) and a row whose `turnOrigin` is `"sdk"`.

### A label isn't proof that a person typed

The app records some of its own text as `"human"`. The reader knows these:

- `Something went wrong while you were working. Please continue from where you left off.`
- `[Request interrupted by user]`
- `[Request interrupted by user for tool use]`

**The list may be incomplete**, so another app text would show as `typed`. A
clicked button can also look like a typed message. A person who types one of
these texts shows as `app-text`.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Fine: at least one message matched, and nothing is in doubt. |
| 2 | Wrong use: bad options or times, or a path that doesn't exist. |
| 3 | Can't tell. Messages that were found are still listed. |
| 4 | Problem found: nothing matched, and nothing is in doubt. |

Treat any other code as "can't tell". The reader itself never exits 1, which is
what Python does when a script fails to start properly. `--help` exits 0.

## When it can't tell

Doubts count whatever `--from` asks for, since a row in doubt may be from anyone.

- A row in the window couldn't be parsed, such as a cut-off last line.
- A row in the window is of a kind the reader doesn't know and may hold a
  message: an unlisted row type or attachment type, an attachment with an
  `origin` or `prompt`, an unknown `origin.kind`, a `user` message or queued
  command with no `origin` and no mark above, or content the reader can't read
  on a row the app didn't mark as its own.
- A row that normally names no sender names one.
- A tool call looks declined by a person (see below).
- A result looks like an answer but its call isn't in the file, or a question
  card has no answer record, closed by itself after a timeout, or holds no answer
  without marking every question unanswered.
- Text was queued and the file records no delivery or removal for it, or a queue
  operation is unknown.
- A file or folder couldn't be read in full, a file held no rows, or no
  transcript was read at all.
- A `--session` was never seen in any row or file name.
- A message under a time window has no readable time, or under `--session` names
  no session.

The row types and attachment types known to hold no delivered message are
`BOOKKEEPING` and `NO_MESSAGE_ATTACHMENTS` in the script.

### Declined permission prompts

A person can type a reply while declining a tool call, and it is stored with that
call's result. **The reader doesn't read it; it answers "can't tell".** A result
counts as declined when the row records a rejection that wasn't decided by
configuration or a hook, carries a `toolDenialKind` that isn't one of the app's
own, or is an error that begins with the app's rejection wording. None of this
has been confirmed against a real record of a person declining, so a decline
recorded some other way would be missed.

### Queued text

A queue entry has no id, so the reader counts entries in and out. If entries are
left at the end of a file, it can't always tell which texts they are, so it
reports one doubt for each entry left.

### Subagent transcripts

The opening instructions show as `agent-task`. Later messages from other agents
record senders the reader doesn't know, so these transcripts usually come out as
"can't tell".

## Time windows

With `--since`, a plain file is read from near its end. Rows are not strictly in
time order: a queued message carries the time it was queued, which can be hours
before the rows around it. The reader therefore starts only after finding 50
timestamped rows in a row that are each more than five minutes older than
`--since`, and **assumes that no row before such a run is inside the window**. A
longer stretch of late or copied rows than that would break the assumption.
Without such a run, or when a result in the window belongs to an earlier call,
it reads the whole file. A near-end read still counts the queue from the start of
the file. Compressed files are always read whole.

A row without a readable time counts unless its neighbours put it outside the
window: the row after it, and the latest time before it. **One case is still
dropped:** a bad row that is the first in the window and is followed directly by
a late-stamped row looks like it came before the window.

## What it doesn't see

- The words typed while declining a permission prompt (see above).
- A queued message that was removed before delivery.
- Agents' own messages and tool calls. There is no filter for them yet.
- Rows that a resumed or forked session copied into another file are listed once
  per file.

The record formats are Claude Code's own and change between versions. A new row
type makes the answer "can't tell" until the reader learns it.

## Test

```bash
python3 -m unittest discover -s tooling/claude-transcript-reader/tests
```

All test data is made up.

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

**The reader can open files you didn't name.** To find where a queued message
went, it may read the session's subagent transcripts, in `SESSION_ID/subagents/`
beside `SESSION_ID.jsonl`, and list a person's message from them (see
[Queued messages](#queued-messages)). `--leave-out` applies to them too.

| Option | Effect |
|---|---|
| `--since TIME`, `--until TIME` | Keep this time window, both ends included. ISO 8601 with `Z` or an offset. |
| `--session ID` | Keep this session. Repeatable. |
| `--from WHO` | `person`, `peer`, `app`, or `summary`. Repeatable. Default: all but `summary`. |
| `--leave-out FOLDER` | Don't read transcripts under this folder, even through a link or while looking for a queued message. Repeatable. The folder must exist. |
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

After the messages come totals (files read and left out, subagent files searched
for queued messages if any were, rows read, rows that couldn't be parsed or are
of an unknown kind, messages shown) and one of
`result: found`, `result: nothing found`, or `result: can't tell`. Each `why:`
line under the last gives a reason, how often it came up, and where it was first
seen.

## Kinds

| `KIND` | `--from` | What the label rests on |
|---|---|---|
| `typed` | `person` | A `user` row with `origin.kind` `"human"`. |
| `queued` | `person` | A `queued_command` attachment with `origin.kind` `"human"`: typed during a turn. It may come from a subagent transcript the message was delivered to. |
| `answer` | `person` | A tool result whose call was `AskUserQuestion`, holding answers, a free reply, or notes. |
| `declined` | `person` | A tool result on a row with `toolDenialKind` `"user-rejected"`: a person declined the call. |
| `peer` | `peer` | `origin.kind` `"peer"`: from another session. |
| `agent-task` | `peer` | In a subagent's transcript, the instructions from the agent that started it: a sidechain `user` row with an `agentId`, a `brief` field, no `origin`, and a `parentUuid` that is null or names the file's first row without a parent. |
| `coordinator` | `peer` | `origin.kind` `"coordinator"`: in a subagent's transcript, a message from the agent that started it. |
| `app-task` | `app` | `origin.kind` `"task-notification"`. |
| `app-meta` | `app` | A row marked `isMeta`. |
| `app-turnOrigin` | `app` | No `origin`, and `turnOrigin` `"host_synthetic"` or `"auto_continuation"`. |
| `app-text` | `app` | A whole message, in one block, that the app is known to write itself, though it may record it as `"human"`, or that has no `origin` and begins with `<local-command-stdout>`. |
| `summary` | `summary` | `isCompactSummary`: the summary after a compaction, never a message from anyone. |

For an `answer`, `LENGTH` counts only what the person chose or wrote, while
`TEXT` also shows each question. For a `declined`, `LENGTH` and `TEXT` hold only
what was typed, and a decline with nothing typed is listed with length 0.

A `system` row with subtype `local_command` is read like a message: its command
output is `app-text`, and the command itself is "can't tell".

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

- A row that may be in the window couldn't be parsed (see
  [Time windows](#time-windows)). For a cut-off last line the `why:` line says so:
  if the session is live, run the reader again.
- A row in the window is of a kind the reader doesn't know and may hold a
  message: an unlisted row type or attachment type, an attachment with an
  `origin` or `prompt`, an unknown `origin.kind`, a `user` message or queued
  command with no `origin` and no mark above, or content the reader can't read
  on a row the app didn't mark as its own.
- A row that normally names no sender names one.
- A tool call was denied, or may have been, and the record doesn't settle it (see
  below).
- A result looks like an answer but its call isn't in the file, or a question
  card has no answer record, closed by itself after a timeout, or holds no answer
  without marking every question unanswered.
- A queued message's delivery can't be found, queued text has no removal and no
  later message is the same, or there is a queue operation the reader can't
  follow (see below).
- A file or folder couldn't be read in full, a file held no rows, or no
  transcript was read at all.
- A `--session` was never seen in any row or file name.
- A message under a time window has no readable time, or under `--session` names
  no session.

The row types and attachment types known to hold no delivered message are
`BOOKKEEPING` and `NO_MESSAGE_ATTACHMENTS` in the script.

### Declined tool calls

A person can type a reply while declining a tool call. The app stores it in that
call's result and records what denied the call in the row's `toolDenialKind`.
**The values and wordings below were seen only in the installed program, Claude
Code 2.1.358, never in a real row.** Check them against one when it turns up.

| `toolDenialKind` | Reading |
|---|---|
| `user-rejected` | A person. Listed as `declined`. The typed reply is what follows `user said:`, in any letter case, when that is on the first line of the result's text. With neither that nor `STOP what you are doing and wait for the user to tell you how to proceed.` on the first line, it is also "can't tell". |
| `automode-blocked`, `automode-parsing-error`, `automode-unavailable`, `permission-rule` | Not a person. Nothing is listed or doubted. |
| anything else, including `cancelled` and `interrupted` | Can't tell. |

When the field is present it alone decides. It belongs to the whole row, so a
row that has it and holds more than one tool result is "can't tell", and nothing
is listed from those results. When the field is absent, as in older versions,
the reader says "can't tell" if:

- the row records a rejection that wasn't decided by configuration or a hook;
- the result is an error and its call is `ExitPlanMode` or `AskUserQuestion`, or
  its call isn't in the file;
- the result, error or not, starts with one of the app's decline sentences
  (`DECLINE_STARTS` in the script), in any letter case; or
- the result is an error that contains `user said:`, `tool use was rejected`,
  `wait for the user to tell you how to proceed`, `plan that was rejected by the
  user`, or one of the app's rejection sentences (`DECLINE_MARKERS` in the
  script), in any letter case.

A decline recorded some other way would be missed.

### Queued messages

A message typed or sent during a turn is queued first, as a `queue-operation`
row. The reader follows both the entries and the removals.

**A removal** (`remove`) is matched to its message by id: the row's `deliveryId`
is the `delivery_id` of a `queued_command` attachment, whose `origin` says who
sent it. The reader looks in the same file, then in the session's subagent
transcripts, which it opens only if something is still unmatched.

- Found: nothing is in doubt on this account. A person's message that reached a
  subagent is listed from that file, with the file's name in `RECORD`. A message
  from anyone else that reached a subagent isn't listed unless that file is
  among those being read.
- Not found, no `deliveryId`, or a subagent folder or file that is missing,
  unreadable, or left out: "can't tell", and the `why:` line says which.

Neither the removal's `reason` nor the wording of the text is trusted.

Any queue operation other than `enqueue` and `remove` is "can't tell", unless it
is a `dequeue` or `popAll` with no content.

**An entry with text and no removal** (`enqueue`) counts as delivered only if a
later message of the same session in the same file has that text as the whole of
a text block. One
exception: a `peer` message may wrap an entry that is one whole tagged
element, on lines of its own. A compaction summary doesn't count, and neither
does an attachment that has a `delivery_id`, since it belongs to a removal. One
message accounts for one entry. Otherwise the answer is "can't tell".

**An entry without text that was never delivered can't be seen at all.**

### Subagent transcripts

The opening instructions show as `agent-task` and later messages from the
starting agent as `coordinator`. A message with `origin.kind` `"unclassified"`
stays "can't tell": it can retell the main session, and so may hold a person's
words.

## Time windows

Every file is read from the start, whatever the window. Rows are not strictly in
time order, so each message is kept or left out by its own time.

**That time depends on how the message arrived:**

- Delivered during a turn (`queued`): the time it was **queued**, which can be
  hours before the agent got it and before the rows around it.
- Held for the next turn: it arrives as a `user` row, such as `typed`, with the
  time it was **delivered**. This was seen for app notifications held a few
  seconds, not yet for a person's message that had to wait.

So when a window ends between queueing and delivery, a message delivered during
the turn is listed, but one held for the next turn is left out with nothing in
doubt. Its "nothing found" doesn't mean nobody had typed by then. A window that
starts between the two works the other way round. To cover what was typed up to
some moment, end the window after the agent could have received it.

A doubt is dropped only when everything it could be about is outside the window:

- A removed message that wasn't found may date from five minutes before the
  earliest entry with that text, or from any time if it has no known entry, up to
  five minutes after its removal.
- A row with no readable time, or that can't be parsed, has no earliest time, so
  `--until` never rules it out. Its latest is five minutes after the later of the
  latest time before it and the next row with a time. Queued commands and
  compaction summaries don't count as that next row, since they carry earlier
  times. With no such row after it, it has no latest time either.
- A queued text with no removal and no later message the same may date from the
  earliest entry with that text up to the time of the entry left over.
- Other doubts use the time of their row.

## What it doesn't see

- A decline recorded in a way described nowhere above.
- A queued entry without text that was never delivered.
- The words of a queued entry that the reader can't tie to a message, which it
  reports as "can't tell".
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

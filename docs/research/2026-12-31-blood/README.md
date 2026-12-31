# Blood evaluation, 2026-12-31

The evidence behind the research ticket "what Blood is and whether it is ready for
agent-written code" (issue 190). The verdict is in that ticket's resolution comment, not
here.

| File | What it is |
|---|---|
| `stage-a-report.md` | Reading only: the public record against 17 questions, with sources. Gives no verdict. |
| `stage-b-facts.md` | Facts for assessing the v0.0.28 toolchain as a third-party component, read before anything was fetched. |
| `evaluation/counting.md` | Build-and-fix rounds, tokens, time and cost for the three test programs, and the compiler messages that did not help. |
| `evaluation/injection.md` | The planted mistake in program 3, in Blood and in Python. |

The test was one sealed container run. A model given only Blood's public documentation
wrote three small programs: a pure function with tests (p1), a command-line tool that
reads input, reports errors and emits JSON (p2), and a decision program built to take a
planted hidden effect (p3). Its one tool ran the compiler through a wrapper script, which
the evaluation files mention.

## What the test left out

- Blood's own first example and a sample of its tests were never run.
- The combined disk use of the image, base layers, archive and unpacked tree was to be
  checked before unpacking, with a stop above 3 GiB. That check was skipped.
- Two of the three programs were rerun after our own setup mistakes.

## Where stage B corrects stage A

Section 13 of `stage-b-facts.md` lists the corrections. In short: 14 of the published
advisories are high severity, not 13; and although issue 2551 is still open, the project's
release job shows that Debian 12's `clang-16` and `lld-16` packages bring what linking
needs. Stage A read only part of the third-party notices; stage B searched the whole file.

## What was removed for publication

Lines about the machine we ran on, internal roles, and the address of the project's build
runner quoted from its public log. Paths to working files that are not published were
replaced by a plain description. No finding was changed. Some cited `outputs/`, `diffs/`
and run files are not published.

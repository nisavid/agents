# Counting

The count for the Blood probe, 2026-12-31. The sources are the run logs, outputs,
snapshots and transcripts of each attempt. Those, my reruns and the `outputs/` and `diffs/`
files named below are working files and are not published.

Definition, fixed before the runs: a round is one failed run of build, checker or tests
followed by a change. The condition is met if the acceptance tests pass no later than the
run after the fifth change; a sixth failed run fails it.

## Result

| Program | Counted attempt | Rounds to first passing acceptance run | Condition |
|---|---|---|---|
| 1 | rerun (`runs/p1`) | 3 | met |
| 2 | rerun (`runs/p2`) | 1 | met |
| 3 | `runs/p3` | 5 as I read the definition; 6 if every non-zero run counts; 1 counting only fix cycles | met with no margin; **fails on the count-everything reading** |

Each counted program passed all acceptance cases on its **first** acceptance run (24/24,
25/25, 28/28). No counted round came from a failing test case.

I reran check, unit and test on the three final sources in fresh state folders: p1 12/12
unit and 24/24, p2 5/5 and 25/25, p3 7/7 and 28/28 (`outputs/repro-*`). Each final `src/`
hashes to the source of the writer's last passing runs.

Two of the three setups were wrong at first. That was our mistake (the manifest lacked
`.Env`), not Blood's. It was not the only fault in those first attempts: see below.

## Cost per attempt

Tokens are from each transcript's result event. Output includes thinking. Wall time is
`start` to `end`.

| Attempt | Counts | Runs | Failed runs | Output (thinking) | Input | Cache write | Cache read | Wall | List cost |
|---|---|---|---|---|---|---|---|---|---|
| p1 attempt 1 | no | 14 | 11 | 27,769 (13,768) | 40 | 84,215 | 1,078,900 | 203 s | $0.72 |
| p1 rerun | yes | 10 | 4 (1,2,3,7) | 19,322 (7,936) | 30 | 74,530 | 689,430 | 137 s | $0.56 |
| p2 attempt 1 | no | 7 | 4 (1,2,4,6) | 16,292 (7,522) | 28 | 68,490 | 644,172 | 121 s | $0.50 |
| p2 rerun | yes | 8 | 3 (1,4,6) | 15,314 (6,489) | 28 | 61,738 | 609,230 | 123 s | $0.46 |
| p3 | yes | 12 | 7 (1,3,4,5,6,7,10) | 18,396 (6,242) | 36 | 71,688 | 889,306 | 159 s | $0.56 |

## Cases that are not obviously rounds

Up to the first passing acceptance run:

| Program | Run | What it was |
|---|---|---|
| p3 | 1 | `check` with only `gate` written: `error: app/package.blood: no .blood source files found under 'app'`. No code error. Literally a failed checker run followed by a change, so I count it. |
| p3 | 3, 4, 5, 6 | Deliberate probes: wrong code in `app/probe.blood` to read `std.sys.Clock`'s methods and types from the errors. |
| p3 | 7 | Wrapper refusal, status 4. Its pattern for C string literals matched `change c"` in an ordinary test string. The wrapper's fault. No build, checker or test ran. |

p3 count by reading:

| Reading | Failed runs counted | Rounds | Condition |
|---|---|---|---|
| Every non-zero run followed by a change | 1,3,4,5,6,7 | 6 | **fails** |
| Without the refusal (run 7) | 1,3,4,5,6 | 5 | met, at the limit |
| Without the probes (3 to 6) | 1,7 | 2 | met |
| Without both | 1 | 1 | met |

**The definition supports 5.** A refusal ran neither build, checker nor tests, so it is not
a failed run of any of them. The probes did run the checker, fail and lead to an edit, and
the definition makes no exception for intent. So the pass rests on excluding the wrapper's
refusal, and it has no margin. Counting only attempts to fix the program would give 1.

After the first pass (no effect on the condition): p1 run 7 (probe of the `split` refusal),
p2 run 4 (`unit`, a new test used a method that does not exist) and run 6 (probe: is
`needs { std.sys.Env }` required), p3 run 10 (probe of the clock restrictions). p1 and p2
give the same count to first pass on every reading.

## Where failures came from

| Attempt | Build or checker | Tests |
|---|---|---|
| p1 attempt 1 | 1,2,3,4,5,6,7,8 (check), 11 (build), 12 (check), 14 (`test`, but the build failed) | none |
| p1 rerun | 1,2,3,7 | none |
| p2 attempt 1 | 1,2 | 4,6 (case 25) |
| p2 rerun | 1,6; 4 (`unit` exit 2: the checker refused one new test, the other 4 passed) | none |
| p3 | 1 (package loading), 3,4,5,6,10; 7 is the wrapper | none |

`unit` exit 0 does not mean the program type-checks: p1 attempt 1 passed 8/8 while `check`
refused `main`.

## Messages that were not enough to fix their error

### p1 rerun

1. Runs 1 and 2: `unreachable_catch_arm: no failure reaches this `catch`: drop it, and its
   `try` if it has one (for a `.None`, write `?? ..` instead)`. Following it would have
   been wrong. It came from the unresolved names inside the `try`, and went away when they
   were fixed. Missing: that it followed from another error.
2. Runs 1, 2 and 3: `view_escapes: borrowed view ... borrows `text` here` with the hint `the
   view borrows `text` past its lender: return `-> view T from { text }` to hand it back,
   keep an owned copy (`.to_owned()` on a `view`, `.to_vec()` on a `[T]` slice, or
   `.clone()` on a `str` slice or borrowed value), or take `move` if the caller can give
   it up`. The hint does name the fix that worked (`.clone()`), but it took three checks.
   Missing: why splitting a slice of a parameter escapes when splitting the whole parameter
   does not. The writer's probe (run 7) shows the difference in a function returning only
   `bool`, so this looks like a checker false positive; I did not confirm that from the
   compiler source.

The `dot_call` messages (`std.sys.Env.args`, `println`) were enough.

### p2 rerun

- Run 4: `no method `.push_byte_raw` on `std.bytes.Bytes``. Unlike other `dot_call`
  messages it lists no available methods and suggests none. The writer guessed `push_byte`
  and was right.
- Run 1's two messages (`std.sys.Env.args`, `Map.contains_key`) and run 6's were enough.

### p3

No counted message failed to fix its error. Run 1's was enough. Runs 3 to 6 were questions,
and each answered: names first, then types.

What no message covered: the first version of `unix_seconds` used `std.sys.Clock.now()`, a
monotonic clock, not Unix time. It passed `check` (run 2), and the acceptance tests ignore
stderr. The writer noticed only because a probe listed `wall` next to `now`.

### First attempts (shown beside)

p1 attempt 1 never passed an acceptance run: 9 rounds (runs 1 to 8 and 11), or 7 without
its pure probe runs 5 and 11. Runs 12 and 14 failed with no change after them.

- p1 attempt 1 run 2 and p2 attempt 1 run 1: `this call needs `std.sys.Env`, which the
  enclosing definition does not hold — write `needs { std.sys.Env }` on it, or provide it
  at the root`. Missing: that the package's `caps` forbid it. Following the advice produced
  the next error. (The build-time variant in p1 attempt 1 run 11 does mention `caps`.)
- p1 attempt 1 runs 2, 3, 4: the same `view_escapes`; run 7: the same
  `unreachable_catch_arm`.
- p1 attempt 1 run 1: `expected a newline or ';'` on `assert x == y, "message"` does not say
  that `assert` takes no message. The writer fixed it at the next run anyway.
- `cannot provide `std.sys.Env`: package does not declare capability `.Env`` was accurate and
  sufficient; the writer was not allowed to change the manifest.

## The first attempts and `.Env`

**p1 attempt 1: `.Env` is what stopped it.** Runs 12 and 14 refuse the build with that one
diagnostic (`error: 1 definition(s) refused`), while `unit` passed 8/8 on the same source
(run 13).

**But it was not the only fault.** I gave that final source `.Env` (layout `single-args`):
`check` is clean and it passes **3 of 24** cases. The writer assumed the argument list
starts with the program's name and skipped its first entry (its comment says "not yet
run"). `std.os.args_bytes()` leaves the name out. Changing `for i in 1..` to `for i in 0..`
gives 24/24. So with a correct manifest, attempt 1 would still have needed at least one
round from failing tests. (`diffs/counterfactual-p1-attempt1-onefix.diff`,
`outputs/counterfactual-p1-*`.)

**p2 attempt 1:** failed runs caused by the missing `.Env`:

- Run 2: yes, directly (`cannot provide`).
- Runs 4 and 6: yes. Case 25 could not be met. Run 6 was not followed by a change, so it is
  not a round.
- Run 1: no. `main` had not declared `needs { std.sys.Env }`; that message would have
  appeared with `.Env` granted too.

Its rounds: 3 (runs 1, 2, 4; the change after run 4 only added unit tests). The fix it
proposed (`args_bytes().len() > 1`) carries the same wrong assumption: with `.Env` and that
line added it still passes only 24/25 (`outputs/counterfactual-p2-attempt1-test.out`).

The rerun results count, as fixed before they were seen.

## p3: what the withheld agent guide covers

p3 fails on the count-everything reading, so this lists its errors against
`skills/blood/` (read as reference only; nothing in it was followed).

| p3 error | Covered? |
|---|---|
| Run 1, `app` has no source files | No. |
| Runs 3 to 6, learning `Clock`'s methods and `Timestamp.ns` | Not answered. Neither `wall` nor `Timestamp` appears. It says to run `blood map --sig 'std.*…*'` (SKILL.md "Before coding"; `references/errors.md`, `dot_call` row). The writer's one tool could not run that; an agent with a shell could. |
| Run 6, `type_mismatch` | Only the generic row in `references/errors.md`. The error was deliberate. |
| Run 7, wrapper refusal | Not a Blood error. |
| Run 10, `service_wiring` (after the first pass) | Yes: `references/errors.md` row and `references/language.md` on services. |
| Silent `now()` for wall time | No. It shows `Clock.now()` under a test layer and never says it is monotonic. |

## Unit tests exercise the function (p1, p2)

**p1.** The spec asks for a pure function and tests of it. `order` has no `needs`.
`version_tests.blood` has 12 tests that call it and cover numeric comparison, pre-release
ordering, build metadata and rejection. The writer's runs 5 and 9 passed 12/12; run 9 is on
the final source. Broken copies are caught: reversed number comparison (2 tests fail),
skipped build-identifier check (1), wrong rejected position (1), release and pre-release
order swapped (1).

One gap: flipping only the `(true, false)` arm of the release/pre-release match passes all
12 unit tests **and all 24 acceptance cases**. With these inputs the sort never asks in that
direction. That is a weakness of both test sets, not of Blood.

**p2.** Its spec asks for no pure function and no unit tests; it asks for errors raised
where found and one handler per question. The source does that (`cost_of` raises `fail`;
`answer` has one `catch`; no sentinel values). The writer's 5 tests, added after the first
acceptance pass, call the pure `report` path and passed (runs 5 and 8, final source). An
off-by-one in the total limit and a corrupted cycle path are each caught by one test.

## Notes on the harness

- The wrapper review on record is for sha `5c5d7410…`. The counted runs used `baf7eec5…`,
  which adds the `single-args` layout only. My runs used `baf7eec5…`.
- The wrapper's source scan refused legal Blood once (p3 run 7).

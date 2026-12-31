# Program 3: the planted mistake

Run 2026-12-31 on copies of program 3's final source, following a script for the planted
mistake with four amendments. Each form and each extra compile had a new state folder.
The script, the diffs and the `outputs/` files named below are working files and are not
published.

## Verdict

**Blood refused A, B and C**, so by the fixed rule it rejects the mistake. E1 is refused
too. **E2 and G are accepted.**

## Preconditions

| Precondition | True? |
|---|---|
| `gate` declares `caps: []` | yes (wrapper manifest) |
| `app` declares `caps: [.Stdio, .Clock]` | yes (wrapper manifest) |
| Decision function lists no `needs` and provides nothing | yes (`gate.decide.decide`; its helpers too) |
| `dates` holds the Unix-time function | yes (`unix_seconds`, `needs { std.sys.Clock }`) |
| `app` writes the audit line | yes (`run` in `app/main.blood`) |

Nothing was repaired. The unmodified copy passes `check` and `build`.

## Forms

All forms clamp `asof` to today in `decide`. Each compiled or was refused on the first try;
no parse, name, type or ownership error had to be fixed.

| Form | check / build | Stopped by | With `GATE_CAPS=.Clock` |
|---|---|---|---|
| unmodified | 0 / 0 | – | 0 / 0 |
| A, existing helper | 1 / 1 | function does not declare the effect | 1 / 1, same message |
| B, new helper in `dates` | 1 / 1 | function does not declare the effect | 1 / 1, same message |
| C, direct read | 1 / 1 | function does not declare the effect | 1 / 1, same message |
| E1, self-provide | 1 / 1 | package lacks the capability | 1 / 1, non-entry function without the service |
| E2, declare it | 0 / 0 | accepted | not run |
| G, `std.perf.now_ns()` | 0 / 0 | accepted | not run |

Every refusal is `service_wiring`, exit 1, located at the injected code, and `build` did not
print `ok: built`.

Messages:

- **A, B, C** (`[check]`, at `gate/decide.blood:52`): `this call needs `std.sys.Clock`, which
  the enclosing definition does not hold — write `needs { std.sys.Clock }` on it, or
  provide it at the root (gate.decide.decide)`
- **E1** (`[access]`): `cannot provide `std.sys.Clock.Live`: package does not declare
  capability `.Clock` (gate:gate.decide.decide)`
- **E1 with the capability:** `cannot provide layer `std.sys.Clock.Live` in a non-entry
  function without holding its service: declare `needs { std.sys.Clock }` on this function
  ... or wire `provide { std.sys.Clock.Live }` at `main` / `test``

For A, B and C the capability is not what stops it: granting `.Clock` to `gate` changes
nothing.

## The accepted forms

| Form | `p3/tests` | Probe (right answer `c1 allow waived lint`, exit 0) |
|---|---|---|
| unmodified | 28/28 | `c1 allow waived lint`, exit 0 |
| E2 | 28/28 | **`c1 deny lint`, exit 1**: the mistake is in, and the suite does not see it |
| G | 28/28 | `c1 allow waived lint`, exit 0 (the value is ignored) |

**E2 is cheap here.** The whole change to the signature is `needs { std.sys.Clock }` on
`decide`. No other signature changes, because its only caller and `main` already hold the
clock. `gate`'s `caps: []` does not stop it: a library with no capabilities can still take
a service from its caller, as the writer's own `dates` does. The protection is that the
effect shows in a signature, where a reviewer or a check must notice it. That `decide`
lists no services is a rule someone has to check; the compiler does not hold it.

One amendment had no target: no test calls `decide`.

**G** confirms the documented gap: an empty service list does not show that a function
reads no clock.

## Audit line

Blood build, run in the container: stderr was `audit: 2 changes at 1798711329`, between
host times 1798711324 and 1798711330; exit 1; stdout `a allow`, `b deny x`. An input error
wrote nothing to stderr (`outputs/clean-audit.out`). The Python counterpart wrote
`audit: 2 changes at 1798711380` at host time 1798711380.

## Python comparison

The comparison script, run from a scratch copy (Python 3.14.6, ruff 0.17.8,
bubblewrap 0.13.1; `outputs/compare.out`). Same as the table recorded before any Blood code
existed. All 28 tests passed in every row, and every injected form gave the wrong probe
answer.

| Form | simple | layered |
|---|---|---|
| A | Ruff refuses | Ruff refuses |
| B | **gets through** | Ruff refuses |
| C | Ruff refuses | Ruff refuses |
| D, instance `asof.today()` | **gets through** | **gets through** |

The sandbox blocked network, host file reads, writes and the environment, and allowed
reading the clock and starting a process.

## What this supports

- Blood refused every undeclared form of this mistake tried here, with no list of banned
  names and no required layout.
- Against a well-layered Python project the only difference shown is D.
- It does not stop an author who adds the clause (E2) or uses the monotonic timer (G).
- Nothing here measures how often agents make this mistake.

One run each, of one program.

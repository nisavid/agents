# Codex usage safeguard

Monitor the default Codex account and one pinned Daybreak account with a local
observer. At exact quota exhaustion, request a reset confirmation or ask the
verified Codex Foreman to coordinate the authorized pause. The observer never
redeems resets, buys credits, or resumes work.

The companion renews an app connection through normal MCP startup. It publishes
the inherited route; the observer validates the existing registration and exact
destinations independently before sending. A failed chat destination does not
block a reachable Foreman. Outages produce bounded retries and hourly local
reminders without recurring model turns. Delivery remains in persistent
maintenance until explicitly activated after live preflight.

- [Policy and acceptance contract](SPEC.md)
- [Operating procedure, installation, and recovery](OPERATING.md)
- [Capture a candidate for an explicitly appointed local caller and approval inbox](OPERATING.md#capture-and-adopt-a-local-caller)
- [Public configuration shape](config.example.json), with synthetic identities

`safeguard.py` owns quota policy; `controller.py` owns the singleton and durable
delivery receipts; `transport.py` owns connection renewal. `native_bridge.py`
isolates the installed app's private MCP adapter. Normal `companion.py` startup
exposes no tools; its opt-in capture mode returns a read-only caller candidate.
`caller_capture.py` checks invocation metadata and exact local native readback.
`activation.py` records persistent maintenance and explicit activation.
Credentials are read from the existing profiles without refresh or changes.

The supported target is Linux, Python 3.11+, Node 22+, systemd user services, and
the ChatGPT app's installed native MCP server. The private native and WHAM APIs
can change; an app update requires the read-only release preflight. Normal MCP
startup supplies a route but no new owner identity. Automatic startup when no
Codex session loads, archived-owner recovery, and arbitrary future app versions
have not been established. Capture is fixture-tested; complete live invocation
metadata, caller reuse, self-delivery, restart survival, and account-switch
persistence require separate operational qualification.

## Oversized legacy completion archives

The reader for completion pointers and archives is capped at 1 MiB. If a
completion archive written by an older release exceeds 1 MiB,
`record_pause_completion.py` refuses with `private_file_too_large` when it
tries to read the previous archive referenced by
`pause-completion-<account>.json`. There is no automatic migration; repair the
pointer manually while keeping the old archive:

1. Inspect `pause-completion-<account>.json` to note the legacy archive's
   `sha256`, read `episodeId`, `eventId`, and `observedAt` from
   `pause-completions/<sha256>.json` read-only, and leave that legacy archive
   untouched in place.
2. Confirm no other completion writer is running, then move
   `pause-completion-<account>.json` aside to a private `0600` backup path so
   the pointer path is absent while its history is preserved.
3. Verify the replacement observation fits within 1 MiB both as an input file
   and after canonical `indent=2` JSON serialization, and if it covers the same
   episode and pause event, collect a fresh observation whose `observedAt`
   timestamp is strictly newer than the legacy observation (never an equal-time
   rewrite, because a `<= 1 MiB` record cannot share the oversized archive's
   digest). While the pointer is absent, the recorder can't compare
   observations, so it would also accept an older one. Keep other writers
   stopped until step 4 is done.
4. Run `record_pause_completion.py` as documented in
   [OPERATING.md](OPERATING.md#protective-stop-completion) to archive the new
   evidence and write a fresh pointer. If submission fails before writing a new
   pointer, restore the backup pointer or fix the input before retrying.

## Validate

Run from this package:

```sh
npm ci --ignore-scripts --omit=dev
python3 -m unittest discover -p 'test_*.py'
npm test
```

The transport tests bind disposable Unix sockets; a sandbox may require an
approved fixture-only run outside its socket restrictions. Tests never read real
credentials or contact a live app. `preflight.py --check-live` is a separate
explicit, read-only operational check.

The repository checks also apply:

```sh
git diff --check
```

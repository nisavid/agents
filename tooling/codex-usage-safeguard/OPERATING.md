# Operate the quota safeguard

Keep one observer, the existing private state, and the verified Codex Foreman as
the sole pause coordinator. Use this procedure for a release handoff, connection
incident, pending reset, or uncertain delivery. [SPEC.md](SPEC.md) owns the policy.

## Configure and preflight

Copy the shape of `config.example.json` into the existing private installation
config. Preserve its accounts, native owner registration, parent/Foreman IDs,
policy and shared singleton lock. Supply `stateDir`, `nodeBinary`, and the
installed app's `nativeBridgeScript`. Main ignores profile overrides and reads
the default `.codex/auth.json`. Pin Daybreak email, ID, and auth file explicitly.
The example's registration values are placeholders and cannot be used live.

The config must be a user-owned file with mode `0600`, and state a user-owned
directory with mode `0700`. State must live outside the release directory.
`sharedLock` names the existing predecessor singleton lock; it must already exist
and differ from the current state's `observer.lock`. Preserve both lock inodes.
Do not create a second state directory to get around a running watcher.

The config stores the originating caller's thread, turn, and host, separately
from the recipient IDs. The adapter forwards this caller context to the app;
there is no separate service-identity registration operation in this package.
These values must come from genuine app tool-call context with operator
authorization. MCP initialize does not supply fresh caller identity. Do not
infer or manufacture an identity from thread listings, copy another owner's
context, scrape a pipe from logs, or resume an owner into another app-server.

From a reviewed staged release, run:

```sh
python3 preflight.py --config "$private_config" --state-dir "$existing_state"
python3 preflight.py --config "$private_config" --state-dir "$existing_state" --check-live
```

The live check requires a genuinely inherited `CODEX_APP_TOOLS_PIPE_PATH`. It
reads both configured accounts and verifies exact Foreman and parent routes;
it sends nothing and redeems nothing. Capture its output privately. A successful
read is evidence only for that app generation and registration, not proof that
a later pause will be acknowledged.

## Capture and adopt a local caller

Use this procedure when an explicitly appointed local control chat needs genuine
caller capture or when the operator chooses to replace an inaccessible caller.
Read it at the reviewed source revision and retain that revision with the private
evidence. [SPEC.md, Local caller and approval inbox](SPEC.md#local-caller-and-approval-inbox)
defines the candidate and its evidence. Source tests qualify synthetic boundaries;
live enrollment, installation, inbox transfer, and activation need their own
explicit operational scope.

1. Obtain authority for the reviewed installation, temporary MCP exposure, local
   chat creation, and bounded initial capture turn. Keep the current account and
   exact Foreman unless the approved scope expressly changes them. Complete
   source review and package/repository checks before installation. Creating a
   chat, selecting a title, or reading history does not establish caller context.
2. Create the approved ordinary local chat through the native app. Retain its
   actual final creation result privately as a user-owned `0600` JSON file. Its
   direct `threadId` and `hostId: "local"` fields constrain enrollment. A queued
   `clientThreadId` is insufficient; wait for the final result. Keep the complete
   receipt bytes unchanged after capture. The receipt is a constraint against
   enrolling another chat, not an authenticated substitute for the invocation.
3. Configure a temporary MCP entry to run the reviewed package directly in capture
   mode. Supply the private receipt and reviewed adapter paths:

   ```sh
   python3 companion.py --capture-receipt "$private_creation_receipt" \
     --node-binary "$reviewed_node_binary" --native-bridge-script "$native_adapter"
   ```

   This is the MCP server command, not a shell capture invocation. Forward only
   the genuinely inherited `CODEX_APP_TOOLS_PIPE_PATH` and, when supplied by the
   runtime, `CODEX_APP_TOOLS_CALLER_HOST_ID`. Preserve the normal companion entry
   and unrelated MCP settings. Capture mode requires no production configuration
   or state and publishes no route. A configured or copied host/socket value is
   not runtime provenance. Absence of the host variable qualifies local only
   with all independent checks defined in the specification.
4. Have the approved initial turn in that exact chat explicitly invoke
   `capture_native_context` with `{}`. The tool must receive its thread, turn, and
   model/native tool-call ID in actual runtime metadata. It uses the inherited
   native route for one bounded read of that chat and checks returned ID, Codex
   kind, and local host. If it returns `unsupported_capture`, retain the bounded
   reason and stop before adoption. Missing tool-call metadata is a supported
   refusal; request IDs, shell variables, and transcripts cannot repair it.
   Malformed MCP frames produce an unsupported-capture parse error.
5. Retain the returned `candidateJson` string as exact UTF-8 bytes without adding
   a newline, together with the returned lowercase hexadecimal SHA-256. Recompute
   that digest independently. Verify the recorded receipt digest against the
   retained file, the runtime metadata sources, explicit or default-derived host
   provenance, and exact local native readback. A mismatch rejects the candidate.
   Remove only the temporary MCP entry within the approved cleanup scope. This
   step ends with a reviewable candidate and evidence; it changes no stored caller,
   inbox, activation, route registry, receipt, or quota policy.
6. Before adoption, obtain explicit decisions appointing the captured chat as
   native caller and as approval/status inbox. Those are separate responsibilities;
   the Foreman remains the pause coordinator. Authorize the minimal context
   handoff to the new inbox and exact Foreman. Refresh current episodes and
   receipts. Retain submitted, `attempting`, and `outcome_unknown` receipts with
   their original targets; uncertain outcomes require reconciliation rather than
   retry. Define whether known-unsent active events may transfer. Once delivery is
   active, the next qualifying poll sends them; a decision not to transfer is kept
   only by leaving delivery in maintenance, which withholds every other delivery
   too. Preserve the previous inbox as history, without fallback delivery or
   archived-event backfill.
7. Qualify the captured context through the current inherited app route and read
   both exact proposed recipients. A read proves access in that app generation.
   If delivery proof is required, separately authorize one harmless, uniquely
   marked message to each recipient and verify readback. Qualify saved-caller use
   after the originating turn and after an approved app restart before claiming
   persistence. An actual account switch requires its own approved test and
   observations; synthetic account-environment changes do not establish it.
   Self-delivery remains unqualified until observed. A real pause or reset is
   never a qualification test.
8. Adopt only within the controlled release handoff below, preserving both locks
   and all current ledgers. Caller changes invalidate caller-bound routes, and
   configuration changes invalidate activation. Start the normal companion to
   renew the inherited route. Obtain fresh activation approval and strict live
   preflight of both recipients before enabling delivery. Observe quota and
   delivery health separately. Compatible rollback retains current ledgers;
   restoring an inaccessible historical caller is not a verified recovery.

Fixture qualification runs through `test_runtime.py` at the companion process/MCP
boundary. It exercises discovery, capture success/refusal, metadata conflicts,
exact receipt bytes, inherited-route and local-readback requirements, stable output
across fixture process restarts and changed account environment, and production
file preservation. No live capture, new chat, self-send, restart, account switch,
installation, or adoption is established by that suite. Future capture consumers
load this procedure before execution, retain its reviewed revision, and compare
their actual result to its completion criteria.

## Controlled release handoff

1. Complete local tests, independent review, source publication approval, and
   immutable agents commit/archive checksum selection. Preview the dotfiles
   adapter and selected targets. Prepare the new release and its locked Node
   dependencies before changing the live launcher. Publication and production
   installation require their own explicit approvals.
2. Capture the current unit, code selection, config and state evidence privately.
   Record open episode IDs, identity generations, reset keys, approval references,
   and delivery receipts. Backups are evidence; never restore them over later
   actions. Run the new release's read-only preflight with the actual config and
   state. Resolve failures before stopping the existing observer.
3. Before an intentional stop or withheld activation on a maintenance-aware
   release, persist the hold using the command below. For the **first upgrade
   from an older release that ignores activation.json**, explicitly stop and
   disable the same unit during the approved deployment, recording its previous
   enablement. Otherwise the old controller could restart at boot while the
   upgrade is incomplete. After the approved handoff starts, stop the existing
   `codex-usage-safeguard.service`. Confirm it stopped. Materialize only the reviewed
   launcher, immutable release and unit selection; retain the same unit identity,
   private config, state paths and both locks. Install locked dependencies if they
   were not already staged. Do not enable a parallel watcher.
4. Register the companion through the normal supported Codex MCP configuration:

   ```toml
   [mcp_servers.codex_quota_connection]
   command = "codex-quota-safeguard"
   args = ["companion"]
   env_vars = ["CODEX_APP_TOOLS_PIPE_PATH"]
   ```

   Use the installed launcher's absolute path if the app's PATH does not contain
   it. Preserve all unrelated MCP settings. The app must load the new normal MCP
   entry; its startup publishes the route. A launch from a CLI without the app
   route is a no-op. Do not embed a socket path or caller identity in this block.
5. Reload systemd and start the same unit in maintenance. Restore previous
   enablement only within the approved deployment. Quota observation should be
   fresh, with delivery held. After reviewing current episodes and obtaining the
   explicit activation decision, run the activation command below; it repeats
   exact live preflight and the running observer notices the transition.
   Inspect `codex-quota-safeguard status`
   and the journal. Require fresh samples for both accounts and transport health
   `healthy=true` with exact destination checks. Compare the preserved episode,
   reset and delivery fields; expect fresh observations, not identical whole-file
   hashes after polling. Submitted or uncertain deliveries must not reappear as
   new sends. No live reset or pause is a test.
6. If checks fail, persist maintenance, stop the new unit and restore the previously verified **code
   selection and unit**, retaining current state. Roll back only to code that
   understands this state schema and enforces activation.json. An older release
   that ignores maintenance cannot be restarted as a safe rollback; keep its
   unit disabled until a separately approved compatible recovery. Restart the previous observer and verify its
   genuine route and health. Never rewind receipts, approvals or reset keys.

The dotfiles adapter materializes files but does not enable/start services,
reload systemd, install Node dependencies, or change MCP configuration. Disabling
its selection does not stop an already installed observer.

## Connection and delivery incidents

`transport/foreman/accepted.json` and `transport/parent/accepted.json` retain
independently verified routes; the old shared accepted record is a read-only
fallback. The companion registry coalesces duplicate generations and retains at
most 16. Each destination checks liveness every 60 seconds, tries at most two
candidates per poll and backs off locally up to five minutes. RPC timeout is five
seconds; quota reads begin concurrently. Observation-failure fallback uses the
connections checked in that poll. Unavailable recipients are checked again in
later polls. While reads keep failing, a later poll retries only an unsent pause
that meets the [failed-read rule](SPEC.md#delivery-after-a-failed-read); every
other unsent event waits for a successful exhausted reading. These are
best-effort safeguards, not a hard spending cap or an app-boot guarantee.

The controller can send through a verified Foreman connection even when the
parent is unreadable. An unavailable recipient remains unsent without an
`attempting` or uncertain receipt. A real send with unknown outcome retains its
original reconciliation requirement, even if another destination later works.
`status` reports persistent delivery mode, observation freshness and per-recipient
availability separately. After a failed read, `fallbackDelivery: submitted` means the
pause was sent to the Foreman, not that work stopped; on `unconfirmed`, do not assume
the Foreman has it. An absent value, in active delivery or in maintenance, does not
show that the Foreman has the pause: it may be unsent or have an uncertain receipt.
Check the Foreman's receipt in `status`, at
`episodes.<account>.deliveries.foreman_pause_required.foreman`. If
`foreman_pause_required` is listed without a `foreman` receipt, the pause is unsent.
See [SPEC.md](SPEC.md#delivery-after-a-failed-read). A healthy systemd process alone
is not acceptance.

Failed checks keep bounded `lastFailures` in each recipient's health: category,
stage, numeric RPC code and recipient role when available. Raw error text and
credentials are excluded. A socket access denial does not establish invalid
caller authorization. Use the supported approval flow for a bounded diagnostic;
never substitute caller metadata or discover an alternative socket.

The aggregate `transport/health.json` keeps one incident while either destination
is unavailable. It attempts one local desktop notification initially and at most
once per hour thereafter, including across process/host restarts. Each attempt's
intent and timestamp are durable before `notify-send`; failed and uncertain
attempts wait the same hour. Legacy notices use their incident start as the old
attempt time. `submitted` means command success, not user acknowledgment. Both
verified destinations close the incident. These reminders create no model turns
or pause/reset requests. Inspect status and the journal if desktop notifications
are unavailable.

If opening the app and loading a Codex session supplies a valid route, renewal
is automatic for the existing registration. If caller authorization is rejected,
stop at that boundary. Use [Capture and adopt a local caller](#capture-and-adopt-a-local-caller)
when the operator authorizes that recovery direction. A candidate is not a
persistent grant, and creating or reading a task alone does not establish caller
context. The current sending method requires an explicit recipient thread ID;
successful sending does not imply automatic discovery of the current dot.
Normal companion startup supplies a connection route, not that recipient.
Until a supported account-to-destination mapping is verified, preserve the
explicitly approved destination. Repeat exact Foreman/parent preflight before
the controlled restart. Do not relax peer checks or invent caller metadata.

An account switch can leave a cloud owner inaccessible with an app diagnostic
such as `thread placement belongs to a different actor`. A fresh socket cannot
repair that actor boundary. Stop retrying that owner during maintenance and
identify a supported context-refresh path under the intended account/owner;
never copy this repair task's context into the config. Approval to
repair the service is not approval to transfer owner authorization or change the
notification parent. Resolve those decisions separately, preserve the ledger and
both locks, then verify the exact owner/Foreman/parent route before restarting.

Ordinary new sends require a successful exhausted core-window reading from the
current observer poll. Retained `lastSample`, activation preflight, and earlier
successful polls cannot supply that evidence after a failed read. The only exception,
the separately approved observation-failure fallback, is defined in
[Delivery after a failed read](SPEC.md#delivery-after-a-failed-read). Submitted and
uncertain receipts retain their no-replay rules.

A Daybreak no-reset pause is conditional on Daybreak still being the default
main account. Dispatch checks that identity before each unsent recipient. A
verified mismatch durably invalidates the stale event while preserving existing
receipts. It is never replayed after switching back; a later fresh policy
condition can create a distinct event. Missing identity evidence blocks dispatch.
An uncertain combined pause/confirmation receipt also remains uncertain for
the confirmation; connection recovery does not generate a second request.

For `attempting` or `outcome_unknown` delivery, read the exact destination thread
and search for that episode/event marker. Reconcile the receipt from actual
thread evidence before any explicit resend decision. A reconnect is never resend
permission. Parent submission is not a second Foreman or proof of a stopped root.

## Hold or activate delivery

Use the selected release's helper, the existing private config and state, and a
reference to the verified operator decision. A typed reference is audit evidence,
not consent by itself. These commands do not change enablement or service state.

```sh
python3 activation.py --config "$private_config" --state-dir "$existing_state" \
  --mode maintenance --reference "$verified_maintenance_decision"
python3 activation.py --config "$private_config" --state-dir "$existing_state" \
  --mode active --reference "$verified_activation_decision"
```

Persist maintenance **before** stopping the service or staging an upgrade. The
controller checks it each poll and serializes each new intent/send/receipt with
maintenance decisions. Delivery stops at once, because every send re-checks the
record; native connection stops from the next poll. The maintenance command waits
for an already-started send to finish; inspect its receipt before claiming a stop.
A newer maintenance decision supersedes an older activation still running
preflight. Keep both locks and all account/approval/delivery state. Observe the recorded
maintenance mode before proceeding with a handoff.

Activation writes maintenance first, then performs fresh read-only account and
exact-destination preflight, then binds the approved activation to this private
configuration. A failed check leaves maintenance intact. Inspect existing
pending episodes and uncertain receipts before activation; do not rewind or
replay them. A current observer reading with restored or unknown core allowance
blocks new sends from an old pending episode while preserving its receipts and
any separate hold. A successful preflight does not replace the next observer
poll's evidence. The preflight's reading is not recorded, so if the first quota read
after activation fails, a pause from before may still be sent. Configuration edits
require a new activation decision/preflight.
A route renewal alone never clears maintenance. This helper does not release
Foreman holds or redeem quota resets.

Changing the pinned Daybreak account is not supported yet. The old account's
`daybreak.json` stays in place, so every Daybreak reading of the new account ID is
rejected with `state_account_mismatch` and raises no pause. If the new account is
also main's account, main's successful readings are not checked either. If `status`
shows that reason, treat the account as unprotected: record maintenance, restore the
pin whose account ID matches `accountId` in `daybreak.json`, and restart the observer.
Delivery then needs a new activation. Do not delete or move the ledger; it holds
receipts.

Changing only the pinned email counts as a pin change too, while an episode opened
under the earlier email is active. Successful readings go on using that episode, but a
failed read ignores Daybreak's ledger, so no pause is raised or sent from it then. The
episode cannot be released under the new email, and `status` does not show
`state_account_mismatch`. Restore the earlier email in the same way, together with an
auth file that signs in with it. If that sign-in no longer exists, do not restore the
email: every Daybreak read would fail with `identity_mismatch`, and delivery could not
be activated. Keep the new email and treat the account as unprotected.

## Confirm a reset and release a hold

The standing monitor request is not per-use reset confirmation. Ask once in the
parent for one reset for the exact account and episode after refreshing applicable
availability. Return; the local observer tracks the wait without model polling.
Main uses the native `consume_usage_reset` tool with its tool-level confirmation
only after fresh exact-zero and app/default identity checks. Native allowance
thresholds alone may be weaker than this safeguard's exact-zero rule.

For the separately pinned Daybreak profile, verify the actual human reply and
episode first, then use the foreground helper from the reviewed package:

```sh
python3 reset_once.py --config "$private_config" --state-dir "$existing_state" \
  --account daybreak --episode "$episode" \
  --confirmation-reference "$verified_human_reply" --execute
```

An `attempting` or `outcome_unknown` saved reset is marked
`reconciliation_required` on a later invocation. That invocation performs no
consume request and preserves the exact saved request, credit, key and approval.
Determine the actual provider outcome before any separately authorized retry;
restored quota or a missing credit is not a reason to bypass eligibility checks.
Known `reset`, `already_redeemed`, `no_credit`, and `nothing_to_reset` results
are terminal for the saved logical attempt. Later helper invocations return the
saved result without a new request; an unrecognized saved status blocks execution.

The reference is an audit pointer; typing an arbitrary string does not establish
consent. The caller must verify the reply and honor any execution approval gate.
The helper rechecks exact identity, zero, applicable availability and credit
eligibility, and saves the same redemption idempotency key before POST. An
uncertain attempt requires investigation; never choose another key or credit as
a retry. This command is not part of the observer and must never be scheduled.

After verified restored allowance and explicit release of any pause hold, record
the exact release evidence with `request_rearm.py --state-dir ... --account ...
--episode ... --evidence-reference ... --hold-released`. This only records a
request for the observer to verify. It does not resume threads or redeem a reset.

## Lessons and evidence limits

The installed app accepted an existing genuine caller registration after one
real restart in a temporary, read-only companion experiment. Several normal MCP
copies inherited the new socket, and exact Foreman reads succeeded. Startup had
no new thread/turn metadata. Separate CLI app-server instances exposed different
loaded-thread state and could not substitute for the running app connection.
The temporary registration was removed and the original config restored after
the experiment. The production module is tested with fixtures; deployment must
establish its own current-app evidence.

Raw WHAM usage exposes core windows, applicable resets and credit balance that a
summary CLI may omit. Inventory count, chatpass allowance and native account IDs
that are null are not substitutes for that evidence. Keep API assumptions in the
small adapters and fail visibly when they no longer hold. Account-wide debit
estimates include other concurrent activity and can undercount when grants mask
consumption; the configured $8 threshold leaves headroom, not a guarantee.

## Protective-stop completion

After a pause request, collect the actual root roster, each root's stopped state,
its owned workers or processes, and held continuation wakes. Record coverage
limits and evidence references. A submitted message proves delivery only;
missing return messages require supported readback or an explicit unknown.
Retain verified human approval with its source, target, and scope. Distinguish
an instruction refusal from an actual tool denial and escalate either unresolved
stop through the existing parent route without bypassing a denial.

Use the maintained producer from this package after collecting those observations:

```sh
python3 record_pause_completion.py --config "$private_config" \
  --state-dir "$existing_state" --account main --record "$private_observations"
```

The private input has exactly these fields (identifiers and evidence below are
synthetic; read the current identifiers from private state before invoking):

```json
{
  "schemaVersion": 1,
  "episodeId": "current-episode",
  "eventId": "current-episode:foreman_pause_required",
  "accountId": "current-account",
  "identityGeneration": "current-main-generation",
  "foremanThreadId": "configured-foreman",
  "observedAt": 1791240000,
  "inventory": {"complete": true, "evidenceReferences": ["private-roster-observation"]},
  "roots": [{
    "threadId": "observed-root",
    "status": "stopped",
    "workersComplete": true,
    "workers": [{"id": "owned-worker-or-process", "status": "stopped"}],
    "continuationHeld": true,
    "failureKind": null,
    "evidenceReferences": ["private-root-worker-and-wake-observations"]
  }]
}
```

Use `--account daybreak` with its pinned account ID and `identityGeneration: null`.
Root and worker states are `stopped`, `blocked`, `unknown`, or `running`.
`failureKind` is null, `instruction_refusal`, `tool_denial`, or `unknown`; blocked
roots require a non-null kind. Stopped roots require complete worker coverage,
all workers stopped, held continuation wakes, and a null failure kind. An empty
root roster can establish a stop only with a complete, evidenced inventory.
Incomplete inventories stay unknown or partial. Mixed root states stay partial;
uniform blocked roots stay blocked; running or unknown roots never count as
stopped. Evidence references must be nonempty; their contents and authority must
be verified by the caller. This file interface does not authenticate its writer
as Foreman or attest product state.

The producer validates private ownership and modes, current account, main
selection generation, active episode, latest valid pause event, and configured
Foreman. It retains observations in `pause-completions/<sha256>.json` and updates
`pause-completion-main.json` or `pause-completion-daybreak.json` separately from
policy and delivery receipts. Older observations cannot replace newer ones for
the same episode and event. At an equal timestamp, only a retry with the identical
currently selected record digest is accepted. A conflicting tie is rejected and
leaves the pointer, archives, and receipts intact. Inspect the producer's exit
status: the retained record does not prove that a rejected submission was accepted.
Use the actual observation time; do not alter it to bypass a rejection.

The producer and consumers compare `observedAt` directly with the active episode's
`openedAt`, with no tolerance: an earlier time is rejected on submission and reads
as unconfirmed if already retained. Equal or later times satisfy this lower bound,
subject to the other checks. It is not an expiry interval or proof of observation
after the current pause request; collect the evidence after that request as above.

The observer's one-pass run and `status.py` revalidate
that record and expose `protectiveStop` independently of delivery health. Invalid,
missing, or stale records report unconfirmed. A restart performs no completion
message replay, release, reset, or automatic resume.

Read this procedure at the reviewed source revision before producing a record.
Preserve that revision with the observation evidence. Qualification uses the CLI
and observer boundaries in `test_pause_completion.py`, with disposable state.
Installing this producer or writing live completion evidence remains a separate
approved rollout; source tests do not establish either.

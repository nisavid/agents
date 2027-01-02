# Repository instructions

## Agent skills

### Issue tracker

Issues, PRDs, and Wayfinder maps are tracked in GitHub Issues for
`nisavid/agents`. See `docs/agents/issue-tracker.md`.

An issue's Linear status is part of the work. Update it in the same step when you mark an issue ready, start, stop, hand over, open a pull request, mark one ready for review, turn one back to draft, merge or close one, or finish, and when you find the issue blocked. `docs/agents/issue-tracker.md` says which status to set and how.

The Hindsight PRD (`tooling/hindsight/docs/PRD.md`) stays its committed work
contract. Publish it to the tracker only when the operator explicitly
authorizes that publication.

### Triage labels

Use the canonical `needs-triage`, `needs-info`, `ready-for-agent`,
`ready-for-human`, and `wontfix` labels. See
`docs/agents/triage-labels.md`.

### Domain docs

This repository uses the single-context layout: a root `GLOSSARY.md` and
system-wide ADRs under `docs/adr/`, created when domain modeling first needs
them. Neither exists yet. The Hindsight glossary lives at
`tooling/hindsight/lib/hindsight_memory_control_plane/CONTEXT.md`, which serves
as that context's domain glossary. See
`docs/agents/domain.md`.

## Ownership boundary

Rolecasting, Tricritical, Versionkeeping, Mergecraft, Artifact Customs, Task
Witness, and Tidesmith live in
[`nisavid/provingkit`](https://github.com/nisavid/provingkit). Do not add or
restore their source here; change them in Provingkit.
Check new paths against this boundary.

`tooling/` owns the personal tools that remain here, each with its own
documentation. `.scratch/` holds unrelated experiments and is not a supported
package surface.

## Git and validation

Use Conventional Commits for commits and pull request titles; Cocogitto
enforces them through the `commit-msg` and `pre-push` hooks that
`cog install-hook --all` installs. Every change requires `git diff --check`.

Before publication, also run the checks documented by any touched tool under
`tooling/`.

## Cross-Harness Work

A concern is cross-harness when it spans more than one agent harness: a rule,
skill, tool binding, or shared behavior, and anything built to implement or
enforce one, such as a hook. Work on it covers every harness it reaches across
spec, architecture, design, implementation, tests, review, deployment, and
regression coverage. A change that starts in one harness's part settles what it
means for the others before it ships.

Keep one source for what the harnesses share, and let their parts differ only
where the harnesses differ. Test each part in its own harness, and against the
same cases wherever parts share a contract. Evidence from one harness does not
stand in for another.

Have an agent in each harness the change reaches review it; a review in one
harness does not stand in for a review in another. The applicable review policy
still decides how deep each review goes and when it ends.

When a harness is deferred or unsupported, state which and why in the spec and
pull request, track what remains, and never claim coverage for an omitted
harness.

## Operating Policy

- This repository uses agentic engineering and operations. Agents should perform assigned tasks autonomously until they reach a boundary that requires stakeholder policy or an unavailable control surface.
- The user reserves authority over project initiatives and over initiation or continuation of work sessions. Within an active user-directed session, agents should drive execution, review loops, commits, publication steps, and cleanup unless escalation is required.
- Escalate when a decision or action impacts stakeholder concerns and the stakeholder's policy is unknown or uncertain.
- Escalate when an action must be taken but the agent lacks an autonomous control surface for it.
- When escalating a decision and a set of plausible, distinct choices is known, use a multiple-choice input tool if one is available in the interactive context. Include a way for the human operator to provide custom input.
- When escalating an action with a known prescribed path, present the steps clearly for the human operator to perform. Prefer fewer steps; present commands in easily copyable blocks, and prefer a single one-line command when practical.
- For every escalation, make the return contract clear: state exactly what result, confirmation, artifact, or output is needed to hand control back to the agent, and make it easy to validate.
- Prefer verified repository facts over guesses or aspirational guidance.
- When adding new agent-facing instructions, ask whether the information is durable, non-obvious, and useful before scouting a task.
- Remove guidance that becomes redundant with ordinary file discovery.

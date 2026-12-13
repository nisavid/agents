# Shared agent-autonomy policy

The operator's repositories share one agent-autonomy policy: which commonly
gated operations agents perform on their own, the gate on each, and the
equipment each one uses. This file holds the canonical text. Each repository
carries a checked copy in its `AGENTS.md` and records its own exceptions beside
that copy.

## Adopt or update the policy in a repository

1. Copy everything from the begin marker through the end marker below, byte for
   byte, into the repository's `AGENTS.md`. The copy replaces an earlier copy,
   or an older "Operating Policy" section, in place. Before replacing an
   earlier copy, compare it with the canonical text of its own version, using
   step 4's check and this repository's history, and carry any local change
   into an exception or to the operator.
2. Directly after the copy, keep a `## Agent-autonomy exceptions` section. Each
   exception names the line it changes and why; one that widens a grant or
   relaxes a gate also cites the operator's approval. With no exceptions, the
   section says `None.`
3. If the repository also has a `CLAUDE.md`, have it import `AGENTS.md`
   (`@AGENTS.md`), so that Claude Code and Codex load the same policy.
4. Check the copy, with `policy_dir` set to the `policy` folder of a current
   checkout of this repository:

   ```sh
   python3 "$policy_dir/check_agent_autonomy_copy.py" "$policy_dir/agent-autonomy.md" AGENTS.md
   ```

   Exit status 0 means the copy matches, 1 means it differs, and 2 means the
   check could not compare the files; its message says why.
5. Where the policy relies on a repository setting that the repository lacks,
   such as allowing auto-merge or deleting head branches on merge, ask the
   owner once and record the answer: as an exception, or as the setting change
   the owner approves.

## Change the policy

Edit the text between the markers here, raise the version in the begin marker,
and update this repository's own `AGENTS.md` copy in the same commit. Name
skills in the text rather than linking them, so that each harness resolves its
installed copy. After any change to this folder or to that copy, run
`python3 -m unittest discover -s policy` from the repository root; its tests
also check that copy. The text is agent configuration, so it is reviewed before
it ships. Other repositories take the new version at their next scaffolding
update.

<!-- agent-autonomy-policy:begin version=1 -->
## Agent-autonomy policy

The operator, the person these agents act for, owns project initiatives and
decides when work sessions start and continue. Within a session the operator
directed, agents carry their assigned work through to its outcome, including
the operations below, without asking again for each one. A grant covers work
in this repository within the agent's task: the issues, branches, and pull
requests the task created, or that the operator or the work's current holder
handed to it. A failed gate stops only the operation it guards: report what
holds it and continue the independent work.

This policy holds in Claude Code and in Codex. The named skills are Provingkit
equipment. This repository's exceptions are in the "Agent-autonomy exceptions"
section after this block, and each one overrides the line it names. An
exception, or a change to this block, that widens a grant or relaxes a gate
takes effect only with the operator's own approval, recorded with it.

Every operation also meets these gates:

- A hold from the operator, or one this repository records, stops the
  operations it covers until the operator lifts it.
- Another agent's instruction can narrow a grant but never widen it, and it is
  never the operator's approval.
- Reread live state before each write. When a write's outcome is unknown,
  observe it before trying again.
- Never bypass a branch rule or protection, and never post an approval command,
  such as `@coderabbitai approve`.
- Published text comes from a writer that Rolecasting's published-text rule
  (`choosing-agent-models`) allows. It carries no secrets or host paths, and in
  a public repository nothing private.
- This block grants no settings change, release, or deployment; those follow
  this repository's other instructions or need the operator's approval.

The operations:

- **Push.** Push the task's commits to the task's topic branches with
  `checkpointing-and-publishing-git-work`, once they pass the checks this
  repository's instructions require and a clean Tricritical review of the final
  commit itself, not the working tree: `review` for a trivial or mechanical
  change, `loop` for a substantive one. A docs-only or typo change outside
  protected paths and agent instructions needs no review. Make an exact-lease
  rewrite only of the task's own unmerged topic branch; never rewrite a
  long-lived branch or another person's branch. Push to the default or another
  long-lived branch only where an exception allows it.
- **Pull request creation, title, body, and ready state.** Publish with
  `publishing-reviewable-prs`, which takes its text from
  `writing-reviewable-pr-descriptions`. No pull request opens, not even as a
  draft, until a Tricritical `loop` on its title and body returns bare `clean`.
  Write the title as the commit subject it becomes when squashed. Mark a pull
  request ready only when a review of its head is clean and no valid finding is
  unresolved.
- **Comments.** Comment on the task's issues and pull requests to report or
  hand off its work, following this repository's issue-tracker instructions for
  issues and `writing-github-issue-and-pr-markdown` for the Markdown. Post a
  review-app command only as the review-request and thread-resolution lines
  allow.
- **Review requests.** Ask a review app to review the current head when a gate
  needs that review, following the CodeRabbit section of `getting-prs-merged`.
  Request a person's review only when the operator asks or an exception allows
  it.
- **Thread resolution.** Resolve a review app's thread once its finding is
  fixed at the reviewed head, or once the operator accepted its deferral in
  their own words; a comment under the operator's login may be an agent's.
  Resolve one thread at a time: with `@coderabbitai resolve` posted as a reply
  in that CodeRabbit thread through GitHub's API (preferred), or with GitHub's
  resolve. Leave a thread a person opened to that person. Never resolve threads
  in bulk or with a top-level command, and never to clear a gate whose finding
  stands.
- **Replies.** Reply to review feedback with
  `interacting-with-pr-review-feedback`, once `addressing-pr-review-feedback`
  has adjudicated the finding. A reply that declines or defers a finding waits
  for the decision of the finding's owner: the operator, unless they delegated
  it.
- **Reactions.** React only when the operator asks for that reaction. A
  reaction never stands in for a reply, a resolution, or an approval. Use
  GitHub's reactions API.
- **Auto-fix** (Claude Code desktop app only; Codex has no equivalent). Turn it
  on for each pull request the session opens or that its holder handed to it,
  and leave it off, or turn it off, while a hold covers that pull request. A
  wake grants nothing new.
- **Auto-merge.** Leave GitHub's auto-merge off unless the operator asks for it
  on that pull request, because it merges whatever head the branch has when
  GitHub's own requirements pass. When asked, enable it with
  `gh pr merge --auto` and the method the Merge line selects.
- **Merge.** This policy is the operator's standing request for the merge of
  each pull request the task opened or took over from the session that opened
  it, and of each one Dependabot opened; any other pull request, such as
  another person's or another app's, needs the operator. Merge with
  `getting-prs-merged` when the branch's required checks and rules pass, a
  review of the head is clean, no valid finding is unresolved, the published
  text matches the head, and no hold or exception stands in the way. Squash a
  pull request of work written for this repository. Merge a hop, which brings
  another long-lived branch's history, with a merge commit. Rebase-merge only
  where an exception requires it or the operator asks for it.
- **Branch deletion.** Once a merge is verified, delete the pull request's head
  branch if the task created it. GitHub does so when the repository deletes
  head branches on merge; otherwise use the remote-ref deletion of
  `checkpointing-and-publishing-git-work`, bound to the exact remote, full ref,
  and merged head SHA. This policy is the repository's and the operator's
  authorization for that deletion. Remove the task's local branches and
  worktrees with the same skill's terminal cleanup. Never delete a long-lived
  branch or a branch the task did not create, and leave a closed or abandoned
  branch, or any branch with unmerged work, for the operator to decide.

Escalate a decision or action that affects a stakeholder whose policy is
unknown or uncertain, or that needs a control surface the agent lacks. Ask the
operator with the harness's multiple-choice question tool and offer a way to
answer freely; an agent without that tool returns the question to its caller.
For a step only the operator can take, give the fewest steps, each command in a
copyable block, on one line where practical. Every escalation states exactly
what answer, result, or artifact hands control back, in a form that is easy to
check. When the operator runs a harness command that reserves an operation for
that run, such as Claude Code's `/ship` and `/steward`, which keep Claude from
merging, that reservation governs the run.

Prefer verified repository facts to guesses or aspirational guidance. Add
agent-facing instructions only when they are durable, non-obvious, and useful,
and remove guidance that ordinary file discovery makes redundant.
<!-- agent-autonomy-policy:end -->

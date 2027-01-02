# Issue tracker: GitHub

Issues and specs for this repo live as GitHub issues. Use the `gh` CLI for all operations.

## Conventions

Commands substitute values through shell variables such as `$n` and `$map`, and `gh api` paths use gh's own `{owner}`/`{repo}` substitution; angle brackets appear only in issue-body templates, never in a command, because the shell reads them as redirections. A capital word such as `TITLE_FILE` or `BODY_FILE` stands for the full path of a file, which you write out, in quotes if it has a space.

- **Create, comment on, or close an issue**: use the forms under [Pass issue text through a file](#pass-issue-text-through-a-file).
- **Read an issue**: `gh issue view "$n" --json title,body,comments,labels --jq '{title, body, labels: [.labels[].name], comments: [.comments[].body]}'`. `--comments` prints human-readable text and carries no labels, so it cannot feed `jq`.
- **List issues**: `gh issue list --state open --limit 500 --json number,title,body,labels,comments --jq '[.[] | {number, title, body, labels: [.labels[].name], comments: [.comments[].body]}]'` with appropriate `--label` and `--state` filters. `gh issue list` returns 30 by default, so always pass `--limit` and raise it rather than reading a truncated page.
- **Apply / remove labels**: `gh issue edit "$n" --add-label "..."` / `--remove-label "..."`

Infer the repo from `git remote -v`; `gh` does this automatically when run inside a clone.

## Linear statuses

The status says what is true now. Set it from the facts, not from what the plan was.

The first row that fits decides.

| What is true | Status |
| --- | --- |
| It is finished | Done |
| It won't be done | Canceled |
| It is a map (labeled `wayfinder:map`) and has child issues | In Progress while a child is In Progress or In Review, otherwise Backlog |
| It is on hold | Backlog, with a note |
| The pull request whose merge will finish it is open and ready for review, not a draft | In Review, until the merge |
| Somebody has it and is working on it, or is waiting briefly to go on | In Progress |
| Nobody has assessed it yet | Triage |
| It can't start or go on | Backlog, with a note if it was started |
| Anything else: it can be started | Todo |

**Where to set it.** Set the status in Linear on the issue that is synced with exactly this issue's URL (`syncedWith` in Linear's tools). A plain link to the issue doesn't count. Without access to Linear, leave the status as it is and report the change that is due.

**Linear also moves issues by itself** when a linked pull request changes. Opening a draft, for example, can move an issue back to Todo. This happens a few seconds later. So after you open, convert, mark ready, merge, or close a pull request, wait a minute, read the issue's status, and set it again from the table.

**Assessing an issue takes it out of Triage.** When you label an issue as ready, set its status from the table in the same step. An issue waiting for information goes to Backlog.

**Close an issue labeled `wontfix` as not planned,** and then check that it reads Canceled. If it reads Done, set it to Canceled.

**When your work has to wait,** write a comment that says what it waits for. If another issue blocks it, set the blocking link. If you can go on with another part, or the wait is short and you will go on yourself, keep the issue. Put it down if the work has stood still or will stand still for more than seven days, or if you won't go on and nobody takes it over from you. To put it down, say in the comment what is done, where it is, and what has to happen before the work goes on. Take your name off it. Then set the status from the table again. That is usually Backlog, but a ready pull request whose merge will finish the issue keeps it In Review, and a map follows its own row.

**A hold always puts the issue down,** with its note. If you put the issue down and its ready pull request is waiting for anything other than a review or the merge, give the issue a hold, or turn the pull request back to draft.

**When the last blocker is gone,** read the comment about the wait, and then set the status from the table. Don't count on an issue to move by itself.

**Read it back.** After each change, read the issue in both GitHub and Linear.

**Hold notes.** A hold note gives the date, the owner, the reason, and what ends the hold. Write it before moving the issue to Backlog. A map on hold still gets its hold note, and its status follows the map row.

**Assessed issues.** An issue with a recorded intake counts as assessed even without a label. An issue with a `wayfinder:` label other than `wayfinder:map` counts as assessed, unless it is labeled `needs-triage`.

[Provingkit's tracker page](https://github.com/nisavid/provingkit/blob/main/docs/agents/issue-tracker.md) explains these status rules. Where the two pages differ, this repository's page decides. Its claim lines and leases apply only in a repository whose own tracker page carries them.

### Pass issue text through a file

Write every title, body, and comment with your file tool, each to a new file at a path you choose in a folder of your own (`mktemp -d` makes one). Give the command only that path, never the text itself, and keep double quotes around `$(cat FILE)`. Write out the file's full path, in quotes if it has a space, and check that the file exists before you run the command. With `gh api`, pass a text field only as `-F FIELD=@FILE`. This rule covers issues and pull requests, including `gh` commands without an example below.

- **Create an issue:** `gh issue create --title "$(cat TITLE_FILE)" --body-file BODY_FILE`
- **Comment on an issue:** `gh issue comment "$n" --body-file BODY_FILE`
- **Close an issue:** post the explanation with `gh issue comment "$n" --body-file BODY_FILE`, then run `gh issue close "$n"`, or `gh issue close "$n" --reason "not planned"` to close as not planned. On an already-closed issue, `gh issue close --comment` drops the comment and still exits 0.
- **Resolve a Wayfinder ticket:** `gh issue comment "$n" --body-file ANSWER_FILE`, then append a context pointer (gist and link) to the map's Decisions-so-far, then run `gh issue close "$n"` last, as "Resolve" under Wayfinding operations describes.

## Pull requests as a triage surface

**PRs as a request surface: no.** _(Set to `yes` if this repo treats external PRs as feature requests; `/triage` reads this flag.)_

When set to `yes`, PRs run through the same labels and states as issues, using the `gh pr` equivalents:

- **Read a PR**: `gh pr view "$n" --comments` and `gh pr diff "$n"` for the diff.
- **List external PRs for triage**: `gh pr list --json` does not expose the author association, so use the REST list: `gh api 'repos/{owner}/{repo}/pulls?state=open&per_page=100' --paginate --jq '[.[] | {number, title, author_association}]'`, then keep only `author_association` of `CONTRIBUTOR`, `FIRST_TIMER`, `FIRST_TIME_CONTRIBUTOR`, or `NONE` (drop `OWNER`/`MEMBER`/`COLLABORATOR`).
- **Comment / label / close**: `gh pr comment`, `gh pr edit --add-label`/`--remove-label`, `gh pr close`.

GitHub shares one number space across issues and PRs, so a bare `#42` may be either: resolve with `gh pr view 42` and fall back to `gh issue view 42`.

## When a skill says "publish to the issue tracker"

Create a GitHub issue.

## When a skill says "fetch the relevant ticket"

Run `gh issue view "$n" --comments`.

## Wayfinding operations

Used by `/wayfinder`. The **map** is a single issue with **child** issues as tickets.

- **Map**: a single issue labelled `wayfinder:map`, holding the Notes / Decisions-so-far / Fog body. `gh issue create --label wayfinder:map --title "$(cat TITLE_FILE)" --body-file BODY_FILE`.
- **Child ticket**: an issue linked to the map as a GitHub sub-issue. Create new children with `gh issue create --parent "$map"`; attach existing issues with `gh issue edit "$n" --parent "$map"` or `gh issue edit "$map" --add-sub-issue "$n"`. These flags need a recent `gh` (present in 2.97, absent in 2.23), so probe each flag you intend to use, separately (`gh issue create --help | grep -q -- --parent`, `gh issue edit --help | grep -q -- --add-sub-issue`, `gh issue edit --help | grep -q -- --parent`); when the flags are unavailable, use the API instead. Create the child as an ordinary issue and capture its number from the URL `gh issue create` prints (`n=$(gh issue create --title "$(cat TITLE_FILE)" --body-file BODY_FILE | grep -oE '[0-9]+$')`), or take the number of an existing issue, then resolve that number to the database id the endpoint requires and attach it:

  ```sh
  child_id=$(gh api "repos/{owner}/{repo}/issues/$n" --jq .id)
  gh api --method POST "repos/{owner}/{repo}/issues/$map/sub_issues" -F sub_issue_id="$child_id"
  ```

  The endpoint takes the numeric **database id**, not the `#number` or `node_id`, which is why the lookup is a separate step. Where sub-issues aren't enabled at all, add the child to a task list in the map body and put `Part of #<map>` at the top of the child body. Labels: `wayfinder:<type>` (`research`/`prototype`/`grilling`/`task`). Once claimed, the ticket is assigned to the driving dev.
- **Blocking**: GitHub's **native issue dependencies**, the canonical, UI-visible representation. Add an edge with `gh api --method POST "repos/{owner}/{repo}/issues/$child/dependencies/blocked_by" -F issue_id="$blocker_id"`, where `$blocker_id` is the blocker's numeric **database id** (`gh api "repos/{owner}/{repo}/issues/$n" --jq .id`, _not_ the `#number` or `node_id`). GitHub reports `issue_dependencies_summary.blocked_by` (open blockers only, the live gate). Where dependencies aren't available, fall back to a `Blocked by: #<n>, #<n>` line at the top of the child body. A ticket is unblocked when every blocker is closed.
- **Frontier query**: read the map's children in map order with one GraphQL query, then pick the first open, unassigned, unblocked child:

  ```sh
  gh api graphql -f owner="$owner" -f repo="$repo" -F map="$map" -f query='
    query($owner: String!, $repo: String!, $map: Int!, $after: String) {
      repository(owner: $owner, name: $repo) {
        issue(number: $map) {
          subIssues(first: 100, after: $after) {
            pageInfo { hasNextPage endCursor }
            nodes {
              number
              state
              assignees(first: 1) { totalCount }
              blockedBy(first: 50) { pageInfo { hasNextPage endCursor } nodes { state } }
            }
          }
        }
      }
    }'
  ```

  `subIssues` returns children in map order; keep that order. Paginate with `endCursor` while `hasNextPage` is true rather than trusting one page. The frontier ticket is the first node with `state == "OPEN"`, `assignees.totalCount == 0`, and no `blockedBy` node whose `state == "OPEN"` (`totalCount` also counts closed blockers, so never gate on it; a child with 50+ blockers needs its `blockedBy` connection paginated too). Stay inside this one response shape; do not mix in the REST `issue_dependencies_summary`. For a task-list map (the sub-issues fallback), parse the map body's checklist order, then `gh issue view "$n" --json state,assignees,body` per child; parse the issue numbers out of its `Blocked by:` body line and fetch each one's state (`gh issue view "$blocker" --json state`), since the child's own JSON carries only the child's state. Any blocker still open blocks the child.
- **Claim**: `gh issue edit "$n" --add-assignee @me`, the session's first write. `--add-assignee` is additive, not exclusive, so this is an advisory claim: two sessions that read an unassigned ticket before either writes can both claim it. `/wayfinder` owns that protocol (it defines the assignee as the claim while expecting concurrent sessions), so treat a ticket that gained another assignee as taken, abandon it, and re-run the frontier query rather than racing. A serialized claim needs a change in the skill, not in this file.
- **Resolve**: `gh issue comment "$n" --body-file ANSWER_FILE`, then append a context pointer (gist + link) to the map's Decisions-so-far, then `gh issue close "$n"` last. `gh issue edit "$map" --body-file BODY_FILE` replaces the whole body, so the append must be read-modify-write: fetch the current body, add one stable child-specific marker (for example `<!-- decision:$n -->`) only if that marker is absent, write the complete body back, then re-read and confirm the marker is present before closing. That makes the append idempotent and safe to retry, though it is still last-writer-wins against a simultaneous edit by another session. Closing last keeps the failure mode recoverable: a child is never closed without its map pointer, and a partial run resumes from whichever write is missing (each step is safe to re-check before re-writing).

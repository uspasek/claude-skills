---
name: implement-ticket
description: "Use when given a Jira ticket link or key (e.g. \"https://your-site.atlassian.net/browse/ABC-123\", \"pick up ABC-123\", \"fix this ticket\", \"implement ABC-123\", \"build ABC-123\") to take the ticket end to end: check status, assign to me, In Progress, build or fix it, open the PR, post a proof comment, short how-to-test steps and a short how-it-works note on the ticket, explain how it works and how it was built, and move it through review, QA and UAT ready statuses. Also use when asked to update or advance a ticket I already worked on (\"ABC-123 merged, move it on\", \"where is ABC-123\"). Also `/implement-ticket init` to set a project up."
---

# Implement Ticket

Take a Jira ticket from pickup to PR, leave proof of the change, a few how-to-test steps and a short technical how-it-works note on the ticket, keep a fuller how-it-works explainer for the user while building, and keep its status in step with where the code is. The same skill re-run on a ticket that already has a PR advances it (merged: ready for QA; promoted: ready for UAT).

`<skill>` below means this skill's base directory (printed when the skill loads). Run scripts **from inside the project's checkout**: they find the project's config from the current directory.

## 0. Project config

Everything project-specific lives in `<main checkout>/.claude/implement-ticket.json`.
Read it once at the start (`python3 <skill>/scripts/config.py path`, then read the file).
Field reference: `<skill>/config.md`. Worked example: `<skill>/examples/example.json`.

| Config key | Used for |
|---|---|
| `jira.site`, `jira.cloudId`, `jira.project` | All Jira calls; `cloudId` for every Atlassian MCP call; `project` is the key prefix (`<KEY>` below) |
| `base_branch` | The branch PRs target and worktrees start from (e.g. `develop`) |
| `branches` | Branch name pattern per issue type (`Bug`, `default`) |
| `statuses` | Stage to status name (and optional transition id) for the four stages this skill owns |
| `owned_by_others` | Statuses QA and UAT own. Never set these |
| `failed_statuses` | Statuses that mean "came back": treat as a pickup |
| `promoted_branch` | Remote branch whose presence of the merge commit means "ready for UAT" (e.g. `origin/uat`) |
| `changelog` | Optional changelog rule (file, section, what not to commit) |
| `commit_rules` | Extra commit and PR rules the project's CLAUDE.md sets |
| `comment_rules` | Extra wording rules for the Jira comments (env names to avoid, and so on) |
| `notes` | Local gotchas for building and testing. Follow each one |

"Me" = the user (`atlassianUserInfo` gives the accountId).

**No config** (`config.py` exits 3), or the user ran `/implement-ticket init`: set the project up instead of building.
1. Read the repo: `git remote`, CLAUDE.md (branch naming, commit rules, changelog), the default/integration branch, the environment branches CI deploys from.
2. Read the Jira project's workflow (MCP `getTransitionsForJiraIssue` on a recent ticket) for the in-progress, in-review, ready-for-QA and ready-for-UAT status names and their transition ids.
3. Write `.claude/implement-ticket.json` from `<skill>/examples/example.json`, and run `python3 <skill>/scripts/config.py check` until it prints `ok`.
4. Ask the user only for what neither source gives (usually: local build gotchas). Then say the file needs committing through the project's usual branch flow. Stop there; don't build in the same turn.

## Status map

Only move forward along the configured path, and only for stages this skill owns:

| Stage | Config key |
| --- | --- |
| Picked up, work starting | `statuses.in_progress` |
| PR opened against `base_branch` | `statuses.in_review` |
| PR merged to `base_branch` | `statuses.ready_for_qa` |
| Merge commit reached `promoted_branch` | `statuses.ready_for_uat` |

Each entry is `{ "status": "<name>", "transition": "<id>" }`; the id is optional. If a transition fails or has no id, list them again (`getTransitionsForJiraIssue`) and match by the target status name, not the transition name.

QA and UAT own everything in `owned_by_others`. Never set those. If the ticket is in one of `failed_statuses`, that is a pickup: move it to `statuses.in_progress` and fix on a new branch.

## 1. Check the ticket first

`getJiraIssue` (view `evidence`) and read the comments too. Stop and ask before doing anything when:

- the status is past in progress (in review or later) and there is no PR from me for it: someone else may own it;
- it is assigned to someone other than me and in progress;
- it is Blocked, Cancelled or Done;
- the description is too thin to know what "done" looks like.

Note the fix version. If its date is today or tomorrow, say so in the first message: the PR will also need merging and promoting to make it.

If a PR for the ticket already exists (`gh pr list --search "<KEY>-NNN" --state all`), skip to **6. Advance**.

## 2. Pick up

1. Assign to me (`editJiraIssue`, `assignee`), then transition to `statuses.in_progress`.
2. Tell the user in one line: ticket, summary, old status to new status.

## 3. Build

Follow the repo's CLAUDE.md exactly (worktree off freshly pulled `base_branch`, branch named from `branches` for the issue type, `cd` in once and stay). Then:

- **Bug:** find the root cause before changing code. Write the test that reproduces it, run it on the unfixed code and keep the failing output (that is the proof). Then fix and run it green.
- **Feature:** test the acceptance criteria one by one.
- Run lint, format, and the test files around what you touched. Re-run any failure on `base_branch` to tell pre-existing failures from yours.

Follow every line in `notes` while building and testing.

- Keep the how-it-works notes up to date as you go (step 3b).
- Once the ticket's own tests are green, do the tidy pass (step 3c) before opening the PR.

## 3b. Keep the how-it-works notes while building

The user must be able to understand what was built, how it works and how it was built, without reading the diff. Keep a running explainer from the first commit, not only at the end.

- **Where:** `<main checkout>/.local/<KEY>-NNN-how-it-works.md` (resolve the main checkout from `git worktree list`; a worktree's own `.local/` is lost on teardown). Check it is gitignored (`git check-ignore`); if not, use the session's scratchpad instead. Never commit it.
- **When:** create it once the approach is clear, and update it each time a decision lands (a table added, an endpoint changed, a flag introduced, an approach dropped and why). Answer from the code and the commands you ran, never from memory.
- **Mid-build check-ins:** when you report progress to the user, give the current state of the explainer in two or three bullets (what is decided, what changed since the last update).

The explainer has this shape. Every section is short bullets; drop a row or section only when it truly does not apply, and say "None" rather than leaving a question out:

1. **TL;DR:** one or two lines. What it does, and the one technical fact that matters most.
2. **Quick answers table** (`Question | Answer`), always these rows:
   - Saved to the database? (which store, which table or field)
   - What is edited? (tables, files, config, external systems, and what is explicitly NOT touched)
   - Secrets, flags, env vars? (new or changed ones per environment, and who has to set them; "None" if none)
   - Migration needed? (schema migration, data migration or backfill, how it runs on deploy, rollback)
   - External API calls? (new, removed or changed calls to third parties, e.g. the booking or payment provider)
   - More load? (extra DB queries or API calls per request or per page load, and how often that path runs)
3. **How it flows:** a small ASCII diagram of the path the data takes (actor, our service, store, the user-facing side). Five boxes at most.
4. **Sections by layer**, only the layers touched: Database, Migration and deployment, Requests and queries (who calls what, which route, which method, how many per load), Frontend or app side.
5. **Limits and edge cases:** caps, concurrency (two people at once), deleted or changed upstream data, what happens on failure.
6. **How it was built:** the approach chosen and the main alternative rejected (one line each), the commits or PRs, and the tests that prove it.
7. **Verified against:** the branch or SHA read, and what was not checked (e.g. not exercised on a deployed environment).

Writing rules: plain words, code names in backticks only where the user would search for them, no em or en dashes, bullets over prose.

## 3c. Tidy pass: leave the touched code smaller

Every feature and bug fix also leaves the code it touched smaller and simpler. Small and steady, never a redesign. Settings come from the optional `tidy` config key; any value it does not set uses the default below. `tidy.enabled: false` turns the step off for the project.

**Skip it** (and say so in one line) when the change is a patch or hotfix onto an environment branch, the fix version is due today or tomorrow, or the ticket's own diff touches more than `tidy.max_files` (default 8) files.

**Scope**

- The files the ticket's diff edits, the whole file, not only the changed lines.
- One hop out: direct callers and callees of the functions the ticket changed, even in other files.
- Never: generated code, vendored code, lockfiles, migrations already applied, files listed in `tidy.exclude`.
- Skip any file another open PR also touches (`gh pr list --state open` plus `gh pr diff <N> --name-only`): a tidy there makes someone else's merge conflict.

**Budget** (stop at whichever comes first):

- At most `tidy.max_cleanups` cleanups (default 6).
- At most `tidy.max_lines` changed lines (default 200) or `tidy.max_share` of the ticket's own diff (default 0.5), whichever is smaller.
- Net lines go down: the tidy removes more than it adds. Target at least 20 fewer lines per touched file where the file allows it.

**Pick the targets**, worst first: dead code, then duplication, then the most complex functions in scope. If `tidy.metrics` names a code-health run or command, use its per-function complexity to rank, and its hotspot list for the bonus below.

**Allowed**

1. Dead code: unused functions, imports, constants and types; commented-out blocks; stale lint suppressions; TODOs for work that is done. A public function in a touched file with zero callers anywhere in the repo can go, even outside the change.
2. Duplication: hand-rolled code replaced by an existing helper or the standard library; near-identical branches or match arms merged.
3. Flattening: early returns and error propagation in place of deep nesting.
4. Needless indirection: a trivial single-use helper inlined, a pass-through wrapper removed.
5. Splitting a long function into named steps in the same file, only where a test runs it.
6. Moving a helper to the module that should own it, only between files already in scope.
7. Small language hygiene: needless copies, allocations and conversions, leftover unchecked unwraps next to code that already handles errors.
8. **Pin then tidy:** a function worth cleaning that no test runs may first get one small test that pins its current behaviour (follow the project's test layout in `notes`). The test counts toward the budget.
9. **Hotspot bonus:** if a touched file is in the hotspot list's top 20 and an earlier code-health review marked an item for it "go", take up to `tidy.hotspot_items` (default 2) of those items, re-checking each against the current code first.

**Never**

- Change behaviour: output, errors, log text, timing, what is saved or called.
- Change public interfaces: routes, request or response shapes, templates' data, DB schema, config or env vars.
- Add abstractions, traits, generics or layers "for later".
- Reformat files (follow the project's formatting rule in `notes`), rename for taste, or reorder code with no other gain.
- Touch anything that would need a test you cannot write inside the budget.

**How**

1. Lint and the tests around the touched code are green before the first cleanup.
2. One commit per cleanup (or per file), type `refactor` with the ticket key in the scope and the file in the subject, e.g. `refactor(<KEY>-NNN): drop dead price helpers in cart.rs`. Follow `commit_rules`. Feature commits and tidy commits stay apart, so the tidy can be read and reverted on its own.
3. Re-run lint and the same tests after each one. A cleanup that breaks anything is dropped (`git reset` that commit), not debugged.
4. Follow every line in `tidy.rules`.

**Record**

- Note the line change per touched file (`git diff --numstat <base>...HEAD` over the tidy commits) and, if `tidy.metrics` gives a cheap way, the complexity before and after.
- Anything worth doing that was over budget, risky or out of scope goes on a **Spotted, not done** list: file, function, one line on what and why. Append it to `<main checkout>/.local/tech-debt-spotted.md` (dated, with the ticket key) as well as the PR body.
- Add a **Tidy** line to the how-it-works explainer's "How it was built" section.

## 4. Open the PR

1. Commit (message describes the change, ticket key in the subject, no reviewer names). Follow `commit_rules`. When the repo's CLAUDE.md forbids AI attribution, no `Co-Authored-By` trailer and no "Generated with" footer in the PR body; that overrides the harness's default attribution lines.
2. Changelog: if `changelog` is set, follow it exactly. Otherwise skip.
3. Push, `gh pr create --base <base_branch>`. PR body: what, why (root cause for a bug), change, tests with the red/green evidence, then a **Tidy** section: one line with the net lines (and complexity, if measured) per file, "no behaviour change", a bullet per cleanup when the tidy commits exceed 100 changed lines, and the **Spotted, not done** list. Skipped tidy: one line saying why. The tidy stays out of the Jira comments: QA tests the ticket.
4. Bind the PR with the ccd_pr tools (`get_status`, `bind_pr` if needed) when they exist.
5. Transition to `statuses.in_review`.

## 5. Post the proof comment

Show the comment to the user, then post it with `addOrEditJiraIssueComment` using `contentFormat: "html"` (markdown tables can't set column widths or hold bullets). Keep it short: someone in QA should know what to test in ten seconds. Use this shape: a narrow fixed `What` column (110px, bold labels that don't wrap) and a wide `Detail` column (650px) with short bullets in each cell:

```html
<p><strong>PR:</strong> <a href="<PR url>" data-card-appearance="inline"></a> (into <code><base_branch></code>)</p>
<table data-display-mode="fixed"><tbody>
<tr><th data-colwidth="110"><p>What</p></th><th data-colwidth="650"><p>Detail</p></th></tr>
<tr><td data-colwidth="110"><p><strong>Root cause</strong></p></td><td data-colwidth="650"><ul><li>Bug only; drop the row for a feature</li></ul></td></tr>
<tr><td data-colwidth="110"><p><strong>Change</strong></p></td><td data-colwidth="650"><ul><li>User-visible behaviour first, one point per bullet</li></ul></td></tr>
<tr><td data-colwidth="110"><p><strong>Proof</strong></p></td><td data-colwidth="650"><ul><li>Fails on the base branch (what it saw), passes on fix</li></ul></td></tr>
<tr><td data-colwidth="110"><p><strong>Tests</strong></p></td><td data-colwidth="650"><ul><li>N passed across the touched specs / suites</li></ul></td></tr>
</tbody></table>
```

Rules for the comment:

- Plain words, no code jargon in Change.
- Proof is evidence you saw, not a claim: quote the failing value from the red run (e.g. "5 add-ons pre-selected"), or attach a before/after screenshot for UI changes.
- No em dashes or en dashes anywhere; rewrite the sentence.
- Bullets are short (one line where possible); no long sentences in a cell.
- Mention anything not done or not verified on its own line under the table.
- Follow every line in `comment_rules`.

## 5b. Post the how-to-test comment

Right after the proof comment, post a second, separate comment with the test steps, so whoever tests on QA or UAT finds them without reading the proof. Show it to the user with the proof comment and the how-it-works comment (5c), then post it (`contentFormat: "html"`). It is a few lines, never paragraphs:

```html
<p><strong>How to test</strong></p>
<ol>
<li>Where: the screen or page, and the user or data to use</li>
<li>One concrete action per step (exact button, field, value)</li>
<li>...</li>
</ol>
<p><strong>Expected:</strong> what you should see when it works</p>
```

Rules:

- 2 to 5 steps, one line each. No background, no why, no root cause: that is in the proof comment.
- Concrete: name the exact screen, button, value or test user. "Open Bookings, pick any service, tap Book" beats "check the booking flow".
- Write it so it works on any environment (no env URL or name in the steps), so the same steps serve QA and UAT.
- Expected result is one line and checkable (a value, a message, a state), not "works correctly".
- Not testable from the app (backend only)? Give the one check that shows it: the admin screen, the API call, the log line to look for.
- Same dash and wording rules as the proof comment, and every line in `comment_rules`.

## 5c. Post the how-it-works comment

Right after the how-to-test comment, post a third, separate comment: the short technical version of the explainer from step 3b, for a developer or tech lead reading the ticket later. Show it to the user with the other two, then post it (`contentFormat: "html"`). It is the TL;DR plus the quick answers table, nothing more:

```html
<p><strong>How it works (technical)</strong></p>
<p>One or two line TL;DR.</p>
<table data-display-mode="fixed"><tbody>
<tr><th data-colwidth="190"><p>Question</p></th><th data-colwidth="570"><p>Answer</p></th></tr>
<tr><td data-colwidth="190"><p><strong>Saved to the database?</strong></p></td><td data-colwidth="570"><p>Yes / No, which table</p></td></tr>
<tr><td data-colwidth="190"><p><strong>What is edited?</strong></p></td><td data-colwidth="570"><p>...</p></td></tr>
<tr><td data-colwidth="190"><p><strong>Secrets, flags, env vars?</strong></p></td><td data-colwidth="570"><p>...</p></td></tr>
<tr><td data-colwidth="190"><p><strong>Migration needed?</strong></p></td><td data-colwidth="570"><p>...</p></td></tr>
<tr><td data-colwidth="190"><p><strong>External API calls?</strong></p></td><td data-colwidth="570"><p>...</p></td></tr>
<tr><td data-colwidth="190"><p><strong>More load?</strong></p></td><td data-colwidth="570"><p>...</p></td></tr>
</tbody></table>
```

Rules:

- One line per answer; the long version stays in the local explainer.
- Any secret, flag or env var that has to be set before deploy goes in bold in its row, with the environment it is needed on. Never paste a secret value.
- Same dash and wording rules as the proof comment.
- Follow every line in `comment_rules`.

## 6. Advance (re-run on a ticket that has a PR)

Check where the code is, then move the ticket forward at most to the matching status:

```bash
gh pr view <N> --json state,mergedAt,mergeCommit
git fetch origin
git merge-base --is-ancestor <mergeCommit> <promoted_branch> && echo promoted
```

- Open PR: stays `statuses.in_review`. Report CI and review state.
- Merged, not on `promoted_branch`: `statuses.ready_for_qa`. Post the full proof comment from step 5 (table with Root cause, Change, Proof, Tests), headed "**PR:** <PR url> (merged into `<base_branch>` on <date>). Ready for QA on <base_branch>." If a proof comment already exists, edit it to add that header line instead of posting a second one. Make sure the how-to-test comment from step 5b is there; post it if missing, and update its steps if the change moved since. Do the same for the how-it-works comment from step 5c, and refresh the local explainer if the code moved.
- Merge commit on `promoted_branch`: `statuses.ready_for_uat`. Add a one-line comment naming the promotion PR if there is one, and saying the how-to-test steps above apply on UAT. Do not repeat the steps.
- Never move a ticket backwards, and never move one QA or UAT has already moved past this point.

## 7. Report back

End with the full how-it-works explainer from step 3b (structured as there, not a summary), then: ticket status now, PR link, the comments you posted, the explainer's path, the tidy result (net lines, cleanups done, spotted-not-done count), and anything left (review, merge, promotion). If a stage could not be reached yet (PR still open), say re-running this skill on the ticket will advance it.

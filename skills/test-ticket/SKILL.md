---
name: test-ticket
description: "Test a Jira ticket on a deployed environment and record the QA verdict on it, with proof. Use when the user runs /test-ticket, pastes a Jira ticket link and asks to test, QA, verify or retest it, or asks to approve or fail a ticket in QA. Also `/test-ticket init` to set a project up."
---

# Test a ticket (`/test-ticket <jira link>`)

Test one ticket in a real browser, leave proof on it that anyone can check without
having been there, and move it on.

`<skill>` below means this skill's base directory (printed when the skill loads).
Run every script **from inside the project's checkout**: they find the project's
config from the current directory.

**Fully automatic.** Run every step through to Jira without asking. No checkpoint,
no "go", no offering shortcuts after preflight, even when the ticket has no UI.
Speak once, at the end, with what landed. Ask only for what you cannot do yourself:
an expired sign-in, a card number to type, a FAIL that reverses an Approved ticket.

**The verdict comes from this run, never from what someone says they saw.** A
report like "the confirm bit is broken" is a lead: reproduce it, capture it, then
judge.

## 0. Project config

Everything project-specific lives in `<main checkout>/.claude/test-ticket.json`.
Read it once at the start (`python3 <skill>/scripts/config.py path`, then read the file).
Field reference: `<skill>/config.md`. Worked examples: `<skill>/examples/`.

| Config key | Used for |
|---|---|
| `jira.site`, `jira.cloudId`, `jira.project` | All Jira calls; `cloudId` for every Atlassian MCP call |
| `repo`, `ci.*`, `envs.<ENV>.branch/deploy_job` | Proving the fix is deployed (`build-proof.sh`) |
| `envs.<ENV>.urls` | Where to test (customer, admin, any other surface) |
| `statuses` | Status → env to test on, and the approve / fail statuses |
| `browser` | Chrome profile name and viewport |
| `smoke` | The smoke steps (step 3) |
| `regression_cases`, `test_data` | Where regression cases and test-data rules live |
| `run_rules` | Project rules for the run (bookings, payments, shared accounts). Follow each one |
| `old_vs_new` | How to prove a fix PR's test (CI route). Absent: the CI route is unavailable |

**No config** (`config.py` exits 3), or the user ran `/test-ticket init`: set the
project up instead of testing.
1. Read the repo: `git remote`, the CI workflow files (which branches deploy, the
   deploy job and test job names, as GitHub shows them: check one run with
   `gh run view <id> --json jobs`), the Helm/deploy values for env hostnames, the
   admin route, the test folders.
2. Read the Jira project's workflow statuses (MCP) for the ready-for-test,
   approved and failed names.
3. Write `.claude/test-ticket.json` from the closest file in `<skill>/examples/`, and
   run `python3 <skill>/scripts/config.py check` until it prints `ok`.
4. Ask the user only for what neither source gives (usually: the Chrome profile, the
   smoke steps, payment and booking rules). Then say the file needs committing, through
   the project's usual branch flow. Stop there; don't test in the same turn.

**Jira credentials** (scripts upload files and read the changelog through the REST
API): `JIRA_EMAIL` + `JIRA_API_TOKEN`, or a macOS keychain item named by
`jira.keychain_service`. If missing, `jira-auth.sh` prints the one-time setup:
relay it to the user. Never ask them to paste a token into chat.

## Flow

### 1. Preflight (one call)
```sh
bash <skill>/scripts/preflight.sh <KEY> <ENV>
```
Prints the ticket as plain text (description, links, comments), the developer, the
build proof, the old build and the smoke cache, fetched in parallel. Do not also call
`getJiraIssue`; use it only if `ticket_exit` is non-zero.

Pick the env from the ticket's status and the config's `statuses` before the call
(first entry whose `match` holds the status). If unsure, run it with no env, then run
`build-proof.sh <KEY> <ENV>` on its own.

- Status in no `statuses` entry: test anyway on the title/env-field env (else the first
  env in `envs`); say the status in the final report. The Jira write then uses the
  first `statuses` entry whose `env` is the env tested on (none: no transition).
- A `[DEV]`/`[QA]`/`[UAT]`-style title prefix (any env name in `envs`) or the Jira
  environment field overrides the status.
- Already in an `approve` status: test; if the result is FAIL, ask before writing it
  (a reversal).
- Jira may allow any status move, so this guard may be the only one there is.

**Build block:**
- `FIX_DEPLOYED`: carry on.
- `FIX_NOT_DEPLOYED` / `NO_DEPLOY`: stop, "Fix not on <ENV> yet", no test, no Jira
  write. On a downstream env a cherry-picked patch shows as not contained: check the
  `patch:` PRs into that branch first.
- `NO_FIX_PR`: carry on (config, data or no-code tickets).
- `LOOKUP_FAILED` (exit 5): a GitHub lookup failed, so nothing was concluded. Rerun
  `build-proof.sh <KEY> <ENV>`; never read it as "fix not deployed". If it says the
  config is wrong (a missing key, an unsupported strategy), stop and say so.
- `ci_suite` not `success`: carry on; the comment's Health line shows it.

**Old build block:** `old_build: <ENV> <sha>` is an env still without the fix, where a
bug's repro should still show the bug. Copy the line into results.json `old_build`.
`unknown`: rerun `build-proof.sh` for the envs it names. A project with one env
always reads `none`.

**Developer block:** exit 5 means no rule matched: use the assignee, else the fix PR's
author mapped to Jira. Only ask if a FAIL needs an assignee and neither exists.

### 2. Plan the checks (no checkpoint)
- **Rerun of a PARTIAL:** if preflight shows an earlier `QA result: PARTIAL` comment
  from this skill on the same build SHA, plan **only its outstanding rows** plus one
  regression. Copy each earlier PASS row in as `"carried": {"run": "<its seen time>",
  "proof": "<its proof>", "how": "browser|ci|simulated"}` (plus `ci_why` when `ci`, and
  `before`, that run's without-the-fix line, for a CI or repro row). A different SHA:
  retest everything (the code changed).
- **A PASS must tell the old code from the fix** (render.py refuses one that doesn't).
- **Bug ticket: check 1 is the original repro steps, verbatim** (`kind: repro`), run on
  the old build first: expect the bug, save `check-1-before.png`, record
  `"before": {"result": "bug seen" | "bug not seen", "shot": "check-1-before.png"}`. Then
  run it on <ENV>. `old_build: none`: <ENV> only. Bug not seen on the old build: the row
  is `NOT_TESTED` (render.py prints the why). A fix cherry-picked as a patch makes an env
  look old: check its `patch:` PRs before trusting "bug not seen".
- One check per acceptance criterion, in the ticket's order, in the ticket's words.
- 1 or 2 regression checks from `regression_cases` for the same area, by case ID or
  spec name.
- **Route every check before opening the browser**, so nothing ends `NOT_TESTED`
  because the run gave up early. Pick the first route that fits:
  1. **UI**: a page shows the outcome.
  2. **UI, wider search**: the condition exists on <ENV> but not where you looked
     (a date with no availability, a sold-out item): try other dates, items or
     venues. Use at most 3 places.
  3. **Admin creates it**: admin can set the condition up. Put it back afterwards and
     log it in `cleanup`.
  4. **Injected in the page**: a failure the browser can't produce naturally (a
     script that fails to load, a broken image, a slow or failing call). Use
     `javascript_tool` to stub `fetch`, or point an `img` at a 404, then watch the
     app's reaction. Record `"how": "simulated: <what was injected>"`. This proves
     the handling, not the trigger.
  5. **CI proof** (only when the config has `old_vs_new`): only for behaviour <ENV> can
     **never** show (boot, DB, worker, metrics, or a vendor failure the env can't be
     made to produce). Write that reason in `ci_why`. A route that exists but didn't
     work this time is `NOT_TESTED`, never CI. Find the test the fix PR added for it
     (`gh pr view <n> --repo <repo> --json files` + `gh pr diff`). As soon as it's
     known, start in the background
     `python3 <skill>/scripts/old_vs_new.py <PR> <run folder> <test name>`
     (minutes; read its result before rendering). If CI on the deployed SHA is
     `success` and contains it, and old_vs_new says `PROVEN` (fails without the fix,
     passes with it), the check is `PASS` with `"proof": "ci", "test": "<test name>"`,
     `before` = its `before_json`, `files` = its log (no screenshot). `NOT_PROVEN`:
     `NOT_TESTED` (render.py prints the why). `INCONCLUSIVE`: rerun once, then
     `NOT_TESTED` with its reason. "No log access" is never a reason on its own: look
     for the test first.
  6. Only now `NOT_TESTED` (or `BLOCKED` when it's missing data from `test_data`,
     citing the row). Each one needs `why` (what blocked it) and `to_close` (who does
     what, then rerun). Native-app-only: `NOT_TESTED`, "needs the native app".
- **Effort cap:** at most 2 attempts on each route. A route that fails twice moves to
  the next one.
- Backend tickets still get UI regressions on the nearest admin or customer screen.

### 3. Browser, sign-in, smoke
1. Claude in Chrome: `list_connected_browsers`. The extension does not report the
   Chrome profile name (it shows e.g. "Browser 1"): pick the one with `isLocal: true`
   (several: the one `inUse`, else the first). None: stop, ask the user to open the
   `browser.profile` profile. `tabs_context_mcp`, `resize_window` to `browser.viewport`,
   then **verify** with the viewport `read_page` reports. A maximised window ignores the
   resize: record what you got in `tested.viewport`; never claim a size you did not get.
2. **Sign-in check** per surface the test needs (a bug's old-build env too): load it,
   confirm it is not a sign-in screen, and note the account and tier. If the session has
   expired (at any point in the run, not just here): stop at once and send exactly one
   line, nothing else, no progress summary:
   **`BLOCKED: can't sign in to <ENV> <surface>. Sign in in the <profile> tab, then say go.`**
   Send it the moment you see the sign-in screen, before any other work. Never type a
   password.
3. **Smoke**, skipped if preflight printed `smoke: cached PASS`: run the config's
   `smoke` steps on the env's first URL. No booking, no payment. If it fails: stop,
   "<ENV> unhealthy: <what broke>", and leave the ticket alone. If it passes: write
   `PASS <time>` to the cache path preflight printed.

### 4. Run (cheap on tokens, strong on proof)
- **Follow every `run_rules` entry.** They override the defaults below.
- **Pages can be slow to swap.** After `navigate` or a click, `wait` 2 to 3 s and check
  the tab title/URL changed before `get_page_text`. Cards that are links: `navigate`
  to the `href` from `read_page` rather than clicking.
- **Waiting on a background job:** `wait` 10 s at a time, at most 3 minutes, and
  **reload** to read the state.
- **Drive with text, not pictures.** Navigate and assert with `find` / `read_page`
  (`filter: interactive` to act, a `ref_id` to read one region). Screenshot only when
  you can't locate an element any other way.
- **One proof screenshot per check** (a bug repro: one per build), at the moment the
  outcome shows: `computer screenshot` with `save_to_disk`, `scale: 0.5`. The file lands
  in the session's `tool-results/` folder as `mcp-claude-in-chrome-blob-*.jpg` (newest):
  copy it to the run folder as `check-N.png`.
- **Filtered reads only:** `read_console_messages` with `onlyErrors: true`;
  `read_network_requests` with a `urlPattern` for the call that proves the outcome.
  Record it as `METHOD path → status[, ref]`.
- `gif_creator start_recording` once at the start; one recording for the whole run.
- Append each check to `run-log.txt`: time, URL, action, result, console, request.
- **Payment:** never type a card number; if a test needs one, pause and ask the user.
- **Bookings/orders** a check creates: cancel each before the Jira write and log its ref.
- **Admin settings** changed by a check: put them back and log it.
- A failure outside the ticket's scope does not fail the ticket: mention it in the
  one extra report line.
- **Scripts and commands that prove a check** (a curl, a SQL read, a test line): put
  them in the check's `script`, at most 20 lines. Longer output goes in a file in the
  run folder, listed in the check's `files`.

Run folder: `<main checkout>/.local/test-runs/<KEY>-<YYYYMMDD-HHMM>/`
(main checkout: `python3 <skill>/scripts/config.py main`). Make sure `.local/` is
git-ignored.

### 5. Render the comment
`gif_creator stop_recording`, `export` with `download: true`, filename `<KEY>-run.gif`
(render.py moves it from `~/Downloads` into the run folder). Write `results.json` in the
run folder (shape: `<skill>/results.example.json`), then:
```sh
python3 <skill>/scripts/render.py <run folder>
```
It derives the verdict from the check results (any FAIL → FAIL, nothing run →
BLOCKED, anything not run → PARTIAL, else PASS) and refuses to render if any proof is
missing (a screenshot not on disk, a FAIL without steps, an outstanding row without
`why` and `to_close`, a script over 20 lines). Fix what it lists and rerun it; never
stop to ask about it. Do not edit the HTML by hand.

The comment always has the same shape: a coloured panel with
`QA result: <VERDICT>, X of Y criteria passed, Z still outstanding`; three short
facts (Build, Health, Tested on); a text-only scorecard table; **Failed** and **Still
outstanding** blocks; **Evidence**, one collapsed expand per check; the regression
list; on a FAIL, a **Back to** mention of the developer; and the GIF collapsed at the
bottom. It carries only what the renderer fills: no cause analysis, suggestions or
tester voice. Anything unknown reads `Not captured`.

### 6. Write to Jira (no checkpoint)
1. Upload, then resolve the inline ids:
   ```sh
   bash <skill>/scripts/attach.sh <KEY> <run folder>/check-*.png <run folder>/<KEY>-run.gif <run folder>/run-log.txt <any check files>
   bash <skill>/scripts/media.sh <KEY> <run folder>
   python3 <skill>/scripts/render.py <run folder> --post
   ```
   `--post` embeds every screenshot in its row and the GIF at the bottom, and refuses
   if any image has no media id.
2. Post `comment.html` as a comment (Atlassian MCP, `cloudId` from the config,
   `contentFormat: html`). Check that the echoed body still holds one
   `data-type="media"` node per image. If any are missing, edit the comment with the
   same body once. Still missing: leave it (the files are attached) and say so.
3. Transition by **target status** name from the matched `statuses` entry (or, for an
   unmatched status, the first entry whose `env` is the tested env; look up
   transitions, never hard-code an id): PASS → `approve`, FAIL → `fail`, PARTIAL /
   BLOCKED → no change. No `approve`/`fail` in the entry: no transition. Never move a
   ticket to a status for an env it was not tested on (a pass on an earlier env never
   moves it to a later env's "ready" status).
4. Assignee: approved → the runner (`atlassianUserInfo`), FAIL → the preflight
   developer, anything else → no change.
5. Read back status and assignee.

### 7. Report (the only message)
Print `report.md` exactly as render.py wrote it, and nothing else in its place. It
opens with the ticket as a link and a plain verdict ("Passed and approved", "Failed",
"Not finished", "Could not be tested"), one sentence of counts, then a table: what
should happen, works / broken / not checked, and how it's known (seen on <ENV>, faked
in the page, automated test only, or why it wasn't checked). Then regressions, what
changed in Jira with the link, and **Next**.

Write criterion text so someone who hasn't read the ticket understands the row. Add at
most one line after it, only for an out-of-scope problem or a Jira write that didn't
land. No other bullets.

## Red flags: stop
| Thought | Reality |
|---|---|
| "The tester already saw it fail" | Reproduce it in this run |
| "I'll add a note on the likely cause" | No slot for it. A theory reads as a finding |
| "The env is flaky, fail the ticket" | Smoke failed: stop, ticket untouched |
| "render.py is fussy, I'll write the HTML myself" | Its refusals are the quality bar. Fix the run |
| "Assign the reporter" | `developer.sh` decides; never the reporter |
| "Backend-only, I'll suggest skipping" | Run it all: CI proof for the backend, UI regressions, post it |
| "I'll check with the user before posting" | No checkpoint. Post, then report |
| "No log access, NOT_TESTED" | Work through the route ladder: wider search, admin, inject, CI test |
| "The UI route failed, I'll use the CI test" | CI is only for what the env can never show. Otherwise NOT_TESTED |
| "The PR added a test and CI is green" | Proof only if it fails without the fix: `old_vs_new.py` |
| "Bug not seen on the old build, but the fix works" | The repro can't tell old from new: NOT_TESTED |
| "Close enough, mark it PASS" | Each route only counts if it shows this criterion's outcome. Simulated is labelled |
| "Rerun everything to be safe" | Same SHA: only the outstanding rows. New SHA: everything |
| "The config is probably wrong, I'll guess the URL" | Stop and fix the config (or run init). Never guess an env |

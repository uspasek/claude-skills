---
name: promote
description: "Use when the user runs /promote, asks to promote a branch to UAT or production, cut a release, make a release report or release PDF, write the data team release note, check env vars or Helm chart values across environments, or asks whether a PR's config is set on every environment. Also `/promote init` to set a project up."
---

# Promote (`/promote`)

One promotion between two environments, checked the same way on every project: gates,
one short report (a PDF for the client, an artifact for the team), then a pull request
that a human merges. Scripts decide, gather, render and cut; you write short plain
sentences and run each command as written. The skill never merges, deploys or sends
anything to a client or a data team: it hands over the PDF path and the artifact link.
**No questions:** `/promote` runs from the gates straight to the open PR (a human merges
it). Only a FAIL gate, a script refusal or a missing config stops it; never end with an offer.

Run every command **from inside the project's checkout**. `<skill>` is this skill's base
directory (printed when it loads); `<out>` is the directory of the `gate.json` path that
`preflight.py` prints; `<a.b>` is `python3 <skill>/scripts/config.py get a.b`. Shell
variables do not survive between commands: write paths out in full.

## Commands

```
/promote init                    write .claude/promote.json, asking only what cannot be found
/promote check [<ref>] [<env>]   config and schema checks for a branch; no report
/promote report <target-env>     full report for the pending promotion; promotes nothing
/promote <target-env>            gates, report, branch, PR; stops before the merge
```

## 0. Project config

Everything project-specific lives in `.claude/promote.json` (fields: `<skill>/config.md`,
example: `<skill>/examples/example.json`). `python3 <skill>/scripts/config.py path` exit 3: run
init instead. Scripts exit 0 ok, 1 FAIL or a stopping finding, 2 usage, 3 no config, 4 key missing or bad.

### `/promote init`

1. Propose what the repo already says:
   - `envs`: the long-lived branches in `git ls-remote --heads origin`, lowest first.
     Two environments may share a branch, and two may share values files.
   - `values_files` per environment, base first, from `ls charts/*/values*.yaml`
     (`values.yaml`, then that environment's overlay). Always write `env.values_path` and
     `env.secrets_path`: the dotted paths of the env map and the secret map in those files.
   - From the migration crate (the `Cargo.toml` that depends on `sea-orm-migration`):
     `schema.migrations_path` is its `src` folder, `schema.migrate_cmd` is
     `CARGO_TARGET_DIR="$PROMOTE_REPO/target" cargo run --manifest-path <crate>/Cargo.toml -- up`
     (see `config.md`); no such crate: ask. `schema.postgres_url`: the local server,
     database `postgres`, host `localhost`. `env.example_file`: `.env.example` if present.
   - `jira.site`, `jira.cloudId`, `jira.project` from other `.claude/*.json` files or
     CLAUDE.md, else ask; `jira.key_pattern` is `<project>-[0-9]+`.
2. Fill the rest without asking, then show the values so they can be corrected: `title` (the
   product name); `client_name` (from CLAUDE.md or `.claude/*.json`, else omit); no
   `jira.fix_version`; `jira.tested_statuses` keyed by the last environment listed for each
   target branch (statuses at or past QA approved, then UAT approved); `schema.critical_action`
   "Tell the data team before release and agree the change date"; `ci.check_name`: one check
   that passed, never `skipped`, on every source branch (all but the top one), from
   `gh api "repos/{owner}/{repo}/commits/<branch>/check-runs?per_page=100" --jq '.check_runs[] | "\(.name)\t\(.conclusion)"' | sort -u`.
3. Write `.claude/promote.json`; run `python3 <skill>/scripts/config.py check` until `ok`.
   If `git check-ignore -q "$(python3 <skill>/scripts/config.py get out_dir --default .local/promote)/x"`
   exits 1, the run folder is not gitignored: tell the user. If `git check-ignore -q
   .claude/promote.json` exits 0, the config is ignored: tell the user it must be force-added
   or un-ignored to be shared with the team. Say it needs committing via the usual flow; stop.

## `/promote check [<ref>] [<env>]`

The daily check for a branch, in the terminal only: no report, no artifact.

1. Configuration. `<base-branch>` is the PR's base branch when `<ref>` has an open PR (`gh pr view
   [<ref>] --json state,baseRefName`), else the first entry's `branch` in `<envs>`:
   ```sh
   git fetch --quiet origin <base-branch>
   python3 <skill>/scripts/envcheck.py branch --base <base-branch> [<ref>] [<env>]
   ```
   It compares `<ref>` (default `HEAD`) with its merge base on `origin/<base-branch>`;
   `<env>` limits it to one environment. Exit 1 means it found something to fix. Exit 2
   "already merged": rerun without `--base`, `<merge>^1..<merge>^2` as `<ref>` (`gh pr view <n>
   --json mergeCommit`); step 2 then reads `<merge>^1` as `origin/<base-branch>`, `<merge>^2` as `<ref>`.
2. Data model, only when the branch touches the migrations folder:
   ```sh
   git merge-base origin/<base-branch> <ref>     # <base-sha>
   git rev-parse <ref>                           # <head-sha>
   git diff --name-only <base-sha>...<head-sha> -- "$(python3 <skill>/scripts/config.py get schema.migrations_path)"
   ```
   No files: the data model line reads "No migrations". Otherwise run in the background (it
   builds two schemas) `python3 <skill>/scripts/schema.py <base-sha> <head-sha>` and wait.
3. Summarise in a few lines: variables added, removed or changed; each new variable's
   `missing` environments (fix: set it in that environment's values file, or list it in
   `env.intentional_differences` with a reason); new variables read but set nowhere; secrets
   to confirm, with their path; unreadable files (environment not verified); schema
   changes, CRITICAL first (`table.column`, change). `"verified": false`: "Never claim".

## `/promote report <target-env>` and `/promote <target-env>`

`<target-env>` is a `name` in `<envs>`; the source is the environment on the branch below
the target's branch (the script resolves it). Run every step, in order; `report` ends after step 7.

1. **Gates.** `python3 <skill>/scripts/preflight.py <target-env> --for report`
   (`--for promote` for `/promote`). One line per gate, then `gate.json: <path>`.
   Exit 1: stop and print the FAIL lines as they are; never soften, reword or work
   around a FAIL. `drift` (a FAIL for `/promote`, a WARNING for `report`) names the
   back-merge to make first (`sync-merge-<target>-<source>`). WARNING continues; the report prints it.
2. **Keys and fix version.** `python3 <skill>/scripts/collect.py keys <target-env>` prints
   the ticket keys (none is valid). `<V>` is `<jira.fix_version>` read with `--default ""`;
   empty means no fix version. Never ask for one.
3. **Jira.** `rm -f "<out>/jira.json"`. No keys and no fix version: write `[]` to it.
   Otherwise dispatch one subagent with this brief, filled in with every key from step 2,
   and wait. Stop unless it replies with the path of a file that exists.
   > With the Atlassian MCP (cloudId `<jira.cloudId>`) fetch the issues `<keys>` (if a JQL
   > `key in (...)` search fails, fetch them one at a time with `getJiraIssue`) and every issue
   > in JQL `project = <jira.project> AND fixVersion = "<V>"` (skip when there is no fix
   > version); comments for `<keys>` only, via `getJiraIssue` or `listJiraIssueComments`. Write
   > all of `<out>/jira.json`, a JSON list with one row per issue (`summary` in plain text):
   > `{"key": "", "summary": "", "status": "<status name>", "fix_versions": ["<name>"], "qa_comment_url": null}`,
   > `qa_comment_url` being `https://<jira.site>/browse/<key>?focusedCommentId=<id>` of the
   > newest comment whose text starts with `QA result:`, else null. A key Jira does not return:
   > `{"key": "<key>", "summary": "", "status": "Not found in Jira", "fix_versions": [], "qa_comment_url": null}`;
   > never invent a summary or status. Reply with the file path, then the keys not found.
4. **Facts.** `python3 <skill>/scripts/collect.py <target-env> --fix-version "<V>"` (no flag
   when there is no `<V>`) builds two schemas on local Postgres: run it in the background and
   wait; it prints `facts.json: <path>`. Exit 1 says why (a jira.json row missing: step 3, every key).
5. **Copy.** Write `<out>/copy.json` from `<out>/facts.json` by the copy rules; never reuse an old one.
6. **Render.** `python3 <skill>/scripts/render.py "<out>/facts.json" "<out>/copy.json" "<out>"`
   writes `report.html` (the artifact) and the PDF (for the client). Exit 2: copy.json is
   not JSON. Exit 1 with no `report.html:` line: each `render:` line is a broken copy rule;
   fix `copy.json`, rerun. Exit 1 after `report.html:`: only the PDF failed; pass the reason
   on (no Chrome: set `chrome_path`), go on.
7. **Publish.** `<out>/artifact-url` exists: `Artifact` action `read` on that URL, then
   publish `<out>/report.html` with `url` set to it. No file: publish it with
   `icon: "rocket"`, then write the returned URL to `<out>/artifact-url`.
8. **Preview** (`/promote` only). No question: show this, then go straight on to step 9.
   - `python3 <skill>/scripts/cut.py <target-env> --dry-run` prints the push (or that the
     branch is already pushed) and the `gh pr create` it will run; show both. A refusal
     stops the run; "Source moved" or "Target moved since the gate": start again from step 1.
   - Show page one as the PR body carries it, then each WARNING in `gates` of `<out>/facts.json`
     and, when `data_model.verified` is false, `Schema not verified: <unverified_reason>`:
     ```sh
     python3 -c 'import json, sys; sys.path.insert(0, sys.argv[1]); import cut; f, c = (json.load(open(p, encoding="utf-8")) for p in sys.argv[2:]); print(cut.pr_body(f, c))' "<skill>/scripts" "<out>/facts.json" "<out>/copy.json"
     ```
   - Print each entry of `python3 <skill>/scripts/config.py get notes --default "[]"` on its
     own line.
9. **Cut.** `python3 <skill>/scripts/cut.py <target-env>` pushes the gated SHA (never
   the moving branch tip), opens the PR and prints its URL. Report a refusal as it is.
   A run stopped after the push (branch pushed, no PR) can simply be run again.

## Copy rules (`copy.json`)

- Shape: `{"summary": "<what this release is>", "lines": {"<fact id>": "<sentence>"}}`.
  `lines` has exactly these ids from `facts.json`: every `scope.tickets[].id`, every
  `platform.changes[].id`, and every `data_model.changes[].id` whose `level` is `WARNING`
  and `kind` is not `view_changed`; no other id. The script words CRITICAL changes (kind
  and `schema.critical_action`) and `view_changed` (definition changed, columns unchanged).
- Every string is one sentence of at most 140 characters, for the client's reader:
  what changes, and for whom. No file names, PR numbers, branch names, ticket keys, SHAs,
  code terms, people, internal tool names, em or en dashes, "TBD", "TODO" or "lorem".
- Ticket line: from its Jira summary and its PR titles in `scope.prs`, in a product
  owner's words; a ticket with status `Not found in Jira` gets exactly "No matching
  ticket was found for this reference." WARNING schema line: what it means for someone
  reading the data; for allowed values, name the values added or dropped (`before`, `after`).
- Platform line: read `git diff <base_sha>...<source_sha> -- <path>` (SHAs from `facts.hop`)
  first and say what the change does for the running service; a line that diff cannot
  support is exactly "Deployment configuration changed."
- `facts.json` is never edited: when render.py refuses, the fix is in `copy.json`.
  Good copy: `<skill>/tests/fixtures/copy_full.json` (for `facts_full.json`).

## The report (do not drift)

Page one, in this order and nothing else: the title row (`<title> Release`, the client
name, `<source env> to <last target env> · <D Mon YYYY>`); the summary; `CRITICAL FOR
DATA TEAM` only when a CRITICAL change exists (`table.column`, the change in words, the
configured action); WARNING banners `Schema not verified: <reason>` and `Configuration
not verified for <env>`; five rows, Data model, Configuration, Scope, Platform, Testing
(`CI passed` or not, `<n> of <m> QA approved`, keys not yet approved); one line per
WARNING gate; the first 12 tickets with their line, then `and N more, see Scope`.

Then one detail page per area in the same order, and Reference last (the only place for
SHAs, PR numbers, previous promotion date, gap in days, CI run link). Status words are
CRITICAL, WARNING, CONFIRM, OK. Never edit `report.html`: the look is `template.html`,
the structure is `scripts/render.py`.

## Never claim

- That a secret is in place. The scripts see a secret's reference (its path in the
  secret store), never its value; a CONFIRM row is a check a person makes.
- That configuration matches, or has no gaps, when an environment was unreadable.
- That the schema is safe, or the release has no schema changes, when it was not
  verified. Say plainly "Schema not verified: <reason>", then offer the fix and a rerun:
  - `psql not found`: install the Postgres client (`brew install libpq`) or set `schema.psql`.
  - `local Postgres not reachable`, `database host is not local`, `database url is invalid`:
    start the project's local Postgres, or fix `schema.postgres_url` (host `localhost`).
  - `migrate command created no tables`: expected on a first schema release; else fix `schema.migrate_cmd` (`DATABASE_URL`, schema `public`).
  - Any other reason: show the `promote schema:` lines from stderr.
- That a ticket is tested beyond the `testing` counts, the report was sent, or the PR merged.

## Reply

The artifact link (for the team), then the PDF path (the file for the client) or why there is no
PDF; after `/promote`, the PR URL first and "A human merges this PR." Then at most five lines, each
only when it applies: critical data changes (`table.column`, change), config gaps (variable, where
missing), secrets to confirm, sections not verified, tickets not yet approved and keys not found in Jira.

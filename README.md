# Mike's Skills

![Latest version](https://img.shields.io/badge/latest_version-0.9.1-2ea44f?style=for-the-badge&logo=claude&logoColor=white) ![Released](https://img.shields.io/badge/released-2_Dec_2026-555?style=for-the-badge)

<p align="center"><img src="docs/bufo-juggling-skills.gif" alt="Bufo the frog juggling slash commands" width="336"></p>

Claude Code plugin.

| #  | Skill            | Command                         | What it does                                                                                                                                                                                                                                                                     |
| -- | ---------------- | ------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1  | test-ticket      | `/test-ticket <jira link>`      | • QAs a Jira ticket in a real browser<br>• Posts the proof on the ticket                                                                                                                                                                                                         |
| 2  | pr-review        | `/pr-review <PR>`               | • Reviews a GitHub PR<br>• Posts a Must / Nice to have table<br>• Approves if clean                                                                                                                                                                                              |
| 3  | implement-ticket | `/implement-ticket <jira link>` | • Takes a ticket from pickup to PR<br>• Explains how it works and how it was built<br>• Leaves the touched code smaller with a capped tidy pass<br>• Posts proof, how-to-test steps and a short technical note on it<br>• Moves it through review, QA and UAT                    |
| 4  | bug-internal     | `/bug-internal <notes>`         | • Turns a messy bug report into one clean Jira bug<br>• Checks duplicates<br>• Attaches the evidence                                                                                                                                                                             |
| 5  | raid             | `/raid`                         | • Adds, closes, searches and dedupes entries in a repo-based RAID log<br>• Republishes its page                                                                                                                                                                                  |
| 6  | programme-report | `/programme-report [DD.MM.YY]`  | • Builds the weekly programme report deck from last week's<br>• Reviewed with the owner slide by slide                                                                                                                                                                           |
| 7  | envs-diff        | `/envs-diff`                    | • Publishes one page showing which changes are on which environment (DEV, UAT, PROD)<br>• Shows what each does, and its PRs                                                                                                                                                      |
| 8  | roadmap          | `/roadmap`                      | • Redraws a FigJam roadmap timeline each week<br>• Uses transcripts, Slack, Jira and the RAID log<br>• Keeps one fixed high-level format                                                                                                                                         |
| 9  | investigate      | `/investigate <problem>`        | • Finds why something isn't working and proves it<br>• One compact report with the journey, root cause, proof and a developer fix block<br>• Saved as Markdown and published as a shareable artifact                                                                             |
| 10 | promote          | `/promote <env>`                | • Checks a promotion between environments (schema changes, env vars and chart values, tickets, testing)<br>• Writes a one-page client report as a PDF and an artifact<br>• Opens the promotion PR for a human to merge<br>• `/promote check` checks a branch's config on its own |

## Install

In Claude Code:

```
/plugin marketplace add uspasek/claude-skills
/plugin install mikes-skills@mikes-skills
```

## Set up a project

Every skill except pr-review and investigate reads one config file in the project,
`.claude/<skill>.json`. Run `/<skill> init` and Claude writes it, asking only for
what it can't find. Fields are documented in `skills/<skill>/config.md`, with
examples in `skills/<skill>/examples/`.

## Requirements

- `gh` signed in with access to the project repo
- Atlassian MCP connected (Jira Cloud)
- test-ticket and bug-internal: a Jira API token for uploads (`JIRA_EMAIL` +
  `JIRA_API_TOKEN`, or a macOS keychain item; the first run prints setup steps)
- test-ticket: Claude in Chrome, signed in to the test environments. Build proof
  supports GitHub Actions deploys and Rust / `cargo test`; see its `config.md`
- promote: `git` and `gh`; a local Postgres and its client (`psql`) for the schema check;
  Chrome for the PDF; a YAML reader (PyYAML, `yq` or the system `ruby`)

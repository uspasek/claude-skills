# `.claude/implement-ticket.json` reference

One file per project, committed at `<repo>/.claude/implement-ticket.json`. Check it with
`python3 <skill>/scripts/config.py check`. Example: `examples/example.json`.

| Key | Required | Meaning |
|---|---|---|
| `name` | no | Human name, shown nowhere critical |
| `jira.site` | no | e.g. `https://your-site.atlassian.net`, for ticket links |
| `jira.cloudId` | yes | Atlassian cloud id, passed to every MCP call |
| `jira.project` | yes | Project key, e.g. `ABC` |
| `base_branch` | yes | Branch PRs target and worktrees start from, e.g. `develop` |
| `branches` | no | `{ "<issue type>": "<pattern>", "default": "<pattern>" }`. `{key}` and `{desc}` are filled in. Default `feature/{key}/{desc}` |
| `statuses` | yes | `in_progress`, `in_review`, `ready_for_qa`, `ready_for_uat`, each `{ "status": "<name>", "transition": "<id>" }` (`transition` optional) |
| `owned_by_others` | no | Statuses QA and UAT own. The skill never sets them |
| `failed_statuses` | no | Statuses that mean the ticket came back. Treated as a pickup |
| `promoted_branch` | no | Remote branch meaning "promoted to UAT", e.g. `origin/uat`. Absent: the ready-for-UAT stage is skipped |
| `changelog` | no | One string: the changelog rule (file, section, tools not to use). Absent: no changelog step |
| `commit_rules` | no | List of extra commit and PR rules |
| `comment_rules` | no | List of extra wording rules for Jira comments |
| `notes` | no | List of local build and test gotchas the run must follow |
| `tidy` | no | Tidy pass settings (step 3c). Absent: the pass runs with defaults. Keys: `enabled` (default true), `max_files` (8), `max_cleanups` (6), `max_lines` (200), `max_share` (0.5), `hotspot_items` (2), `metrics` (string: where per-function complexity and the hotspot list come from), `exclude` (list of paths or globs never tidied), `rules` (list of extra tidy rules) |

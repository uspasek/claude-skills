# `.claude/bug-internal.json` reference

One file per project, committed at `<repo>/.claude/bug-internal.json`. Check it with
`python3 <skill>/scripts/config.py check`. Example: `examples/example.json`.

| Key | Required | Meaning |
|---|---|---|
| `name` | no | Human name, shown nowhere critical |
| `jira.site` | yes | e.g. `https://your-site.atlassian.net`. Used by the scripts and for issue links |
| `jira.cloudId` | yes | Atlassian cloud id, passed to every MCP call |
| `jira.project` | yes | Project key every bug is created in, e.g. `ABC` |
| `jira.issue_type` | no | Issue type name (default `Bug`) |
| `jira.parent_epic` | yes | Epic every bug is created under, e.g. `ABC-38` |
| `jira.labels` | no | List of labels set on every bug (default none) |
| `jira.keychain_service` | no | macOS keychain item holding the API token (default `jira-api-token`). `JIRA_EMAIL` + `JIRA_API_TOKEN` env vars win over it |
| `jira.epics_jql` | no | JQL for the epics a bug can relate to (default `project = <jira.project> AND issuetype = Epic ORDER BY key ASC`) |
| `envs` | yes | Ordered list, nearest first: `{ "token": "DEV", "meaning": "..." }`. The only tokens allowed in titles, banners and the Environment field |
| `local_env_note` | no | One line on why local is not a bug environment, and which env to retry on |
| `promotion_doc` | no | Repo path of the doc describing the promotion path between envs |
| `surfaces` | yes | List: `{ "name": "Browser", "meaning": "...", "notes": "..." }`. Where a bug was seen (app shell, emulator, plain browser) |
| `duplicate_search_paths` | no | Repo folders that also track bugs, grepped in the duplicate check (default none) |
| `priorities` | no | List: `{ "name": "High", "when": "...", "default": true }`. Default: Highest / High / Medium (default) / Low |

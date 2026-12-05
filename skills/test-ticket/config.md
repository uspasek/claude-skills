# `.claude/test-ticket.json` reference

One file per project, committed at `<repo>/.claude/test-ticket.json`. Check it with
`python3 <skill>/scripts/config.py check`. Examples: `examples/`.

| Key | Required | Meaning |
|---|---|---|
| `name` | no | Human name, shown nowhere critical |
| `jira.site` | yes | e.g. `https://your-site.atlassian.net` |
| `jira.cloudId` | for MCP | Atlassian cloud id, passed to every MCP call |
| `jira.project` | yes | Project key, e.g. `SG` |
| `jira.keychain_service` | no | macOS keychain item holding the API token (default `jira-api-token`). `JIRA_EMAIL` + `JIRA_API_TOKEN` env vars win over it |
| `repo` | yes | GitHub `owner/name` holding the code and CI |
| `ci.workflow` | yes | GitHub Actions workflow name that deploys, e.g. `CI` |
| `ci.suite_job` | no | Test job name in that workflow, for the Health line (default `test`) |
| `build_proof.strategy` | no | How to tell what an env runs. Only `ci-deploy-job` so far (default) |
| `envs` | yes | Ordered map, nearest first (e.g. DEV, QA, UAT). The order is the old-build ladder |
| `envs.<ENV>.branch` | yes | Branch whose pushes deploy that env |
| `envs.<ENV>.deploy_job` | yes | Job name exactly as `gh run view --json jobs` shows it, e.g. `deploy_dev / helm` |
| `envs.<ENV>.urls` | yes | `{ "<surface>": "<url>" }`, e.g. `customer`, `admin` |
| `statuses` | yes | List, first match wins: `{ "match": [status, ...], "env": "<ENV>", "approve": "<status>", "fail": "<status>" }`. A ticket whose status matches no entry is written back with the first entry whose `env` is the env it was tested on, so give every env you test on an entry |
| `developer.in_progress` | no | Status meaning "being built" (default `In Progress`) |
| `developer.ready` | no | Statuses meaning "ready for test" (default: every `statuses[].match`) |
| `browser.profile` | no | Chrome profile to test in (the user signs in there) |
| `browser.viewport` | no | `[width, height]`, e.g. `[390, 844]` |
| `smoke` | no | List of smoke steps run once per env per hour |
| `regression_cases` | no | Folder or doc of regression cases |
| `test_data` | no | Doc listing required test data (cited by BLOCKED rows) |
| `run_rules` | no | List of project rules the run must follow (payments, bookings, shared accounts) |
| `old_vs_new` | no | Enables the CI-proof route. `runner` (`cargo` only so far), `clone` (path to a local clone of `repo`, relative to the main checkout; default the checkout itself), `strip_env`, `ignored_setup`, `ignored_setup_port` |

## Adding a new strategy or runner

`build-proof.sh` and `old_vs_new.py` refuse an unknown `build_proof.strategy` or
`old_vs_new.runner` with exit 5. To support e.g. a `/version` endpoint or `npm test`,
add a branch in that script keyed on the new name and document it here.

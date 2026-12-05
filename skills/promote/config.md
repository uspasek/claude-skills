# `.claude/promote.json` reference

One file per project, committed at `<repo>/.claude/promote.json`. Check it with
`python3 <skill>/scripts/config.py check`. Example: `examples/example.json`.

Required keys are marked yes. Everything else has the default shown or is skipped when absent.

## Top level

| Key | Required | Meaning |
|---|---|---|
| `title` | yes | Report title, e.g. `Example Promotion` |
| `client_name` | no | Client named on the report cover |
| `logo` | no | Path to a logo image for the report, relative to the main checkout |
| `envs` | yes | The environment ladder, lowest first (see below) |
| `plumbing` | no | Regex for merged branch names that only move code between environments (default: `^(promote\|patch\|sync)/\|^sync-merge-\|^(NAMES)(-(NAMES)-sync)?$`, where `NAMES` is the env branches plus `main` and `master`, regex-escaped and joined by `\|`) |
| `out_dir` | no | Where a run writes its files (default `.local/promote`, keep it gitignored). A relative path resolves against the main checkout (the first `git worktree list` entry), never the current worktree: this is deliberate, so every worktree shares one run folder and the saved artifact link stays the same |
| `chrome_path` | no | Chrome binary used to render the report to PDF (default: found on the machine) |
| `notes` | no | List of per-repo deployment rules that are prose, not data (for example "tell the data team before a production release"). Printed in the terminal at the preview step, never in the client report |

## `envs`

A list of `{name, branch, values_files, url}`, lowest first (`url` is optional).

| Key | Meaning |
|---|---|
| `name` | Column and step name, e.g. `UAT`. Also the key used in `jira.tested_statuses` and `env.intentional_differences[].envs` |
| `branch` | The deploying branch on `origin` |
| `values_files` | Deploy values files for that environment, relative to the repo root, read for the env-var comparison |
| `url` | Informational only, not read by any script: the environment's base URL, for the people reading the config |

## `jira`

| Key | Required | Meaning |
|---|---|---|
| `site` | yes | Jira host, e.g. `example.atlassian.net` |
| `cloudId` | yes | Atlassian cloud id for MCP calls |
| `project` | yes | Jira project key |
| `key_pattern` | yes | Regex that finds ticket keys in commit and PR text, e.g. `EX-[0-9]+` |
| `fix_version` | no | Release name to check tickets against; absent means no fix version (never asked) |
| `tested_statuses` | no | Map of target env name to the Jira statuses that count as tested for that promotion, e.g. `{"UAT": ["QA Approved"]}` |

## `ci`

| Key | Required | Meaning |
|---|---|---|
| `check_name` | yes | Name of the CI check that must be green on the source branch |

## `schema`

Drives the migration check against throwaway local Postgres databases.

| Key | Required | Meaning |
|---|---|---|
| `migrate_cmd` | yes | Command that applies all migrations. It runs in a temporary checkout of each commit with `DATABASE_URL` (the throwaway database), `PROMOTE_REPO` (absolute path of the main checkout) and `PROMOTE_SIDE` (`target` or `source`) set. It must connect through `DATABASE_URL` only (no other URL, `.env` file or default database) and create its tables in schema `public`: a run that leaves no table there is reported as "migrate command created no tables", never as no changes. A cargo crate can reuse the main checkout's build cache instead of two cold builds: `CARGO_TARGET_DIR="$PROMOTE_REPO/target" cargo run --manifest-path <crate>/Cargo.toml -- up` |
| `postgres_url` | yes | Server URL used to create the throwaway databases; host must be `localhost` or `127.0.0.1`, and the database in its path (default `postgres`) a plain name of letters, digits and `_` |
| `migrations_path` | yes | Folder holding the migration files, relative to the repo root |
| `psql` | no | Path or command name of `psql`. Default: `psql` on PATH, then `/opt/homebrew/opt/libpq/bin/psql`, then `/usr/local/opt/libpq/bin/psql` |
| `migrations_table` | no | Migration bookkeeping table left out of the comparison (default `seaql_migrations`) |
| `critical_action` | no | The action line printed for the data team on every critical change |
| `down_refuses_pattern` | no | Regex marking a down migration that refuses to run, so the change is roll-forward only. Unset: every migration reads "Not checked" |

## `env`

Drives the environment-variable comparison between the values files.

| Key | Default | Meaning |
|---|---|---|
| `values_path` | required | Dotted path to the plain env map inside each values file. It must be a map of name to value; a list or a string there makes that environment not verified |
| `secrets_path` | none | Dotted path to the secret env map (also a map of name to value); absent means the project keeps no secret map |
| `example_file` | none | File that lists the variables a developer sets locally, compared with the code reads |
| `read_patterns` | `["env::var\\(\\s*\"([A-Z0-9_]+)\"", "env!\\(\\s*\"([A-Z0-9_]+)\""]` | Regexes, one capture group each, that find variable names read by the code |
| `read_exclude` | `["tests/", "test/"]` | Path prefixes whose files are not searched for reads, so a variable only test code reads is not a finding |
| `external` | `[]` | `[{name, owner}]` variables set outside the repo (platform, toolchain), so a gap is not a finding and the name is never listed as read but not set, or set but not read |
| `intentional_differences` | `[]` | `[{name, envs, reason}]` variables that differ between environments on purpose |
| `optional` | `[]` | `[{name, reason}]` variables the code reads with a safe default and that no environment sets on purpose; listed under "Optional, unset by design", never a finding |
| `secret_pattern` | `SECRET\|TOKEN\|PASSWORD\|KEY\|DSN` | Regex on a variable name, case-insensitive; matching values are never shown in the report. Whatever the name, a URL that carries a password is shown with it redacted (`scheme://***@host/...`) |

## `platform`

| Key | Default | Meaning |
|---|---|---|
| `paths` | `["charts/*/templates/", "charts/*/Chart.yaml", "charts/*/Chart.lock", ".github/workflows/", "Dockerfile", "docker-compose"]` | Globs of files whose change is a platform change worth flagging in the promotion. Each is a path prefix; an entry with no `/` (such as `Dockerfile`) also matches by file name prefix at any depth, so `services/api/Dockerfile` counts. Changes are read from the merge base, so a file changed only on the target is not reported |

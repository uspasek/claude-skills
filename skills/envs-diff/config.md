# `.claude/envs-diff.json` reference

One file per project, committed at `<repo>/.claude/envs-diff.json`. Check it with
`python3 <skill>/scripts/config.py check`. Example: `examples/example.json`.

| Key | Required | Meaning |
|---|---|---|
| `title` | yes | Page title, e.g. `Wellness Envs Diff` |
| `envs` | yes | The environment ladder, lowest first: `[{"name": "DEV", "branch": "develop"}, ...]`. `name` is the column header, `branch` the deploying branch on `origin` |
| `repo` | no | The clone that holds those branches, absolute or relative to the main checkout, e.g. a submodule folder (default: the project itself) |
| `out_dir` | no | Where the run writes its files and keeps the artifact URL (default `.local/envs-diff`, keep it gitignored) |
| `plumbing` | no | Regex for merged branch names that only move code between environments (default: `promote/*`, `patch/*`, `sync/*` back-merges, the env branches and `<env>-<env>-sync`) |

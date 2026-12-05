# `.claude/raid.json` reference

One file per project, committed at `<repo>/.claude/raid.json`. Check it with
`python3 <skill>/scripts/config.py check`. Example: `examples/example.json`.

| Key | Required | Meaning |
|---|---|---|
| `name` | no | Human name, shown nowhere critical |
| `log_dir` | yes | Folder holding the entries, one subfolder per type, e.g. `raid` |
| `template` | no | Entry template (default `<log_dir>/TEMPLATE.md`) |
| `rubric` | no | Style contract for entry text (default `<log_dir>/rubric.md`) |
| `counters` | no | JSON of next IDs per type letter (default `<log_dir>/.state/counters.json`) |
| `id_check_refs` | no | Extra git refs a new ID must not exist on, e.g. `["origin/raid/inbox"]` |
| `base_branch` | yes | Branch the PRs target, e.g. `develop` |
| `tool_dir` | no | Folder the commands run from (default: repo root) |
| `commands.readme` | yes | Regenerates the index in `log_dir` |
| `commands.lint` | yes | Style gate, run before every commit |
| `commands.close` | no | Closes entries. Placeholders `{ids}`, `{by}`, `{status}`, `{note}` |
| `commands.neighbours` | no | Lists likely duplicates. Placeholder `{out}` |
| `commands.check_meeting` | no | Runs the meeting filter on one transcript or meeting id and prints the verdict. `{file}` |
| `commands.extract` | no | Extracts candidate entries from one transcript. `{file}`, `{out}` |
| `commands.extract_force` | no | `extract` that ignores the meeting filter, for a meeting the user confirmed. `{file}`, `{out}` |
| `commands.publish` | no | Republishes the generated page |
| `commit.add` | no | Commit message for a new entry. `{id}`, `{title}` (default `docs: add {id} {title}`) |
| `commit.close` | no | Commit message for closures. `{ids}` (default `docs: resolve {ids}`) |
| `meeting_overrides` | no | Where a person records include/ignore for one meeting id, e.g. `tools/raid/config.toml [classification] allow_ids / deny_ids` |
| `review_queue` | no | File listing meetings the scheduled run was unsure about |
| `published` | no | Where the page lives, e.g. `Confluence: <space> / <page>` |
| `rules` | no | List of project rules every change must follow |

Placeholders are filled before running; an optional flag whose value is empty is
dropped (e.g. no `--note` when there is no note).

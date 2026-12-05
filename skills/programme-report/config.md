# `.claude/programme-report.json` reference

One file per project, committed at `<repo>/.claude/programme-report.json`. Check it
with `python3 <skill>/scripts/config.py check`. Example: `examples/example.json`.

The deck tool, the voice guide and the deck notes live in the project, not in this
skill. The skill is the weekly workflow; the project says what its deck looks like.

| Key | Required | Meaning |
|---|---|---|
| `owner` | yes | First name of the person who writes, reviews and approves the report |
| `client` | yes | Who the deck is for, as written in the deck |
| `tool.dir` | yes | The deck tool's folder, relative to the main checkout |
| `tool.run` | yes | How to call it from `tool.dir`, e.g. `uv run python -m preport`. Must offer `latest`, `extract`, `history`, `diff`, `check`, `apply`, `pdf`, `version`, `publish`, `link` |
| `tool.setup` | no | Run once in `tool.dir` before anything, e.g. `uv sync -q` |
| `deck_name` | yes | Published deck file name, `{date}` is `DD.MM.YY`, e.g. `Client - Programme report_{date}.pptx` |
| `work_dir` | no | Gitignored working folder relative to the main checkout (default `.local/programme-report`) |
| `base_branch` | no | Branch the repo sources are read from (default `develop`) |
| `voice` | yes | Path to the owner's voice guide (tone, sentence shapes, section by section rules, never list) |
| `deck_notes` | no | Path to this deck's lessons: section kinds and their shapes, where each fact appears (consistency table), fonts, timeline caveats, slide patch style |
| `sources.meetings.download` | no | Command that fetches new transcripts, `{from}` is `YYYY-MM-DD`, run from the main checkout |
| `sources.meetings.dir` | no | Where the downloaded transcripts land |
| `sources.meetings.include` | no | Title terms that make a meeting relevant (client name plus workstream topics) |
| `sources.meetings.exclude` | no | Rules for titles to skip, in plain words |
| `sources.meetings.commercial` | no | The meeting that is the source for commercial and cross-workstream lines |
| `sources.meetings.limit_exit_code` | no | Exit code that means the download hit a rate limit (carry on without it) |
| `sources.meetings.notes` | no | Quirks, e.g. "file names carry UTC times" |
| `sources.repo_transcripts` | no | Folders on the base branch holding transcripts named `YYYYMMDD_...` |
| `sources.raid_dir` | no | RAID log folder on the base branch |
| `sources.jira.cloudId` | no | Atlassian cloud id for the MCP calls |
| `sources.jira.jql` | no | Query for the week, `{from}` is `YYYY-MM-DD` |
| `sources.jira.projects` | no | `{ "KEY": "what it is" }` |
| `copy_as_is` | no | Slide titles that are never drafted (finance and the like) |
| `never_commit` | no | Extra things that must never reach git, in plain words |
| `client_doc_skill` | no | Writing skill to follow for client-facing text |

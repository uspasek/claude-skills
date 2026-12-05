# `.claude/roadmap.json` reference

One file per project, committed at `<repo>/.claude/roadmap.json`. Check it with
`python3 <skill>/scripts/config.py check`. Example: `examples/example.json`.

| Key | Required | Meaning |
|---|---|---|
| `title` | yes | Text in the title band, e.g. `Acme Team  ·  Q4 2026` |
| `audience` | no | Who reads the board; keep the wording at their level |
| `board.url` | yes | FigJam board link, opened in the built-in browser |
| `board.page_id` | no | Page id (the `node-id` in the link), for checking you are on the right page |
| `board.parent_node_id` | yes | Node the timeline section lives in (a section or the page) |
| `board.section_name` | yes | Name prefix of the section this skill owns; any section starting with it is replaced on each build |
| `board.position` | no | `{x, y}` inside the parent for the first build; later builds reuse the old section's spot |
| `quarter.start` | yes | Monday of week 1, `YYYY-MM-DD` |
| `quarter.weeks` | yes | Number of working weeks shown |
| `quarter.holiday` | no | `{start, label, weeks}`: one extra column, e.g. `{"start": "2026-12-21", "label": "21 Dec to 1 Jan", "weeks": 2}`. It sits after the weeks, or between them when `quarter.weeks` carries on past `start`; `weeks` is how many calendar weeks it stands in for (default 1). Week numbers count working weeks only |
| `lanes` | yes | Ordered list: `{key, label, color}`; `band: true` draws the lane's items as one full-width band (hypercare); `separate: true` puts the lane below a gap and divider, with `note` as its label; `pills: false` hides customer/internal pills |
| `sources` | yes | Where to look each week: `transcripts` (folders), `raid` (folder), `jira` (`cloudId`, `queries` map of name to JQL), `slack` (`search` terms or `channels`), `programme_report` (folder) |
| `out_dir` | no | Run files and client data (default `.local/roadmap`, keep it gitignored) |

## Data file (`<out_dir>/data.json`)

Not committed. `key_dates`: `[{date, label}]`. `items`:
`{lane, title, start (YYYY-MM-DD, a weekday), weeks (may be fractional),
status (done|progress|testing|planned|hold), kind (customer|internal|both),
blocked (optional text)}`. `assemble.py lint` enforces the format rules.

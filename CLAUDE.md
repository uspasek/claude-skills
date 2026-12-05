# Mike's Skills plugin

Claude Code plugin. The repo is its own marketplace (`.claude-plugin/marketplace.json`); it is public on `uspasek/claude-skills`.

- Skills: `test-ticket`, `pr-review`, `implement-ticket`, `bug-internal`, `raid`, `programme-report`, `envs-diff`, `investigate`, `roadmap`, `promote` under `skills/`. Each configured skill keeps scripts in `scripts/` and reads all project values via `scripts/config.py` (reads `<project>/.claude/<skill>.json`, the file named after the skill folder). The new skills share one `config.py`; keep their copies identical, required keys live in its `REQUIRED` map.
- Never hard-code a repo, Jira site, env URL or status name in a script or SKILL.md. Add a config key and document it in that skill's `config.md`. Project tooling (RAID scripts, deck tools) and project prose (voice guides, deck notes) stay in the project; the config points at them.
- New deploy models / test runners: add a named `build_proof.strategy` or `old_vs_new.runner`, keep the old ones working.
- Keep `examples/` working: after a change, run `config.py check` and `build-proof.sh <real key> <env>` from a folder holding each example as `.claude/test-ticket.json`.
- Bump `version` in `.claude-plugin/plugin.json` on every release. Do not touch the two badges at the top of `README.md`: the `README badges` workflow sets them to the new version and date when the bump lands on `main`.
- No em or en dashes in any text.

---
name: raid
description: "Work with a project's RAID log (risks, assumptions, issues, decisions kept as markdown files in the repo): add an entry, close entries after a review, find duplicates, search it, check whether a meeting belongs (including untitled or unnamed recordings), run extraction on one meeting transcript, work the meeting review queue, or republish the generated page. Use when the user mentions the RAID log, a risk, assumption, issue or decision to log or close, or the published RAID page. Also `/raid init` to set a project up."
---

# RAID log companion (`/raid`)

The log lives in the project repo, one markdown file per entry with YAML
frontmatter. The published page (Confluence or similar) is generated from it;
never edit the page directly. Every change goes through a PR to the base branch.
Never bypass the PR gate.

`<skill>` below means this skill's base directory (printed when the skill loads).
Run every command **from inside the project's checkout**.

## 0. Project config

Everything project-specific lives in `<main checkout>/.claude/raid.json`. Read it
once at the start (`python3 <skill>/scripts/config.py path`, then read the file).
Field reference: `<skill>/config.md`. Worked example: `<skill>/examples/`.

| Config key | Used for |
|---|---|
| `log_dir` | Where the entries live (one subfolder per type) |
| `template`, `rubric`, `counters` | Entry template, style contract, next-ID counters |
| `id_check_refs` | Extra refs an ID must not already exist on (e.g. a branch a nightly job writes to) |
| `base_branch` | Where the PRs go |
| `tool_dir` | Where `commands.*` run from |
| `commands.*` | The project's own scripts: `readme`, `lint`, `close`, `neighbours`, `check_meeting`, `extract`, `extract_force`, `publish` |
| `meeting_overrides`, `review_queue` | Where a person's include/ignore call on a meeting is recorded, and the scheduled run's unsure list |
| `commit` | Commit message templates: `add`, `close` |
| `published` | Where the generated page lives, for telling the user |
| `rules` | Project rules every change must follow. Follow each one |

A `commands.*` value is a shell string run from `tool_dir`. Placeholders in braces
(`{ids}`, `{by}`, `{file}`, `{out}`, `{status}`, `{note}`) are filled in before
running; drop an optional flag whose value is empty. A command missing from the
config means that flow is not available in this project: say so, do not improvise
a replacement.

**No config** (`config.py` exits 3), or the user ran `/raid init`: set the project
up instead.
1. Find the log: a folder of markdown entries with `id:` and `type:` frontmatter,
   a template, a rubric or style guide, a counters file. Find the scripts that
   regenerate the index, lint entries, close entries, find neighbours, extract
   from a transcript, and publish (often a `tools/` folder and a CI workflow).
2. Write `.claude/raid.json` from `<skill>/examples/example.json`, and run
   `python3 <skill>/scripts/config.py check` until it prints `ok`.
3. Ask the user only for what the repo does not show (usually the commit message
   convention and any visibility rule). Then say the file needs committing through
   the project's usual branch flow. Stop there.

## Add an entry conversationally

1. Copy `template` (default `<log_dir>/TEMPLATE.md`) and fill the frontmatter
   from the conversation (`source.kind: manual`, who told you, where, when). Body:
   at most two sentences, following the style contract in `rubric`.
2. Take the next ID for the type from `counters` and bump that counter IN THE SAME
   COMMIT. Fetch first, and check the ID is free on the base branch and on every
   ref in `id_check_refs`; if it is taken anywhere, take the next free one and bump
   past it.
3. File name `<ID>-<kebab-title>.md` in the matching type folder. Regenerate the
   index with `commands.readme`.
4. Run `commands.lint` before committing. Fix every violation (dashes, filler,
   caps per the rubric); CI rejects it otherwise.
5. Branch, commit with `commit.add`, push, `gh pr create --base <base_branch>`.

## Close entries from a review

Run `commands.close` on a branch with the IDs, and `{by}` set to who closed them.
Typically issues go to resolved, risks to closed, decisions to decided, and an
assumption needs an explicit validated or invalidated status (`{status}`). Add
`{note}` for a specific reason (the style contract applies). The project's script
stamps the date, appends the dated bullet and regenerates the index; if it refuses
because one ID is wrong or inactive, fix the list, never force it. Commit with
`commit.close` and PR as usual.

## Find duplicates

Run `commands.neighbours` (`{out}` a scratch file). It lists, for every active
entry, the entries that look like the same problem. Review the pairs with the
user; a merge is a human decision, usually a closing bullet on one entry pointing
at the other.

## Search the log

`grep -ri "<term>" <log_dir> --include="*.md"`, or read the generated index in
`log_dir`. Cite entries by ID.

## Extract from one transcript now

1. **Check the meeting belongs first** when the project has `commands.check_meeting`
   (`{file}` the transcript path or meeting id). It runs the same meeting filter
   the scheduled extraction uses and prints the verdict (include, review,
   exclude or ignore), the named people, the emails and the overview.
2. **Untitled or unnamed recordings.** Recorders often give a meeting with no
   calendar entry a clock-time title ("Jul 29, 10:49 AM") or a generated one,
   and label voices "Speaker 1", "Speaker 2". A missing name is not proof that
   nobody from the project was there, so such a meeting must be judged on its
   content and end in review, never be dropped silently. If the project's check
   drops it because nobody is named, say so: that is a filter bug to fix, not a
   verdict. Show the user the overview and let them decide; never decide a
   review meeting yourself. Record the answer where `meeting_overrides` says
   (an allow or deny list keyed by meeting id) so the scheduled run agrees.
3. **Extract.** Run `commands.extract` with `{file}` the transcript and `{out}` a
   scratch file. If it skips the meeting because the filter did not include it,
   rerun with `commands.extract_force` only after the user confirmed it in step 2.
   Review the output with the user. Anything they accept goes in through the
   manual-entry flow above (a scheduled extraction would find it too; dedup keeps
   this safe).

If the project keeps a `review_queue` (meetings the scheduled run was unsure
about), work through it with step 2.

## Republish

Run `commands.publish`, or merge any change under `log_dir` to the base branch if
the project publishes on merge. Tell the user where the page is (`published`).

## Rules

Follow every entry in `rules` on every change, for example a field only a human
may set. When a rule and a user request collide, stop and ask.

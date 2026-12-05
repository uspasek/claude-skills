---
name: roadmap
description: "Keep a project's high-level roadmap timeline on a FigJam board up to date: read the board, work out what moved this week from meeting transcripts, Slack, Jira and the RAID log, then redraw it in one fixed format (status colours, customer or internal pills, key dates, a few real blockers, today line). Use when the user runs /roadmap, asks to update or refresh the roadmap or timeline, or a weekly scheduled run fires. Also `/roadmap init` to set a project up."
---

# Roadmap (`/roadmap`)

One timeline on a FigJam board, redrawn every week in the same format, so a
client lead (for example a programme director) can read where everything is in
one glance. The board is the source of truth: people edit it by hand between
runs, so every run reads it back first and only then applies what changed.

`<skill>` below means this skill's base directory (printed when the skill loads).
Run every command **from inside the project's checkout**.

## 0. Project config

Everything project-specific lives in `<main checkout>/.claude/roadmap.json`.
Field reference: `<skill>/config.md`. Example: `<skill>/examples/example.json`.

**No config** (`python3 <skill>/scripts/config.py path` exits 3), or the user ran
`/roadmap init`: ask for the board link and the section to own, open the board,
list the lanes the existing timeline uses, propose the config (quarter start
Monday, number of weeks, holiday column, lanes and colours, sources), confirm,
write it, run `config.py check`.

## What the board must look like (the format)

The format was set with the owner and is not up for reinterpretation. `build.js`
draws all of it; never hand-draw or restyle.

- **High level only.** One card per feature a client would recognise. Merge
  related small items into one card ("Event admin and booking views", "Meet the
  trainer v1.1 and v1.2"). No ticket IDs, no small bits and bobs. The linter warns
  above 16 cards a lane and 34 characters a title.
- **Five statuses, colour only:** Done (green), In progress (blue), In testing
  (yellow), Planned (white), On hold (grey). Nothing ahead of this week is in
  progress or in testing; future work is Planned. Built work is Done and sits in
  the weeks it was actually built, not where it was once planned.
- **Every card says who it is for:** a `customer`, `internal` or `both` pill.
- **Blockers are rare and real.** A red outline plus one short red line under
  the card: something outside the team that stops the item (an app release, an
  email template from another team, a legal or commercial decision, a vendor
  fix). Never UAT, QA, testing, review or "in progress"; those are normal
  delivery. Keep two to four on the board. Write what it waits on, e.g.
  "Partner app release 30 Nov", "CRM email template, or legal OK to go
  live without emails".
- **Next features show as Planned** in every product lane for the coming weeks,
  so no lane looks finished.
- **Key dates** are big pink chips in their own row (label plus date, e.g.
  "Workshop  25 Nov"), with lines down the lanes. Only client-level dates:
  go-lives, releases, board meetings, workshops, big sales.
- **Weeks read as date ranges** ("23 to 27 Nov"), week number underneath, past
  weeks faded, this week dark with "this week", red Today line.
- **A separate team's work** sits in its own lane below a gap and divider.
- Plain words, no em or en dashes, no internal jargon the reader would not know.

## Steps

1. **Worktree and paths.** Follow the project's worktree rule if it has one.
   `OUT="$(python3 <skill>/scripts/config.py get out_dir --default .local/roadmap)"`
   relative to the main checkout. Keep `$OUT` gitignored: it holds client data.

2. **Read the board back.** Open `board.url` in the built-in browser pane (it is
   signed in to Figma; the `figma` Plugin API global is on the board page).
   `python3 <skill>/scripts/assemble.py extract` writes `$OUT/extract.run.js`;
   pass its full text to the browser JavaScript tool. Save the returned JSON
   (drop `section`) as `$OUT/board-<date>.json` and copy it to
   `$OUT/data.json`. If the section is missing, start from the last
   `$OUT/data.json`. The board wins over the last data file: hand edits are
   intentional.

3. **Find what changed since the last update** (the section name holds its date).
   Spawn one reader subagent for the transcripts so their text stays out of the
   main context, and do the rest yourself:
   - `sources.transcripts`: every transcript since the last update, read in full,
     newest wins. Ask for: features that shipped, moved to testing, started or
     slipped; new or cleared blockers (who it waits on, needed by when); new key
     dates; new features agreed for the coming weeks.
   - `sources.jira`: run each JQL in `queries` for current statuses. Jira status
     maps: Done/Closed to done; In Progress/In Review to progress; QA/UAT
     Approved/Ready for UAT/QA Approved to testing; To Do/Ready for Dev/Backlog
     to planned; anything "on hold" to hold.
   - `sources.slack`: search the terms (or the channels) for the same window.
   - `sources.raid`: open issues and risks dated since the last update.
   - `sources.programme_report` if set: the latest deck's milestones.
   Calls and Slack beat Jira when they disagree and are newer.

4. **Update `$OUT/data.json`.** Apply the format rules above. Typical moves:
   flip statuses; move a finished card to the weeks it was built; turn an
   in-progress card that slipped into Planned in its new weeks; add a blocker
   only if it is real and external; remove a cleared one; add next features as
   Planned; add or drop key dates. When `quarter.weeks` is used up, stop and ask
   the owner before starting a new quarter (new `quarter.start` and section).

5. **Lint and build.**
   `python3 <skill>/scripts/assemble.py build --data $OUT/data.json` (add
   `--today YYYY-MM-DD` when not run on the day). Fix every ERROR it prints and
   rerun; read the warnings. It writes `$OUT/build.run.js`; pass its full text to
   the browser JavaScript tool. It replaces the section in place.

6. **Check it.** Screenshot the section zoomed out, then zoomed in on this week
   and the next two. Screenshots lag the render, so take a second one before
   judging. Look for clipped card or blocker text and overlapping chips; shorten
   the text in the data and rebuild rather than nudging nodes by hand.

7. **Report** in a few short bullets: done this week, slipped, new, blockers
   added or cleared, key dates changed. Write the same to `$OUT/changes-<date>.md`.

## Unattended weekly run

When a scheduled run fires, do steps 1 to 7 without asking. Do not invent
dates or features: if a source is unclear, leave the card as it is and list the
question in the report. If the browser pane or Figma is not reachable, stop and
report that; never fall back to a different board or an image.

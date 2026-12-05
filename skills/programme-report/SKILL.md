---
name: programme-report
description: Build the weekly programme report deck (a PowerPoint that is rolled forward from last week's deck) in the report owner's voice. Copies last week's deck from the synced reports folder, rolls the dates, RAG and Today line forward, drafts the text from the week's meetings, RAID log and Jira, reviews it with the owner slide by slide, writes review versions to a Drafts folder, publishes the final deck and returns the PowerPoint online link for leadership review. Use when the user runs /programme-report, asks for this week's programme report or weekly report deck, or asks to export the reviewed report as PDF (/programme-report pdf). Also `/programme-report init` to set a project up.
---

# Weekly programme report

The owner's weekly deck for the client: same slides every week, mostly new text.
This skill does the routine parts with the project's deck tool, drafts the text
in the owner's voice, and leaves the leadership review and sending to the owner.

`<skill>` below means this skill's base directory (printed when the skill loads).
"The owner" is config `owner`, "the client" is config `client`.

## 0. Project config

Everything project-specific lives in `<main checkout>/.claude/programme-report.json`.
Read it once at the start (`python3 <skill>/scripts/config.py path`, then read the
file). Field reference: `<skill>/config.md`. Example: `<skill>/examples/`.

| Config key | Used for |
|---|---|
| `owner`, `client` | Who reviews and approves; who the deck is for |
| `tool.dir`, `tool.run` | The project's deck tool and how to call it (`$PR` below) |
| `tool.setup` | Command run once in `tool.dir` before anything else |
| `deck_name` | The published deck's file name, `{date}` is `DD.MM.YY` |
| `work_dir` | Gitignored working folder, relative to the main checkout |
| `base_branch` | Branch the repo transcripts and RAID log are read from (default `develop`) |
| `voice` | The owner's voice guide. **Read it before drafting anything** |
| `deck_notes` | This deck's lessons: section kinds, where each fact appears, fonts, timelines, slide patches. **Read it before drafting** |
| `sources` | Where the week's evidence comes from (step 3) |
| `copy_as_is` | Slides that are never drafted (e.g. finance) |
| `never_commit` | What must never reach git |
| `client_doc_skill` | Writing skill to follow for client-facing text, if any |

**Read `voice` and `deck_notes` before drafting.** The voice guide is the
difference between a draft the owner can send and one they rewrite.

**No config** (`config.py` exits 3), or the user ran `/programme-report init`:
set the project up instead of building a deck.
1. Find the deck tool in the repo (a folder whose README describes `latest`,
   `extract`, `apply`, `check`, `publish` and friends) and how it is run.
2. Ask the user for: owner, client, the deck name pattern, the meeting sources
   and title terms, the Jira query, which slides are copied as they are, and
   where the voice guide and deck notes live (offer to start them from the
   last four decks).
3. Write `.claude/programme-report.json` from `<skill>/examples/example.json` and
   run `python3 <skill>/scripts/config.py check` until it prints `ok`. Say the file
   needs committing through the project's usual branch flow. Stop there.

## Hard rules

- **Never touch an existing deck.** Review versions go to
  `Drafts/DD.MM.YY/` (`..._DD.MM.YY vN.pptx`, one new file per fix). The only
  write to the reports folder itself is the one clean `deck_name` file, made
  by `publish` once the owner says final. Every write refuses to overwrite.
  No moving, renaming, archiving or deleting: old decks and versions are the
  record.
- **Nothing reaches the shared folder before the owner says ok** to the review.
- **Never commit** decks, drafts, history, transcripts or anything in the work
  folder, nor anything in `never_commit`.
- **Client voice:** the deck goes to the client. Follow `client_doc_skill` if
  set, and the voice guide: no em or en dashes, no tracker IDs.
- **Commercial lines** (SOWs, budgets, proposals, start dates for unsigned
  work) only from the owner's notes or the `sources.meetings.commercial`
  meeting. Never inferred from delivery meetings.
- **Sources are cited in the review, never in the deck.**
- **`copy_as_is` slides** are not sections and are copied as they are. If the
  owner pastes new figures, tell them to update those tables in PowerPoint
  online; do not edit them.

## Setup (every run)

```sh
MAIN=$(git worktree list | head -1 | awk '{print $1}')   # main checkout
TOOL=$MAIN/<tool.dir>                                     # or the worktree copy if newer
cd $TOOL && <tool.setup>
PR="<tool.run>"                                           # e.g. uv run python -m mytool
```

- Report date: the argument (`/programme-report 13.10.26`) or Monday of this
  week. `DATE=DD.MM.YY`.
- Work folder: `WORK=$MAIN/<work_dir>/$DATE` (gitignored). Create it.
- Last deck: `LAST=$($PR latest)`. Its date is the last report date; the
  evidence window runs from that date to now.
- If the `deck_name` file for `$DATE` already exists in the folder, stop and
  tell the owner. Do not pick another name.

## Step 1: What leadership changed last week

If `$MAIN/<work_dir>/<last date>/approved.json` exists:

```sh
$PR diff $MAIN/<work_dir>/<last date>/approved.json "$LAST"
```

These are the edits made after the owner approved (leadership review in
PowerPoint online). Summarise them in one line at the top of the review, and
treat the edited wording as the strongest voice example there is.

## Step 2: Baseline and history

```sh
$PR extract "$LAST" -o $WORK/baseline.json
$PR history -o $WORK/history.json
```

`baseline.json` is last week as it ended up (after leadership edits).
`history.json` has every past value of every section (voice examples) and the
length budgets. For voice, read the same section over the last four weeks.

## Step 3: Gather the week (in parallel)

Dispatch one subagent per source group. Each returns dated facts, one per
line, each with its citation (meeting file + timestamp, RAID id, Jira key),
and nothing it cannot cite. Window: last report date to now.

1. **The owner's notes** from the command, if any, including emails or
   messages they paste. Highest trust, and a valid source for commercial lines.
2. **Meeting transcripts** (`sources.meetings`): run `download` (in a
   subshell, so `$PR` keeps running from `$TOOL`), with `{from}` as
   `YYYY-MM-DD`, then read the files in `dir` dated in the window whose title
   contains any `include` term. Working sessions often lack the client's name
   in the title, which is why `include` also lists workstream topics. Apply
   every `exclude` rule (other clients have similar calls). List any skipped
   title that looked relevant in the review. Check `notes` for file-name
   quirks (time zones). If `download` exits with `limit_exit_code`, carry on
   with the other sources and say so in the review.
3. **Repo transcripts** on `origin/<base_branch>` (fetch first): each folder
   in `sources.repo_transcripts`, file names start `YYYYMMDD_`.
4. **RAID log** (`sources.raid_dir`, if set):
   `git log origin/<base_branch> --since=<YYYY-MM-DD> --name-only -- <raid_dir>`
   and read the entries added or changed.
5. **Jira** (`sources.jira`, Atlassian MCP with `cloudId`): run `jql` with
   `{from}` filled in, fields summary, status, issuetype. `projects` says what
   each key means.

**Gather again before the review and before publishing.** Transcripts keep
landing all day (the commercial call, client dailies), and a morning draft
misses them. Before step 5, and again before `publish`, fetch the base branch
and re-run the meeting download for anything newer than the last gather, and
fold it in.

## Step 4: Draft

Copy `baseline.json` to `$WORK/draft.json` and edit the values only. Ids and
kinds stay exactly as extracted. `apply` checks the whole draft before writing
anything and refuses unknown or duplicate ids and values of the wrong shape.
The section kinds and their shapes are in `deck_notes`.

Sections whose value you leave exactly as extracted are not rewritten at all,
so their formatting (line breaks, links, superscript ordinals, sub-bullets)
survives untouched. Change a section only when its words change. When a
changed section had such formatting, `apply` warns: check that box in the
preview.

- **Start from last week.** Keep what is still true word for word, update what
  changed, drop what is done, add what is new. See the voice guide on week to
  week change.
- **RAG is the owner's call.** Propose a change only with a one-line reason.
- A planned milestone date that has passed with no actual date: flag it to
  the owner, do not guess.

Then run the **consistency pass** before `check`. Every fact appears on
several slides, and the owner should never have to point out the same thing
twice. For each fact that changed this week, update every place it appears in
the same pass, using the "where each fact appears" table in `deck_notes`.
Then search the draft (and any slide patch) for the old wording and for "TBD",
and fix every hit. When the owner flags something on one slide, apply the
same fix everywhere it occurs before showing them anything.

```sh
$PR check $WORK/draft.json --history $WORK/history.json
```

Budgets come from recent decks only (older layouts held more). A character
flag almost always means the text will spill in the preview: shorten it. A
row or bullet count flag is a prompt to look closely at that box in the
preview, not an error. The preview (step 6) is the final word.

## Step 5: Review with the owner

In chat, short. At the top: the leadership-edits line (step 1), RAG changes
proposed, milestone dates flagged, any source that failed. Then one block per
slide that changed:

```
**<Slide title>**
<Section name>
  before: ...
  after:  ...
  sources: 20261006 Client Daily 09:31, PRJ-412, R-031
```

Unchanged sections: one line per slide listing them, so the owner can see
nothing was missed. Wait for "ok" or edits. Apply edits to `draft.json` and
show only the changed blocks again. Repeat until ok.

## Step 6: Preview, then write

Preview first, in the work folder, so a layout problem never reaches the
shared folder:

```sh
$PR apply "$LAST" $WORK/draft.json --date $DATE --out-dir $WORK/preview
$PR pdf "$WORK/preview/<deck_name for $DATE>" $WORK/preview.pdf --online-fonts
pdftoppm -r 110 -png $WORK/preview.pdf $WORK/page
```

`apply` tidies the layout on every run; do not redo that by hand. `pdf`
drives PowerPoint desktop and falls back to another engine when it cannot;
say in the review which engine rendered the preview.

**Always preview with `--online-fonts`.** PowerPoint online usually lacks the
deck's brand fonts and falls back to a wider face, so text that fits on the
desktop spills online. `deck_notes` says which fonts and why.

Read every page image, every slide, not only the ones you changed. Every
line of every box must be fully visible with clear space before the next box:
nothing cut off, overlapping the next table, or pushed off the slide. Then do
a **UI pass** on every slide: equal gaps between stacked boxes, matching left
edges, one font per table column, headings styled alike, no text crossed by a
timeline line, no label colliding with another, no stale "TBD". A box that
only just fits counts as a spill. If anything does not fit, cut words (drop a
clause, merge or remove a bullet) until it fits with room to spare; never
shrink fonts or move boxes. Then preview again: first
`rm -rf $WORK/preview $WORK/preview.pdf $WORK/page-*.png` (the tool never
overwrites, so a stale preview blocks the next one).

If the preview forced any wording change after the owner's ok, show them just
those lines (before / after) and get a second ok. Nothing they have not
approved goes to the shared folder.

Any edit made after `apply` (a later fix, a hand-patched shape) gets the same
`--online-fonts` preview and full page read before it is written.

**Slide changes the draft cannot express** (a rebuilt timeline, a marker line,
relabelled bars) go in a script in the work folder, `$WORK/slide_patch.py`,
that takes the applied deck and writes the patched one. Run it after every
`apply`, preview the patched file, and `version` that file. Keep these
changes minimal and in the deck's own style: same fonts, sizes and colours as
the neighbouring shapes, nothing decorative (see `deck_notes`). They carry
over by themselves, because next week starts from the published deck.

When the preview is clean, write it as the first review version. It goes to
`Drafts/DD.MM.YY/` in the reports folder, not next to the real decks:

```sh
V=$($PR apply "$LAST" $WORK/draft.json --date $DATE --version)
$PR link "$V"
```

**Fixes after that are always a new version, never an edit in place.** Once
the owner has a version open in PowerPoint online, its session keeps its own
copy and saves it back over anything written to that file, so they see no
change. Make the fix on a copy in the work folder (re-`apply` with
`--out-dir`, or patch the previous version's copy), preview it with
`--online-fonts` and read every page, then:

```sh
V=$($PR version $WORK/fixed.pptx --date $DATE)   # next vN
$PR link "$V"
```

When the owner says final, publish the last version into the reports folder
under the clean name, and keep the snapshot for next week's leadership diff:

```sh
NEW=$($PR publish --date $DATE)
$PR extract "$NEW" -o $WORK/approved.json
$PR link "$NEW"
```

The published deck is the one leadership edits, `latest` finds and next week
builds on. Drafts never count as a week's deck.

Any `warning:` lines (the date is past the last month on a timeline, or a
rewritten box lost formatting) go to the owner.

`apply` also refuses a report date on or before last week's, and one more
than a week ahead (a likely typo: a deck it writes can never be replaced by
the tool). For a genuinely later date, add `--allow-future`.

## Step 7: Hand over

Every version and the published deck: give the owner the link and open it in
their browser (`open "<link>"`). The sync client needs a minute to upload; if
the link 404s, wait and retry once. If it still fails, the tool's folder
address is wrong: open the folder online, copy its address, fix the tool's
config, and tell the owner.

For a review version, tell them in a few bullets what changed and anything
flagged, and ask for "final" or fixes. After `publish`, tell them it is ready
to share with the leadership team.

## /programme-report pdf (after leadership review)

```sh
DECK=$($PR latest)
$PR pdf "$DECK" "$HOME/Downloads/<deck name with .pdf>" --engine powerpoint
```

Exports the reviewed version (leadership edits have synced down) through
PowerPoint desktop, on a temporary copy, so the shared file is never opened.
`--engine powerpoint` makes sure the client PDF never silently comes out of
another engine. Refuses to overwrite an existing PDF. The owner can still
export from PowerPoint online instead; both give the same file.

## When the deck changes shape

Sections are found by header text and shape names, not position, so a rebuilt
or reordered slide keeps working. `extract` lists any table it does not know
under `unrecognised`; mention new ones to the owner and leave them as they
are. A new workstream slide that reuses the standard tables is picked up
automatically.

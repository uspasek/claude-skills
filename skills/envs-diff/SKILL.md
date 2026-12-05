---
name: envs-diff
description: "Show what differs between a project's deployed environments (for example DEV, UAT, PROD) as one compact page published as an artifact: which changes are on which environment, what each change does, and its PRs. Use when the user runs /envs-diff, or asks what is on an environment, what differs between environments, what is waiting to be promoted, or whether two environments are the same. Also `/envs-diff init` to set a project up."
---

# Envs diff (`/envs-diff`)

One page, one screen: a timeline of the environments, then one table of every
change that is not on all of them. Published as an artifact, and the same
artifact is updated on every run so the link never changes.

`<skill>` below means this skill's base directory (printed when the skill loads).
Run every command **from inside the project's checkout**.

## 0. Project config

Everything project-specific lives in `<main checkout>/.claude/envs-diff.json`.
Field reference: `<skill>/config.md`. Example: `<skill>/examples/example.json`.

**No config** (`python3 <skill>/scripts/config.py path` exits 3), or the user ran
`/envs-diff init`: set the project up. Find the clone that deploys (the repo
itself, or a submodule), list its long-lived branches with
`git ls-remote --heads origin`, propose the environment ladder lowest first
(for example `develop` DEV, `uat` UAT, `main` or `master` PROD), ask the
user to confirm or correct it and the page title, write the file, then run
`config.py check`.

## Steps

1. **Collect the facts.**

   ```sh
   OUT="$(python3 <skill>/scripts/config.py get out_dir --default .local/envs-diff)"
   mkdir -p "$OUT"
   python3 <skill>/scripts/collect.py > "$OUT/collect.json"
   ```

   It fetches each environment branch, pins each to a SHA once, and lists
   every feature PR that is not on all of them, with the environments it is on.
   A PR that reached an environment by cherry-pick counts as there. Promotion
   (`promote/*`), patch (`patch/*`), back-merge (`sync/*`) and environment sync
   merges are plumbing and never listed. A missing branch drops its column. It
   reads `origin/*` refs only. It takes a few seconds per PR (one `gh` call each).

2. **Write the areas** to `$OUT/areas.json`: a list of
   `{"area": "...", "bullets": ["..."], "prs": [101, 102]}`. Read each PR's
   title and body in `collect.json` to write them. This is the only part that
   is judgment; every fact on the page comes from `collect.json`.

   - **Every PR in exactly one area.** The renderer refuses otherwise.
   - **Group PRs that are one change**: the same ticket, or follow-up fixes to
     the same feature. Keep each area's PRs on the same environments. If a
     feature's PRs are split (some promoted, some not), make two areas. The one
     exception is the same change landed separately on two branches (one PR to
     the lowest branch, another straight to production): that is one area.
   - **Area name: 1 to 3 words, saying what the change is.** "Trainer
     profiles", "Bookings backfill", "Debug console", "IP restriction removed".
     Never a generic bucket: no "Ops", "Config", "Chore", "Misc", "Fixes",
     "Infra". Never a ticket ID or branch name.
   - **Bullets: 1 to 4, short, plain.** What changes and for whom, the way a
     product person would say it. No PR numbers, ticket IDs, file names or code
     terms. No em or en dashes.
   - CI-only or test-only PRs join the feature they serve rather than getting
     their own row.

3. **Render.**

   ```sh
   python3 <skill>/scripts/render.py "$OUT/collect.json" "$OUT/areas.json" "$OUT/envs-diff.html"
   ```

   A warning that an area mixes environments means step 2 grouped wrongly,
   unless it is the separately landed case. Fix and re-render.

4. **Publish to the same artifact.** The URL lives in `$OUT/artifact-url`.
   - File exists: `Artifact` action `read` on that URL, then publish
     `$OUT/envs-diff.html` with `url` set to it.
   - No file: publish with `icon: "layers"`, then write the returned URL to
     `$OUT/artifact-url`.

5. **Reply in a few lines**: the link, then one line per timeline gap
   ("DEV is 17 PRs ahead of UAT", "UAT = PROD"), and anything collect.py could
   not resolve (a PR with no title means `gh` failed for it).

## The page (do not drift)

- **Timeline**: each environment with "Last changed <date>". Between each
  pair: "N PRs to promote", "Same" (identical code), or "Nothing to promote"
  (the higher one has changes of its own but lacks nothing from the lower).
- **Table**: `#`, Area, one column per environment, What changes, PRs.
  Environment cells: purple "Only here" when the change is on that one
  environment only, green tick when it is there and somewhere else too, empty
  grey when it is not there. PRs are chips linking to GitHub, title on hover.
- **Legend** under the table. Only areas that differ are listed.
- Compact: capped at 1280px wide, fits one laptop screen for a screenshot.
- Never show commit SHAs, branch names, subtitles or explanatory text.

Design changes go in `template.html` (look) and `scripts/render.py` (structure).

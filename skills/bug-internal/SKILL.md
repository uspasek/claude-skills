---
name: bug-internal
description: "Raise an internal bug in Jira under the project's internal bugs epic, from an unstructured report. Use when the user runs /bug-internal, says raise/log/file a bug, or hands over testing notes that describe something broken. Also `/bug-internal init` to set a project up."
---

# Raise an internal bug (`/bug-internal`)

Turn an unstructured report into one Jira bug a developer can pick up and work on
without asking a single follow-up question. Short is the point. A ticket nobody
scrolls past beats a thorough one nobody reads.

`<skill>` below means this skill's base directory (printed when the skill loads).
Run every script **from inside the project's checkout**: they find the project's
config from the current directory.

## 0. Project config

Everything project-specific lives in `<main checkout>/.claude/bug-internal.json`.
Read it once at the start (`python3 <skill>/scripts/config.py path`, then read the
file). Field reference: `<skill>/config.md`. Worked example: `<skill>/examples/`.

| Config key | Used for |
|---|---|
| `jira.site`, `jira.cloudId` | Every Jira call; `cloudId` for every Atlassian MCP call |
| `jira.project`, `jira.issue_type`, `jira.parent_epic`, `jira.labels` | The fixed target every bug lands on |
| `jira.epics_jql` | Which epics a bug can be related to (step 7) |
| `jira.keychain_service` | Where the API token for uploads lives |
| `envs` | The environment tokens allowed in the title, banner and Environment field |
| `local_env_note`, `promotion_doc` | Why local is not a bug environment, where the promotion path is written up |
| `surfaces` | Where the bug was seen (app shell, emulator, plain browser) |
| `duplicate_search_paths` | Repo folders that also track bugs, searched in step 2 |
| `priorities` | The priority scale and when each level applies |

**No config** (`config.py` exits 3), or the user ran `/bug-internal init`: set the
project up instead of raising a bug.

1. Read the repo: `git remote`, any environment or promotion docs, the CI deploy
   workflows (which branches deploy which environment), any in-repo bug or work-item
   folders.
2. Read the Jira project (MCP): its key, issue types, the epic internal bugs live
   under, the labels in use, the priority scheme.
3. Write `.claude/bug-internal.json` from `<skill>/examples/example.json` and run
   `python3 <skill>/scripts/config.py check` until it prints `ok`.
4. Ask the user only for what neither source gives (usually: the parent epic, the
   surfaces). Then say the file needs committing through the project's usual
   branch flow. Stop there; do not raise a bug in the same turn.

## First run on a new machine

Two things, both per-person, neither in the repo:

1. **The Atlassian connector, authenticated as you.** Everything except the file
   upload goes through it. Without it, stop and say so rather than half-filing.
2. **A Jira API token in the keychain**, for the upload. `attach.sh` prints the
   exact setup when it is missing, and refuses to upload rather than authenticate
   as the wrong person.

Both are per-user on purpose. Tickets are then reported by whoever actually
raised them, and nobody is filing under someone else's name.

## Fixed target, never negotiated

| Setting | Value |
|---|---|
| Site / `cloudId` | `jira.site` / `jira.cloudId` |
| Project | `jira.project` |
| Issue type | `jira.issue_type` (default `Bug`) |
| Parent epic | `jira.parent_epic` |
| Labels | `jira.labels` |

Every bug raised by this skill lands under the parent epic. If the user asks for a
different epic or project, stop and confirm before doing it, then say plainly that
it left the normal path.

## Flow

### 1. Read the input

Accept anything: a paragraph, a Slack paste, a voice-note transcript, bullet
scribbles. Do not ask the user to restructure it. That is this skill's job.

### 2. Duplicate check (before anything else)

Two places, because the same bug often gets tracked in both:

```
searchJiraIssuesUsingJql  jql: project = <jira.project> AND parent = <jira.parent_epic> ORDER BY created DESC
                          fields: ["summary", "status", "resolutiondate"]   <- keep it narrow
grep -ril "<the screen> <the symptom>" <each duplicate_search_paths entry>
```

Always pass a narrow `fields` list. The default pulls every description in the
epic, which grows without limit as bugs accumulate.

**Search the whole epic, closed bugs included.** Never narrow the JQL with
`statusCategory != Done` or similar. A bug that was fixed and has come back is
the single most useful thing this check can find, and filtering the closed ones
out is exactly how it gets missed. `status` is in the field list so the state of
every match is visible without a second call.

**Compare titles first, then symptoms.** Read every existing title under the epic
and ask whether any of them describes the same thing in different words. Titles
follow `[ENV] Area: what is broken, where`, so two reports of one bug usually
share the area and the screen even when the wording differs. Same area plus same
screen is enough to stop and check, it does not have to be a word-for-word match.

**Ignore the environment prefix when matching.** The same defect seen on two
environments is one bug, not two. If a match differs only by environment, comment
on the existing ticket saying it also reproduces there rather than opening a second
one.

The repo check (`duplicate_search_paths`) is not optional either, when the config
lists any. The first bug ever raised through this skill on one project had already
been written up in the repo from the same recording, and the Jira search came back
clean because the epic was empty.

**What a match means depends on whether it is still open.**

*Still open*: any status that is not Done or resolved. This is a duplicate.
Show it to the user and ask whether to comment there instead of opening a second
ticket. Do not decide this alone.

*Already Done and resolved*: this is a **recurrence, not a duplicate, and it
gets a brand new bug.** Never reopen the closed one, never comment on it and
leave it at that, never change its status. Raise the new bug through the normal
flow and link it back to the closed one (step 7).

A closed bug is a record of a fix that shipped. Reopening it overwrites that
record: the original close date, the build it was fixed in, and the fact that it
came back all collapse into one ticket that reads as though it was simply never
finished. A new ticket per recurrence keeps each return countable, so "this is
the fourth time the confirm button has broken" is something the backlog can
answer rather than something someone has to remember.

Tell the user which closed bug it matches and that a new one is being raised
against it, then carry on. This one does not need approval: the new ticket
still goes through the normal draft-and-approve step, and no existing ticket is
being touched.

If the match is Done but there is real doubt that it was ever actually fixed
(closed as "cannot reproduce", closed with no fix, closed the same day it was
raised), say so and ask. That is the one case where the user may want the old
ticket reopened instead, and it is their call, not yours.

### 3. Gap check

A developer cannot start without these. If one is missing from the input, ask for
it:

- **URL** where it happens
- **Environment**: one of the `envs` tokens (see the environment rules below). It
  is needed for the title, so it is never left to the draft stage
- **Surface**: one of the `surfaces` (see the surface rules below). Ask this every
  time, even when the report reads as though it is obvious
- **Build state** the app was in when it was found (see below)
- **Steps** that led to it
- **Expected** result
- **Actual** result

If the user hands over a screenshot or a screen recording, read it before asking
anything. Half the gaps are usually answered in the file, and a video is evidence
rather than decoration. For a recording, `frames.swift` pulls stills out of it
without needing ffmpeg (macOS):

```sh
swift <skill>/scripts/frames.swift <video> /tmp/frames n:14
```

Watch the width trap. A recording that shows a device frame is wider than the
viewport it captured, because the bezel is part of the image. Measure the screen
interior before quoting a viewport width. Quoting the video's width as the
viewport once sent an investigation chasing the wrong hypothesis for a week.
Emulators that draw a bezel are always subject to this.

A bezel in the evidence is a hint about the surface, never the answer. An
emulator session and a real device look much the same in a screenshot, and two
emulated platforms look much the same as each other. Ask.

Everything else is nice to have. Ask about the missing must-haves in **one**
round, four questions maximum, then move on. If something is genuinely inferable
from the input, state the assumption in the draft rather than spending a question
on it.

### 4. Draft

Read `<skill>/ticket-template.md` and fill it in, with the config values in place
of its config placeholders. Show the whole thing in chat, field values included,
exactly as it will land. Nothing goes to Jira yet.

### 5. Approve

Wait for the user's go-ahead. Creating a Jira issue is visible to the whole team,
so it is never done off the back of an assumption.

**Ask who to assign it to, in the same message as the draft.** Every bug gets an
assignee question: do not guess one from git blame or from who fixed the area
last time, and do not create the issue unassigned without having asked. If the
user answers with a name, set it at creation (or with `editJiraIssue` straight
after). If they say leave it, unassigned is fine and is not a gap to fix later.

### 6. Create

The field values come from the template's frontmatter, the description from
everything below it.

```
createJiraIssue
  cloudId:        <jira.cloudId>
  projectKey:     <jira.project>
  issueTypeName:  <jira.issue_type>
  summary:        [<ENV>] <title>
  contentFormat:  markdown
  description:    <the six sections, in order>
  additional_fields: {
    "parent":      {"key": "<jira.parent_epic>"},
    "labels":      <jira.labels>,
    "priority":    {"name": "<one of priorities>"},
    "environment": "<CAPS TOKEN>, <surface>. <the rest of the one-line environment>"
  }
```

Two things that can bite:

- **`environment` rejected as a plain string.** The Jira v3 API sometimes wants
  rich text. Retry that one field as ADF:
  `{"type":"doc","version":1,"content":[{"type":"paragraph","content":[{"type":"text","text":"<env>"}]}]}`
  If it still refuses, drop the environment into the first line of the
  description and say so.
- **`parent` silently not applied.** Always verify after creating:
  `getJiraIssue` with `fields: ["parent","environment","labels","priority"]`.
  If the parent did not stick, fix it with `editJiraIssue` rather than leaving an
  orphan bug in the backlog.

### 7. Link the feature epic, and any bug this one recurs from

The bug lives under the parent epic. It also gets a **`Relates` link to the epic
that owns the broken feature**, so it shows up for whoever is working that area
rather than sitting in a bug pile nobody browses.

```
createIssueLink  type: "Relates"  inwardIssue: <the bug>  outwardIssue: <the epic>
```

Pick the epic from the live list, never from memory, because the roster changes:

```sh
<skill>/scripts/epics.sh
```

**Use the script, not the MCP JQL tool.** That tool returns full epic
descriptions whatever field list you ask it for, which on a real project was
about 107,000 characters, some 27,000 tokens, on every run. The script asks the
REST API for two fields and prints about a hundredth of that. Same information,
far cheaper.

Match on the feature area the bug is in, not on where you think the fix lands. A
scrolling defect on the availability screen relates to the availability epic even
if the cause turns out to be a shared stylesheet. If two epics fit, pick the one
that owns the screen the user was on. If none fits, or it is a coin toss, say so
and ask rather than linking something plausible.

**`Relates` only.** Never `Blocks`, never `Duplicate`, and never change the
parent: the parent epic stays the parent in every case.

**If step 2 found a closed bug this one has come back from, link that too:**

```
createIssueLink  type: "Relates"  inwardIssue: <the new bug>  outwardIssue: <the closed bug>
```

`Relates` again, deliberately. `Duplicate` reads as "close this one, the other
covers it", which is the opposite of the point: both tickets stay open on their
own terms, one closed and one live, and the link is what makes the pair visible.
`Blocks` and `Cloners` are wrong for the same reason.

Link every earlier occurrence, not just the most recent one. If the closed bug
already carries links to its own predecessors, the new bug relates to all of
them. A chain where each ticket only knows the one before it means nobody can
count the recurrences without walking it end to end, and the count is the whole
reason for doing this.

Then say the count out loud in the handback: "third occurrence, previous ones
<KEY> and <KEY>". A number in front of the user is what turns a recurring bug
into a decision about the underlying cause.

### 8. Attach the evidence

**Every screenshot, image or video the user provided goes onto the issue. This is
not optional and it is not something to hand back as a chore for the user.**

```sh
<skill>/scripts/attach.sh <ISSUE-KEY> "/path/to/recording.mov" /path/to/shot.png
```

**A pasted image has no file path. Extract it, do not give up.** Images pasted
into chat are never written to disk, so there is nothing to hand `attach.sh`.
Searching the filesystem for them finds nothing and proves nothing. They are in
the session transcript as base64, and `extract-pasted.sh` pulls them back out:

```sh
<skill>/scripts/extract-pasted.sh "$SCRATCHPAD/shots"
```

It writes `pasted_0.png`, `pasted_1.png` and so on in paste order across the
**whole** session, so the list includes images from earlier turns and any image
you yourself read back (a Read echoes into the transcript and reappears as a
duplicate). Read each file, work out which is which, rename them to what the
description calls them, then attach. Never attach `pasted_N.png` unread.

Telling the user to drag the files in is the last resort, and it is only honest
after this has been tried. Handing a screenshot back as the user's chore when it
was sitting in the transcript the whole time is the failure this exists to stop.

Attach the original file the user gave you, at full quality. If it was a screen
recording and you cut stills out of it to make a point, attach those too, named so
the point is obvious. A dev should not have to scrub a 16 second video to find the
one frame that matters.

The script needs a Jira API token, once, set up by the user (it prints the exact
commands if it is missing). If it is not set up, say so plainly in the handback,
name the files that did not make it across, and ask the user to drag them in.
Never let a bug read as though a screenshot is attached when it is not.

### 9. Hand back

Give the user the issue key and URL (`<jira.site>/browse/<KEY>`), open the URL in
their browser, and confirm what actually attached and which epic it was linked to.
If it is a recurrence, say which occurrence it is and list the earlier keys.

## The ticket template

**`<skill>/ticket-template.md` is the structure. Read it every time and fill it
in. Never write a ticket from memory of what the sections were.**

That file is the single definition of a bug ticket, so every ticket looks the same
and a dev learns where to look once. If the structure needs to change, change that
file. Do not keep a second copy of it anywhere, including in this skill.

How to use it:

- Everything above the closing `---` is Jira field values. Everything below it is
  the description body, starting with the `# Environment:` banner.
- Fill every `<placeholder>`. A placeholder left in a created ticket is a bug in
  its own right.
- **Do not reorder the sections, and do not add new ones.** If something does not
  fit, it goes in Additional info as one line, or it does not go in.
- Drop any Additional info bullet with no real content. An empty bullet is noise.
- Drop the whole **Attachments** block if there were no files. Never leave it
  listing something that did not go up.

## Rules that keep it useful

**Never invent.** No plausible-sounding console errors, no guessed browser
versions, no reconstructed steps. If it was not in the input and the user did not
confirm it, write `Not captured`. A dev who sees `Not captured` asks you. A dev
who sees a fabricated stack trace chases it for an hour.

**No padding.** No impact analysis, no suggested fix, no acceptance criteria, no
severity essay. If the reporter genuinely has a theory about the cause, it goes in
Additional info as one line, flagged as a guess.

**Steps are literal.** Numbered, one action each, starting from a state anyone can
reach. "Go to the booking page" is not a step if you have to be a signed-in member
with a particular membership to see it. Say that.

**Actual result includes the silence.** "Nothing happens, no error, no spinner"
tells a dev far more than "does not work".

## Title format

`[ENV] Area: what is broken, where`

**The title always opens with the environment in square brackets**, before
anything else. A backlog is read as a list of titles, and where a bug was seen
decides whether it is a release blocker or a nothing, so it belongs in the part
that is always visible rather than in a field somebody has to open the ticket to
see. It also makes the list sortable by eye: every PROD bug lines up together.

Good: `[UAT] Booking: Confirm booking button does nothing on the review step`
Bad: `Booking broken`, `Booking: confirm does nothing` (no environment),
`[uat] ...` (lowercase), `URGENT!! cannot book`

The bracketed token is one of the `envs` tokens, in capitals, nothing else inside
the brackets. No build numbers, no browser, no priority markers. Priority is a
field, and the rest of the environment detail goes in the Environment field.

If the environment is genuinely unknown, the title opens `[NOT CAPTURED]`. It
reads badly on purpose: it is a prompt for someone to pin it down, and it is
still better than a guess.

## Environment

The `envs` tokens from the config, and only those, each with the meaning the config
gives it. Use the token exactly as written there (for example `STAGE` never
`STAGING` if the config says `STAGE`). The promotion path, if the project has one
written up, is in `promotion_doc`.

**Local is not a bug environment** (`local_env_note`). Something broken on a
developer's own machine gets fixed there, not filed. If a report is clearly from
local, say so and ask whether it reproduces on the nearest deployed environment
before raising anything.

**The environment name is always in capitals.** `DEV`, not `dev` or `Dev`. A bug
read at a glance should never leave any doubt about where it was seen, and a
lowercase environment name disappears into the sentence around it.

The word `Environment:` in front of it is a normal capitalised label, not
shouted. Only the environment name is in caps, so it is the thing your eye lands
on: `Environment: DEV`.

It goes in three places, all required, and they must agree:

1. **The front of the title**, in square brackets: `[DEV] Area: ...`. See the
   title format above.
2. **The banner at the top of the description**, on its own line as an `#`
   heading, with the surface after it: `# Environment: DEV, <surface>`.
   It is the first thing in the body, above the URL, because it is the first
   thing a dev needs to know.
3. **The native Jira Environment field**, starting with the same capitalised
   token, then the surface, then any detail worth carrying: browser, emulation,
   viewport, device.

If the environment is genuinely unknown, all three read `NOT CAPTURED`. Never
guess it. Which environment a bug came from decides whether it is a release
blocker or a nothing, so a wrong guess here is worse than an admitted gap.

## Surface

**Where the bug was seen, as distinct from which environment it was seen on.**
Environment says which deployment. Surface says what was wrapped around it. The
same URL behaves differently in a native shell or an emulator than it does in a
desktop browser tab, so a dev who knows only the environment still cannot set up
to reproduce.

The `surfaces` from the config, and only those, each with its meaning and notes.

**Always ask which one.** It is one of the must-haves in the gap check, in the
same single round as the rest, and it is not inferable from the input. A report
that mentions a phone might be any of the mobile surfaces; a report that quotes a
URL might be any of them, because an emulator running in a browser tab shows the
emulator's address bar, not the app's. Guessing here sends a dev to the wrong
runtime.

For a plain browser surface, also get the browser and, if the report is about
layout, whether device emulation was on and at what viewport. It goes in the
Environment field with the rest of the detail.

It matters because surfaces fail in different ways and a dev needs to know which
one is in play before spending time on it:

- An emulator-only defect can be the emulator rather than the product. Touch,
  keyboard, safe area, camera, deep links and performance are all approximations
  there, and a bug that only ever appears in an emulator is worth confirming on
  another surface before anyone rewrites anything.
- A plain-browser-only defect may be on a surface no real user ever reaches, which
  usually moves it down the priority scale rather than up.
- Something that reproduces on every surface is in the shared web layer, which is
  the most useful thing a triaging dev can learn in the first ten seconds.

The config's `notes` on each surface say what to watch for there.

So say what was tried, not just where it broke. The template has an Additional
info bullet for the other surfaces: list the ones actually checked and what they
did. If only one was tried, say only that one. Never write that a surface was
clear when nobody looked at it.

It goes in two places, and they must agree:

1. **The native Jira Environment field**, straight after the environment token:
   `DEV, <surface>. <the rest of the detail>`.
2. **The banner at the top of the description**, after the environment and
   separated by a comma: `# Environment: DEV, <surface>`.

The title is unchanged. It carries the environment only, in the square brackets,
and nothing else goes in there.

If the user genuinely does not know, both places read `Not captured`. As with the
environment, an admitted gap is better than a guess, and it is a prompt for
someone to pin it down.

**Surface does not merge duplicates on its own.** Two reports of the same symptom
on two different surfaces may be one cross-platform bug or two platform-specific
ones, and the difference is not visible from the titles. Treat it the way step 2
treats everything else: show the user the match and ask, rather than deciding
alone. The environment rule, where the same defect on two environments is one bug,
does not carry over to surfaces.

## Build state

**Say what the app was running when the bug was found.** Without it a dev cannot
tell a live defect from something already fixed last week, and "cannot reproduce"
usually means they were on a different build.

Whatever the user can actually tell you, in this order of usefulness:

- The deployed build or release, with the date it went up.
- The branch or PR, if they were on a feature deploy rather than the main one.
- The commit SHA, if they have it.
- Failing all that, **the date and time they saw it**, which at least lets a dev
  work out what was deployed then.

It goes in the first bullet of Additional info as `Build: <what you know>`. Ask
for it if the input does not say. If the user does not know, write
`Build: Not captured, seen <date and time>` rather than leaving it out, so it is
obvious the dev needs to pin it down.

## Priority

Use the `priorities` scale from the config, and only that one. Some Jira projects
carry a second, older scheme as well (Blocker / Critical / Major / Minor); stick to
the configured one. Default is the level the config marks `default` (Medium if the
config has no `priorities`).

Default scale when the config has none:

| Level | When |
|---|---|
| Highest | Blocks the whole journey or a release, no workaround |
| High | A core journey is broken, or a workaround exists but is not obvious |
| Medium | Real problem, journey still completes |
| Low | Cosmetic, copy, or edge case with no user impact |

If the user did not say, propose one in the draft with a one-line reason.

## Reporter

**Always the person running the skill.** The issue is created under the calling
Jira account and stays there. Do not look up other accounts, do not reassign the
reporter, and do not add a "Found by" line naming someone else.

Whoever runs `/bug-internal` is the reporter of record, which is also who the dev
comes back to with questions. If the bug came from someone else, the person
running the skill is the one holding the context, so they are the right contact.

## Assignee

**Always asked, never guessed.** The assignee question rides along with the
draft-approval message (step 5): "who should this be assigned to?" The user
holds the team context (who owns the area this sprint, who is on leave) and a
plausible-looking guess assigns real work to the wrong person silently. If the
user does not name anyone, the bug is created unassigned, which is a valid
answer, not a failure.

## Attachments

**If the user provides a screenshot, an image or a video, it gets attached to the
Jira issue. Always.** A bug report that describes a recording nobody can watch is
half a bug report, and the dev's first move will be to come back and ask for it.

The Atlassian MCP connector cannot upload attachments, so `<skill>/scripts/attach.sh`
does it against the Jira REST API. It needs a token, once. The user creates it at
`https://id.atlassian.com/manage-profile/security/api-tokens`, then stores it with
this, and only this (`<service>` is `jira.keychain_service`, default
`jira-api-token`):

```sh
read -rs TOKEN && security add-generic-password -U -s <service> \
  -a you@example.com -w "$TOKEN"; unset TOKEN
```

Run the command first, then copy the token, then paste at the silent prompt and
press Enter. That order matters: copying the command overwrites the clipboard.

Two other forms look reasonable and both store a broken value silently. Jira then
answers the attachment endpoint with `404 Issue does not exist`, which reads as a
permissions problem and is not one:

| Form | What goes wrong |
|---|---|
| `-w` with no value | Prompts via `getpass()`, which truncates at 128 characters. Atlassian tokens are longer. |
| `-w "$(pbpaste)"` | Copying the command replaces the clipboard, so it stores the command text. |

`attach.sh` checks both: a token that is not `ATAT`-prefixed, or is exactly 128
characters, is rejected before any upload with the correct command printed.
`JIRA_EMAIL` + `JIRA_API_TOKEN` env vars work instead of the keychain.

Never ask the user to paste a token into chat, and never write one into a file in
the repo.

Rules:

- Attach the original file, at the quality it was given. Do not substitute a
  downscaled still for a video.
- A pasted image is not a missing file. Run `extract-pasted.sh` and attach it.
- Stills cut from a recording are additional, not a replacement, and only worth
  attaching if they show something the video makes hard to see.
- The description references attachments **by filename**, so it is obvious when
  one is missing.
- If the token is not configured, say so in the handback, name the files that did
  not go up, and ask the user to drag them in.

Never imply a file made it across when it did not.

---
# Jira fields. Everything above the second --- is field values, not description.
# {...} are config values from .claude/bug-internal.json; <...> are filled per bug.
# <ENV> is one of the config's envs tokens, in capitals, and is the same token in
# the summary, the environment field and the banner below. Never local.
# <SURFACE> is one of the config's surfaces. Same value in the environment field
# and the banner. "Not captured" if the user does not know.
project:     {jira.project}
issuetype:   {jira.issue_type}
parent:      {jira.parent_epic}
relates_to:  "<KEY of the epic that owns the broken feature. Relates link, not parent.>"
recurs_from: "<KEY(, KEY) of every closed bug this one has come back from. Relates
             links too. Drop this line entirely if it is not a recurrence.>"
labels:      {jira.labels}
summary:     "[<ENV>] <Area>: <what is broken, where>"
environment: "<ENV>, <SURFACE>. <browser, device, viewport, build, anything that narrows it down>"
priority:    "<one of the config's priorities>"
---

# Environment: <ENV>, <SURFACE>

### URL
<The exact URL, query string included if it matters. "Not captured." if unknown.>

### Description
<Two or three sentences. What breaks, where, and what it stops the user doing.
No theory about the cause unless it was actually observed.>

### Steps to reproduce
1. <One action per step, starting from a state anyone can reach.>
2. <...>
3. <...>

### Expected result
<What should have happened.>

### Actual result
<What happened instead, including what did NOT happen: no error, no spinner, no
navigation. The silence is usually the most useful part.>

**Attachments**

- `<filename>` is <what it shows and why it is worth opening>.

### Additional info
- Build: <deployed build or release and when it went up, or the branch / PR / commit.
  If unknown: "Not captured, seen <date and time>".>
- <Recurrence of <KEY>, closed <when>. Nth time this has been raised. Drop this
  bullet if it is not a recurrence.>
- <How many attempts out of how many reproduced it.>
- <Device, OS, browser and version.>
- <Whether it reproduces on the other surfaces, and which ones were actually
  tried. Only list what was checked, never what is assumed.>
- <Whether it reproduces elsewhere, which narrows it down.>
- Console: `<exact error text>`
- Test account: <account used>

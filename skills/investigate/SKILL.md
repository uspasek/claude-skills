---
name: investigate
description: Use when asked why something is not working, whether something is a bug, how something really behaves, or to investigate, root-cause, prove or explain a reported problem, especially one a client or stakeholder raised. Also when the user runs /investigate.
---

# Investigate

## Overview

Find out what is really happening, prove it, and hand back one compact report. The top half lets anyone understand and explain the problem; the bottom block lets a developer fix it. **Every claim carries its proof. Nothing is guessed.** Where something could not be proven, the report says so.

## How to investigate

1. **Pin the ground.** Work from a fresh checkout of the current base branch (a worktree where the project asks for one). Note the repo and short SHA you read: the report quotes it.
2. **State the symptom** as the reporter sees it, in one line. If it is too vague to test, find the concrete case (ticket, message, data row) before going further.
3. **Trace the real path end to end**: input, code, external system, stored result. Read the code that runs, not the docs about it.
4. **Form one hypothesis**, then test it with the strongest evidence you can get, in this order:
   - **Live**: reproduce it in a test environment, and read back what was stored.
   - **Data**: real records, counted across the whole population, not one example.
   - **Code**: `file:line` of the exact line that causes it.
   - **Docs/spec**: the vendor or API contract.
5. **Run a control.** Find the case that works and show the one difference between it and the case that fails. A control is what turns "it looks like" into "it is".
6. **Try to disprove yourself.** Look for counter-examples (a fixture, a record, a test that contradicts the hypothesis) and explain each one you find. An unexplained counter-example means the investigation is not finished.
7. **Check how you classified things.** When a count rests on a label you assigned ("these are app bookings", "these are affected services"), say how you assigned it. Unless the label was confirmed at the source, the claim is ⚠️.
8. **Write the report** below. Keep the working notes out of it.
9. **Save and publish it** (see "Saving and sharing"). Every report, every time.

## Proof status

Every proof item and journey step gets exactly one status:

| Status | Meaning |
|---|---|
| ✅ Verified | You ran, read or counted it in this session, and every label it depends on was confirmed at the source. |
| ⚠️ Inferred | Follows from verified facts, or depends on a label you assigned, or comes from a different environment than the one reported. Say which. |
| ❌ Not checked | Relevant but not tested. Say what it would take to check. |

Confidence is High only when the root cause stands on ✅ items alone. Supporting counts can be ⚠️ without lowering it, as long as each one says why it is ⚠️.

## The report

A finished report is in `examples/example.md` next to this file: match its density and tone. Reply in chat with exactly these parts, in this order. Short lines and plain words in the top half: no code identifiers above "For the developer" except in "Field by field" and the footer.

```markdown
# <Problem in a few words>

**<🐞 Bug | ✅ Not a bug | ⚙️ Setup/config | ❓ Unclear> · <High / Medium / Low> confidence**: <the whole story in one plain sentence>

### Where it breaks
| Step | <the thing under investigation> | |
|---|---|---|
| <step as the user experiences it> | <what happens to it, a few words> | ✅ |
| **<step where it breaks>** | **<what goes wrong>** | ❌ |
| <what the reporter sees> | <consequence> | ⚠️ |

### Field by field
| | <field or value A> | <related field B, when the same gap hits it> |
|---|---|---|
| **What it is** | <plain meaning> | <plain meaning> |
| **<Source system> setting** | `<name>` (<how many records use it, with unit>) | `<name>` (<count>) |
| **<Hop 1, e.g. search returns>** | `<name>` ✅ | `<name>` ✅ |
| **<Hop 2, e.g. app reads it>** | `<name in our code>` ✅ or ❌ not read | ... |
| **<Hop 3, e.g. app uses it>** | <where, or ❌> | ... |
| **<Hop 4, e.g. app sends it>** | `<name on the wire>` ❌ missing | ... |
| **<Hop 5, e.g. stored as>** | `<name>` = <value> ✅ | ... ⚠️ not checked |
| **Shown to users** | <yes / no> | <yes / no> |
| **Fix** | <the hop to repair, as a short chain> | ... |

### What it means
- <what users see, or "nothing" if they see nothing>
- <the real-world risk or cost>
- <whether that risk has actually happened, or "unknown">

### Root cause
**<The cause in one bold sentence, plain words.>**
- **<How close the right answer was, or the key mechanism>**
- **<What the other system does with it>**
- **<Since when, with the git evidence>**
- **Why nobody spotted it:** <the decision behind it, why nothing errored, why tests didn't catch it>

### Proof
- ✅ **<claim>.** <evidence in one line, with counts>
- ✅ **Control:** <the case that works, and the single difference>
- ⚠️ **<claim>.** <why it is only inferred: label assigned, other environment, not observed>

### Fix
- **<the change in plain words>.** <size>
- **Affected:** <who or what, with counts and the unit counted>

### Still open
- **<each ⚠️ or ❌ item>:** <the exact check that would settle it>

### Next
→ **<recommended next step, including how the fix reaches the environment the reporter uses (the project's promotion route)>**
→ <clean-up or follow-up for the people affected>

### For the developer
| Path | Endpoint | Code |
|---|---|---|
| <user-facing path> | `<METHOD /path>` | `<file:line of the call>` |

<one line: where these paths meet, `file:line`, so one change covers them>

<the exact change, as a short code block with `file:line` comments>

| | |
|---|---|
| **Value source** | <where the correct value comes from, `file:line`> |
| **Impact** | <migration, flag, session; new records only?> |
| **Leave alone** | <related code that is already right, and other callers of the changed code that it doesn't affect, `file:line` and why each, separated by ·> |
| **Test** | <file (pattern at :line): what is asserted> |
| **Pass after deploy** | <action on DEV, then on the environment the problem was reported on → read-back call → expected value (was …)> |
| **Past bookings / records** | <filter to find them → who fixes them> (only when there are some) |
| **Follow-up** | <related gap, as a short chain> (only when one was found) |

<sub>`<repo>` @ `<short SHA>` · <environment the evidence came from> · <date></sub>
```

Rules for the parts:
- **Weight follows importance.** Root cause is the heaviest section in the top half. A step, bullet or section that does not change the reader's understanding is cut, not shortened.
- **"Why nobody spotted it" names the decision**: the assumption or design choice that let the gap in, quoted from code, docs or a decision record when one exists.
- **"Field by field"** is required whenever a value is lost, changed or ignored on its way between systems (setting, API, our code, storage). One row per hop, with the field's real name at that hop and a status, so a reader can see exactly where it stops. Add a column for each related field the same gap hits (for example a "before" and an "after" buffer), and count how many records use each. Leave it out only when no data passes between systems.
- **"Where it breaks":** from where the user starts to where the reporter sees the symptom, four or five rows, exactly one bold ❌ row.
- **Proof:** at most six items. Each ⚠️ says why it is not ✅.
- **Name the unit of every count**: listings or services, bookings or lines, sandbox or production. A count is ambiguous without it.
- **Say which environment the evidence came from.** If the problem was reported somewhere else (production, a different client), that environment goes under Still open until it has been checked.
- **"What it means" answers the first question a stakeholder will ask**: what users see, what it costs, and whether it has already happened.
- **The developer block is verified against the code, not just written down.** Find every caller of the changed function (grep for it, don't stop at the obvious ones). Each caller that sends the change somewhere gets a row with its real endpoint and the `file:line` of the call. Each caller it doesn't affect goes under Leave alone, with the reason you read in the code. Each cell in the second table fits on one line: use arrows and `file:line`, not sentences. Name the nearby code that must not change. Every `file:line` is one you read at the footer's SHA.

When the verdict is "Not a bug", every row in "Where it breaks" is ✅, and the step that *looks* broken gets a note on why it isn't. "Root cause" becomes "Why it looks like a bug", with the same depth, and Fix says "None needed" or names a wording or design change.

Write it in plain words: no em dashes, gloss internal names once, bold only the real decision.

## Saving and sharing

Every report is saved as a Markdown file **and** published as an artifact. The chat reply is the report, followed by two lines: the file path and the artifact link.

| | Where | Rule |
|---|---|---|
| **Markdown file** | `<main checkout>/.local/investigations/<YYYY-MM-DD>-<topic>.md` | The main checkout is the first entry in `git worktree list`, never a throwaway worktree. Use it only when `git check-ignore -q .local/x` confirms `.local/` is ignored. Otherwise, or outside a repo, use `~/investigations/`. The file holds exactly the report from the chat. |
| **Artifact (full)** | HTML built from the report, saved beside the MD as `<same name>.html` | Load the artifact design guidance first (the `artifact-design` skill, or Artifact `quickstart` with intent `other`). Same sections, tables and status icons, readable in light and dark. Publish with the Artifact tool. It starts private. |
| **Artifact (client version)** | `<same name>-client.html` | Only when the user asks for a client or stakeholder version: the top half only, with no "For the developer" block and no `file:line` footer. |

- **Same investigation, same URL.** Re-running or amending an investigation rewrites the same MD and HTML files and republishes the same path, so the link people already have stays current.
- **No Artifact tool in this session:** say so in one line, and give the MD path.
- **After publishing**, offer the client version in one line when the problem came from a client or stakeholder.

## Common mistakes

| Mistake | Instead |
|---|---|
| One example presented as the rule | Count the whole population and give the number |
| Counting records under a label you assigned, presented as ✅ | Say how the label was assigned, and mark ⚠️ until it is confirmed at the source |
| Evidence from one environment, conclusion about another | Name the environment, and list the reported one under Still open |
| A count with no unit ("820 services" that are really listings) | State the unit, and what makes one item |
| Reading the code and calling the behaviour proven | Read back what the system actually stored, or mark it ⚠️ |
| No control case | Show a case that works, and the single difference |
| A counter-example skipped because it was inconvenient | Explain it under Proof, or the hypothesis is wrong |
| No way to prove the fix worked | "Pass after deploy" names the read-back |
| Only the obvious callers of the changed code listed | Grep every caller; each is either a path row or a Leave alone entry |
| Fix shipped to develop, but the reporter is on another environment | Next names the promotion route, and Pass after deploy re-checks the reporter's environment |
| Code identifiers in the top half | Plain words on top, code in "Field by field" and "For the developer" |
| Saying a value is "dropped" without naming it at each hop | "Field by field" gives its name in the setting, the API, our code and storage |
| Investigating one field when a related one shares the gap | A column per related field, with its own counts and status |
| Evidence gathered on a stale or dirty tree | Fresh checkout of the base branch, SHA quoted in the footer |
| Report only in chat | Save the MD and publish the artifact, then put both in the reply |
| MD saved inside a throwaway worktree | The main checkout's `.local/investigations/`, resolved from `git worktree list` |
| Developer block in a page sent to a client | Publish the client version (top half only) |

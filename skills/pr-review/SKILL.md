---
name: pr-review
description: Use when asked to review or re-review a GitHub pull request (PR number or URL) and leave the verdict on the PR itself, e.g. "review PR 676", "rereview this", "post must fixes and nice to haves".
---

# PR Review

Review a PR, post ONE comment with a padded table of **Must** and **Nice to have** fixes, and approve the PR when there are no musts.

## 1. Gather

```bash
gh pr view <N> --json title,body,author,headRefName,baseRefName,headRefOid,files,commits
gh pr diff <N>
gh pr checks <N>
gh api repos/{owner}/{repo}/issues/<N>/comments     # earlier review tables + author replies
gh api repos/{owner}/{repo}/pulls/<N>/reviews
gh api repos/{owner}/{repo}/pulls/<N>/comments      # inline threads
gh api user --jq .login                             # who will post
```

**Re-review** (an earlier review table exists): note the SHA it was written at, take the incremental diff (`gh api repos/{owner}/{repo}/commits/<sha> -H "Accept: application/vnd.github.diff"` per new commit) and check every earlier Must against the new code, plus the author's reply on anything they declined.

## 2. Read the code, not just the diff

Fetch the head (`git fetch origin pull/<N>/head:pr-<N>-review`) and read it where the repo's rules say work happens (a worktree if CLAUDE.md requires one). Follow callers and every path the change touches. Check the repo's CLAUDE.md rules and the PR's own claims (tests red before, docs updated).

## 3. Classify

- **Must:** bug or regression, a path the fix misses, data/money/security risk, a11y regression, a broken repo rule, a fix with no test that would catch it, failing CI.
- **Nice to have:** duplication, a helper that prevents the next regression, docs, naming, follow-up tickets.

Every finding needs a concrete failure scenario you verified in the code. Drop anything you could not verify; never pad the table.

## 4. Write the comment

Write to a scratch file, in this order:

1. One to three lines: the SHA reviewed, the verdict, and (re-review) what was fixed since last time.
2. The table: `| # | Priority | Where | Issue | Fix |`. Musts first. `Where` = `` `file:line` `` at the reviewed SHA. Issue and Fix are under ~50 chars each.
3. A short **N:** paragraph only for rows that need the scenario or reasoning spelled out.

No musts → say "No must fixes." above the table; with no nice to haves either, skip the table.

Style: plain sentences, no em/en dashes, no reviewer names, no AI attribution. Then pad the table (`<skill>` is this skill's base directory, printed when it loads):

```bash
python3 -I <skill>/scripts/pad-tables.py <file>
```

## 5. Post and decide

```bash
gh pr comment <N> --body-file <file>
```

| Situation                                   | Action                                                          |
| ------------------------------------------- | --------------------------------------------------------------- |
| Any Must                                    | Comment only                                                    |
| No Must, CI green or pending                | `gh pr review <N> --approve --body "No must fixes, approving."` |
| No Must, but `gh api user` is the PR author | Comment only, tell the user GitHub blocks self-approval         |

A failing required check is a Must, so it never reaches approve. To fix a posted comment, `gh api -X PATCH repos/{owner}/{repo}/issues/comments/<id> -F body=@<file>`.

## 6. Report back

Comment link, approve or not, and the musts in one line each. Remove the review worktree and branch when done.

## Common mistakes

- Reviewing only the new commit on a re-review and missing that an earlier Must is still open.
- Unpadded tables (the padding script fixes it; run it every time).
- Approving when a Must was "agreed" by the author but not pushed.
- Line numbers from `develop` instead of the PR head SHA.

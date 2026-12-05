"""What a promotion ships: PRs, Jira tickets, testing state and platform changes.

Used by collect.py. Reads git by SHA only; Jira comes from a file the skill writes
(`jira.json`, see `load_jira`), because this script has no Jira access.
"""
import fnmatch
import html
import json
import os
import subprocess
import tempfile

import config
import gitutil
import yaml_json

PLATFORM_PATHS = ["charts/*/templates/", "charts/*/Chart.yaml", "charts/*/Chart.lock",
                  ".github/workflows/", "Dockerfile", "docker-compose"]
JIRA_FIELDS = ("key", "summary", "status", "fix_versions", "qa_comment_url")


class JiraFileError(Exception):
    pass


def pr_meta(number):
    """{"title", "url"} of a pull request via `gh pr view`. Tests patch this."""
    data = gitutil.gh_json(["pr", "view", str(number), "--json", "title,url"]) or {}
    return {"title": data.get("title") or "", "url": data.get("url") or ""}


def _keys(cfg, *texts):
    pat = gitutil.config_regex(config.get(cfg, "jira.key_pattern"), "jira.key_pattern")
    found = []
    for text in texts:
        for m in pat.finditer(text or ""):
            if m.group(0) not in found:
                found.append(m.group(0))
    return found


def prs(repo, cfg, target_sha, source_sha, pr_meta):
    """(prs, already_released): feature PRs in target..source with title, url and ticket keys.

    Keys come from the title, then the branch. A PR is already released when the target
    has every one of its commits, by patch-id (`git cherry`) or by a cherry-pick trailer
    naming the commit; a trailer naming the PR's merge commit (`cherry-pick -x -m 1`)
    covers the whole PR. A PR with at least one commit the target lacks ships now, and so
    does a PR with no commits of its own (nothing shows it is on the target).
    """
    unreleased = gitutil.unreleased_commits(repo, target_sha, source_sha)
    picked = gitutil.picked_onto(repo, target_sha)

    def is_picked(sha):
        return any(sha.startswith(p) for p in picked)

    shipping, released = [], []
    merged = gitutil.merged_prs(repo, target_sha, source_sha, gitutil.plumbing_re(cfg))
    merged += picked_prs(repo, cfg, target_sha, source_sha, merged)
    for p in merged:
        meta = pr_meta(p["number"])
        row = {"number": p["number"], "title": meta["title"], "url": meta["url"],
               "keys": _keys(cfg, meta["title"], p["branch"])}
        new = [c for c in p["commits"] if c in unreleased and not is_picked(c)]
        on_target = bool(p["commits"]) and (is_picked(p["sha"]) or not new)
        (released if on_target else shipping).append(row)
    return shipping, released


def picked_prs(repo, cfg, target_sha, source_sha, merged):
    """PRs that reached target..source only as cherry-picks of their commits (`git cherry-pick -x`).

    Such a pick carries no `Merge pull request` commit, so `merged_prs` cannot see it. Each
    `(cherry picked from commit X)` trailer in target..source names an original commit; the PR
    that brought X onto the lowest environment branch is the `Merge pull request #N` merge on
    that branch whose second parent has X and whose first parent does not. A later PR merge
    also descends from X but has it on its first parent, so it never takes the credit. A trailer
    whose original came in without a PR merge (pushed straight, or squash merged) is ignored,
    as is a pick that `merged` (from `merged_prs`) already lists, and a PR `merged` already has.
    """
    known = {p["number"] for p in merged}
    listed = {c for p in merged for c in p["commits"]}
    lowest = "origin/" + config.get(cfg, "envs")[0]["branch"]
    log = gitutil.git(repo, "log", "--no-merges", "--fixed-strings", "--grep=(cherry picked from commit ",
                      "--format=%H%x09%B%x1e", "%s..%s" % (target_sha, source_sha))
    by_number = {}
    for entry in log.split("\x1e"):
        entry = entry.strip()
        if not entry:
            continue
        picked_sha, body = entry.split("\t", 1)
        if picked_sha in listed:
            continue
        for orig in gitutil.PICKED.findall(body):
            # Not --first-parent: the path from the original commit to the branch runs through the
            # PR branch (the merge's second parent), which a first-parent walk never visits.
            merges = gitutil.git(repo, "log", "--merges", "--ancestry-path", "--reverse",
                                 "--format=%H%x09%P%x09%s", "%s..%s" % (orig, lowest), check=False)
            m, merge_sha = None, ""
            for line in merges.splitlines():
                merge_sha, parents, subject = line.split("\t", 2)
                parents = parents.split()
                m = gitutil.MERGE_PR.match(subject)
                if (m and len(parents) > 1 and _has(repo, orig, parents[1])
                        and not _has(repo, orig, parents[0])):
                    break
                m = None
            if not m or int(m.group(1)) in known:
                continue
            pr = by_number.setdefault(int(m.group(1)),
                                      {"number": int(m.group(1)), "branch": m.group(2), "sha": merge_sha, "commits": []})
            if picked_sha not in pr["commits"]:
                pr["commits"].append(picked_sha)
    return list(by_number.values())


def _has(repo, commit, tip):
    """True when commit is an ancestor of (or is) tip."""
    return subprocess.run(["git", "merge-base", "--is-ancestor", commit, tip], cwd=repo,
                          capture_output=True).returncode == 0


def plain_summary(text):
    """A Jira summary as plain text: HTML entities decoded (the MCP returns them), whitespace
    collapsed, em and en dashes made a plain hyphen (report text never carries them)."""
    text = html.unescape(text).replace("\u2014", "-").replace("\u2013", "-")
    return " ".join(text.split())


def load_jira(path, needed_keys):
    """Rows of jira.json: [{key, summary, status, fix_versions: [str], qa_comment_url}].

    Summaries come back as plain text (`plain_summary`).
    """
    try:
        with open(path) as f:
            rows = json.load(f)
    except OSError:
        raise JiraFileError("%s cannot be read" % path)
    except ValueError:
        raise JiraFileError("%s is not valid JSON" % path)
    if not isinstance(rows, list):
        raise JiraFileError("%s must be a list of rows" % path)
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise JiraFileError("%s row %d is not an object" % (path, i))
        missing = [k for k in JIRA_FIELDS if k not in row]
        if missing:
            raise JiraFileError("%s row %d (%s) is missing: %s"
                                % (path, i, row.get("key", "no key"), ", ".join(missing)))
        fv = row["fix_versions"]
        if not isinstance(fv, list) or not all(isinstance(v, str) for v in fv):
            raise JiraFileError("%s row %s: fix_versions must be a list of strings" % (path, row["key"]))
        if not isinstance(row["summary"], str):
            raise JiraFileError("%s row %s: summary must be a string" % (path, row["key"]))
        row["summary"] = plain_summary(row["summary"])
    absent = sorted(set(needed_keys) - {r["key"] for r in rows})
    if absent:
        raise JiraFileError("%s has no row for: %s" % (path, ", ".join(absent)))
    return rows


def tested_statuses(cfg, env):
    table = ((cfg.get("jira") or {}).get("tested_statuses")) or {}
    for name, statuses in table.items():
        if name.lower() == str(env).lower():
            return {s.lower() for s in statuses}
    return None


def section(prs_, jira_rows, cfg, target_envs, fix_version, already_released=()):
    """(scope, testing_partial): the `scope` object and the ticket counts of `testing`.

    `already_released` PRs (see `prs`) are listed as they are and add no tickets or counts.
    """
    site = config.get(cfg, "jira.site")
    by_key = {r["key"]: r for r in jira_rows}
    statuses = tested_statuses(cfg, target_envs[-1]) or set()
    keys = []
    for p in prs_:
        for k in p["keys"]:
            if k not in keys:
                keys.append(k)
    tickets = []
    for k in keys:
        r = by_key[k]
        tickets.append({"id": k, "key": k, "url": "https://%s/browse/%s" % (site, k),
                        "summary": r["summary"], "status": r["status"],
                        "tested": str(r["status"]).lower() in statuses,
                        "qa_comment_url": r["qa_comment_url"] or None})
    shipped_not_tagged, tagged_not_shipped = [], []
    if fix_version:
        shipped_not_tagged = sorted(k for k in keys if fix_version not in by_key[k]["fix_versions"])
        tagged_not_shipped = sorted(r["key"] for r in jira_rows
                                    if r["key"] not in keys and fix_version in r["fix_versions"])
    scope = {"prs": [dict(p) for p in prs_], "tickets": tickets,
             "shipped_not_tagged": shipped_not_tagged, "tagged_not_shipped": tagged_not_shipped,
             "no_ticket_prs": [p["number"] for p in prs_ if not p["keys"]],
             "already_released": [dict(p) for p in already_released]}
    testing = {"tested_count": sum(t["tested"] for t in tickets), "ticket_count": len(tickets),
               "below_required": [t["key"] for t in tickets if not t["tested"]]}
    return scope, testing


def _kind(path):
    base = os.path.basename(path)
    if path.startswith("charts/"):
        return "chart"
    if path.startswith(".github/workflows/"):
        return "workflow"
    if base.startswith("Dockerfile") or base.startswith("docker-compose"):
        return "docker"
    return "other"


def _dependencies(repo, sha, path):
    """{name: version} from a Chart.yaml's `dependencies` at sha; {} when absent there."""
    try:
        text = gitutil.git(repo, "show", "%s:%s" % (sha, path))
    except gitutil.GitError:
        return {}
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "Chart.yaml")
        with open(p, "w") as f:
            f.write(text + "\n")
        try:
            doc = yaml_json.load(p)
        except yaml_json.YamlUnreadable:
            return {}
    deps = doc.get("dependencies")
    return {str(d.get("name")): str(d.get("version", "")) for d in deps
            if isinstance(d, dict) and d.get("name")} if isinstance(deps, list) else {}


def _matches(path, glob):
    """A glob is a path prefix; one with no "/" also matches the file name's prefix at any depth."""
    if fnmatch.fnmatchcase(path, glob + "*"):
        return True
    return "/" not in glob and fnmatch.fnmatchcase(os.path.basename(path), glob + "*")


def platform(repo, cfg, target_sha, source_sha):
    """The `platform` object: changed platform files and chart dependency version changes."""
    globs = (cfg.get("platform") or {}).get("paths") or PLATFORM_PATHS
    base_sha = gitutil.git(repo, "merge-base", target_sha, source_sha)
    changed = gitutil.git(repo, "diff", "--name-only", "%s...%s" % (target_sha, source_sha)).splitlines()
    hits = sorted(p for p in changed if any(_matches(p, g) for g in globs))
    changes = [{"id": "plat-%d" % i, "path": p, "kind": _kind(p)} for i, p in enumerate(hits, 1)]
    deps = []
    for p in hits:
        if os.path.basename(p) != "Chart.yaml":
            continue
        before, after = _dependencies(repo, base_sha, p), _dependencies(repo, source_sha, p)
        for name in sorted(set(before) | set(after)):
            if before.get(name, "") != after.get(name, ""):
                deps.append({"name": name, "before": before.get(name, ""), "after": after.get(name, "")})
    return {"changes": changes, "chart_dependency_changes": deps}

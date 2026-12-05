#!/usr/bin/env python3
"""Collect which pull requests are on which environment.

Reads the environment branches named in .claude/envs-diff.json, pins each one
to a SHA once, and works out for every feature PR that is not on all of them
which environments carry it. Prints JSON on stdout.

Usage (from inside the project): collect.py

Only origin/* refs are read, never a working tree, so the shared checkout is
safe to point at.
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config  # noqa: E402

MERGE_PR = re.compile(r"^Merge pull request #(\d+) from [^/\s]+/(\S+)")
SQUASH_PR = re.compile(r"\(#(\d+)\)\s*$")


def die(msg):
    print("envs-diff: " + msg, file=sys.stderr)
    sys.exit(2)


def git(repo, *args, check=True):
    r = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True)
    if check and r.returncode != 0:
        die("git %s failed: %s" % (" ".join(args), r.stderr.strip()))
    return r


def patch_ids(repo, rev_range):
    """patch-id -> commit for every non-merge commit in the range."""
    log = git(repo, "log", "-p", "--no-merges", "--format=commit %H", *rev_range).stdout
    r = subprocess.run(["git", "-C", repo, "patch-id", "--stable"], input=log,
                       capture_output=True, text=True)
    return {line.split()[0]: line.split()[1] for line in r.stdout.splitlines() if line.strip()}


def diff_patch_id(repo, old, new):
    """patch-id of the whole change old..new, or None when it is empty."""
    diff = git(repo, "diff", old, new).stdout
    r = subprocess.run(["git", "-C", repo, "patch-id", "--stable"], input=diff,
                       capture_output=True, text=True)
    return r.stdout.split()[0] if r.stdout.strip() else None


PICKED = re.compile(r"\(cherry picked from commit ([0-9a-f]{7,40})\)")


def picked_from(repo, rev_range):
    """Every SHA named by a `cherry picked from commit` trailer in the range."""
    log = git(repo, "log", "--no-merges", "--format=%B", *rev_range).stdout
    return set(PICKED.findall(log))


def main():
    cfg = config.load()
    main_dir = config.main_checkout()
    repo = cfg.get("repo") or "."
    repo = repo if os.path.isabs(repo) else os.path.join(main_dir, repo)
    if not os.path.isdir(repo):
        die("repo %s does not exist" % repo)

    url = git(repo, "remote", "get-url", "origin").stdout.strip()
    m = re.search(r"github\.com[:/](.+?)(?:\.git)?$", url)
    if not m:
        die("origin is not a GitHub remote: " + url)
    slug = m.group(1)

    branches = [e["branch"] for e in cfg["envs"]]
    # Merges that move code between environments rather than add a change:
    # promotion and patch snapshots, back-merges, env-to-env syncs, and the env
    # branches.
    names = "|".join(re.escape(b) for b in branches + ["main", "master"])
    plumbing = re.compile(cfg.get("plumbing") or
                          r"^(promote|patch|sync)/|^(%s)(-(%s)-sync)?$" % (names, names))

    # Stale refs give a wrong page, so a fetch that fails stops the run. SSH
    # can be refused where the gh login works, so HTTPS through gh is the
    # fallback. A branch missing upstream is dropped below, not an error.
    live = set(git(repo, "ls-remote", "--heads", "https://github.com/%s.git" % slug, check=False).stdout.split())
    refspecs = ["+refs/heads/%s:refs/remotes/origin/%s" % (b, b) for b in branches if "refs/heads/" + b in live] \
        or ["+refs/heads/%s:refs/remotes/origin/%s" % (b, b) for b in branches]
    r = git(repo, "fetch", "--quiet", "origin", *refspecs, check=False)
    if r.returncode != 0:
        r = git(repo, "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential",
                "fetch", "--quiet", "https://github.com/%s.git" % slug, *refspecs, check=False)
    if r.returncode != 0:
        die("could not fetch the environment branches: " + r.stderr.strip())

    envs = []
    for e in cfg["envs"]:
        r = git(repo, "rev-parse", "--verify", "--quiet", "origin/" + e["branch"], check=False)
        if r.returncode != 0:
            continue
        sha = r.stdout.strip()
        changed = git(repo, "log", "-1", "--format=%cs", sha).stdout.strip()
        envs.append({"name": e["name"], "branch": e["branch"], "sha": sha, "last_changed": changed})
    if len(envs) < 2:
        die("fewer than two environment branches found on origin")

    shas = [e["sha"] for e in envs]
    base = git(repo, "merge-base", "--octopus", *shas).stdout.strip()

    # Every change made after the point all environments share.
    candidates = {}
    for line in git(repo, "log", "--format=%H%x09%P%x09%s", *shas, "^" + base).stdout.splitlines():
        sha, parents, subject = line.split("\t", 2)
        parents = parents.split()
        if len(parents) == 2:
            mm = MERGE_PR.match(subject)
            if not mm or plumbing.search(mm.group(2)):
                continue
            commits = git(repo, "rev-list", "--no-merges", "%s..%s" % (parents[0], parents[1])).stdout.split()
            candidates[int(mm.group(1))] = {"merge": sha, "parent": parents[0], "commits": commits}
        elif len(parents) == 1:
            sm = SQUASH_PR.search(subject)
            if sm and int(sm.group(1)) not in candidates:
                candidates[int(sm.group(1))] = {"merge": sha, "parent": parents[0], "commits": [sha]}

    # Patch-ids per environment catch a PR that reached an environment by
    # cherry-pick or by a separate PR of the same change. The copy can sit at
    # or below `base` (the top environment's tip often is `base`), so look back
    # to where the candidates' own branches started, not just to `base`.
    starts = [c["commits"][-1] + "^" for c in candidates.values() if c["commits"]]
    lower = git(repo, "merge-base", "--octopus", base, *starts).stdout.strip() or base
    env_ids = {e["name"]: set(patch_ids(repo, ["%s..%s" % (lower, e["sha"])]).keys()) for e in envs}
    # A patch can also land the whole PR as one commit (a cherry-pick of its
    # merge), which no single PR commit's patch-id matches.
    env_picked = {e["name"]: picked_from(repo, ["%s..%s" % (lower, e["sha"])]) for e in envs}

    prs = []
    for number, c in sorted(candidates.items()):
        if not c["commits"]:
            continue
        pr_ids = set()
        for commit in c["commits"]:
            pr_ids |= set(patch_ids(repo, ["-1", commit]).keys())
        whole = diff_patch_id(repo, c["parent"], c["merge"])
        own = [c["merge"]] + c["commits"]
        on = {}
        for e in envs:
            merged = git(repo, "merge-base", "--is-ancestor", c["merge"], e["sha"], check=False).returncode == 0
            picked = any(o.startswith(p) for o in own for p in env_picked[e["name"]])
            on[e["name"]] = (merged or picked or (whole in env_ids[e["name"]])
                             or (bool(pr_ids) and pr_ids <= env_ids[e["name"]]))
        if all(on.values()) or not any(on.values()):
            continue
        r = subprocess.run(["gh", "pr", "view", str(number), "-R", slug, "--json",
                            "title,body,headRefName,mergedAt,url"], capture_output=True, text=True)
        meta = json.loads(r.stdout) if r.returncode == 0 else {}
        prs.append({
            "number": number,
            "title": meta.get("title", ""),
            "body": (meta.get("body") or "")[:1500],
            "branch": meta.get("headRefName", ""),
            "merged": (meta.get("mergedAt") or "")[:10],
            "url": meta.get("url") or "https://github.com/%s/pull/%d" % (slug, number),
            "on": on,
        })

    pairs = []
    for left, right in zip(envs, envs[1:]):
        same = git(repo, "diff", "--quiet", left["sha"], right["sha"], check=False).returncode == 0
        pairs.append({
            "from": left["name"], "to": right["name"], "identical": same,
            "to_promote": sum(1 for p in prs if p["on"][left["name"]] and not p["on"][right["name"]]),
        })

    json.dump({"title": cfg["title"], "repo": slug, "envs": envs, "pairs": pairs, "prs": prs}, sys.stdout, indent=2)
    print()


if __name__ == "__main__":
    main()

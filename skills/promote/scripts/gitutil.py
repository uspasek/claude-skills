"""Git helpers shared by every promote script.

Everything reads `origin/*` refs by SHA; nothing here checks out a branch in the
user's worktree. Plumbing conventions follow skills/envs-diff/scripts/collect.py.

    hop = gitutil.resolve_hop(cfg, "PROD")     # source env, target envs, branches
    sha = gitutil.pin(repo, hop.target_branch) # origin/<branch> as a SHA
"""
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass

import config

MERGE_PR = re.compile(r"^Merge pull request #(\d+) from [^/\s]+/(\S+)")
SQUASH_PR = re.compile(r"\(#(\d+)\)\s*$")
PICKED = re.compile(r"\(cherry picked from commit ([0-9a-f]{7,40})\)")


class GitError(Exception):
    pass


class GhError(Exception):
    pass


class ConfigError(Exception):
    """A config value that cannot be used; the message names the key. Scripts exit 4."""


def config_regex(pattern, key, flags=0):
    """`pattern` compiled, or ConfigError naming the config `key` when it is not a valid regex."""
    try:
        return re.compile(pattern, flags)
    except (re.error, TypeError) as e:
        raise ConfigError("config key %s is not a valid regex (%r): %s" % (key, pattern, e))


def gh_json(args):
    """Run `gh <args>` and return its JSON output. The one gh entry point; tests patch it."""
    try:
        r = subprocess.run(["gh", *args], text=True, capture_output=True)
    except FileNotFoundError:
        raise GhError("gh is not installed")
    if r.returncode != 0:
        raise GhError((r.stderr or "gh failed").strip())
    try:
        return json.loads(r.stdout or "null")
    except ValueError:
        raise GhError("gh returned output that is not JSON")


@dataclass
class Hop:
    source_env: str
    target_envs: list
    source_branch: str
    target_branch: str


def die(msg, code=2):
    print("promote: " + msg, file=sys.stderr)
    sys.exit(code)


def git(repo, *args, check=True):
    """Run `git <args>` in repo (its own working directory) and return stdout, stripped."""
    r = subprocess.run(["git", *args], cwd=repo, text=True, capture_output=True)
    if check and r.returncode != 0:
        raise GitError("git %s failed: %s" % (" ".join(args), r.stderr.strip()))
    return r.stdout.strip()


def toplevel():
    try:
        return subprocess.run(["git", "rev-parse", "--show-toplevel"], check=True, text=True,
                              capture_output=True).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        die("not inside a git repository")


def slug(repo):
    """`owner/repo` from the origin remote URL."""
    url = git(repo, "remote", "get-url", "origin")
    parts = [p for p in re.split(r"[/:]", re.sub(r"\.git$", "", url.rstrip("/"))) if p]
    if len(parts) < 2:
        raise GitError("cannot read owner/repo from origin: " + url)
    return "%s/%s" % (parts[-2], parts[-1])


def resolve_hop(cfg, target_env):
    envs = cfg["envs"]
    names = [e["name"] for e in envs]
    idx = next((i for i, n in enumerate(names) if n.lower() == str(target_env).lower()), None)
    if idx is None:
        die("unknown env %r; the ladder is %s" % (target_env, ", ".join(names)))
    branch = envs[idx]["branch"]
    first = next(i for i, e in enumerate(envs) if e["branch"] == branch)
    if first == 0:
        die("%s is the lowest rung, so nothing is promoted into it" % envs[idx]["name"])
    source = envs[first - 1]
    return Hop(source["name"], [e["name"] for e in envs if e["branch"] == branch],
               source["branch"], branch)


def out_dir(cfg, hop, base=None):
    """<out_dir>/<source_branch>-<target_branch>/, absolute, created on demand."""
    root = cfg.get("out_dir") or ".local/promote"
    if not os.path.isabs(root):
        root = os.path.join(base or config.main_checkout(), root)
    name = ("%s-%s" % (hop.source_branch, hop.target_branch)).replace("/", "-")
    path = os.path.join(root, name)
    os.makedirs(path, exist_ok=True)
    return path


def fetch(repo, branches):
    """Fetch the given branches from origin into origin/<branch>; return an error text or ""."""
    specs = ["+refs/heads/%s:refs/remotes/origin/%s" % (b, b) for b in branches]
    try:
        git(repo, "fetch", "--quiet", "origin", *specs)
    except GitError as e:
        return str(e)
    return ""


def pin(repo, branch):
    return git(repo, "rev-parse", "--verify", "--quiet", "origin/" + branch)


def plumbing_re(cfg):
    if cfg.get("plumbing"):
        return config_regex(cfg["plumbing"], "plumbing")
    names = "|".join(re.escape(b) for b in [e["branch"] for e in cfg["envs"]] + ["main", "master"])
    return re.compile(r"^(promote|patch|sync)/|^sync-merge-|^(%s)(-(%s)-sync)?$" % (names, names))


def merged_prs(repo, base_sha, head_sha, plumbing):
    """Feature PRs merged in base..head, as dicts (number, branch, sha, commits).

    Merge commits are read from `Merge pull request #N from org/branch`; squash
    commits from a trailing `(#N)` (their branch is unknown, so ""). Merges whose
    branch is plumbing (promotion snapshots, back-merges) are dropped. `commits` are
    the PR's own non-merge commits: the merged branch's (first parent..second parent),
    or the squash commit itself. A PR number seen twice (a squash commit picked onto another
    branch, a follow-up carrying the same `(#N)`) is one PR: the newest entry, with the
    commits of every entry.
    """
    out, by_number = [], {}
    log = git(repo, "log", "--format=%H%x09%P%x09%s", "%s..%s" % (base_sha, head_sha))
    for line in log.splitlines():
        sha, parents, subject = line.split("\t", 2)
        parents = parents.split()
        pr = None
        if len(parents) == 2:
            m = MERGE_PR.match(subject)
            if m and not plumbing.search(m.group(2)):
                commits = git(repo, "rev-list", "--no-merges", "%s..%s" % tuple(parents)).split()
                pr = {"number": int(m.group(1)), "branch": m.group(2), "sha": sha, "commits": commits}
        elif len(parents) == 1:
            m = SQUASH_PR.search(subject)
            if m:
                pr = {"number": int(m.group(1)), "branch": "", "sha": sha, "commits": [sha]}
        if pr is None:
            continue
        seen = by_number.get(pr["number"])
        if seen:
            seen["commits"] += [c for c in pr["commits"] if c not in seen["commits"]]
            seen["branch"] = seen["branch"] or pr["branch"]
            continue
        by_number[pr["number"]] = pr
        out.append(pr)
    return out


def unreleased_commits(repo, target_sha, source_sha):
    """Non-merge commits of target..source with no patch-equivalent on the target side.

    One `git cherry <target> <source>`: commits marked `-` are already on the target. A
    commit of the PR that is not listed at all is reachable from the target, so also there.
    """
    return {line[2:].strip() for line in git(repo, "cherry", target_sha, source_sha).splitlines()
            if line.startswith("+ ")}


def picked_onto(repo, sha):
    """Every SHA (maybe abbreviated) named by a `cherry picked from commit` trailer in sha's history.

    `git cherry-pick -x` writes the trailer (the one /envs-diff's collect.py honours), so a
    pick that reached the target through another branch is found even below the merge base,
    where `git cherry` does not look. The whole history is read, filtered by --grep.
    """
    log = git(repo, "log", "--no-merges", "--fixed-strings", "--grep=(cherry picked from commit ",
              "--format=%B", sha)
    return set(PICKED.findall(log))


def drift(repo, source_sha, target_sha, plumbing):
    """Subjects of non-merge commits on the target with no patch-equivalent on the source.

    `plumbing` is accepted for a uniform signature; only merge commits carry
    plumbing branch names and merges are skipped here anyway.
    """
    out = []
    for line in git(repo, "cherry", source_sha, target_sha).splitlines():
        if not line.startswith("+ "):
            continue
        sha = line[2:].strip()
        if len(git(repo, "show", "-s", "--format=%P", sha).split()) > 1:
            continue
        out.append(git(repo, "show", "-s", "--format=%s", sha))
    return out

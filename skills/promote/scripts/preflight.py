#!/usr/bin/env python3
"""Preflight gates for one promotion hop.

    preflight.py <target-env> [--for report|promote]

Writes <out_dir>/<source-branch>-<target-branch>/gate.json (an earlier run's is removed
first) and prints one line per gate. Exit 1 when any gate is FAIL, 2 usage, 3 no config,
4 config key missing or invalid.

Gates, in order: clean_tree, gh_auth, fetch, something_to_promote, drift, ci,
no_open_promotion. `--for report` only reads: drift (target commits the source lacks)
and an existing promotion branch are WARNINGs, and the tip of a promotion branch with an
open PR becomes the source (one with no open PR, such as a merged branch never deleted, is not).
`--for promote` (default) fails on both, except for a run cut short after its push: the
branch is at the pinned source SHA and has never had a PR, so the gate is a WARNING and
cut.py opens the PR.
"""
import contextlib
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config  # noqa: E402
import gitutil  # noqa: E402

BAD_CONCLUSIONS = {"failure", "cancelled", "timed_out"}


GhError = gitutil.GhError
gh_json = gitutil.gh_json


def gh_authenticated():
    """True when `gh auth status` succeeds. Tests patch this."""
    try:
        return subprocess.run(["gh", "auth", "status"], capture_output=True).returncode == 0
    except FileNotFoundError:
        return False


def _gate(name, level, detail="", data=None):
    g = {"name": name, "level": level, "detail": detail}
    if data is not None:
        g["data"] = data
    return g


def _never_had_pr(branch):
    """True only when gh answers that `branch` has had no PR in any state."""
    try:
        return not gh_json(["pr", "list", "--head", branch, "--state", "all", "--json", "number,url"])
    except GhError:
        return False


def _ci_gate(repo, cfg, sha):
    check = config.get(cfg, "ci.check_name")

    def data(verdict, url=""):
        return {"check_name": check, "verdict": verdict, "url": url}

    try:
        found = gh_json(["api", "repos/%s/commits/%s/check-runs?per_page=100" % (gitutil.slug(repo), sha)])
    except (GhError, gitutil.GitError) as e:
        return _gate("ci", "FAIL", "could not read check runs: %s" % e, data("not run"))
    runs = [r for r in (found or {}).get("check_runs", []) if r.get("name") == check]
    if not runs:
        return _gate("ci", "WARNING", "no verdict for this commit (no run named %s)" % check, data("not run"))
    passing = [r for r in runs if r.get("status") == "completed" and r.get("conclusion") == "success"]
    if passing:
        return _gate("ci", "OK", "%s passed on %s" % (check, sha[:8]),
                     data("passed", passing[0].get("html_url") or ""))
    states = sorted({"in progress" if r.get("status") != "completed" else str(r.get("conclusion"))
                     for r in runs})
    verdict = "running" if any(r.get("status") != "completed" for r in runs) else "failed"
    return _gate("ci", "FAIL", "%s has no passing run on %s (%s)" % (check, sha[:8], ", ".join(states)),
                 data(verdict, runs[0].get("html_url") or ""))


def _merge_changes_target(repo, target, source):
    """True when merging source into target would change the target's tree, or would conflict.

    `git merge-tree --write-tree` (git 2.38+) prints the merged tree on its first line and exits 1
    on a conflict; a conflict is a change to promote.
    """
    r = subprocess.run(["git", "merge-tree", "--write-tree", target, source], cwd=repo, text=True,
                       capture_output=True)
    if r.returncode == 1:
        return True
    if r.returncode != 0:
        raise gitutil.GitError("git merge-tree --write-tree failed (needs git 2.38+): %s" % r.stderr.strip())
    return r.stdout.splitlines()[0].strip() != gitutil.git(repo, "rev-parse", target + "^{tree}")


def run_gates(cfg, repo, target_env, mode="promote"):
    hop = gitutil.resolve_hop(cfg, target_env)
    sync_branch = "sync-merge-%s-%s" % (hop.source_branch, hop.target_branch)
    plumbing = gitutil.plumbing_re(cfg)
    gates = []
    result = {"source_sha": None, "target_sha": None, "for": mode,
              "hop": dict(vars(hop), target_env=target_env), "gates": gates, "passed": False}

    def finish():
        result["passed"] = not any(g["level"] == "FAIL" for g in gates)
        return result

    dirty = gitutil.git(repo, "status", "--porcelain", "--untracked-files=no")
    gates.append(_gate("clean_tree", "FAIL", "uncommitted changes in the working tree") if dirty
                 else _gate("clean_tree", "OK"))

    gates.append(_gate("gh_auth", "OK") if gh_authenticated()
                 else _gate("gh_auth", "FAIL", "gh is not logged in; run `gh auth login`"))

    try:
        listed = gitutil.git(repo, "ls-remote", "--heads", "origin",
                              "refs/heads/" + sync_branch)
    except gitutil.GitError as e:
        listed = ""
        err = str(e)
    else:
        err = ""
    sync_on_origin = bool(listed)
    wanted = [hop.source_branch, hop.target_branch] + ([sync_branch] if sync_on_origin else [])
    err = err or gitutil.fetch(repo, wanted)
    if err:
        gates.append(_gate("fetch", "FAIL", err))
        return finish()
    try:
        result["target_sha"] = gitutil.pin(repo, hop.target_branch)
        result["source_sha"] = gitutil.pin(repo, hop.source_branch)
        sync_sha = gitutil.pin(repo, sync_branch) if sync_on_origin else ""
    except gitutil.GitError as e:
        gates.append(_gate("fetch", "FAIL", "branch missing on origin: %s" % e))
        return finish()
    gates.append(_gate("fetch", "OK", "pinned %s and %s" % (hop.source_branch, hop.target_branch)))

    open_pr = None
    try:
        prs = gh_json(["pr", "list", "--head", sync_branch, "--state", "open", "--json", "number,url"])
        open_pr = (prs or [None])[0]
    except GhError:
        pass  # the branch on origin is still checked
    if mode == "report" and sync_sha and open_pr:  # a merged-but-undeleted branch is not the promotion
        result["source_sha"] = sync_sha
    source, target = result["source_sha"], result["target_sha"]

    # Something to promote only when merging the source would change the target's tree. A commit
    # count misses two normal histories: after a back-merge the source holds merge commits the
    # target lacks, and after a full patch the target already has every source change by cherry-pick.
    ahead = gitutil.git(repo, "rev-list", "--count", "--no-merges", "%s..%s" % (target, source))
    gates.append(_gate("something_to_promote", "OK", "%s commits to promote" % ahead)
                 if _merge_changes_target(repo, target, source)
                 else _gate("something_to_promote", "FAIL",
                            "%s has nothing that %s lacks" % (hop.source_branch, hop.target_branch)))

    extra = gitutil.drift(repo, source, target, plumbing)
    if extra:
        gates.append(_gate("drift", "FAIL" if mode == "promote" else "WARNING",
                           "%s has commits not on %s: %s. Back-merge first: sync-merge-%s-%s"
                           % (hop.target_branch, hop.source_branch, "; ".join(extra),
                              hop.target_branch, hop.source_branch)))
    else:
        gates.append(_gate("drift", "OK"))

    gates.append(_ci_gate(repo, cfg, source))

    if (mode == "promote" and sync_on_origin and not open_pr and sync_sha == source
            and _never_had_pr(sync_branch)):
        gates.append(_gate("no_open_promotion", "WARNING",
                           "promotion branch already pushed, PR not opened"))
    elif open_pr or sync_on_origin:
        what = ("open PR #%s" % open_pr["number"]) if open_pr else "branch %s on origin" % sync_branch
        gates.append(_gate("no_open_promotion", "FAIL" if mode == "promote" else "WARNING",
                           "%s already exists" % what))
    else:
        gates.append(_gate("no_open_promotion", "OK"))
    return finish()


def main(argv):
    args = list(argv)
    mode = "promote"
    if "--for" in args:
        i = args.index("--for")
        mode = args[i + 1] if i + 1 < len(args) else ""
        del args[i:i + 2]
    if len(args) != 1 or mode not in ("report", "promote"):
        print(__doc__, file=sys.stderr)
        return 2
    cfg = config.load()
    repo = gitutil.toplevel()
    try:
        path = os.path.join(gitutil.out_dir(cfg, gitutil.resolve_hop(cfg, args[0])), "gate.json")
        with contextlib.suppress(FileNotFoundError):
            os.remove(path)  # an earlier run's gate must not outlive a run that stops before writing one
        result = run_gates(cfg, repo, args[0], mode)
    except gitutil.GitError as e:
        print("promote: " + str(e), file=sys.stderr)
        return 1
    except KeyError as e:
        print("config key missing: %s" % e.args[0], file=sys.stderr)
        return 4
    except gitutil.ConfigError as e:
        print("promote: %s" % e, file=sys.stderr)
        return 4
    with open(path, "w") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    for g in result["gates"]:
        print("%-8s %-22s %s" % (g["level"], g["name"], g["detail"]))
    print("gate.json: " + path)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

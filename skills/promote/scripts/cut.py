#!/usr/bin/env python3
"""Push the gated commit to a promotion branch and open the pull request.

    cut.py <target-env> [--dry-run]

Reads gate.json, facts.json and copy.json from the hop's out dir. Refuses (exit 1) unless the
gate passed for a promotion, origin/<source branch> and origin/<target branch> still equal the
gated SHAs, facts.json was collected at those SHAs, copy.json is valid and the promotion branch
does not exist yet (or is the gated SHA with no PR, from a run cut short after its push). Then runs
`git push origin <source_sha>:refs/heads/sync-merge-<source>-<target>` and `gh pr create`, and
prints the PR URL. `--dry-run` prints the push (or, when the branch is already pushed at the
gated SHA, that there is none) and the PR command, and runs neither. Never merges, never
force-pushes, never checks out a branch. Exit 2 usage, 3 no config, 4 config key missing.
"""
import json
import os
import shlex
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config  # noqa: E402
import gitutil  # noqa: E402
import render  # noqa: E402

AREAS = [("Data model", "data_model"), ("Configuration", "configuration"), ("Scope", "scope"),
         ("Platform", "platform"), ("Testing", "testing")]


class Refused(Exception):
    pass


def _load(path, what):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        raise Refused("no usable %s; %s" % (path, what))


def summary_rows(facts, copy):
    """[(area, status, text)] for the five rows of page one, worded by render.py."""
    lines = copy.get("lines") or {}
    tickets = facts["scope"]["tickets"]
    areas = {"data_model": render.data_model_area(facts["data_model"], lines),
             "configuration": render.configuration_area(facts["configuration"], facts["hop"]),
             "scope": render.scope_area(facts["scope"], lines),
             "platform": render.platform_area(facts["platform"], lines),
             "testing": render.testing_area(facts["testing"], tickets)[:2]}
    return [(label, areas[key][0], areas[key][1]) for label, key in AREAS]


def _table(header, rows):
    cells = [header] + [[c.replace("|", "\\|") for c in r] for r in rows]
    widths = [max(len(r[i]) for r in cells) for i in range(len(header))]

    def line(r):
        return "| " + " | ".join(c.ljust(w) for c, w in zip(r, widths)) + " |"

    return "\n".join([line(cells[0]), "| " + " | ".join("-" * w for w in widths) + " |"]
                     + [line(r) for r in cells[1:]])


def pr_body(facts, copy):
    lines = copy.get("lines") or {}
    out = [copy["summary"].strip(), ""]
    critical = [c for c in facts["data_model"]["changes"] if c["level"] == "CRITICAL"]
    if critical:
        out.append("**Critical for data team**")
        out.append("")
        for c in critical:
            out.append("- `%s`: %s. %s" % (render.obj_name(c), render.kind_words(c["kind"]),
                                            (c.get("action") or "").strip()))
        out.append("")
    out.append(_table(["Area", "Status", "Summary"], [list(r) for r in summary_rows(facts, copy)]))
    tickets = facts["scope"]["tickets"]
    if tickets:
        out += ["", "**Tickets**", ""]
        for t in tickets:
            ref = "[%s](%s)" % (t["key"], t["url"]) if t.get("url") else t["key"]
            said = lines.get(t["id"], "").strip()
            out.append("- %s: %s" % (ref, said) if said else "- " + ref)
    return "\n".join(out) + "\n"


def remote_branch_sha(repo, branch):
    """The SHA of origin's branch, or "" when it does not exist."""
    listed = gitutil.git(repo, "ls-remote", "--heads", "origin", "refs/heads/" + branch)
    return listed.split()[0] if listed else ""


def run_gh(args):
    """Run `gh <args>` and return stdout. The one place `gh pr create` runs; tests patch it."""
    try:
        r = subprocess.run(["gh", *args], text=True, capture_output=True)
    except FileNotFoundError:
        raise Refused("gh is not installed")
    if r.returncode != 0:
        raise Refused("gh pr create failed: %s" % (r.stderr or r.stdout).strip())
    return r.stdout


def run(repo, cfg, target_env, dry_run=False, out=print):
    """Cut the branch and open the PR; returns the PR URL (None on a dry run)."""
    hop = gitutil.resolve_hop(cfg, target_env)
    folder = gitutil.out_dir(cfg, hop)
    gate_path = os.path.join(folder, "gate.json")
    gate = _load(gate_path, "run preflight.py first")
    if not isinstance(gate, dict):
        raise Refused("%s is malformed: not a JSON object; run preflight.py again" % gate_path)
    if gate.get("for") != "promote":
        raise Refused("gate.json was produced for %s, not for a promotion; run preflight.py again"
                      % (gate.get("for") or "an unknown purpose"))
    if not gate.get("passed"):
        raise Refused("gate.json did not pass; fix the failing gates and run preflight.py again")
    sha, target_sha = gate.get("source_sha"), gate.get("target_sha")
    if not all(isinstance(x, str) and x for x in (sha, target_sha)):
        raise Refused("gate.json is malformed: no source_sha or target_sha; run preflight.py again")
    facts = _load(os.path.join(folder, "facts.json"), "run collect.py first")
    copy = _load(os.path.join(folder, "copy.json"), "write the copy first")
    try:
        facts_sha, facts_target = facts["hop"]["source_sha"], facts["hop"]["target_sha"]
        facts["hop"]["date"]
        problems = render.validate(facts, copy)
        body = pr_body(facts, copy) if not problems else ""
    except (KeyError, TypeError, AttributeError, IndexError):
        raise Refused("facts.json or copy.json is malformed (missing or mistyped keys); "
                      "run collect.py again and rewrite the copy")
    if facts_sha != sha:
        raise Refused("facts.json was collected at %s, the gate approved %s; run collect.py again"
                      % (str(facts_sha)[:8], sha[:8]))
    if facts_target != target_sha:
        raise Refused("facts.json was collected against target %s, the gate approved %s; run collect.py again"
                      % (str(facts_target)[:8], target_sha[:8]))
    if problems:
        raise Refused("copy.json is invalid:\n  " + "\n  ".join(problems))

    err = gitutil.fetch(repo, [hop.source_branch, hop.target_branch])
    if err:
        raise Refused("could not fetch %s and %s: %s" % (hop.source_branch, hop.target_branch, err))
    if gitutil.pin(repo, hop.source_branch) != sha:
        raise Refused("Source moved since the gate. Run /promote again.")
    if gitutil.pin(repo, hop.target_branch) != target_sha:
        raise Refused("Target moved since the gate. Run /promote again.")
    branch = "sync-merge-%s-%s" % (hop.source_branch, hop.target_branch)
    repo_slug = gitutil.slug(repo)
    remote_sha = remote_branch_sha(repo, branch)
    resume = False
    if remote_sha:
        if remote_sha != sha:
            raise Refused("%s already exists on origin at a different commit; not overwriting it" % branch)
        try:
            existing = gitutil.gh_json(["pr", "list", "--repo", repo_slug, "--head", branch,
                                        "--state", "all", "--json", "number,url"])
        except gitutil.GhError as e:
            raise Refused("%s already exists on origin and gh could not say whether it has a PR: %s"
                          % (branch, e))
        if existing:
            raise Refused("%s already exists on origin with a pull request (%s)"
                          % (branch, existing[0].get("url") or "#%s" % existing[0].get("number")))
        resume = True

    title = "chore: promote %s to %s (%s)" % (hop.source_branch, hop.target_branch, facts["hop"]["date"])
    push = ["git", "push", "origin", "%s:refs/heads/%s" % (sha, branch)]

    def create(body_file):
        return ["gh", "pr", "create", "--repo", repo_slug, "--base", hop.target_branch, "--head", branch,
                "--title", title, "--body-file", body_file]

    if dry_run:
        out("no push: %s is already on origin at the gated commit" % branch if resume
            else " ".join(shlex.quote(a) for a in push))
        out(" ".join(shlex.quote(a) for a in create("<body file>")))
        return None
    if not resume:
        gitutil.git(repo, *push[1:])
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "body.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write(body)
        try:
            stdout = run_gh(create(path)[1:])
        except Refused as e:
            first = (str(e).splitlines() or [""])[0]
            raise Refused("%s was pushed but the PR could not be opened: %s. Run the promotion again "
                          "to retry, or open the PR by hand." % (branch, first))
    url = (stdout.strip().splitlines() or [""])[-1]
    out(url)
    return url


def main(argv):
    args = list(argv)
    dry = "--dry-run" in args
    args = [a for a in args if a != "--dry-run"]
    if len(args) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    cfg = config.load()
    repo = gitutil.toplevel()
    try:
        run(repo, cfg, args[0], dry)
    except (Refused, gitutil.GitError) as e:
        print("promote: %s" % e, file=sys.stderr)
        return 1
    except KeyError as e:
        print("config key missing: %s" % e.args[0], file=sys.stderr)
        return 4
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

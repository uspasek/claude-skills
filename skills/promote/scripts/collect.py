#!/usr/bin/env python3
"""Assemble facts.json for one promotion hop.

    collect.py keys <target-env>                        # ticket keys of the hop, one per line
    collect.py <target-env> [--fix-version V]           # write <out>/facts.json (old one removed first)

Reads <out>/gate.json (from preflight.py) and <out>/jira.json (rows written by the
skill: [{"key", "summary", "status", "fix_versions": ["..."], "qa_comment_url": null}],
one for every ticket key in the hop's PRs). Exit 1 when gate.json is absent or did not
pass, or jira.json is missing or wrong; 2 usage; 3 no config; 4 config key missing or unusable.
"""
import contextlib
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config  # noqa: E402
import envcheck  # noqa: E402
import gitutil  # noqa: E402
import schema  # noqa: E402
import scope  # noqa: E402
import yaml_json  # noqa: E402

JIRA_SHAPE = '[{"key": "", "summary": "", "status": "", "fix_versions": [""], "qa_comment_url": null}]'


class Refused(Exception):
    pass


def read_gate(out):
    path = os.path.join(out, "gate.json")
    try:
        with open(path) as f:
            gate = json.load(f)
    except (OSError, ValueError):
        raise Refused("no usable %s; run preflight.py first" % path)
    if not isinstance(gate, dict):
        raise Refused("no usable %s (not a JSON object); run preflight.py again" % path)
    if not gate.get("passed"):
        raise Refused("%s did not pass; fix the failing gates and run preflight.py again" % path)
    return gate


def previous_promotion(repo, target_sha, plumbing, hop=None):
    """Committer date (YYYY-MM-DD) of the newest first-parent plumbing merge on the target.

    With `hop`, a `sync-merge-*` merge counts only when it is this hop's own branch
    (`sync-merge-<source>-<target>`): a back-merge into the target is not a promotion."""
    own = "sync-merge-%s-%s" % (hop.source_branch, hop.target_branch) if hop else None
    log = gitutil.git(repo, "log", "--first-parent", "--merges", "--format=%cI%x09%s", target_sha)
    for line in log.splitlines():
        date, subject = line.split("\t", 1)
        m = gitutil.MERGE_PR.match(subject)
        if m and plumbing.search(m.group(2)):
            if own and m.group(2).startswith("sync-merge-") and m.group(2) != own:
                continue
            return date[:10]
    return None


def check_unique_ids(facts):
    ids = []
    for key, rows in (("data_model", "changes"), ("configuration", "changed"), ("configuration", "gaps"),
                      ("configuration", "confirm"), ("scope", "tickets"), ("platform", "changes")):
        ids += [r["id"] for r in facts[key][rows]]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        raise Refused("duplicate fact ids: %s" % ", ".join(dup))


def build(repo, cfg, target_env, fix_version, today=None):
    hop = gitutil.resolve_hop(cfg, target_env)
    out = gitutil.out_dir(cfg, hop)
    gate = read_gate(out)
    source, target = gate["source_sha"], gate["target_sha"]
    today = today or datetime.date.today()

    try:
        prs, released = scope.prs(repo, cfg, target, source, scope.pr_meta)
    except gitutil.GhError as e:
        raise Refused("gh pr view failed: %s" % e)
    needed = {k for p in prs for k in p["keys"]}
    jira_path = os.path.join(out, "jira.json")
    if os.path.isfile(jira_path) or needed:
        if not os.path.isfile(jira_path):
            raise Refused("%s is missing; write one row per ticket key (%s) as %s"
                          % (jira_path, ", ".join(sorted(needed)), JIRA_SHAPE))
        try:
            rows = scope.load_jira(jira_path, needed)
        except scope.JiraFileError as e:
            raise Refused("%s; expected shape %s" % (e, JIRA_SHAPE))
    else:
        rows = []
    fix_version = fix_version or (cfg.get("jira") or {}).get("fix_version") or None
    scope_obj, testing = scope.section(prs, rows, cfg, hop.target_envs, fix_version, released)

    gates = [{"name": g["name"], "level": g["level"], "detail": g["detail"]}
             for g in gate["gates"] if g["level"] == "WARNING"]
    if scope.tested_statuses(cfg, hop.target_envs[-1]) is None:
        gates.append({"name": "tested_statuses_missing", "level": "WARNING",
                      "detail": "jira.tested_statuses has no entry for %s, so no ticket counts as tested"
                                % hop.target_envs[-1]})
    ci = next((g.get("data") for g in gate["gates"] if g["name"] == "ci" and g.get("data")), None)
    testing["ci"] = ci or {"check_name": config.get(cfg, "ci.check_name"), "verdict": "not run", "url": ""}

    prev = previous_promotion(repo, target, gitutil.plumbing_re(cfg), hop)
    # What this release changes is measured from the merge base: a hotfix made on the target (drift)
    # is not removed by the promotion. Without drift the merge base is the target itself.
    base = gitutil.git(repo, "merge-base", target, source)
    configuration = envcheck.check_hop(repo, cfg, hop, source, base)  # quick: before the schema builds
    facts = {
        "project": {"title": cfg["title"], "client_name": cfg.get("client_name") or "",
                    "logo": cfg.get("logo") or None},
        "hop": {"source_env": hop.source_env, "target_envs": hop.target_envs,
                "source_branch": hop.source_branch, "target_branch": hop.target_branch,
                "source_sha": source, "target_sha": target, "base_sha": base, "date": today.isoformat(),
                "previous_promotion_date": prev,
                "gap_days": (today - datetime.date.fromisoformat(prev)).days if prev else None},
        "gates": gates,
        "data_model": schema.section(repo, cfg, source, base),
        "configuration": configuration,
        "scope": scope_obj,
        "platform": scope.platform(repo, cfg, target, source),
        "testing": {"ci": testing["ci"], "tested_count": testing["tested_count"],
                    "ticket_count": testing["ticket_count"], "below_required": testing["below_required"]},
    }
    check_unique_ids(facts)
    return facts, out


def keys_for(repo, cfg, target_env):
    hop = gitutil.resolve_hop(cfg, target_env)
    gate = read_gate(gitutil.out_dir(cfg, hop))
    try:
        prs, _ = scope.prs(repo, cfg, gate["target_sha"], gate["source_sha"], scope.pr_meta)
    except gitutil.GhError as e:
        raise Refused("gh pr view failed: %s" % e)
    seen = []
    for p in prs:
        seen += [k for k in p["keys"] if k not in seen]
    return seen


def main(argv):
    args = list(argv)
    fix_version = None
    if "--fix-version" in args:
        i = args.index("--fix-version")
        if i + 1 >= len(args):
            print(__doc__, file=sys.stderr)
            return 2
        fix_version = args[i + 1]
        del args[i:i + 2]
    keys_mode = args[:1] == ["keys"]
    if keys_mode:
        args = args[1:]
    if len(args) != 1 or (keys_mode and fix_version):
        print(__doc__, file=sys.stderr)
        return 2
    cfg = config.load()
    repo = gitutil.toplevel()
    try:
        if keys_mode:
            for k in keys_for(repo, cfg, args[0]):
                print(k)
            return 0
        with contextlib.suppress(FileNotFoundError):  # never leave an earlier run's facts behind
            os.remove(os.path.join(gitutil.out_dir(cfg, gitutil.resolve_hop(cfg, args[0])), "facts.json"))
        facts, out = build(repo, cfg, args[0], fix_version)
    except Refused as e:
        print("promote: %s" % e, file=sys.stderr)
        return 1
    except (gitutil.GitError, yaml_json.YamlToolMissing) as e:
        print("promote: %s" % e, file=sys.stderr)
        return 1
    except KeyError as e:
        print("config key missing: %s" % e.args[0], file=sys.stderr)
        return 4
    except gitutil.ConfigError as e:
        print("promote: %s" % e, file=sys.stderr)
        return 4
    path = os.path.join(out, "facts.json")
    with open(path, "w") as f:
        json.dump(facts, f, indent=2)
        f.write("\n")
    print("facts.json: " + path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

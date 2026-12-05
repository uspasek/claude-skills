"""Read the project's test-ticket config: <main checkout>/.claude/test-ticket.json.

    python3 config.py path                 # where the config is (exit 3 if missing)
    python3 config.py get jira.site        # one value (dicts and lists print as JSON)
    python3 config.py get envs.DEV.branch --default develop
    python3 config.py check                # validate the required keys, list problems
    python3 config.py envs                 # env names, nearest first (the ladder)
    python3 config.py main                 # the main checkout (first `git worktree list` line)

Scripts call this instead of hard-coding a repo, a Jira site or an env. The config is
looked up from the current directory, so run the scripts from inside the project.
Exit 3: no config (run `/test-ticket init`). Exit 4: a key is missing.
"""
import json
import os
import subprocess
import sys

REQUIRED = ["jira.site", "jira.project", "repo", "ci.workflow", "envs", "statuses"]


def main_checkout():
    try:
        out = subprocess.run(["git", "worktree", "list"], check=True, text=True,
                             capture_output=True).stdout
        return out.splitlines()[0].split()[0]
    except (subprocess.CalledProcessError, IndexError, FileNotFoundError):
        return os.getcwd()


def path():
    # the current worktree first (a branch may change the config), then the main checkout
    for root in (_toplevel(), main_checkout()):
        if root:
            p = os.path.join(root, ".claude", "test-ticket.json")
            if os.path.isfile(p):
                return p
    return None


def _toplevel():
    try:
        return subprocess.run(["git", "rev-parse", "--show-toplevel"], check=True, text=True,
                              capture_output=True).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None


def load():
    p = path()
    if not p:
        print("no .claude/test-ticket.json in this project; run `/test-ticket init`", file=sys.stderr)
        sys.exit(3)
    with open(p) as f:
        return json.load(f)


def get(cfg, dotted):
    cur = cfg
    for part in dotted.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            raise KeyError(dotted)
    return cur


def show(v):
    print(json.dumps(v) if isinstance(v, (dict, list)) else ("" if v is None else v))


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    cmd = args[0]
    if cmd == "main":
        print(main_checkout())
    elif cmd == "path":
        p = path()
        print(p or "")
        sys.exit(0 if p else 3)
    elif cmd == "envs":
        print(" ".join(load()["envs"].keys()))
    elif cmd == "get":
        cfg = load()
        try:
            show(get(cfg, args[1]))
        except KeyError:
            if "--default" in args:
                print(args[args.index("--default") + 1])
            else:
                print(f"config key missing: {args[1]}", file=sys.stderr)
                sys.exit(4)
    elif cmd == "check":
        cfg = load()
        bad = []
        for k in REQUIRED:
            try:
                get(cfg, k)
            except KeyError:
                bad.append(f"missing: {k}")
        for name, e in (cfg.get("envs") or {}).items():
            for k in ("branch", "deploy_job", "urls"):
                if k not in e:
                    bad.append(f"missing: envs.{name}.{k}")
        for i, s in enumerate(cfg.get("statuses") or []):
            for k in ("match", "env"):
                if k not in s:
                    bad.append(f"missing: statuses[{i}].{k}")
        print("\n".join(bad) or f"ok: {path()}")
        sys.exit(4 if bad else 0)
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)

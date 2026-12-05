"""Read this skill's project config: <main checkout>/.claude/<skill name>.json.

The skill name is this script's skill folder (e.g. skills/raid -> .claude/raid.json).

    python3 config.py path                 # where the config is (exit 3 if missing)
    python3 config.py get jira.site        # one value (dicts and lists print as JSON)
    python3 config.py get base_branch --default develop
    python3 config.py check                # validate the required keys, list problems
    python3 config.py main                 # the main checkout (first `git worktree list` line)

Scripts call this instead of hard-coding a Jira site, project, folder or command. The
config is looked up from the current directory, so run from inside the project.
Exit 3: no config (run `/<skill> init`). Exit 4: a key is missing.
"""
import json
import os
import subprocess
import sys

SKILL = os.path.basename(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FILE = f"{SKILL}.json"

REQUIRED = {
    "implement-ticket": ["jira.cloudId", "jira.project", "base_branch", "statuses"],
    "bug-internal": ["jira.site", "jira.cloudId", "jira.project", "jira.parent_epic", "envs", "surfaces"],
    "raid": ["log_dir", "base_branch", "commands.lint", "commands.readme"],
    "programme-report": ["owner", "client", "tool.dir", "tool.run", "deck_name", "voice", "sources"],
    "envs-diff": ["title", "envs"],
    "roadmap": ["title", "board.url", "board.parent_node_id", "board.section_name", "quarter.start", "quarter.weeks", "lanes", "sources"],
    "promote": ["title", "envs", "jira.site", "jira.cloudId", "jira.project", "jira.key_pattern", "ci.check_name",
                "schema.migrate_cmd", "schema.postgres_url", "schema.migrations_path", "env.values_path"],
}.get(SKILL, [])


def main_checkout():
    try:
        out = subprocess.run(["git", "worktree", "list"], check=True, text=True,
                             capture_output=True).stdout
        return out.splitlines()[0].split()[0]
    except (subprocess.CalledProcessError, IndexError, FileNotFoundError):
        return os.getcwd()


def _toplevel():
    try:
        return subprocess.run(["git", "rev-parse", "--show-toplevel"], check=True, text=True,
                              capture_output=True).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None


def path():
    # the current worktree first (a branch may change the config), then the main checkout
    for root in (_toplevel(), main_checkout()):
        if root:
            p = os.path.join(root, ".claude", FILE)
            if os.path.isfile(p):
                return p
    return None


def load():
    p = path()
    if not p:
        print(f"no .claude/{FILE} in this project; run `/{SKILL} init`", file=sys.stderr)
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
        print("\n".join(bad) or f"ok: {path()}")
        sys.exit(4 if bad else 0)
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)

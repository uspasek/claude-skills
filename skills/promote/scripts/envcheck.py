"""Configuration check: environment variables across values files, code reads and secrets.

    python3 envcheck.py branch [--base <branch>] [<ref>] [<env>]   # a feature branch against its base
    python3 envcheck.py branch <base>..<head> [<env>]               # an explicit range, e.g. a merged PR

`<ref>` (default HEAD) is compared with its merge base on origin/<branch>: the `--base`
branch (pass the PR's base branch when there is an open PR), else the lowest rung's branch.
A ref already on that branch exits 2 (pass a range). A range compares <head> with its merge
base with <base> (`..` and `...` alike), so `<merge>^1..<merge>^2` is the PR; it takes no `--base`.

`check_hop` returns the `configuration` object of facts.json for one promotion hop, comparing
the source with the merge base of target and source (the target itself unless it has drifted).
Every file is read by SHA with `git show <sha>:<path>`; nothing is checked out.

Design rule: an environment that cannot be read is reported as `unreadable` and is left
out of every comparison. It is never treated as empty, because an empty view would turn
into a false "no gaps". Variables and secrets are read from the dotted paths
`env.values_path` and `env.secrets_path`; later files in `values_files` win.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field

import config
import gitutil
import yaml_json

DEFAULTS = {
    "secrets_path": "",
    "example_file": "",
    "read_patterns": ['env::var\\(\\s*"([A-Z0-9_]+)"', 'env!\\(\\s*"([A-Z0-9_]+)"'],
    "read_exclude": ["tests/", "test/"],
    "external": [],
    "intentional_differences": [],
    "optional": [],
    "secret_pattern": "SECRET|TOKEN|PASSWORD|KEY|DSN",
}
HIDDEN = "(hidden)"


@dataclass
class EnvView:
    vars: dict = field(default_factory=dict)
    secrets: dict = field(default_factory=dict)
    unreadable: list = field(default_factory=list)

    @property
    def ok(self):
        return not self.unreadable

    @property
    def names(self):
        return set(self.vars) | set(self.secrets)


def _settings(cfg):
    s = dict(DEFAULTS, **(cfg.get("env") or {}))
    if not s.get("values_path"):
        raise gitutil.ConfigError("env.values_path is not set: the dotted path to the env map in each values file")
    return s


def _lookup(doc, dotted):
    """(True, value) at the dotted path of doc, or (False, None) when the path is absent."""
    cur = doc
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return False, None
        cur = cur[part]
    return True, cur


def _show(repo, sha, path):
    """File text at sha, or None when it does not exist there."""
    try:
        return gitutil.git(repo, "show", "%s:%s" % (sha, path))
    except gitutil.GitError:
        return None


def env_at(repo, sha, env_cfg, cfg, absent_ok=False):
    """The merged variables and secrets of one environment at one commit.

    `absent_ok` is for the older side of a range: a file that does not exist there yet
    counts as empty (a new overlay), while a file that is present but broken stays unreadable.
    """
    s = _settings(cfg)
    view = EnvView()
    name = env_cfg["name"]
    files = env_cfg.get("values_files") or []
    if not files:
        view.unreadable.append({"env": name, "file": "", "reason": "no values_files configured"})
        return view
    blockless = []
    found_block = False
    short = sha[:8]
    for path in files:
        text = _show(repo, sha, path)
        if text is None and absent_ok:
            continue
        if text is None:
            view.unreadable.append({"env": name, "file": path,
                                    "reason": "file does not exist at %s" % short})
            continue
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = os.path.join(tmp, "values.yaml")
            with open(tmp_path, "w") as f:
                f.write(text + "\n")
            try:
                doc = yaml_json.load(tmp_path)
            except yaml_json.YamlUnreadable as e:
                view.unreadable.append({"env": name, "file": path,
                                        "reason": "cannot be parsed at %s" % short})
                continue
        paths = [p for p in (s["values_path"], s["secrets_path"]) if p]
        blocks = [(dotted, *_lookup(doc, dotted)) for dotted in paths]
        # A block written as a list or a string holds no names a comparison could read: reading it as
        # empty would turn into a false "no gaps". An empty block (YAML null) is a map with no names.
        bad = [dotted for dotted, has, value in blocks
               if has and value is not None and not isinstance(value, dict)]
        if bad:
            view.unreadable.append({"env": name, "file": path,
                                    "reason": "%s is not a map of name to value" % bad[0]})
            continue
        if not any(has for _, has, _ in blocks):
            blockless.append(path)
            continue
        found_block = True
        view.vars.update(yaml_json.dig(doc, s["values_path"]))
        if s["secrets_path"]:
            view.secrets.update(yaml_json.dig(doc, s["secrets_path"]))
    if not found_block and not view.unreadable:
        for path in blockless:
            view.unreadable.append({"env": name, "file": path, "reason":
                                    "has no %s at %s" % (" or ".join(paths), short)})
    return view


def example_at(repo, sha, cfg):
    """(vars, reason) of the example file; reason is None when readable or not configured."""
    path = _settings(cfg)["example_file"]
    if not path:
        return {}, None
    text = _show(repo, sha, path)
    if text is None:
        return {}, "file does not exist at %s" % sha[:8]
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = re.sub(r"^export\s+", "", line).split("=", 1)
        if k.strip():
            out[k.strip()] = v.strip()
    return out, None


def _grep_pattern(p):
    """Make a Python regex safe for POSIX ERE so git grep can pre-filter lines."""
    return p.replace("\\s", "[[:space:]]").replace("\\d", "[0-9]").replace("\\w", "[A-Za-z0-9_]")


def reads_at(repo, sha, cfg):
    """Variable names the code reads, found by `git grep -E` on the commit.

    Files under an `env.read_exclude` path prefix (default tests/ and test/) are skipped.
    """
    s = _settings(cfg)
    exclude = s["read_exclude"]
    exclude = (exclude,) if isinstance(exclude, str) else tuple(exclude)
    names = set()
    for pat in s["read_patterns"]:
        rx = gitutil.config_regex(pat, "env.read_patterns")
        r = subprocess.run(["git", "grep", "-I", "-z", "-E", "-e", _grep_pattern(pat), sha],
                           cwd=repo, text=True, capture_output=True)
        if r.returncode > 1:
            raise gitutil.GitError("git grep failed: %s" % r.stderr.strip())
        for line in r.stdout.splitlines():
            where, _, text = line.partition("\0")  # <sha>:<path>, then the matching line
            if where[len(sha) + 1:].startswith(exclude):
                continue
            for m in rx.finditer(text):
                if m.groups() and m.group(1):
                    names.add(m.group(1))
    return names


# scheme://user:password@ : the userinfo of a URL that carries a password (a password may hold
# ":", "#" or "@" but not "/", which would end the authority; the host starts after the last
# "@", as URL parsers read it; the user part holds none of :/?#@).
_URL_CREDENTIALS = re.compile(r"\b([A-Za-z][A-Za-z0-9+.\-]*://)[^\s:/?#@]*:[^\s/]+@")


def redact_url_credentials(value):
    """value with the userinfo of every URL that carries a password shown as `scheme://***@host`.

    A map or list value is shown as its JSON text; any other non-text value is returned as it is."""
    if isinstance(value, (dict, list)):
        value = json.dumps(value, sort_keys=True)
    if not isinstance(value, str):
        return value
    return _URL_CREDENTIALS.sub(r"\1***@", value)


def _secret_re(s):
    """env.secret_pattern compiled, case-insensitive; ConfigError naming the key when invalid."""
    return gitutil.config_regex(s["secret_pattern"], "env.secret_pattern", re.I)


def _is_secret(name, s, secrets=()):
    return name in secrets or bool(_secret_re(s).search(name))


def _shown(name, value, s, secrets=()):
    """A value as the report may print it: a secret is hidden, URL credentials are redacted."""
    return HIDDEN if value != "" and _is_secret(name, s, secrets) else redact_url_credentials(value)


def _diff(before_vars, after_vars, before_secrets, after_secrets, s, env):
    rows = []
    b = dict(before_vars, **before_secrets)
    a = dict(after_vars, **after_secrets)
    sec = set(before_secrets) | set(after_secrets)
    for name in sorted(set(a) | set(b)):
        bv, av = b.get(name, ""), a.get(name, "")
        if (name in b) == (name in a) and bv == av:
            continue
        row = {"name": name, "env": env, "before": _shown(name, bv, s, sec),
               "after": _shown(name, av, s, sec), "secret": _is_secret(name, s, sec)}
        if not row["secret"] and bv != av and row["before"] == row["after"]:  # only URL credentials changed
            row.update(before=HIDDEN, after=HIDDEN, secret=True)
        rows.append(row)
    return rows


def _env_cfg(cfg, name):
    return next(e for e in cfg["envs"] if e["name"] == name)


def _add_unreadable(rows, new):
    for r in new:  # one row per bad file, whichever commit showed it first
        if (r["env"], r["file"]) not in {(x["env"], x["file"]) for x in rows}:
            rows.append(r)


def _external_new(cfg, read_now, read_before):
    s = _settings(cfg)
    return [e for e in s["external"] if e["name"] in read_now and e["name"] not in read_before]


def check_hop(repo, cfg, hop, source_sha, base_sha):
    s = _settings(cfg)
    _secret_re(s)  # a bad pattern stops the run even when no value needs hiding
    unreadable = []
    src_cfg = _env_cfg(cfg, hop.source_env)
    src = env_at(repo, source_sha, src_cfg, cfg)
    _add_unreadable(unreadable, src.unreadable)

    changed, confirm, intentional = [], [], {}
    gap_map, target_views = {}, {}
    for tname in hop.target_envs:
        tcfg = _env_cfg(cfg, tname)
        at_src = env_at(repo, source_sha, tcfg, cfg)
        at_tgt = env_at(repo, base_sha, tcfg, cfg, absent_ok=True)
        _add_unreadable(unreadable, at_src.unreadable + at_tgt.unreadable)
        if at_src.ok and at_tgt.ok:
            changed += _diff(at_tgt.vars, at_src.vars, at_tgt.secrets, at_src.secrets, s, tname)
            for name in sorted(at_src.secrets):  # a new secret, or one whose reference moved
                if at_tgt.secrets.get(name) != at_src.secrets[name]:
                    confirm.append({"name": name, "env": tname,
                                    "where": redact_url_credentials(at_src.secrets[name]), "owner": ""})
        if src.ok and at_src.ok and at_tgt.ok:
            for name in sorted(src.names):
                if name in at_src.names:
                    continue
                entry = next((d for d in s["intentional_differences"] if d["name"] == name and
                              tname.lower() in [e.lower() for e in d.get("envs", [])]), None)
                if entry:
                    rec = intentional.setdefault(name, {"name": name, "envs": [],
                                                        "reason": entry.get("reason", "")})
                    rec["envs"].append(tname)
                    continue
                g = gap_map.setdefault(name, {"name": name, "set_in": [hop.source_env],
                                              "missing_in": []})
                g["missing_in"].append(tname)
        target_views[tname] = at_src
    gaps = sorted(gap_map.values(), key=lambda g: g["name"])
    for g in gaps:  # target envs that already have the name sit next to the source env
        g["set_in"] += [t for t, v in target_views.items()
                        if v.ok and t not in g["missing_in"] and g["name"] in v.names]

    ex_src, ex_reason = example_at(repo, source_sha, cfg)
    ex_tgt, _ = example_at(repo, base_sha, cfg)
    if ex_reason:
        _add_unreadable(unreadable, [{"env": "example", "file": s["example_file"],
                                      "reason": ex_reason}])
    elif s["example_file"]:
        changed += _diff(ex_tgt, ex_src, {}, {}, s, "example")

    # Only names this range introduces: a new read set nowhere, a new name that nothing reads.
    read_now = reads_at(repo, source_sha, cfg)
    read_before = reads_at(repo, base_sha, cfg)
    set_names, set_before, any_view = set(), set(), False
    for e in cfg["envs"]:
        v = env_at(repo, source_sha, e, cfg)
        _add_unreadable(unreadable, v.unreadable)
        if v.ok:
            any_view = True
            set_names |= v.names
            old = env_at(repo, base_sha, e, cfg, absent_ok=True)
            set_before |= old.names if old.ok else v.names  # unreadable before: nothing is new
    if not ex_reason and s["example_file"]:
        any_view = True
        set_names |= set(ex_src)
        set_before |= set(ex_tgt)
    external = {e["name"] for e in s["external"]}
    # Optional variables: read with a safe default and unset on purpose. Listed, never a finding.
    optional_cfg = {e["name"]: e for e in s["optional"]}
    optional = [{"name": n, "reason": optional_cfg[n].get("reason", "")}
                for n in sorted(optional_cfg) if n in read_now and n not in set_names] if any_view else []
    read_never_set = sorted(read_now - read_before - set_names - external - set(optional_cfg)) if any_view else []
    set_never_read = sorted(set_names - set_before - read_now - external - set(optional_cfg)) if any_view else []

    for e in _external_new(cfg, read_now, read_before):
        for tname in hop.target_envs:
            confirm.append({"name": e["name"], "env": tname, "where": "platform",
                            "owner": e.get("owner", "")})

    for i, r in enumerate(changed, 1):
        r["id"] = "cfg-%d" % i
    for i, r in enumerate(gaps, 1):
        r["id"] = "gap-%d" % i
    for i, r in enumerate(confirm, 1):
        r["id"] = "sec-%d" % i
    order = lambda r, keys: {k: r[k] for k in keys}
    return {
        "changed": [order(r, ["id", "name", "env", "before", "after", "secret"]) for r in changed],
        "gaps": [order(r, ["id", "name", "set_in", "missing_in"]) for r in gaps],
        "read_never_set": read_never_set,
        "set_never_read": set_never_read,
        "optional": optional,
        "confirm": [order(r, ["id", "name", "env", "where", "owner"]) for r in confirm],
        "intentional": sorted(intentional.values(), key=lambda r: r["name"]),
        "unreadable": unreadable,
    }


def check_branch(repo, cfg, base_sha, head_sha, only_env=None):
    """A feature branch (head) against its base: what it changes and which envs lack it."""
    s = _settings(cfg)
    _secret_re(s)
    envs = cfg["envs"]
    unreadable, changed, per_env, confirm = [], [], [], []
    new_names = {}
    views = {}
    for e in envs:
        before, after = env_at(repo, base_sha, e, cfg, absent_ok=True), env_at(repo, head_sha, e, cfg)
        views[e["name"]] = after
        _add_unreadable(unreadable, before.unreadable + after.unreadable)
        if not (before.ok and after.ok):
            continue
        rows = _diff(before.vars, after.vars, before.secrets, after.secrets, s, e["name"])
        if only_env is None or e["name"].lower() == only_env.lower():
            changed += rows
        for r in rows:
            if r["after"] != "" and r["name"] not in before.names:
                new_names.setdefault(r["name"], r)
        if only_env is None or e["name"].lower() == only_env.lower():
            for name in sorted(after.secrets):
                if before.secrets.get(name) != after.secrets[name]:
                    confirm.append({"name": name, "env": e["name"],
                                    "where": redact_url_credentials(after.secrets[name]), "owner": ""})
    for name in sorted(new_names):
        for e in envs:
            if only_env is not None and e["name"].lower() != only_env.lower():
                continue
            v = views[e["name"]]
            if not v.ok:
                continue
            if name in v.names:
                state = "set"
            elif any(d["name"] == name and e["name"].lower() in [x.lower() for x in d.get("envs", [])]
                     for d in s["intentional_differences"]):
                state = "intentional"
            else:
                state = "missing"
            per_env.append({"name": name, "env": e["name"], "state": state})

    ex_head, ex_reason = example_at(repo, head_sha, cfg)
    ex_base, _ = example_at(repo, base_sha, cfg)
    if ex_reason:
        _add_unreadable(unreadable, [{"env": "example", "file": s["example_file"],
                                      "reason": ex_reason}])
    elif s["example_file"] and only_env is None:
        changed += _diff(ex_base, ex_head, {}, {}, s, "example")

    read_head, read_base = reads_at(repo, head_sha, cfg), reads_at(repo, base_sha, cfg)
    set_names = set(ex_head)
    any_view = bool(s["example_file"]) and not ex_reason
    for v in views.values():
        if v.ok:
            any_view = True
            set_names |= v.names
    external = {e["name"] for e in s["external"]}
    optional_names = {e["name"] for e in s["optional"]}
    new_reads = read_head - read_base
    read_never_set = sorted(new_reads - set_names - external - optional_names) if any_view else []
    for e in _external_new(cfg, read_head, read_base):
        for env in envs:
            if only_env is None or env["name"].lower() == only_env.lower():
                confirm.append({"name": e["name"], "env": env["name"], "where": "platform",
                                "owner": e.get("owner", "")})
    return {"changed": changed, "per_env": per_env, "read_never_set": read_never_set,
            "confirm": confirm, "unreadable": unreadable}


def _table(rows, cols):
    if not rows:
        return ["  (none)"]
    widths = [max(len(c), *(len(str(r[c])) for r in rows)) for c in cols]
    line = lambda vals: "  " + "  ".join(str(v).ljust(w) for v, w in zip(vals, widths)).rstrip()
    return [line(cols), line(["-" * w for w in widths])] + [line([r[c] for c in cols]) for r in rows]


def _commit(repo, ref):
    return gitutil.git(repo, "rev-parse", "--verify", (ref or "HEAD") + "^{commit}")


def _branch_range(repo, cfg, ref, base_branch=None):
    """(base_sha, head_sha) to compare, or (None, None) after printing why there is nothing to.

    A ref is compared with origin/<base_branch>, by default the lowest rung's branch.
    """
    if ".." in ref:
        left, right = ref.split("...", 1) if "..." in ref else ref.split("..", 1)
        tip, head = _commit(repo, left), _commit(repo, right)
        base = gitutil.git(repo, "merge-base", tip, head)
        if base == head:
            print("promote: nothing to compare: %s is already in %s" % (right or "HEAD", left or "HEAD"),
                  file=sys.stderr)
            return None, None
        return base, head
    head = _commit(repo, ref)
    base_branch = base_branch or cfg["envs"][0]["branch"]
    tip = gitutil.pin(repo, base_branch)
    if not tip:
        print("promote: origin/%s not found; fetch first" % base_branch, file=sys.stderr)
        return None, None
    base = gitutil.git(repo, "merge-base", tip, head)
    if base == head:
        print("promote: %s is already on origin/%s, so there is nothing to compare "
              "(already merged: pass a range, for example <merge^1>..<merge^2>)" % (ref, base_branch),
              file=sys.stderr)
        return None, None
    return base, head


def _cli(argv):
    argv, base_branch = list(argv), None
    if "--base" in argv:
        i = argv.index("--base")
        base_branch = argv[i + 1] if i + 1 < len(argv) else ""
        del argv[i:i + 2]
    if not argv or argv[0] != "branch" or len(argv) > 3 or base_branch == "":
        print(__doc__, file=sys.stderr)
        return 2
    cfg = config.load()
    repo = gitutil.toplevel()
    rest = argv[1:]
    names = [e["name"].lower() for e in cfg["envs"]]
    ref, only = "HEAD", None
    if len(rest) == 2:
        ref, only = rest
    elif len(rest) == 1:
        if rest[0].lower() in names and not gitutil.git(repo, "rev-parse", "--verify", "--quiet",
                                                        rest[0], check=False):
            only = rest[0]
        else:
            ref = rest[0]
    if only is not None and only.lower() not in names:
        print("promote: unknown env %r" % only, file=sys.stderr)
        return 2
    if base_branch and ".." in ref:
        print("promote: a range sets its own base; drop --base", file=sys.stderr)
        return 2
    try:
        base, head = _branch_range(repo, cfg, ref, base_branch)
    except gitutil.GitError as e:
        print("promote: %s" % e, file=sys.stderr)
        return 2
    if base is None:
        return 2
    try:
        res = check_branch(repo, cfg, base, head, only)
    except gitutil.ConfigError as e:
        print("promote: %s" % e, file=sys.stderr)
        return 4
    except yaml_json.YamlToolMissing as e:
        print("promote: %s" % e, file=sys.stderr)
        return 1
    print("Changed variables")
    print("\n".join(_table(res["changed"], ["env", "name", "before", "after"])))
    print("Presence per environment")
    print("\n".join(_table(res["per_env"], ["name", "env", "state"])))
    print("Read by code, set nowhere")
    print("\n".join("  " + n for n in res["read_never_set"]) or "  (none)")
    print("Needs confirming")
    print("\n".join(_table(res["confirm"], ["env", "name", "where", "owner"])))
    print("Unreadable")
    print("\n".join(_table(res["unreadable"], ["env", "file", "reason"])))
    bad = any(r["state"] == "missing" for r in res["per_env"]) or res["read_never_set"] \
        or res["unreadable"]
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))

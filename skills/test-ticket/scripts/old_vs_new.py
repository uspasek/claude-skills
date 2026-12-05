"""Prove a fix PR's test tells the old code from the fix.

    python3 <skill>/scripts/old_vs_new.py 616 <run folder> [<test name>...]

Config (.claude/test-ticket.json, key old_vs_new): runner "cargo" (the only one so far),
clone (a local clone of `repo`, relative to the main checkout; default: the main
checkout itself), strip_env (env vars removed before cargo runs), ignored_setup (a
command run in the worktree when an #[ignore]d test needs a service, e.g. a database;
ignored_setup_port is checked first and the command skipped if it answers).

The test must fail on the code just before the PR merged (merge^1, with only the
PR's test files laid over it) and pass on the PR's merge commit. Test names default
to every test function the PR added or changed, or that calls a test helper it
changed. Only the crates those tests live in are built, into a cache kept at
<main checkout>/.local/test-ticket/target; a run takes 3 to 4 minutes, so run it
in the background.

Prints key: value lines and one `before_json:` line per test, ready to paste as the
check's `before` in results.json. The trimmed cargo output goes to
<run folder>/old-vs-new-<PR>.log, which the check lists in `files`.

Exit 0  PROVEN: every test fails (or cannot build) without the fix, passes with it
Exit 3  NOT_PROVEN: a test passes without the fix too, so it proves nothing
Exit 4  NO_TEST_IN_PR: the PR changed no Rust test function
Exit 5  INCONCLUSIVE: a lookup, build or run went wrong; nothing was concluded
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config  # noqa: E402

CFG = config.load()
REPO = CFG["repo"]
OVN = CFG.get("old_vs_new") or {}
TEST_FILE = re.compile(r"(^|/)tests(/|\.rs$)|_tests?\.rs$|(^|/)test_support")
TEST_ATTR = re.compile(r"#\[\s*(\w+::)*(test|rstest)\b")
FN = re.compile(r"^\s*(pub(\([^)]*\))?\s+)?(async\s+)?fn\s+(\w+)")
MOD = re.compile(r"^\s*(pub(\([^)]*\))?\s+)?mod\s+(\w+)\s*;")
KEEP = re.compile(r"^(test |error|failures:|---- |thread .* panicked|\s+(left|right)|test result)")


def sh(*cmd, cwd=None, env=None):
    return subprocess.run(cmd, cwd=cwd, env=env, check=True, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout


def stop(why):
    print(f"verdict: INCONCLUSIVE ({why})")
    sys.exit(5)


def added_lines(diff):
    """{path: set of new-side line numbers} from a -U0 diff."""
    out, path = {}, None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
        m = re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@", line)
        if m and path:
            start, n = int(m.group(1)), int(m.group(2) or 1)
            out.setdefault(path, set()).update(range(start, start + n))
    return out


def fns(src):
    """[(name, first line incl. attributes, last line, attribute text)], 1-based."""
    lines = src.splitlines()
    found = []
    for i, line in enumerate(lines):
        m = FN.match(line)
        if not m:
            continue
        top = i
        while top > 0 and re.match(r"^\s*(#\[|///|//)", lines[top - 1]):
            top -= 1
        depth, end, opened = 0, i, False
        for j in range(i, len(lines)):
            depth += lines[j].count("{") - lines[j].count("}")
            opened = opened or "{" in lines[j]
            if opened and depth <= 0:
                end = j
                break
        found.append((m.group(4), top + 1, end + 1, "\n".join(lines[top:i])))
    return found


def outcome(out, name):
    hits = re.findall(rf"^test (?:\S+::)?{re.escape(name)} \.\.\. (\w+)", out, re.M)
    if hits and all(h == "ok" for h in hits):
        return "passed"
    if "FAILED" in hits:
        return "failed"
    if not hits and re.search(r"^error(\[E\d+\])?:|could not compile", out, re.M):
        return "did not compile"
    return "not found"


def main(pr, run, names):
    if OVN.get("runner", "cargo") != "cargo":
        stop(f"old_vs_new.runner '{OVN.get('runner')}' is not supported yet (only cargo)")
    main_co = config.main_checkout()
    ext = os.path.join(main_co, OVN.get("clone", "."))
    cache = os.path.join(main_co, ".local", "test-ticket")
    wt = os.path.join(cache, f"{REPO.split('/')[-1]}-pr{pr}")
    log = os.path.join(run, f"old-vs-new-{pr}.log")
    os.makedirs(cache, exist_ok=True)

    try:
        state, merge = sh("gh", "pr", "view", pr, "-R", REPO, "--json", "state,mergeCommit",
                          "-q", '"\\(.state) \\(.mergeCommit.oid // "-")"').split()
    except (subprocess.CalledProcessError, ValueError):
        stop(f"gh pr view {pr} failed; rerun")
    if state != "MERGED":
        stop(f"PR #{pr} is {state}, not merged")
    try:
        sh("git", "-C", ext, "fetch", "-q", "origin")
        before = sh("git", "-C", ext, "rev-parse", f"{merge}^1").strip()
    except subprocess.CalledProcessError as e:
        stop(f"git in {ext} failed: {e.stderr.strip()[:200]}")
    print(f"pr: #{pr}\nbefore_sha: {before[:9]} (just before the PR merged)\nfix_sha: {merge[:9]} (the PR's merge)")

    # --- the PR's Rust test files, and the test functions it added or changed
    changed = [p for p in sh("git", "-C", ext, "diff", "--name-only", "--diff-filter=AM", before, merge).split()
               if p.endswith(".rs")]
    test_files = [p for p in changed if TEST_FILE.search(p)]
    touched, info = [], {}
    if test_files:
        adds = added_lines(sh("git", "-C", ext, "diff", "-U0", before, merge, "--", *test_files))
        for p in test_files:
            src = sh("git", "-C", ext, "show", f"{merge}:{p}")
            body = src.splitlines()
            found = fns(src)
            # a changed helper counts through the tests in this file that call it
            helpers = [n for n, top, end, attrs in found if not TEST_ATTR.search(attrs)
                       and any(top <= x <= end for x in adds.get(p, ()))]
            for name, top, end, attrs in found:
                if not TEST_ATTR.search(attrs):
                    continue
                info.setdefault(name, (p, "#[ignore" in attrs))
                text = "\n".join(body[top - 1:end])
                if (any(top <= n <= end for n in adds.get(p, ()))
                        or any(re.search(rf"\b{h}\s*\(", text) for h in helpers)) and name not in touched:
                    touched.append(name)
    names = names or touched
    if not names:
        print(f"verdict: NO_TEST_IN_PR (PR #{pr} changed no Rust test function)")
        sys.exit(4)
    print("tests: " + " ".join(names))

    # crates to build: the member dir each test file sits in
    members = re.findall(r'"([^"]+)"', re.search(r"members\s*=\s*\[(.*?)\]",
                         sh("git", "-C", ext, "show", f"{merge}:Cargo.toml"), re.S).group(1))
    pkgs = set()
    for p in {info[n][0] for n in names if n in info} or set(test_files):
        d = max((m for m in members if p.startswith(m + "/")), key=len, default=None)
        if d:
            toml = sh("git", "-C", ext, "show", f"{merge}:{d}/Cargo.toml")
            pkgs.add(re.search(r'^name\s*=\s*"([^"]+)"', toml, re.M).group(1))
    ignored = any(info.get(n, ("", False))[1] for n in names)

    # --- old code + the PR's tests, in a worktree of the service repo
    def clean():
        subprocess.run(["git", "-C", ext, "worktree", "remove", "--force", wt], capture_output=True)
        shutil.rmtree(wt, ignore_errors=True)
        subprocess.run(["git", "-C", ext, "worktree", "prune"], capture_output=True)

    clean()
    head = [f"# old-vs-new for PR #{pr}", f"before: {before}", f"fix:    {merge}",
            f"tests:  {' '.join(names)}", f"crates: {' '.join(sorted(pkgs))}",
            f"laid over the old code: {' '.join(test_files)}"]
    try:
        sh("git", "-C", ext, "worktree", "add", "-q", "--detach", wt, before)
        sh("git", "-C", wt, "checkout", "-q", merge, "--", *test_files)
        # a new test file needs the `mod foo_test;` the PR added in a non-test file
        other = [p for p in changed if p not in test_files]
        if other:
            diff = sh("git", "-C", ext, "diff", "-U0", before, merge, "--", *other)
            path, prev = None, ""
            for line in diff.splitlines():
                if line.startswith("+++ "):
                    path = line[6:]
                elif line.startswith("+") and path:
                    m = MOD.match(line[1:])
                    if m and ("cfg(test)" in prev or re.search(r"tests?$", m.group(3))):
                        target = os.path.join(wt, path)
                        src = open(target).read() if os.path.isfile(target) else None
                        if src is not None and not re.search(rf"^\s*(pub(\([^)]*\))?\s+)?mod\s+{m.group(3)}\s*;", src, re.M):
                            open(target, "a").write(f"\n#[cfg(test)]\nmod {m.group(3)};\n")
                            head.append(f"declared: mod {m.group(3)} in {path}")
                    prev = line[1:]

        if ignored and OVN.get("ignored_setup"):
            try:
                socket.create_connection(("127.0.0.1", int(OVN.get("ignored_setup_port", 0))), timeout=2).close()
            except (OSError, ValueError):
                subprocess.run(OVN["ignored_setup"], shell=True, cwd=wt, capture_output=True, check=True)

        env = {k: v for k, v in os.environ.items() if k not in
               tuple(OVN.get("strip_env", ["DATABASE_URL"]))}
        env.update(CARGO_TARGET_DIR=os.path.join(cache, "target"), CARGO_TERM_COLOR="never")
        cmd = ["cargo", "test"] + [a for p in sorted(pkgs) for a in ("-p", p)] + ["--tests", "--"]
        cmd += (["--include-ignored"] if ignored else []) + names

        def cargo():
            return subprocess.run(cmd, cwd=wt, env=env, text=True,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT).stdout

        old = cargo()
        sh("git", "-C", wt, "checkout", "-q", "-f", "--detach", merge)
        sh("git", "-C", wt, "clean", "-qfd")
        new = cargo()
    except subprocess.CalledProcessError as e:
        stop(f"{' '.join(e.cmd[:4])} failed: {(e.stderr or '').strip()[:200]}")
    finally:
        clean()

    def trim(out, cap):
        kept = [l for l in out.splitlines() if KEEP.match(l) and "ok. 0 passed; 0 failed" not in l]
        return kept[:cap] + ([f"... {len(kept) - cap} more lines"] if len(kept) > cap else [])

    with open(log, "w") as f:
        f.write("\n".join(head + [f"\n## without the fix ({before[:9]})"] + trim(old, 120)
                          + [f"\n## with the fix ({merge[:9]})"] + trim(new, 60)) + "\n")

    status = 0
    for name in names:
        b, a = outcome(old, name), outcome(new, name)
        print(f"test: {name} without_fix={b} with_fix={a}")
        if a != "passed" or b == "not found":
            status = max(status, 5) if status != 3 else 3
        elif b == "passed":
            status = 3
        print("before_json: " + json.dumps({"test": name, "sha": before[:9], "fix_sha": merge[:9],
                                            "result": b, "log": os.path.basename(log)}))
    print(f"log: {log}")
    print({0: "verdict: PROVEN (fails without the fix, passes with it)",
           3: "verdict: NOT_PROVEN (a test passes without the fix too, so it proves nothing)",
           5: "verdict: INCONCLUSIVE (a test did not pass with the fix, or never ran without it; see the log)"}[status])
    return status


if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)  # readable while it runs in the background
    if len(sys.argv) < 3 or not sys.argv[1].isdigit() or not os.path.isdir(sys.argv[2]):
        print("usage: old_vs_new.py <PR number> <run folder> [<test name>...]", file=sys.stderr)
        sys.exit(2)
    sys.exit(main(sys.argv[1], os.path.abspath(sys.argv[2]), sys.argv[3:]))

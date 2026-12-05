"""Render the evidence comment from a run's results.json, and refuse a weak one.

    python3 <skill>/scripts/render.py <run folder>          # preview
    python3 <skill>/scripts/render.py <run folder> --post   # final, media embedded

Reads <run folder>/results.json (shape: ../results.example.json) and,
with --post, <run folder>/media.json ({"check-1.png": {"id": ..., "collection": ...}}),
the inline-upload ids that let Jira show each screenshot and the GIF inside the comment.
Writes comment.html (posted to Jira), comment.txt and report.md (the final chat
message), and prints the verdict and report.md.

A check proves a fix only if it tells the old code from the fix: a CI row needs its test
failing without the fix (old_vs_new.py), and a bug's repro row needs the bug seen on the
old build when preflight found one (old_build). Anything else is refused.

The verdict is derived from the checks, never typed: any FAIL is FAIL; nothing run
is BLOCKED; anything not run is PARTIAL; else PASS. Every criterion is one text-only table row;
its evidence sits in a collapsed block below the table; every outstanding one gets a block saying what blocked it
and what closes it. Exit 1 lists every problem and writes nothing.
"""
import html
import json
import os
import re
import sys

RAN = ("PASS", "FAIL")
OUT = ("NOT_TESTED", "BLOCKED")
MARK = {"PASS": "✅ PASS", "FAIL": "❌ FAIL", "NOT_TESTED": "⏳ NOT TESTED", "BLOCKED": "⏳ BLOCKED"}
PANEL = {"PASS": "success", "FAIL": "error", "PARTIAL": "warning", "BLOCKED": "note"}
MAX_SCRIPT_LINES = 20
HOW = ("browser", "ci", "simulated")
# a check proves a fix only if it tells the old code from the fix
WITHOUT_FIX = {"failed": "the test fails", "did not compile": "the test does not build (it needs the fix's code)"}
NOT_PROVEN = ("make the row NOT_TESTED, why: '{why}', to_close: '{close}'")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config  # noqa: E402

JIRA = config.load()["jira"]["site"].rstrip("/") + "/browse/"


def how_of(c):
    """browser | ci | simulated | none: how a criterion's result is known."""
    if c["result"] not in RAN:
        return "none"
    if c.get("carried"):
        return c["carried"].get("how", "browser")
    if c.get("proof") == "ci":
        return "ci"
    if (c.get("how") or "").startswith("simulated"):
        return "simulated"
    return "browser"


SAYS = {
    "browser": "Seen on {env} in the browser",
    "simulated": "Seen on {env}, with the failure faked in the page",
    "ci": "Automated test only, not seen on {env}",
    "none": "Not checked",
}


def esc(s):
    return html.escape(str(s), quote=False)


def code(s):
    return f"<code>{esc(s)}</code>"


def main(run, post):
    r = json.load(open(os.path.join(run, "results.json")))
    checks = r["checks"]
    media = {}
    if post and os.path.isfile(os.path.join(run, "media.json")):
        media = json.load(open(os.path.join(run, "media.json")))
    problems = []

    # the GIF export lands in ~/Downloads: bring it into the run folder
    rec = r.get("recording")
    dl = os.path.expanduser(os.path.join("~/Downloads", rec or ""))
    if rec and not os.path.isfile(os.path.join(run, rec)) and os.path.isfile(dl):
        os.replace(dl, os.path.join(run, rec))

    def has(name):
        return name and os.path.isfile(os.path.join(run, name))

    criteria = [c for c in checks if c.get("kind") != "regression"]
    regressions = [c for c in checks if c.get("kind") == "regression"]

    # --- derive the verdict
    results = [c["result"] for c in checks]
    if "FAIL" in results:
        verdict = "FAIL"
    elif not any(x in RAN for x in results):
        verdict = "BLOCKED"
    elif any(x not in RAN for x in results):
        verdict = "PARTIAL"
    else:
        verdict = "PASS"

    # --- refuse a comment that does not prove itself
    if not criteria:
        problems.append("no criteria checks")
    if r.get("bug") and (not checks or checks[0].get("kind") != "repro"):
        problems.append("Bug ticket: check 1 must be the original repro")
    old = (r.get("old_build") or "").strip()
    old_env = old.split()[0] if old and not old.startswith(("none", "unknown")) else None
    if r.get("bug") and (not old or old.startswith("unknown")):
        problems.append("Bug ticket: old_build must be preflight's old_build line (rerun build-proof.sh for "
                        "the other envs if it said unknown)")
    for i, c in enumerate(checks, 1):
        if c["result"] not in MARK:
            problems.append(f"check {i}: result must be PASS, FAIL, NOT_TESTED or BLOCKED")
            continue
        carried = c.get("carried")
        bf = c.get("before") or {}
        if carried:
            # passed in an earlier run of this ticket; its proof lives in that comment
            if c["result"] != "PASS" or not carried.get("run") or not carried.get("proof"):
                problems.append(f"check {i}: carried needs result PASS, carried.run and carried.proof")
            if carried.get("how") not in HOW:
                problems.append(f"check {i}: carried.how must be one of {', '.join(HOW)}")
            if carried.get("how") == "ci" and not carried.get("ci_why"):
                problems.append(f"check {i}: carried CI proof needs carried.ci_why")
            if (carried.get("how") == "ci" or (c.get("kind") == "repro" and old_env)) and not carried.get("before"):
                problems.append(f"check {i}: carried needs carried.before (that run's without-the-fix result); "
                                "a run that has none: prove the row again now instead of carrying it")
        elif c.get("proof") == "ci":
            # the test must fail on the code before the fix, or it proves nothing
            if bf.get("result") not in ("failed", "did not compile", "passed") or not bf.get("sha") \
                    or not bf.get("fix_sha") or not has(bf.get("log")):
                problems.append(f"check {i}: proof 'ci' needs 'before' from old_vs_new.py's before_json line, "
                                "with its log in the run folder")
            elif bf["result"] == "passed":
                problems.append(f"check {i}: {c.get('test')} passes without the fix too, so it proves nothing: "
                                + NOT_PROVEN.format(
                                    why="the fix PR's test passes without the fix too",
                                    close="the developer adds a test that fails without the fix, then rerun /test-ticket"))
            # backend-only check proved by a named test in the CI suite on the deployed SHA
            if c["result"] != "PASS" or not c.get("test"):
                problems.append(f"check {i}: proof 'ci' needs result PASS and the test name in 'test'")
            if not c.get("ci_why"):
                problems.append(f"check {i}: proof 'ci' needs 'ci_why': why {r['env']} can never show it "
                                "(a route that just didn't work this time is NOT_TESTED, not CI)")
            if (r.get("build") or {}).get("ci_suite") != "success":
                problems.append(f"check {i}: proof 'ci' needs build.ci_suite success on the deployed SHA")
        elif c["result"] in RAN and not has(c.get("shot")):
            problems.append(f"check {i}: screenshot '{c.get('shot')}' not in run folder")
        if not carried and c.get("kind") == "repro" and c["result"] == "PASS" and old_env and c.get("proof") != "ci":
            # the repro must show the bug on the old build, or it can't tell old from new
            if bf.get("result") not in ("bug seen", "bug not seen") or not has(bf.get("shot")):
                problems.append(f"check {i}: repro PASS needs 'before' from {old_env}'s old build: "
                                "result 'bug seen' or 'bug not seen', and its screenshot in 'shot'")
            elif bf["result"] == "bug not seen":
                problems.append(f"check {i}: the bug did not show on {old_env}'s old build either, so this run "
                                "can't tell old from new: " + NOT_PROVEN.format(
                                    why=f"the repro does not show the bug on {old_env}'s old build either",
                                    close="the reporter confirms the repro steps, then rerun /test-ticket"))
            if post and bf.get("shot") and bf["shot"] not in media:
                problems.append(f"check {i}: '{bf.get('shot')}' has no inline upload in media.json")
        if post and c["result"] in RAN and c.get("shot") and not carried and c["shot"] not in media:
            problems.append(f"check {i}: '{c['shot']}' has no inline upload in media.json")
        if c["result"] in OUT:
            if not c.get("why"):
                problems.append(f"check {i}: {c['result']} needs 'why' (what blocked it)")
            if not c.get("to_close"):
                problems.append(f"check {i}: {c['result']} needs 'to_close' (what would close it)")
        if c.get("script") and len(c["script"].splitlines()) > MAX_SCRIPT_LINES:
            problems.append(f"check {i}: script over {MAX_SCRIPT_LINES} lines, save it to a file and list it in 'files'")
        for f in c.get("files") or []:
            if not has(f):
                problems.append(f"check {i}: file '{f}' not in run folder")
        if c["result"] == "FAIL":
            f = c.get("fail") or {}
            for k in ("steps", "expected", "actual", "url"):
                if not f.get(k):
                    problems.append(f"check {i}: FAIL needs fail.{k}")
    ran_now = any(c["result"] in RAN and not c.get("carried") for c in checks)
    if ran_now:
        for k in ("recording", "log"):
            if not has(r.get(k)):
                problems.append(f"{k} '{r.get(k)}' not in run folder")
        if post and r.get("recording") not in media:
            problems.append(f"recording '{r.get('recording')}' has no inline upload in media.json")
    if verdict == "FAIL" and not (r.get("developer") or {}).get("accountId"):
        problems.append("FAIL needs developer.accountId (from preflight)")
    if problems:
        print("NOT RENDERED:\n- " + "\n- ".join(problems))
        return 1

    # --- counts and headline (criteria only; regressions have their own line)
    n = len(criteria)
    passed = [i for i, c in enumerate(criteria, 1) if c["result"] == "PASS"]
    failed = [i for i, c in enumerate(criteria, 1) if c["result"] == "FAIL"]
    outstanding = [i for i, c in enumerate(criteria, 1) if c["result"] in OUT]
    parts = [f"{len(passed)} of {n} criteria passed"]
    if failed:
        parts.append(f"{len(failed)} failed")
    if outstanding:
        parts.append(f"{len(outstanding)} still outstanding")
    if verdict == "PASS":
        parts = [f"all {n} criteria passed"]
    if verdict == "BLOCKED":
        parts = [f"nothing could be run, {n} outstanding"]
    headline = f"QA result: {verdict}, " + ", ".join(parts)

    b = r.get("build") or {}
    t = r.get("tested") or {}
    reg_pass = sum(c["result"] == "PASS" for c in regressions)
    regs_out = [c for c in regressions if c["result"] != "PASS"]

    def img(name, width=60):
        m = media.get(name)
        if not m:
            return f"<p>{esc(name)}</p>"
        return (f'<figure data-type="media-single" data-layout="center" data-width="{width}" '
                f'data-width-type="percentage"><div data-type="media" data-media-type="file" '
                f'data-id="{esc(m["id"])}" data-collection="{esc(m["collection"])}" '
                f'data-alt="{esc(name)}"></div></figure>')

    def proof_short(i, c):
        # one short line per row; the evidence itself sits in the expands below the table
        if c.get("carried"):
            k = c["carried"]
            via = " (CI test)" if k.get("how") == "ci" else ""
            return f"Passed in the {esc(k['run'])} run{via}"
        if c["result"] in OUT:
            return "See Still outstanding"
        if c["result"] == "FAIL":
            return f"See Failed, evidence #{i}"
        if c.get("proof") == "ci":
            return f"CI test, fails without the fix, evidence #{i}"
        if (c.get("before") or {}).get("result") == "bug seen":
            return f"Screenshots on the old build and the fix, evidence #{i}"
        return ("Simulated, screenshot" if how_of(c) == "simulated" else "Screenshot") + f", evidence #{i}"

    def before_line(c):
        """Without-the-fix result of a CI or repro row, as one plain sentence; '' if none."""
        bf = c.get("before") or {}
        if c.get("proof") == "ci" and bf.get("result") in WITHOUT_FIX:
            return (f"Without the fix ({bf['sha'][:7]}) {WITHOUT_FIX[bf['result']]}; "
                    f"with the fix ({bf['fix_sha'][:7]}) it passes")
        if c.get("kind") == "repro" and c["result"] == "PASS":
            if bf.get("result") == "bug seen":
                return f"The bug still shows on {old_env}, which runs the old build ({old.split()[1][:7]})"
            if old.startswith("none"):
                return "No old build to compare: " + old[len("none"):].strip(" ()")
        return ""

    def evidence(i, c):
        bits = []
        if c.get("how"):
            bits.append(f"<p><strong>How:</strong> {esc(c['how'])}</p>")
        if c.get("proof") == "ci":
            bits.append(f"<p><strong>Why CI:</strong> {esc(c['ci_why'])}</p>")
            ci = f' (<a href="{esc(b["ci_run"])}">CI run</a>)' if b.get("ci_run") else ""
            bits.append(f"<p><strong>Test:</strong> {code(c['test'])} on {code(b.get('sha', '')[:7])}{ci}</p>")
        if before_line(c):
            log = (c.get("before") or {}).get("log")
            bits.append(f"<p><strong>Old vs new:</strong> {esc(before_line(c))}"
                        + (f" (attached: {esc(log)})" if log else "") + "</p>")
        if (c.get("before") or {}).get("shot"):
            bits.append(f"<p><strong>On the old build ({esc(old_env)}):</strong></p>" + img(c["before"]["shot"], 50))
        if c.get("request"):
            bits.append(f"<p><strong>Seen:</strong> {esc(c['request'])}</p>")
        if c.get("script"):
            bits.append(f'<pre><code class="language-{esc(c.get("lang", "bash"))}">{esc(c["script"])}</code></pre>')
        if c.get("files"):
            bits.append(f"<p><strong>Attached:</strong> {esc(', '.join(c['files']))}</p>")
        if c.get("shot"):
            if (c.get("before") or {}).get("shot"):
                bits.append(f"<p><strong>On the fix ({esc(r['env'])}):</strong></p>")
            bits.append(img(c["shot"], 50))
        return (f"<details><summary>#{i} {esc(c['text'])}</summary>{''.join(bits)}</details>") if bits else ""

    # --- HTML: headline, run facts, a text-only scorecard, then the evidence collapsed per check
    out = [f'<div data-type="panel-{PANEL[verdict]}"><h2>{esc(headline)}</h2>'
           f"<p>{esc(r['env'])} · {esc(t.get('at', 'Not captured'))} · {esc(t.get('by', 'Not captured'))}</p></div>"]
    facts = []
    if b.get("sha"):
        prs = b.get("fix_prs") or []
        contains = (", ".join(f"#{p['number']}" for p in prs) if prs else f"no fix PR found for {esc(r['key'])}")
        facts.append(f"<li><strong>Build:</strong> {code(b['sha'][:7])}, deployed {esc(b.get('deployed_at', 'Not captured'))}, contains {contains}</li>")
    else:
        facts.append("<li><strong>Build:</strong> Not captured</li>")
    facts.append(f"<li><strong>Health:</strong> CI suite {esc(b.get('ci_suite', 'Not captured'))}"
                 + (f", {esc(r['env'])} smoke {esc(r['smoke'])}" if r.get("smoke") else "") + "</li>")
    who = ", ".join(x for x in (t.get("customer"), t.get("admin") and f"admin {t['admin']}") if x)
    facts.append(f"<li><strong>Tested on:</strong> Chrome, {esc(t.get('viewport', 'Not captured'))}" + (f", {esc(who)}" if who else "") + "</li>")
    out.append("<ul>" + "".join(facts) + "</ul>")

    rows = "".join(
        f'<tr><td data-colwidth="40"><p>{i}</p></td><td data-colwidth="380"><p>{esc(c["text"])}</p></td>'
        f'<td data-colwidth="120"><p>{MARK[c["result"]]}</p></td><td data-colwidth="220"><p>{proof_short(i, c)}</p></td></tr>'
        for i, c in enumerate(criteria, 1))
    out.append('<table data-display-mode="fixed"><thead><tr><th data-colwidth="40"><p>#</p></th>'
               '<th data-colwidth="380"><p>Check</p></th><th data-colwidth="120"><p>Result</p></th>'
               f'<th data-colwidth="220"><p>Proof</p></th></tr></thead><tbody>{rows}</tbody></table>')

    if failed:
        out.append(f"<h3>Failed ({len(failed)})</h3>")
    for i in failed:
        c = criteria[i - 1]
        f = c["fail"]
        out.append(f"<p><strong>#{i} {esc(c['text'])}</strong></p>")
        out.append("<ol>" + "".join(f"<li>{esc(s)}</li>" for s in f["steps"]) + "</ol>")
        out.append(f"<ul><li>Expected: {esc(f['expected'])}</li><li>Actual: {esc(f['actual'])}</li>"
                   f"<li>URL: {code(f['url'])}</li><li>Console: {esc(f.get('console') or 'clean')}</li></ul>")

    if outstanding:
        out.append(f"<h3>Still outstanding ({len(outstanding)})</h3>")
        for i in outstanding:
            c = criteria[i - 1]
            out.append(f"<p><strong>#{i} {esc(c['text'])}</strong></p>"
                       f"<ul><li>Blocked by: {esc(c['why'])}</li><li>To close it: {esc(c['to_close'])}</li></ul>")

    blocks = [evidence(i, c) for i, c in enumerate(criteria, 1) if not c.get("carried") and c["result"] in RAN]
    blocks = [x for x in blocks if x]
    if blocks:
        out.append("<h3>Evidence</h3>" + "".join(blocks))

    if regressions:
        out.append(f"<h3>Regression checks: {reg_pass} of {len(regressions)} passed</h3>")
        out.append("<ul>" + "".join(f"<li>{MARK[c['result']]} {esc(c['text'])}</li>" for c in regressions) + "</ul>")
        shots = "".join(img(c["shot"], 50) for c in regressions if c.get("shot") and c["shot"] in media)
        if shots:
            out.append(f"<details><summary>Regression screenshots</summary>{shots}</details>")

    # CI rows already had to justify themselves (ci_why: the env can never show it),
    # so a PASS approves; anything the env could show but wasn't seen is NOT_TESTED.
    approve = verdict == "PASS"
    status = {"PASS": "moved to Approved", "FAIL": "moved to Failed"}.get(verdict, "unchanged")
    assignee = {"PASS": "the tester", "FAIL": "the developer"}.get(verdict, "unchanged")
    if verdict == "FAIL":
        d = r["developer"]
        out.append(f'<p><strong>Back to:</strong> <span data-type="mention" data-user-id="{esc(d["accountId"])}">@{esc(d["name"])}</span></p>')
    if ran_now:
        out.append(f"<details><summary>Run recording (GIF)</summary>{img(r['recording'], 60)}</details>")

    body = "\n".join(out)
    open(os.path.join(run, "comment.html"), "w").write(body)

    # plain text: same content, tags stripped
    txt = re.sub(r"<figure.*?data-alt=\"([^\"]*)\".*?</figure>", r"[image \1] ", body)

    def row(m):
        cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", m.group(1))
        return " | ".join(" ".join(re.sub(r"<[^>]+>", " ", x).split()) for x in cells) + "\n"
    txt = re.sub(r"<tr>(.*?)</tr>", row, txt)
    txt = re.sub(r"<li>", "  - ", txt)
    txt = re.sub(r"<summary>(.*?)</summary>", r"\1\n", txt)
    txt = re.sub(r"<[^>]+>", "", re.sub(r"</(p|li|h2|h3|tr|pre)>", lambda m: m.group(0) + "\n", txt))
    txt = html.unescape(re.sub(r"\n{2,}", "\n", txt)).strip()
    open(os.path.join(run, "comment.txt"), "w").write(txt + "\n")

    # final chat message: plain words, a table a non-tester can read, and the link
    link = JIRA + r["key"]
    env = r["env"]
    if verdict == "PASS":
        head = "Passed and approved"
    else:
        head = {"FAIL": "Failed", "PARTIAL": "Not finished", "BLOCKED": "Could not be tested"}[verdict]
    seen = sum(how_of(c) in ("browser", "simulated") for c in criteria)
    rep = [f"**[{r['key']}]({link}): {head}**", ""]
    summary = f"{len(passed)} of {n} things the ticket asks for work"
    if seen < len(passed):
        summary += f"; {seen} of those I saw working on {env}, {len(passed) - seen} only in automated tests"
    if failed:
        summary += f"; {len(failed)} broken"
    if outstanding:
        summary += f"; {len(outstanding)} not checked"
    rep.append(summary + ".")
    rep += ["", "| # | What should happen | Result | How I know |", "|---|---|---|---|"]
    for i, c in enumerate(criteria, 1):
        h = how_of(c)
        known = SAYS[h].format(env=env)
        if h == "ci":
            known += f" ({c.get('ci_why') or (c.get('carried') or {}).get('ci_why', '')})"
        if before_line(c):
            known += "; " + before_line(c)[0].lower() + before_line(c)[1:]
        if c["result"] in OUT:
            known += f": {c['why']}"
        if c["result"] == "FAIL":
            known += f": {c['fail']['actual']}"
        res = {"PASS": "✅ Works", "FAIL": "❌ Broken"}.get(c["result"], "⏳ Not checked")
        rep.append(f"| {i} | {c['text']} | {res} | {known} |")
    if regressions:
        rep += ["", f"Nothing nearby broke: {reg_pass} of {len(regressions)} regression checks passed"
                + (" (" + ", ".join(c["text"] for c in regs_out) + " did not)." if regs_out else ".")]
    rep += ["", f"In Jira: test comment posted; status {status}; assignee {assignee}. {link}"]
    nxt = []
    for i in outstanding:
        nxt.append(f"#{i}: {criteria[i - 1]['to_close']}")
    if failed:
        nxt.append(f"the developer fixes " + ", ".join(f"#{i}" for i in failed) + ", then rerun")
    if nxt:
        rep += ["", "Next: " + "; ".join(nxt) + "."]
    report = "\n".join(rep)
    open(os.path.join(run, "report.md"), "w").write(report + "\n")

    print(f"verdict: {verdict}")
    print(f"approve: {'yes' if approve else 'no'}")
    print(report)
    return 0


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--post"]
    if len(args) != 1:
        print("usage: render.py <run folder> [--post]", file=sys.stderr)
        sys.exit(2)
    sys.exit(main(args[0], "--post" in sys.argv))

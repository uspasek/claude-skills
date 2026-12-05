#!/usr/bin/env python3
"""Render the envs-diff page from collect.py's facts and the model's areas.

Usage: render.py COLLECT_JSON AREAS_JSON OUT_HTML

AREAS_JSON is a list of {"area": str, "bullets": [str], "prs": [int]}. Every
PR in COLLECT_JSON must sit in exactly one area; the render refuses otherwise.
Everything else on the page (which environment has what, the timeline labels,
row order, PR titles) comes from COLLECT_JSON, so the model never types a fact.
"""
import datetime
import html
import json
import os
import re
import sys

PREFIX = re.compile(r"^[a-z]+(\([^)]*\))?!?:\s*")


def die(msg):
    print("render: " + msg, file=sys.stderr)
    sys.exit(2)


def short_date(iso):
    return datetime.date.fromisoformat(iso).strftime("%-d %b")


def main():
    if len(sys.argv) != 4:
        die("usage: render.py COLLECT_JSON AREAS_JSON OUT_HTML")
    facts = json.load(open(sys.argv[1]))
    areas = json.load(open(sys.argv[2]))
    envs = [e["name"] for e in facts["envs"]]
    prs = {p["number"]: p for p in facts["prs"]}

    # Every PR placed once, and nothing invented.
    seen = {}
    for a in areas:
        if not a.get("area") or not a.get("bullets") or not a.get("prs"):
            die("area entry needs area, bullets and prs: %r" % a)
        if len(a["area"].split()) > 4:
            die("area name too long (1 to 3 words): %r" % a["area"])
        for n in a["prs"]:
            if n not in prs:
                die("#%d is not in the collected PRs" % n)
            if n in seen:
                die("#%d is in both %r and %r" % (n, seen[n], a["area"]))
            seen[n] = a["area"]
    missing = sorted(set(prs) - set(seen))
    if missing:
        die("PRs in no area: " + ", ".join("#%d" % n for n in missing))

    rows = []
    for a in areas:
        patterns = {tuple(prs[n]["on"][e] for e in envs) for n in a["prs"]}
        if len(patterns) > 1:
            print("render: warning: %r mixes PRs on different environments; split it unless they are "
                  "the same change landed separately" % a["area"], file=sys.stderr)
        on = [any(prs[n]["on"][e] for n in a["prs"]) for e in envs]
        idx = [i for i, v in enumerate(on) if v]
        rows.append((idx[0], idx[-1], -len(a["prs"]), a, on))
    rows.sort(key=lambda r: r[:3])

    body = []
    for i, (_, _, _, a, on) in enumerate(rows, 1):
        cells = []
        for e, v in zip(envs, on):
            if v and sum(on) == 1:
                cells.append('<td class="env"><div class="cell only" aria-label="only on %s">Only here</div></td>' % e)
            elif v:
                cells.append('<td class="env"><div class="cell on" aria-label="on %s">&#10003;</div></td>' % e)
            else:
                cells.append('<td class="env"><div class="cell off" aria-label="not on %s"></div></td>' % e)
        bullets = "".join("<li>%s</li>" % html.escape(b) for b in a["bullets"])
        chips = "".join('<a href="%s" title="%s">#%d</a>' % (
            html.escape(prs[n]["url"]), html.escape(PREFIX.sub("", prs[n]["title"])), n)
            for n in sorted(a["prs"], key=lambda n: prs[n]["merged"] or ""))
        body.append('          <tr><td class="num">%d</td><td class="area">%s</td>%s'
                    '<td class="what"><ul>%s</ul></td><td><div class="chips">%s</div></td></tr>'
                    % (i, html.escape(a["area"]), "".join(cells), bullets, chips))
    if not body:
        body.append('          <tr><td class="none" colspan="%d">All environments are the same.</td></tr>'
                    % (len(envs) + 4))

    timeline = []
    pairs = {(p["from"], p["to"]): p for p in facts["pairs"]}
    for i, e in enumerate(facts["envs"]):
        if i:
            p = pairs[(facts["envs"][i - 1]["name"], e["name"])]
            if p["identical"]:
                label, kind = "Same", "same"
            elif p["to_promote"]:
                label = "%d PR%s to promote" % (p["to_promote"], "" if p["to_promote"] == 1 else "s")
                kind = "behind"
            else:
                label, kind = "Nothing to promote", "same"
            timeline.append('      <div class="link-line"><span class="%s">%s</span><i></i></div>' % (kind, label))
        timeline.append('      <div class="stop"><b>%s</b><small>Last changed %s</small></div>'
                        % (e["name"], short_date(e["last_changed"])))

    page = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "template.html")).read()
    page = (page.replace("{{TITLE}}", html.escape(facts["title"]))
                .replace("{{TIMELINE_COLUMNS}}", " ".join(["auto"] + ["1fr auto"] * (len(envs) - 1)))
                .replace("{{TIMELINE}}", "\n".join(timeline))
                .replace("{{ENV_COLS}}", '<col style="width:96px">' * len(envs))
                .replace("{{ENV_HEADS}}", "".join('<th class="env">%s</th>' % e for e in envs))
                .replace("{{ROWS}}", "\n".join(body)))
    with open(sys.argv[3], "w") as f:
        f.write(page)
    print("render: wrote %s (%d areas, %d PRs)" % (sys.argv[3], len(rows), len(prs)), file=sys.stderr)


if __name__ == "__main__":
    main()

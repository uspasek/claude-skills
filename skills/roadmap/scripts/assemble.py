"""Lint the roadmap data and write paste-ready scripts for the browser.

    python3 assemble.py lint    --data <data.json> [--today YYYY-MM-DD]
    python3 assemble.py build   --data <data.json> [--today YYYY-MM-DD]   # lint, then write <out_dir>/build.run.js
    python3 assemble.py extract                                           # write <out_dir>/extract.run.js

Run from inside the project checkout. The written file is the full text to pass to the
browser's JavaScript tool on the board page. build refuses to write while lint has errors.
Exit 2: lint errors.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import config  # noqa: E402

STATUSES = {"done", "progress", "testing", "planned", "hold"}
KINDS = {"customer", "internal", "both"}
NOT_BLOCKERS = re.compile(r"\b(UAT|QA|testing|test|review(ing)?|in progress|dev(elopment)?)\b", re.I)
DASHES = re.compile("[\u2013\u2014]")
MAX_TITLE, MAX_BLOCK, MAX_BLOCKERS, MAX_PER_LANE = 34, 80, 4, 16


def d(s):
    return dt.date.fromisoformat(s)


def lint(cfg, data, today):
    errs, warns = [], []
    q0, nw = d(cfg["quarter"]["start"]), cfg["quarter"]["weeks"]
    hol = cfg["quarter"].get("holiday")
    if q0.weekday() != 0:
        errs.append(f"quarter.start {q0} is not a Monday")
    cur_mon = today - dt.timedelta(days=today.weekday())
    lanes = {l["key"]: l for l in cfg["lanes"]}
    ncols = nw + (1 if hol else 0)
    # the holiday is one column: after the weeks, or in place of the holiday.weeks
    # calendar weeks it covers when the weeks carry on past it (same rule as build.js)
    hcol = min((d(hol["start"]) - q0).days // 7, nw) if hol else -1
    hn = hol.get("weeks", 1) if hol else 0

    def col_of(day):
        days = (day - q0).days
        wk = days // 7
        if not hol or wk < hcol:
            return days / 7
        if hcol == nw or wk < hcol + hn:
            return float(hcol)
        return (days - (hn - 1) * 7) / 7

    per_lane, blockers = {}, 0
    for i, it in enumerate(data.get("items", [])):
        tag = f"item {i} '{it.get('title')}'"
        for k in ("lane", "title", "start", "weeks"):
            if k not in it:
                errs.append(f"{tag}: missing {k}")
        if errs and errs[-1].startswith(tag):
            continue
        L = lanes.get(it["lane"])
        if not L:
            errs.append(f"{tag}: unknown lane {it['lane']}")
            continue
        per_lane[it["lane"]] = per_lane.get(it["lane"], 0) + 1
        s = d(it["start"])
        col = col_of(s)
        if col < 0 or col + it["weeks"] > ncols + 1e-6:
            errs.append(f"{tag}: runs outside the quarter ({it['start']} + {it['weeks']} weeks)")
        if DASHES.search(it["title"] + it.get("blocked", "")):
            errs.append(f"{tag}: em or en dash")
        if L.get("band"):
            continue
        if it.get("status") not in STATUSES:
            errs.append(f"{tag}: status must be one of {sorted(STATUSES)}")
        if L.get("pills", True) and it.get("kind") not in KINDS:
            errs.append(f"{tag}: kind must be customer, internal or both")
        if len(it["title"]) > MAX_TITLE:
            warns.append(f"{tag}: title over {MAX_TITLE} chars, keep it high level")
        if it.get("status") in ("progress", "testing") and s > cur_mon + dt.timedelta(days=4):
            errs.append(f"{tag}: {it['status']} but starts after this week; future work is planned")
        if it.get("status") == "done" and s > today:
            errs.append(f"{tag}: done but starts in the future; move it to the weeks it was built")
        if it.get("blocked"):
            blockers += 1
            if NOT_BLOCKERS.search(it["blocked"]):
                errs.append(f"{tag}: '{it['blocked']}' is normal delivery (UAT, QA, review), not a blocker")
            if len(it["blocked"]) > MAX_BLOCK:
                warns.append(f"{tag}: blocker text over {MAX_BLOCK} chars")
            if it.get("status") == "done":
                errs.append(f"{tag}: done items are not blocked")
    for k, n in per_lane.items():
        if n > MAX_PER_LANE:
            warns.append(f"lane {k}: {n} cards; merge small items, this is a high-level view")
    if blockers > MAX_BLOCKERS:
        warns.append(f"{blockers} blockers; keep only the obvious external ones")
    for k in data.get("key_dates", []):
        if DASHES.search(k.get("label", "")):
            errs.append(f"key date {k}: em or en dash")
        if len(k.get("label", "")) > 22:
            warns.append(f"key date '{k['label']}': keep chip labels short")
    return errs, warns


def out_dir():
    cfg = config.load()
    o = cfg.get("out_dir", ".local/roadmap")
    if not os.path.isabs(o):
        o = os.path.join(config.main_checkout(), o)
    os.makedirs(o, exist_ok=True)
    return o


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["lint", "build", "extract"])
    ap.add_argument("--data")
    ap.add_argument("--today", default=dt.date.today().isoformat())
    a = ap.parse_args()
    cfg = config.load()
    o = out_dir()
    if a.cmd == "extract":
        p = os.path.join(o, "extract.run.js")
        with open(p, "w") as f:
            f.write(f"const CONFIG = {json.dumps(cfg)};\n" + open(os.path.join(HERE, "extract.js")).read())
        print(p)
        return
    data = json.load(open(a.data))
    errs, warns = lint(cfg, data, d(a.today))
    for w in warns:
        print("warn:", w, file=sys.stderr)
    for e in errs:
        print("ERROR:", e, file=sys.stderr)
    if errs:
        sys.exit(2)
    if a.cmd == "build":
        p = os.path.join(o, "build.run.js")
        with open(p, "w") as f:
            f.write(f"const CONFIG = {json.dumps(cfg)};\nconst DATA = {json.dumps(data)};\nconst TODAY = '{a.today}';\n"
                    + open(os.path.join(HERE, "build.js")).read())
        print(p)
    else:
        print("ok")


if __name__ == "__main__":
    main()

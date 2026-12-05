#!/usr/bin/env python3
"""Render the promotion report from facts.json and copy.json.

    render.py <facts.json> <copy.json> <out_dir>

Writes <out_dir>/report.html (the artifact source, no document skeleton: the publisher adds
one), <out_dir>/report.print.html (the same page as a complete standards-mode document) and
<out_dir>/<Title>-Release-<target env>-<date>.pdf, printed from report.print.html by headless
Chrome. Every fact comes from facts.json; copy.json holds only the summary sentence and one
line per ticket, platform change and WARNING schema change. CRITICAL rows and a view whose
definition changed with its columns unchanged (`view_changed`) are worded here, from the change
kind and the configured action, never from copy.

An earlier run's report.html, report.print.html and PDF are removed first, so a run that stops
leaves none of them behind. Exit 1 when copy.json breaks a rule (each problem printed, nothing
written) or the PDF cannot be printed (report.html is still written); 2 usage or unreadable input.
"""
import base64
import contextlib
import datetime
import html
import json
import mimetypes
import os
import pathlib
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config  # noqa: E402

TEMPLATE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "template.html")
MAC_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PAGE_ONE_TICKETS = 12
MAX_LINE = 140
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
KIND_WORDS = {
    "table_removed": "table removed", "view_removed": "view removed", "column_removed": "column removed",
    "column_renamed": "column renamed", "column_type_changed": "data type changed",
    "column_not_null": "now required", "column_default_removed": "default removed",
    "check_changed": "allowed values changed", "check_added": "new rule on existing data",
    "enum_changed": "allowed values changed",
    "view_changed": "view definition changed, columns unchanged",
    "table_added": "table added", "view_added": "view added", "column_added": "column added",
    "column_nullable": "now optional", "check_removed": "rule removed",
}
PLATFORM_KINDS = {"chart": "Chart", "workflow": "Workflow", "docker": "Docker", "other": "Other"}
CI_WORDS = {"passed": "CI passed", "failed": "CI failed", "running": "CI running"}
ROLL_FORWARD = {True: "Yes", False: "No"}  # null: schema.down_refuses_pattern unset, nothing checked
NOT_CHECKED = '<span class="empty">Not checked</span>'
SCRIPT_WORDED = ("view_changed",)  # WARNING kinds whose whole line is KIND_WORDS: no copy line
DASHES = ("\u2014", "\u2013")
PLACEHOLDER = re.compile(r"\b(tbd|todo|lorem)\b", re.I)
SECOND_SENTENCE = re.compile(r"[.!?][\"')\]]*\s+\S")
SLOT = re.compile(r"\{\{(\w+)\}\}")
# Page one never prints a raw gate detail; the name and detail print under Reference only.
GATE_NOTES = {
    "ci": "Automated tests have no result for this release yet",
    "drift": "The target has changes that are not yet in this release",
    "no_open_promotion": "A promotion for this step is already open",
    "tested_statuses_missing": "Ticket testing status could not be checked",
}
GATE_NOTE_OTHER = "One release check needs attention, see Reference"


class ChromeMissing(Exception):
    pass


class PdfFailed(Exception):
    pass


# ---------------------------------------------------------------- copy rules

def _fact_ids(facts):
    cfg = facts["configuration"]
    return ([c["id"] for c in facts["data_model"]["changes"]]
            + [r["id"] for key in ("changed", "gaps", "confirm") for r in cfg[key]]
            + [t["id"] for t in facts["scope"]["tickets"]]
            + [p["id"] for p in facts["platform"]["changes"]])


def _required(facts):
    """(what, id) for every fact that must carry a line of copy."""
    return ([("ticket", t["id"]) for t in facts["scope"]["tickets"]]
            + [("platform change", p["id"]) for p in facts["platform"]["changes"]]
            + [("WARNING schema change", c["id"]) for c in facts["data_model"]["changes"]
               if c["level"] == "WARNING" and c["kind"] not in SCRIPT_WORDED])


def _text_problems(where, s):
    out = []
    if len(s) > MAX_LINE:
        out.append("%s: %d characters; the limit is %d" % (where, len(s), MAX_LINE))
    if any(d in s for d in DASHES):
        out.append("%s: has an em or en dash" % where)
    m = PLACEHOLDER.search(s)
    if m:
        out.append("%s: contains the placeholder %s" % (where, m.group(0)))
    if SECOND_SENTENCE.search(s.strip()):
        out.append("%s: must be one sentence" % where)
    return out


def validate(facts, copy):
    """Problems with copy.json against facts.json; an empty list means it may be rendered.

    `lines` holds exactly the ids of `_required`: a missing one and any other id are problems.
    """
    if not isinstance(copy, dict):
        return ["copy.json must be an object with summary and lines"]
    problems = []
    summary = copy.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        problems.append("summary: missing")
    else:
        problems += _text_problems("summary", summary)
    lines = copy.get("lines", {})
    if not isinstance(lines, dict):
        return problems + ["lines: must be an object of fact id to sentence"]
    required = _required(facts)
    for what, fid in required:
        if not isinstance(lines.get(fid), str) or not lines[fid].strip():
            problems.append("lines: no line for %s %s" % (what, fid))
    known = set(_fact_ids(facts))
    critical = {c["id"] for c in facts["data_model"]["changes"] if c["level"] == "CRITICAL"}
    scripted = {c["id"] for c in facts["data_model"]["changes"] if c["kind"] in SCRIPT_WORDED}
    required_ids = {fid for _, fid in required}
    for fid, line in lines.items():
        where = "lines.%s" % fid
        if fid not in known:
            problems.append("%s: no fact has this id" % where)
            continue
        if fid in critical:
            problems.append("%s: CRITICAL rows are worded by the script; remove this line" % where)
            continue
        if fid in scripted:
            problems.append("%s: a view definition change is worded by the script; remove this line" % where)
            continue
        if fid not in required_ids:
            problems.append("%s: only tickets, platform changes and WARNING schema changes take a line; "
                            "remove this line" % where)
            continue
        if not isinstance(line, str):
            problems.append("%s: must be a string" % where)
        elif line.strip():
            problems += _text_problems(where, line)
    return problems


# ---------------------------------------------------------------- small pieces

def esc(value):
    return html.escape("" if value is None else str(value))


def href(url):
    """url escaped for an href, or "" when it is not http(s) (no javascript: or data: links)."""
    return esc(url) if re.match(r"https?://", str(url or ""), re.I) else ""


def link(url, text_html, cls=""):
    """<a> to url, or the plain text when url is not http(s)."""
    target = href(url)
    if not target:
        return '<span class="%s">%s</span>' % (cls, text_html) if cls else text_html
    return '<a%s href="%s">%s</a>' % (' class="%s"' % cls if cls else "", target, text_html)


def ident(value):
    """An identifier (table.column, path, variable) escaped, with soft breaks after . _ / -."""
    return re.sub(r"([._/-])", r"\1<wbr>", esc(value))


def css_string(value):
    """value as a quoted CSS string that is also safe inside a <style> element."""
    out = []
    for ch in str(value):
        if ch in '"\\<>&' or ord(ch) < 32:
            out.append("\\%x " % ord(ch))
        else:
            out.append(ch)
    return '"%s"' % "".join(out)


def long_date(iso):
    d = datetime.date.fromisoformat(iso)
    return "%d %s %d" % (d.day, MONTHS[d.month - 1], d.year)


def chip(level):
    return '<span class="st st-%s">%s</span>' % (level.lower(), level)


def header_text(text):
    """A detail page's header line; blank when the page's own empty line already says it."""
    return "" if text in ("No changes", "No tickets") else esc(text)


def plural(n, one, many):
    return "%d %s" % (n, one if n == 1 else many)


def counts(parts, empty="No changes"):
    return " · ".join(plural(n, one, many) for n, one, many in parts if n) or empty


def with_prefix(prefix, parts):
    """Row text that leads with prefix (e.g. Not verified) and keeps any non-zero counts."""
    return " \u00b7 ".join(x for x in (prefix, counts(parts, empty="")) if x)


def kind_words(kind):
    return KIND_WORDS.get(kind, str(kind).replace("_", " "))


def obj_name(change):
    return change["table"] + ("." + change["column"] if change.get("column") else "")


def envs_text(value):
    return ", ".join(value) if isinstance(value, list) else str(value or "")


def shown(row, key):
    """A configuration value as printed: never a secret's value; an absent value reads Not set."""
    if row.get("secret"):
        return '<span class="empty">(hidden)</span>'
    value = row.get(key)
    return '<code>%s</code>' % ident(value) if value else '<span class="empty">Not set</span>'


def note(lines, fid):
    line = lines.get(fid)
    return '<span class="sub">%s</span>' % esc(line) if isinstance(line, str) and line.strip() else ""


def grid(cols, rows, label):
    """A detail table: cols is [(heading, class)], rows are lists of cell HTML."""
    head = "".join('<th class="%s">%s</th>' % (cls, esc(h)) if cls else "<th>%s</th>" % esc(h)
                   for h, cls in cols)
    body = "\n".join("      <tr>%s</tr>" % "".join("<td>%s</td>" % c for c in r) for r in rows)
    return ('  <div class="scroll"><table class="grid" aria-label="%s">\n    <thead><tr>%s</tr></thead>\n'
            '    <tbody>\n%s\n    </tbody>\n  </table></div>' % (esc(label), head, body))


def h3(title):
    return "  <h3>%s</h3>" % esc(title)


def none(text):
    return '  <p class="none">%s</p>' % esc(text)


def key_list(keys):
    return '  <ul class="keys">%s</ul>' % "".join("<li><span class=\"mono\">%s</span></li>" % esc(k)
                                                    for k in keys)


def name_list(names):
    return '  <ul class="names">%s</ul>' % "".join("<li>%s</li>" % ident(n) for n in names)


def logo_img(logo, root):
    """<img> with the logo as a data URI; empty when unset, unresolvable, unreadable or not an image."""
    if not logo:
        return ""
    try:
        path = logo if os.path.isabs(logo) else os.path.join(root or config.main_checkout(), logo)
        mime = mimetypes.guess_type(path)[0] or ""
        if not mime.startswith("image/") or not os.path.isfile(path):
            return ""
        with open(path, "rb") as f:
            data = base64.b64encode(f.read()).decode("ascii")
    except (OSError, TypeError, ValueError, subprocess.SubprocessError):
        return ""  # a logo is decoration: never let it stop the report
    return '<img class="logo" src="data:%s;base64,%s" alt="">' % (mime, data)


# ---------------------------------------------------------------- the five areas

def data_model_area(dm, lines):
    changes = dm["changes"]
    n = {lvl: sum(c["level"] == lvl for c in changes) for lvl in ("CRITICAL", "WARNING", "OK")}
    parts_n = [(n["CRITICAL"], "critical", "critical"), (n["WARNING"], "warning", "warnings"),
               (n["OK"], "addition", "additions")]
    text = counts(parts_n) if dm["verified"] else with_prefix("Not verified", parts_n)
    status = "CRITICAL" if n["CRITICAL"] else "WARNING" if n["WARNING"] or not dm["verified"] else "OK"

    parts = []
    if not dm["verified"]:
        parts.append(banner(unverified_text(dm)))
    if changes:
        rows = []
        for c in changes:
            detail = ""
            if c.get("before") or c.get("after"):
                detail = '<div class="pair">%s%s</div>' % (
                    "<span>Before</span><code>%s</code>" % ident(c["before"]) if c.get("before") else "",
                    "<span>After</span><code>%s</code>" % ident(c["after"]) if c.get("after") else "")
            said = esc(c.get("action")) if c["level"] == "CRITICAL" else note(lines, c["id"])
            if c["level"] == "CRITICAL" and said:
                said = '<span class="sub">%s</span>' % said
            rows.append([chip(c["level"]), '<span class="ident">%s</span>' % ident(obj_name(c)),
                         esc(kind_words(c["kind"])), detail + said])
        parts.append(grid([("Status", "c-st"), ("Table or column", "c-obj"), ("Change", "c-short"),
                           ("Detail", "")], rows, "Data model changes"))
    elif dm["verified"]:  # unverified: the banner above says so, never "No changes"
        parts.append(none("No changes"))
    if dm["migrations"]:
        parts.append(h3("Migrations"))
        parts.append(grid([("Migration", ""), ("Roll forward only", "c-short")],
                          [['<span class="ident">%s</span>' % ident(m["name"]),
                            ROLL_FORWARD.get(m.get("roll_forward_only"), NOT_CHECKED)]
                           for m in dm["migrations"]],
                          "Migrations"))
    return status, text, "\n".join(parts)


def unverified_text(dm):
    reason = dm.get("unverified_reason")
    return "Schema not verified: %s" % reason if reason else "Schema not verified"


def promotion_envs(hop):
    """The environments this promotion touches: its source and every target."""
    return [hop["source_env"]] + list(hop["target_envs"])


def unreadable_envs(cfg, envs):
    """Environments among `envs` with a file that could not be read, in first-seen order.

    A row for another environment, or for the example file, does not make this promotion's
    configuration unverified: it is listed on the Configuration page only.
    """
    out = []
    for r in cfg["unreadable"]:
        if r["env"] in envs and r["env"] not in out:
            out.append(r["env"])
    return out


_AT_COMMIT = re.compile(r" at ([0-9a-f]{7,40})\b")


def unreadable_reason(row, hop):
    """A not-verified row's reason in report words; a commit belongs under Reference only."""
    if row["env"] == "example":
        return "Example environment file could not be read"

    def side(m):
        if str(hop.get("source_sha") or "").startswith(m.group(1)):
            return " in this release"
        if any(str(hop.get(k) or "").startswith(m.group(1)) for k in ("base_sha", "target_sha")):
            return " before this release"
        return ""
    return _AT_COMMIT.sub(side, str(row.get("reason") or ""))


def configuration_area(cfg, hop):
    parts_n = [(len(cfg["changed"]), "changed", "changed"), (len(cfg["gaps"]), "gap", "gaps"),
               (len(cfg["confirm"]), "to confirm", "to confirm"),
               (len(cfg["read_never_set"]), "not set anywhere", "not set anywhere"),
               (len(cfg.get("optional") or []), "optional, unset by design", "optional, unset by design")]
    unread = unreadable_envs(cfg, promotion_envs(hop))
    text = with_prefix("Not verified for %s" % ", ".join(unread), parts_n) if unread else counts(parts_n)
    status = ("WARNING" if cfg["gaps"] or cfg["read_never_set"] or unread
              else "CONFIRM" if cfg["confirm"] else "OK")

    parts = []
    for env in unread:
        parts.append(banner("Configuration not verified for %s" % env))
    if cfg["changed"]:
        parts.append(h3("Changed in this release"))
        parts.append(grid([("Variable", "c-obj"), ("Environment", "c-env"), ("Before", ""), ("After", "")],
                          [['<span class="ident">%s</span>' % ident(r["name"]),
                            esc(r["env"]), shown(r, "before"), shown(r, "after")] for r in cfg["changed"]],
                          "Changed variables"))
    if cfg["gaps"]:
        parts.append(h3("Gaps between environments"))
        parts.append(grid([("Status", "c-st"), ("Variable", "c-obj"), ("Set in", ""), ("Missing in", "")],
                          [[chip("WARNING"), '<span class="ident">%s</span>' % ident(r["name"]),
                            esc(envs_text(r["set_in"])), esc(envs_text(r["missing_in"]))]
                           for r in cfg["gaps"]], "Gaps"))
    if cfg["confirm"]:
        parts.append(h3("To confirm"))
        parts.append(grid([("Status", "c-st"), ("Variable", "c-obj"), ("Environment", "c-env"),
                           ("Where", ""), ("Owner", "c-short")],
                          [[chip("CONFIRM"), '<span class="ident">%s</span>' % ident(r["name"]),
                            esc(r["env"]), '<span class="ident">%s</span>' % ident(r["where"]),
                            esc(r["owner"])] for r in cfg["confirm"]], "To confirm"))
    if cfg["intentional"]:
        parts.append(h3("Intentional differences"))
        parts.append(grid([("Variable", "c-obj"), ("Environments", "c-short"), ("Reason", "")],
                          [['<span class="ident">%s</span>' % ident(r["name"]), esc(envs_text(r["envs"])),
                            esc(r["reason"])] for r in cfg["intentional"]], "Intentional differences"))
    if cfg["read_never_set"]:
        parts.append(h3("New variables read by the code but not set anywhere"))
        parts.append(name_list(cfg["read_never_set"]))
    if cfg["set_never_read"]:
        parts.append(h3("New variables set but not read by the code"))
        parts.append(name_list(cfg["set_never_read"]))
    if cfg.get("optional"):
        parts.append(h3("Optional, unset by design"))
        parts.append(grid([("Variable", "c-obj"), ("Why unset is fine", "")],
                          [['<span class="ident">%s</span>' % ident(r["name"]), esc(r["reason"])]
                           for r in cfg["optional"]], "Optional variables"))
    if cfg["unreadable"]:
        parts.append(h3("Not verified"))
        parts.append(grid([("Status", "c-st"), ("Environment", "c-env"), ("File", "c-obj"), ("Reason", "")],
                          [[chip("WARNING"), esc(r["env"]), '<span class="ident">%s</span>' % ident(r["file"]),
                            esc(unreadable_reason(r, hop))] for r in cfg["unreadable"]], "Files not read"))
    if not (cfg["changed"] or cfg["gaps"] or cfg["confirm"] or cfg["intentional"] or cfg["read_never_set"]
            or cfg["set_never_read"] or cfg["unreadable"] or cfg.get("optional")):
        parts.append(none("No changes"))
    return status, text, "\n".join(parts)


def scope_area(scope, lines):
    tickets = scope["tickets"]
    text = plural(len(tickets), "ticket", "tickets") if tickets else "No tickets"
    status = "WARNING" if scope["no_ticket_prs"] else "OK"  # fix-version mismatches stay on the detail page

    parts = []
    if tickets:
        parts.append(grid([("Ticket", "c-key"), ("What changes", ""), ("Jira status", "c-short")],
                          [[link(t["url"], esc(t["key"]), "mono"),
                            "%s<span class=\"sub\">%s</span>" % (esc(lines.get(t["id"], "")), esc(t["summary"])),
                            esc(t["status"])] for t in tickets], "Tickets"))
    else:
        parts.append(none("No tickets"))
    if scope["shipped_not_tagged"]:
        parts.append(h3("Shipped but not tagged with the release"))
        parts.append(key_list(scope["shipped_not_tagged"]))
    if scope["tagged_not_shipped"]:
        parts.append(h3("Tagged with the release but not shipped"))
        parts.append(key_list(scope["tagged_not_shipped"]))
    if scope["no_ticket_prs"]:
        titles = {p["number"]: p["title"] for p in scope["prs"]}
        parts.append(h3("Pull requests with no ticket"))
        parts.append('  <ul class="plain">%s</ul>' % "".join(
            "<li>%s</li>" % esc(titles.get(n) or "Untitled pull request") for n in scope["no_ticket_prs"]))
    released = scope.get("already_released") or []  # absent in facts collected before the key existed
    if released:
        parts.append(h3("Already released earlier"))
        parts.append('  <ul class="plain">%s</ul>' % "".join(
            "<li>%s%s</li>" % (esc(p.get("title") or "Untitled pull request"),
                               '<span class="sub mono">%s</span>' % esc(", ".join(p["keys"])) if p.get("keys") else "")
            for p in released))
    return status, text, "\n".join(parts)


def platform_area(platform, lines):
    changes = platform["changes"]
    text = plural(len(changes), "change", "changes") if changes else "No changes"
    parts = []
    if changes:
        parts.append(grid([("Kind", "c-st"), ("File", "c-obj"), ("What changes", "")],
                          [[esc(PLATFORM_KINDS.get(p["kind"], p["kind"])),
                            '<span class="ident">%s</span>' % ident(p["path"]), esc(lines.get(p["id"], ""))]
                           for p in changes], "Platform changes"))
    if platform["chart_dependency_changes"]:
        parts.append(h3("Chart dependencies"))
        parts.append(grid([("Dependency", "c-obj"), ("Before", ""), ("After", "")],
                          [['<span class="ident">%s</span>' % ident(d["name"]),
                            esc(d["before"]) or '<span class="empty">Not set</span>',
                            esc(d["after"]) or '<span class="empty">Not set</span>']
                           for d in platform["chart_dependency_changes"]], "Chart dependencies"))
    if not parts:
        parts.append(none("No changes"))
    return "OK", text, "\n".join(parts)


def testing_area(testing, tickets):
    ci = testing["ci"]
    ci_text = CI_WORDS.get(ci.get("verdict"), "CI not run")
    text = "%s · %d of %d QA approved" % (ci_text, testing["tested_count"], testing["ticket_count"])
    status = "OK" if ci.get("verdict") == "passed" and not testing["below_required"] else "WARNING"
    below = ""
    if testing["below_required"]:
        below = '<span class="below">Not yet approved: %s</span>' % ", ".join(
            '<span class="nw">%s</span>' % esc(k) for k in testing["below_required"])

    parts = ['  <table class="kv" aria-label="Continuous integration"><tbody>'
             '<tr><th scope="row">CI check</th><td><code>%s</code></td></tr>'
             '<tr><th scope="row">Result</th><td>%s %s</td></tr></tbody></table>'
             % (esc(ci.get("check_name")), chip("OK" if ci.get("verdict") == "passed" else "WARNING"),
                esc(ci_text))]
    if tickets:
        parts.append(h3("QA by ticket"))
        parts.append(grid([("Ticket", "c-key"), ("Jira status", ""), ("Status", "c-st"), ("Proof", "c-short")],
                          [[link(t["url"], esc(t["key"]), "mono"), esc(t["status"]),
                            chip("OK" if t["tested"] else "WARNING"),
                            link(t["qa_comment_url"], "QA result") if href(t.get("qa_comment_url"))
                            else '<span class="empty">None</span>'] for t in tickets], "QA by ticket"))
    else:
        parts.append(none("No tickets"))
    return status, text, below, "\n".join(parts)


def reference_area(facts):
    hop, scope = facts["hop"], facts["scope"]
    prev = hop.get("previous_promotion_date")
    rows = [("Source", "%s · <code>%s</code> · <code>%s</code>"
             % (esc(hop["source_env"]), esc(hop["source_branch"]), esc(hop["source_sha"]))),
            ("Target", "%s · <code>%s</code> · <code>%s</code>"
             % (esc(", ".join(hop["target_envs"])), esc(hop["target_branch"]), esc(hop["target_sha"])))]
    if hop.get("base_sha"):  # the before side of the schema and configuration comparison
        rows.append(("Merge base", "<code>%s</code>" % esc(hop["base_sha"])))
    rows.append(("Previous promotion", esc(long_date(prev)) if prev else "First recorded promotion"))
    if prev and hop.get("gap_days") is not None:
        rows.append(("Gap", esc(plural(hop["gap_days"], "day", "days"))))
    ci_url = facts["testing"]["ci"].get("url")  # may carry a SHA or run id, so it lives here only
    rows.append(("CI run", link(ci_url, "View run") if href(ci_url) else '<span class="empty">No run</span>'))
    parts = ['  <table class="kv" aria-label="Release identifiers"><tbody>%s</tbody></table>'
             % "".join('<tr><th scope="row">%s</th><td>%s</td></tr>' % (k, v) for k, v in rows)]
    if scope["prs"]:
        parts.append(h3("Pull requests"))
        parts.append(grid([("Number", "c-key"), ("Title", ""), ("Tickets", "c-short")],
                          [[link(p["url"], "#%d" % p["number"], "mono"), esc(p["title"]),
                            esc(", ".join(p["keys"]))] for p in scope["prs"]], "Pull requests"))
    if facts["gates"]:
        parts.append(h3("Release checks"))
        parts.append(grid([("Status", "c-st"), ("Check", "c-obj"), ("Detail", "")],
                          [[chip("OK" if g.get("level") == "OK" else "WARNING"),
                            '<span class="ident">%s</span>' % ident(g.get("name")), esc(g.get("detail"))]
                           for g in facts["gates"]], "Release checks"))
    return "\n".join(parts)


# ---------------------------------------------------------------- page one

def banner(text):
    return '  <p class="banner">%s<span>%s</span></p>' % (chip("WARNING"), esc(text))


def critical_block(changes):
    rows = [c for c in changes if c["level"] == "CRITICAL"]
    if not rows:
        return ""
    body = "\n".join('      <tr><td class="obj">%s</td><td class="kind">%s</td><td>%s</td></tr>'
                     % (ident(obj_name(c)), esc(kind_words(c["kind"])), esc(c.get("action")))
                     for c in rows)
    return ('  <div class="critical" role="group" aria-label="Critical for data team">\n'
            '    <h2>CRITICAL FOR DATA TEAM</h2>\n    <table><tbody>\n%s\n    </tbody></table>\n  </div>'
            % body)


def ticket_block(tickets, lines):
    if not tickets:
        return ""
    items = "\n".join('    <li>%s<span>%s</span></li>'
                      % (link(t["url"], esc(t["key"]), "key"), esc(lines.get(t["id"], "")))
                      for t in tickets[:PAGE_ONE_TICKETS])
    more = ""
    if len(tickets) > PAGE_ONE_TICKETS:
        more = '\n  <p class="more">and %d more, see Scope</p>' % (len(tickets) - PAGE_ONE_TICKETS)
    return ('  <div class="ticket-block">\n  <h2 class="label">Tickets</h2>\n  <ol class="tickets">\n%s\n'
            '  </ol>%s\n  </div>' % (items, more))


def build_html(facts, copy, template, root=None):
    """The report page. root is where a relative project.logo is found (default: main checkout)."""
    lines = copy.get("lines") or {}
    project, hop = facts["project"], facts["hop"]
    route = "%s to %s · %s" % (hop["source_env"], hop["target_envs"][-1], long_date(hop["date"]))
    footer = "%s · %s" % (project["title"], route)

    dm_status, dm_text, dm_detail = data_model_area(facts["data_model"], lines)
    cfg_status, cfg_text, cfg_detail = configuration_area(facts["configuration"], hop)
    sc_status, sc_text, sc_detail = scope_area(facts["scope"], lines)
    pl_status, pl_text, pl_detail = platform_area(facts["platform"], lines)
    te_status, te_text, te_below, te_detail = testing_area(facts["testing"], facts["scope"]["tickets"])

    banners = [banner(unverified_text(facts["data_model"]))] if not facts["data_model"]["verified"] else []
    banners += [banner("Configuration not verified for %s" % e)
                for e in unreadable_envs(facts["configuration"], promotion_envs(hop))]
    alerts = [critical_block(facts["data_model"]["changes"]),
              '  <div class="banners">\n%s\n  </div>' % "\n".join(banners) if banners else ""]
    notes = []
    for g in facts["gates"]:
        wording = GATE_NOTES.get(g.get("name"), GATE_NOTE_OTHER)
        if g.get("level") == "WARNING" and wording not in notes:
            notes.append(wording)
    gate_notes = ('  <div class="notes">%s</div>' % "".join(
        '<p class="note">%s<span>%s</span></p>' % (chip("WARNING"), esc(n)) for n in notes) if notes else "")
    client = project.get("client_name")
    areas = {"data_model": (dm_status, dm_text, dm_detail), "configuration": (cfg_status, cfg_text, cfg_detail),
             "scope": (sc_status, sc_text, sc_detail), "platform": (pl_status, pl_text, pl_detail),
             "testing": (te_status, te_text, te_detail)}

    slots = {
        "page_title": esc(project["title"] + " Release"),
        "footer_css": css_string(footer),
        "footer": esc(footer),
        "logo": logo_img(project.get("logo"), root),
        "client": '<p class="client">%s</p>' % esc(client) if client else "",
        "title": esc(project["title"] + " Release"),
        "route_line": esc(route),
        "summary": esc(copy.get("summary")),
        "alerts": "\n".join(a for a in alerts if a),
        "gate_notes": gate_notes,
        "tickets": ticket_block(facts["scope"]["tickets"], lines),
        "testing_below": te_below,
        "reference_detail": reference_area(facts),
    }
    for name, (status, text, detail) in areas.items():
        slots.update({name + "_status": chip(status), name + "_text": esc(text), name + "_sub": header_text(text),
                      name + "_detail": detail})
    return SLOT.sub(lambda m: slots[m.group(1)], template)


# ---------------------------------------------------------------- output

def _file_part(text):
    return "-".join(re.sub(r"[^\w\s.-]", " ", str(text)).split())


def print_document(page):
    """The page as a complete standards-mode document, for printing (report.html has no skeleton)."""
    cut = page.index("</style>") + len("</style>")
    return ('<!doctype html>\n<html lang="en">\n<head>\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            '%s\n</head>\n<body>\n%s\n</body>\n</html>\n' % (page[:cut].strip(), page[cut:].strip()))


def pdf_name(facts):
    hop = facts["hop"]
    return "%s-Release-%s-%s.pdf" % (_file_part(facts["project"]["title"]), _file_part(hop["target_envs"][-1]),
                                     _file_part(hop["date"]))


def configured_chrome():
    """chrome_path from .claude/promote.json when the project has one, else None."""
    if not config.path():
        return None
    return config.load().get("chrome_path") or None


def _find_chrome(chrome_path):
    if chrome_path:
        found = chrome_path if os.path.isfile(chrome_path) else shutil.which(chrome_path)
        if not found:
            raise ChromeMissing("chrome_path %s is not an executable" % chrome_path)
        return found
    for candidate in (MAC_CHROME, "google-chrome", "chromium"):
        found = candidate if os.path.isfile(candidate) else shutil.which(candidate)
        if found:
            return found
    raise ChromeMissing("no Chrome found (tried %s, google-chrome, chromium); set chrome_path in "
                        ".claude/promote.json" % MAC_CHROME)


def to_pdf(html_path, pdf_path, chrome_path=None):
    """Print html_path to pdf_path with headless Chrome, with no browser header or footer."""
    chrome = _find_chrome(chrome_path)
    url = pathlib.Path(html_path).resolve().as_uri()
    if os.path.isfile(pdf_path):
        os.remove(pdf_path)  # so a print that writes nothing cannot pass for this run's PDF
    try:
        r = subprocess.run([chrome, "--headless=new", "--no-pdf-header-footer",
                            "--print-to-pdf=%s" % os.path.abspath(pdf_path), url],
                           capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise PdfFailed("Chrome did not print the PDF: %s" % e)
    if r.returncode != 0 or not os.path.isfile(pdf_path):
        raise PdfFailed("Chrome did not print the PDF (exit %d)" % r.returncode)


def _remove(paths):
    for p in paths:
        with contextlib.suppress(FileNotFoundError):
            os.remove(p)


def main(argv):
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    facts_path, copy_path, out = argv
    stale = [os.path.join(out, "report.html"), os.path.join(out, "report.print.html")]
    try:
        with open(facts_path, encoding="utf-8") as f:
            facts = json.load(f)
        with open(copy_path, encoding="utf-8") as f:
            copy = json.load(f)
        pdf_path = os.path.join(out, pdf_name(facts))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        _remove(stale)
        print("render: cannot read input: %s" % e, file=sys.stderr)
        return 2
    _remove(stale + [pdf_path])  # an earlier run's report must not pass for this one
    problems = validate(facts, copy)
    if problems:
        for p in problems:
            print("render: " + p, file=sys.stderr)
        return 1
    with open(TEMPLATE, encoding="utf-8") as f:
        page = build_html(facts, copy, f.read())
    os.makedirs(out, exist_ok=True)
    html_path = os.path.join(out, "report.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(page)
    print("report.html: " + html_path)
    print_path = os.path.join(out, "report.print.html")
    with open(print_path, "w", encoding="utf-8") as f:
        f.write(print_document(page))
    try:
        to_pdf(print_path, pdf_path, configured_chrome())
    except (ChromeMissing, PdfFailed) as e:
        print("render: %s; report.html is written, the PDF is not" % e, file=sys.stderr)
        return 1
    print("pdf: " + pdf_path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

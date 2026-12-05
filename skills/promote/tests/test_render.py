import contextlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from html import escape as esc

import helpers  # noqa: F401

import render

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures")
TEMPLATE_PATH = os.path.join(os.path.dirname(HERE), "template.html")


def load(name):
    with open(os.path.join(FIXTURES, name)) as f:
        return json.load(f)


def template():
    with open(TEMPLATE_PATH) as f:
        return f.read()


def text(html):
    """The markup with the soft line-break hints removed, so identifiers read whole."""
    return html.replace("<wbr>", "")


def between(html, start, end):
    i = html.index(start)
    return html[i:html.index(end, i)]


def page_one(html):
    return between(html, 'class="sheet page-one"', "</section>\n\n")


def ticket_list(html):
    return between(html, '<ol class="tickets">', "</ol>")


def chrome():
    for c in (render.MAC_CHROME, "google-chrome", "chromium"):
        if os.path.isfile(c) or shutil.which(c):
            return c
    return None


class Validate(unittest.TestCase):
    def setUp(self):
        self.facts = load("facts_full.json")
        self.copy = load("copy_full.json")

    def test_validate_accepts_the_full_fixture(self):
        self.assertEqual(render.validate(self.facts, self.copy), [])

    def test_validate_flags_missing_ticket_line(self):
        del self.copy["lines"]["EX-104"]
        problems = render.validate(self.facts, self.copy)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("EX-104", problems[0])

    def test_validate_flags_missing_summary_platform_and_warning_lines(self):
        del self.copy["summary"]
        del self.copy["lines"]["plat-2"]
        del self.copy["lines"]["dm-5"]
        problems = " | ".join(render.validate(self.facts, self.copy))
        for needle in ("summary", "plat-2", "dm-5"):
            self.assertIn(needle, problems)

    def test_validate_flags_line_without_fact(self):
        self.copy["lines"]["EX-999"] = "A change nobody shipped."
        problems = render.validate(self.facts, self.copy)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("EX-999", problems[0])

    def test_validate_refuses_a_line_for_a_fact_that_takes_none(self):
        for fid in ("cfg-1", "gap-1", "sec-1", "dm-6"):
            copy = dict(self.copy, lines=dict(self.copy["lines"], **{fid: "A sentence nobody asked for."}))
            problems = render.validate(self.facts, copy)
            self.assertEqual(len(problems), 1, (fid, problems))
            self.assertIn("lines.%s" % fid, problems[0])
            self.assertIn("remove this line", problems[0])

    def test_validate_flags_line_on_critical_change(self):
        self.copy["lines"]["dm-1"] = "The discount code goes away."
        problems = render.validate(self.facts, self.copy)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("dm-1", problems[0])

    def test_view_definition_change_takes_no_line_and_refuses_one(self):
        self.facts["data_model"]["changes"].append(
            {"id": "dm-9", "level": "WARNING", "kind": "view_changed", "table": "event_sold_counts",
             "column": "", "before": "", "after": "", "action": ""})
        self.assertEqual(render.validate(self.facts, self.copy), [])
        self.copy["lines"]["dm-9"] = "The sold counts view now counts confirmed bookings only."
        problems = render.validate(self.facts, self.copy)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("lines.dm-9", problems[0])
        self.assertIn("worded by the script", problems[0])

    def test_validate_flags_long_line_dash_and_tbd(self):
        lines = self.copy["lines"]
        lines["EX-101"] = "x" * 141
        lines["EX-102"] = "Members get an email \u2014 with the refund."
        lines["EX-103"] = "Managers see revenue \u2013 live."
        lines["EX-104"] = "Wording TBD."
        lines["EX-105"] = "Pause one ticket type. Resume it later."
        lines["EX-106"] = "todo: explain the export."
        self.copy["summary"] = "Lorem ipsum."
        problems = render.validate(self.facts, self.copy)
        by_key = {k: [p for p in problems if k in p] for k in
                  ("EX-101", "EX-102", "EX-103", "EX-104", "EX-105", "EX-106", "summary")}
        for key, found in by_key.items():
            self.assertEqual(len(found), 1, (key, problems))
        self.assertIn("141", by_key["EX-101"][0])
        self.assertIn("dash", by_key["EX-102"][0])
        self.assertIn("dash", by_key["EX-103"][0])
        self.assertIn("TBD", by_key["EX-104"][0])
        self.assertIn("one sentence", by_key["EX-105"][0])

    def test_validate_accepts_exactly_140_characters(self):
        self.copy["lines"]["EX-101"] = "a" * 139 + "."
        self.assertEqual(render.validate(self.facts, self.copy), [])

    def test_validate_flags_wrong_copy_shape(self):
        self.assertTrue(render.validate(self.facts, {"summary": "Fine.", "lines": ["EX-101"]}))
        self.assertTrue(render.validate(self.facts, []))


class PageOne(unittest.TestCase):
    def setUp(self):
        self.facts = load("facts_full.json")
        self.copy = load("copy_full.json")

    def build(self):
        return render.build_html(self.facts, self.copy, template())

    def test_every_slot_is_filled(self):
        html = self.build()
        self.assertNotIn("{{", html)
        self.assertIn("<title>Example Service Release</title>", html)

    def test_title_row_and_summary(self):
        one = page_one(self.build())
        self.assertIn("Example Service Release", one)
        self.assertIn("UAT to PROD · 20 Nov 2026", one)
        self.assertIn(self.copy["summary"], one)
        self.assertIn("Example Client", one)

    def test_critical_block_present_only_with_critical(self):
        self.assertIn("CRITICAL FOR DATA TEAM", page_one(self.build()))
        self.facts["data_model"]["changes"] = [c for c in self.facts["data_model"]["changes"]
                                               if c["level"] != "CRITICAL"]
        self.assertNotIn("CRITICAL FOR DATA TEAM", self.build())

    def test_critical_row_text_from_kind_and_action_not_copy(self):
        self.copy["lines"]["dm-1"] = "Model wording that must never be printed."
        block = text(between(page_one(self.build()), "CRITICAL FOR DATA TEAM", "</table>"))
        self.assertNotIn("Model wording", block)
        self.assertIn("booking_line_items.legacy_discount_code", block)
        self.assertIn("column removed", block)
        self.assertIn("column renamed", block)
        self.assertIn("data type changed", block)
        self.assertIn("Reset the warehouse stream for this table before the next sync", block)
        self.assertEqual(block.count("<tr"), 3)

    def test_summary_rows_count_and_pluralise(self):
        one = page_one(self.build())
        self.assertIn("3 critical · 2 warnings · 3 additions", one)
        self.assertIn("5 changed · 1 gap · 3 to confirm · 1 not set anywhere", one)
        self.assertIn("14 tickets", one)
        self.assertIn("3 changes", one)
        self.assertIn("CI passed · 12 of 14 QA approved", one)
        self.assertIn("Not yet approved: EX-109, EX-113", re.sub(r"<[^>]+>", "", one))

    def test_summary_rows_omit_zero_parts_and_use_singular(self):
        dm = self.facts["data_model"]["changes"]
        self.facts["data_model"]["changes"] = [c for c in dm if c["level"] == "OK"][:1]
        self.facts["configuration"]["gaps"] = []
        self.facts["scope"]["tickets"] = self.facts["scope"]["tickets"][:1]
        self.facts["platform"]["changes"] = self.facts["platform"]["changes"][:1]
        self.copy["lines"] = {}
        one = page_one(self.build())
        self.assertIn(">1 addition<", one)
        self.assertIn(">5 changed · 3 to confirm · 1 not set anywhere<", one)
        self.assertIn(">1 ticket<", one)
        self.assertIn(">1 change<", one)

    def test_empty_release_renders_five_rows_with_no_changes(self):
        facts = load("facts_empty.json")
        html = render.build_html(facts, {"summary": "A maintenance release with no visible changes.",
                                         "lines": {}}, template())
        one = page_one(html)
        rows = re.findall(r'<tr class="row">(.*?)</tr>', one, re.S)
        labels = [re.search(r"<th[^>]*>(.*?)</th>", r).group(1) for r in rows]
        self.assertEqual(labels, ["Data model", "Configuration", "Scope", "Platform", "Testing"])
        self.assertIn(">No changes<", rows[0])
        self.assertIn(">No changes<", rows[1])
        self.assertIn(">No tickets<", rows[2])
        self.assertIn(">No changes<", rows[3])
        self.assertIn("CI passed · 0 of 0 QA approved", rows[4])
        self.assertNotIn("CRITICAL", one)
        self.assertEqual(["WARNING" in r for r in rows], [False, False, True, False, False])
        self.assertNotIn('<ol class="tickets">', one)
        self.assertIn("First recorded promotion", html)
        self.assertIn("UAT", one)

    def test_unverified_schema_banner(self):
        self.assertNotIn("Schema not verified", self.build())
        self.facts["data_model"]["verified"] = False
        self.facts["data_model"]["unverified_reason"] = "psql not found"
        one = page_one(self.build())
        self.assertIn('WARNING</span><span>Schema not verified: psql not found</span>', one)
        self.assertIn('<td class="what">Not verified \u00b7 3 critical \u00b7 2 warnings \u00b7 3 additions</td>', one)

    def test_unverified_schema_never_reads_no_changes(self):
        self.facts["data_model"].update(verified=False, unverified_reason="psql not found", changes=[])
        html = self.build()
        row = re.search(r"<th scope=\"row\">Data model</th>.*?</tr>", page_one(html), re.S).group(0)
        self.assertIn('<td class="what">Not verified</td>', row)
        section = between(html, 'id="data-model"', "</section>")
        self.assertIn('<p class="sec-sub">Not verified</p>', section)
        self.assertIn("Schema not verified: psql not found", section)
        self.assertNotIn("No changes", section)
        first = load("facts_full.json")["data_model"]["changes"][0]
        self.facts["data_model"]["changes"] = [first, dict(first, id="dm-2")]
        self.assertIn('<td class="what">Not verified \u00b7 2 critical</td>', page_one(self.build()))

    def test_unreadable_configuration_banner(self):
        self.facts["configuration"]["unreadable"] = [
            {"env": "PROD", "file": "charts/app/values-prod.yaml", "reason": "not valid YAML"},
            {"env": "PROD", "file": "charts/app/values.yaml", "reason": "not valid YAML"}]
        html = self.build()
        one = page_one(html)
        self.assertEqual(one.count("Configuration not verified for PROD"), 1)
        self.assertIn('<td class="what">Not verified for PROD \u00b7 5 changed \u00b7 1 gap \u00b7 3 to confirm'
                      ' \u00b7 1 not set anywhere</td>', one)
        self.assertIn('<p class="sec-sub">Not verified for PROD \u00b7 5 changed',
                      between(html, 'id="configuration"', "</section>"))

    def config_row(self):
        row = re.search(r"<th scope=\"row\">Configuration</th>.*?</tr>", page_one(self.build()), re.S).group(0)
        return re.search(r'class="st st-\w+">(\w+)<', row).group(1), re.search(r'class="what">(.*?)<', row).group(1)

    def test_new_variable_set_nowhere_is_counted_and_warns(self):
        cfg = self.facts["configuration"]
        for key in ("changed", "gaps", "confirm", "intentional", "set_never_read"):
            cfg[key] = []
        self.assertEqual(self.config_row(), ("WARNING", "1 not set anywhere"))
        cfg["read_never_set"] = ["FEATURE_WAITLIST", "FEATURE_QUEUE"]
        self.assertEqual(self.config_row(), ("WARNING", "2 not set anywhere"))
        cfg["read_never_set"] = []
        self.assertEqual(self.config_row(), ("OK", "No changes"))

    def test_optional_variable_is_listed_with_its_reason_and_does_not_warn(self):
        cfg = self.facts["configuration"]
        for key in ("changed", "gaps", "confirm", "intentional", "read_never_set", "set_never_read"):
            cfg[key] = []
        cfg["optional"] = [{"name": "FEATURE_X", "reason": "off unless set"}]
        html = self.build()
        section = text(between(html, 'id="configuration"', "</section>"))
        self.assertIn("Optional, unset by design", section)
        self.assertIn("FEATURE_X", section)
        self.assertIn("off unless set", section)
        self.assertEqual(self.config_row()[0], "OK")

    def test_unreadable_outside_this_promotion_stays_in_the_detail_section(self):
        cfg, hop = self.facts["configuration"], self.facts["hop"]
        for key in ("changed", "gaps", "confirm", "intentional", "read_never_set", "set_never_read"):
            cfg[key] = []
        cfg["unreadable"] = [
            {"env": "TEST", "file": "charts/app/values-test.yaml", "reason": "cannot be parsed at %s" % hop["source_sha"][:8]},
            {"env": "example", "file": ".env.example", "reason": "file does not exist at %s" % hop["source_sha"][:8]}]
        html = self.build()
        one = page_one(html)
        self.assertNotIn("not verified", one.lower())
        self.assertEqual(self.config_row(), ("OK", "No changes"))
        section = text(between(html, 'id="configuration"', "</section>"))
        self.assertNotIn('class="banner"', section)
        self.assertIn("charts/app/values-test.yaml", section)
        self.assertIn("cannot be parsed in this release", section)
        self.assertIn("Example environment file could not be read", section)
        self.assertNotIn(hop["source_sha"][:7], html[html.index("</style>"):html.index('id="reference"')])

    def test_unreadable_reason_never_prints_a_commit(self):
        hop = self.facts["hop"]
        self.facts["configuration"]["unreadable"] = [
            {"env": "PROD", "file": "a.yaml", "reason": "file does not exist at %s" % hop["target_sha"][:8]},
            {"env": "PROD", "file": "b.yaml", "reason": "has neither x nor y at 0123abcd"},
            {"env": "PROD", "file": "c.yaml", "reason": "chart.env is not a map of name to value"}]
        section = text(between(self.build(), 'id="configuration"', "</section>"))
        self.assertIn("file does not exist before this release", section)
        self.assertIn("has neither x nor y<", section)
        self.assertIn("chart.env is not a map of name to value", section)
        self.assertNotIn(hop["target_sha"][:7], section)
        self.assertNotIn("0123abcd", section)

    def test_unreadable_configuration_never_reads_no_changes(self):
        cfg = self.facts["configuration"]
        for key in ("changed", "gaps", "confirm", "intentional", "read_never_set", "set_never_read"):
            cfg[key] = []
        cfg["unreadable"] = [{"env": "STAGING", "file": "a.yaml", "reason": "not valid YAML"},
                             {"env": "PROD", "file": "b.yaml", "reason": "not valid YAML"}]
        html = self.build()
        self.assertIn('<td class="what">Not verified for STAGING, PROD</td>', page_one(html))
        section = between(html, 'id="configuration"', "</section>")
        self.assertIn('<p class="sec-sub">Not verified for STAGING, PROD</p>', section)
        self.assertNotIn("No changes", section)

    GATES = [
        {"name": "ci", "level": "WARNING", "detail": "no verdict for this commit (no run named test)"},
        {"name": "no_open_promotion", "level": "WARNING", "detail": "open PR #742 already exists"},
        {"name": "tested_statuses_missing", "level": "WARNING",
         "detail": "jira.tested_statuses has no entry for PROD, so no ticket counts as tested"},
        {"name": "drift", "level": "WARNING", "detail": "master has commits not on uat: 9a1b3c5d fix"},
        {"name": "something_new", "level": "WARNING", "detail": "raw detail nobody wrote for a client"},
    ]

    def test_gate_notes_use_fixed_wording_by_name(self):
        self.facts["gates"] = [dict(g) for g in self.GATES]
        html = self.build()
        one = page_one(html)
        notes = re.findall(r'<p class="note">.*?<span>(.*?)</span></p>', one)
        self.assertEqual(notes, ["Automated tests have no result for this release yet",
                                 "A promotion for this step is already open",
                                 "Ticket testing status could not be checked",
                                 "The target has changes that are not yet in this release",
                                 "One release check needs attention, see Reference"])
        before_reference = html[html.index("</style>"):html.index('id="reference"')]
        reference = html[html.index('id="reference"'):]
        for g in self.GATES:
            self.assertNotIn(g["detail"], before_reference)
            self.assertIn(esc(g["detail"]), reference)
            self.assertIn(g["name"], text(reference))
        self.assertIsNone(re.search(r"#742\b", before_reference))

    def test_no_word_hop_anywhere(self):
        self.facts["gates"] = [dict(g) for g in self.GATES]
        for facts in (self.facts, load("facts_empty.json")):
            html = render.build_html(facts, self.copy if facts is self.facts else {"summary": "Fine.", "lines": {}},
                                     template())
            self.assertIsNone(re.search(r"\bhop\b", html, re.I))

    def test_scope_chip_warns_only_for_prs_without_ticket(self):
        def scope_status():
            row = re.search(r"<th scope=\"row\">Scope</th>.*?</tr>", page_one(self.build()), re.S).group(0)
            return re.search(r'class="st st-\w+">(\w+)<', row).group(1)
        self.assertEqual(scope_status(), "WARNING")
        self.facts["scope"]["no_ticket_prs"] = []
        self.assertTrue(self.facts["scope"]["shipped_not_tagged"] and self.facts["scope"]["tagged_not_shipped"])
        self.assertEqual(scope_status(), "OK")
        self.assertIn("Shipped but not tagged", between(self.build(), 'id="scope"', "</section>"))

    def test_more_than_12_tickets_truncates_with_count(self):
        html = self.build()
        listed = ticket_list(page_one(html))
        self.assertEqual(listed.count("<li"), 12)
        self.assertIn("EX-112", listed)
        self.assertNotIn("EX-113", listed)
        self.assertIn("and 2 more, see Scope", page_one(html))
        self.assertIn(self.copy["lines"]["EX-101"], listed)

    def test_twelve_tickets_print_without_more_line(self):
        self.facts["scope"]["tickets"] = self.facts["scope"]["tickets"][:12]
        for k in ("EX-113", "EX-114"):
            del self.copy["lines"][k]
        one = page_one(self.build())
        self.assertEqual(ticket_list(one).count("<li"), 12)
        self.assertNotIn("more, see Scope", one)


class Detail(unittest.TestCase):
    def setUp(self):
        self.facts = load("facts_full.json")
        self.copy = load("copy_full.json")

    def build(self):
        return render.build_html(self.facts, self.copy, template())

    def test_sections_in_order(self):
        html = self.build()
        ids = re.findall(r'<section class="sheet detail" id="([a-z-]+)"', html)
        self.assertEqual(ids, ["data-model", "configuration", "scope", "platform", "testing", "reference"])

    def test_no_sha_or_pr_number_before_reference_section(self):
        html = self.build()
        body = html[html.index("</style>"):html.index('id="reference"')]
        hop = self.facts["hop"]
        for sha in (hop["source_sha"], hop["target_sha"], hop["base_sha"]):
            self.assertNotIn(sha[:7], body)
        for pr in self.facts["scope"]["prs"] + self.facts["scope"]["already_released"]:
            self.assertIsNone(re.search(r"#%d\b" % pr["number"], body), pr["number"])
            self.assertNotIn(pr["url"], body)
        reference = html[html.index('id="reference"'):]
        self.assertIn(hop["source_sha"], reference)
        self.assertIn("#455", reference)
        self.assertIn("28 days", reference)

    def test_merge_base_listed_in_reference_only(self):
        base = "5d7e9f0a2b4c6d8e0f1a3b5c7d9e1f3a5b9a1b3c"
        self.facts["hop"]["base_sha"] = base
        html = self.build()
        reference = html[html.index('id="reference"'):]
        self.assertIn('<th scope="row">Merge base</th><td><code>%s</code></td>' % base, reference)
        self.assertNotIn(base[:7], html[html.index("</style>"):html.index('id="reference"')])
        del self.facts["hop"]["base_sha"]  # facts collected before the key existed
        self.assertNotIn("Merge base", self.build())

    def test_secret_value_never_in_html(self):
        row = self.facts["configuration"]["changed"][0]
        row.update(secret=True, before="ex-plain-before-4410", after="ex-plain-after-4411")
        html = self.build()
        for row in self.facts["configuration"]["changed"]:
            if row["secret"]:
                for value in (row["before"], row["after"]):
                    if value:
                        self.assertNotIn(value, html)
        self.assertIn("(hidden)", html)
        self.assertIn("PAYMENTS_API_TOKEN", text(html))

    def test_html_escapes_ticket_summary(self):
        self.facts["scope"]["tickets"][0]["summary"] = "Fix <script>alert(1)</script> & co"
        self.copy["lines"]["EX-102"] = "Members see <b>bold</b> text."
        html = self.build()
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt; &amp; co", html)
        self.assertNotIn("<b>bold</b>", html)

    def test_links_are_http_only(self):
        self.facts["scope"]["tickets"][0]["qa_comment_url"] = "javascript:alert(1)"
        self.facts["scope"]["tickets"][1]["url"] = "data:text/html,hi"
        html = self.build()
        self.assertNotIn("javascript:", html)
        self.assertNotIn('href="data:', html)
        self.assertIn("EX-102", ticket_list(page_one(html)))

    def test_slot_text_in_a_value_is_not_expanded(self):
        self.facts["scope"]["tickets"][0]["summary"] = "{{reference_detail}}"
        self.assertIn("{{reference_detail}}", self.build())

    def test_data_model_detail_lists_changes_and_migrations(self):
        section = text(between(self.build(), 'id="data-model"', "</section>"))
        self.assertIn("now required", section)
        self.assertIn("allowed values changed", section)
        self.assertIn("table added", section)
        self.assertIn(self.copy["lines"]["dm-5"], section)
        self.assertIn("m20261101_000001_create_booking_history.rs", section)
        self.assertIn("Roll forward only", section)

    def test_roll_forward_only_reads_not_checked_when_unknown(self):
        self.facts["data_model"]["migrations"] = [{"name": "m1.rs", "roll_forward_only": None},
                                                  {"name": "m2.rs", "roll_forward_only": True},
                                                  {"name": "m3.rs", "roll_forward_only": False}]
        section = text(between(self.build(), 'id="data-model"', "</section>"))
        self.assertEqual(re.findall(r'<span class="ident">(m\d\.rs)</span></td><td>(.*?)</td>', section),
                         [("m1.rs", '<span class="empty">Not checked</span>'), ("m2.rs", "Yes"), ("m3.rs", "No")])

    def test_view_changed_kind_in_words(self):
        self.facts["data_model"]["changes"].append(
            {"id": "dm-9", "level": "WARNING", "kind": "view_changed", "table": "event_sold_counts",
             "column": "", "before": "", "after": "", "action": ""})
        section = text(between(self.build(), 'id="data-model"', "</section>"))
        self.assertIn("view definition changed, columns unchanged", section)

    def test_check_added_and_removed_kinds_in_words(self):
        self.facts["data_model"]["changes"] += [
            {"id": "dm-9", "level": "WARNING", "kind": "check_added", "table": "bookings",
             "column": "bookings_total_check", "before": "", "after": "CHECK ((total >= 0))", "action": ""},
            {"id": "dm-10", "level": "OK", "kind": "check_removed", "table": "bookings",
             "column": "bookings_legacy_check", "before": "CHECK ((legacy > 0))", "after": "", "action": ""}]
        self.copy["lines"]["dm-9"] = "A booking total can no longer be negative."
        section = text(between(self.build(), 'id="data-model"', "</section>"))
        self.assertIn("new rule on existing data", section)
        self.assertIn("rule removed", section)

    def test_configuration_detail(self):
        section = text(between(self.build(), 'id="configuration"', "</section>"))
        for needle in ("REPORTING_EXPORT_BUCKET", "UAT, STAGING", "FEATURE_WAITLIST", "LEGACY_CACHE_TTL",
                       "names the environment", "vault: example-service/payments/api-token",
                       "platform team", "CONFIRM", "WARNING"):
            self.assertIn(needle, section)
        self.assertIn("<h3>New variables read by the code but not set anywhere</h3>", section)
        self.assertIn("<h3>New variables set but not read by the code</h3>", section)
        self.assertNotIn("never", section)

    def test_already_released_listed_on_the_scope_page_only(self):
        self.facts["scope"]["already_released"] = [
            {"number": 431, "title": "fix: EX-90 earlier refund fix", "url": "https://github.com/example-org/pull/431",
             "keys": ["EX-90"]},
            {"number": 432, "title": "chore: bump a library", "url": "", "keys": []}]
        html = self.build()
        scope = text(between(html, 'id="scope"', "</section>"))
        released = scope[scope.index("<h3>Already released earlier</h3>"):]
        self.assertIn("fix: EX-90 earlier refund fix", released)
        self.assertIn("EX-90", released)
        self.assertIn("chore: bump a library", released)
        self.assertNotIn("EX-90", page_one(html))
        before_reference = html[html.index("</style>"):html.index('id="reference"')]
        self.assertIsNone(re.search(r"#43[12]\b", before_reference))
        self.assertNotIn("EX-90", text(html[html.index('id="reference"'):]))
        self.facts["scope"]["already_released"] = []
        self.assertNotIn("Already released earlier", self.build())
        del self.facts["scope"]["already_released"]  # facts written before the key existed
        self.assertNotIn("Already released earlier", self.build())

    def test_empty_detail_sections_print_no_changes(self):
        html = render.build_html(load("facts_empty.json"), {"summary": "Nothing visible.", "lines": {}},
                                 template())
        for sid in ("data-model", "configuration", "platform"):
            self.assertIn('<p class="none">No changes</p>', between(html, 'id="%s"' % sid, "</section>"))
        scope = between(html, 'id="scope"', "</section>")
        self.assertIn('<p class="none">No tickets</p>', scope)
        self.assertIn("chore: update development dependencies", scope)
        self.assertNotIn("No changes", between(html, 'id="data-model"', "</header>"))
        self.assertNotIn("<table", between(html, 'id="configuration"', "</section>"))

    def test_logo_failures_give_no_logo_and_no_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "logo.png"), "wb") as f:
                f.write(b"\x89PNG\r\n")
            self.facts["project"]["logo"] = "logo.png"
            self.assertIn("<img", render.build_html(self.facts, self.copy, template(), root=tmp))
            with mock.patch("builtins.open", side_effect=PermissionError("denied")):
                self.assertEqual(render.logo_img("logo.png", tmp), "")
            self.assertEqual(render.logo_img(123, tmp), "")
            with mock.patch.object(render.config, "main_checkout", side_effect=OSError("git missing")):
                self.assertEqual(render.logo_img("logo.png", None), "")
            cwd = os.getcwd()
            os.chdir(tmp)  # not a git repository: the main checkout falls back to the current folder
            try:
                self.facts["project"]["logo"] = "docs/absent.svg"
                self.assertNotIn("<img", render.build_html(self.facts, self.copy, template()))
            finally:
                os.chdir(cwd)

    def test_ci_run_link_only_in_reference(self):
        sha = self.facts["hop"]["source_sha"]
        self.facts["testing"]["ci"]["url"] = "https://ci.example.com/example-service/commit/%s/runs/88213" % sha
        html = self.build()
        before_reference = html[html.index("</style>"):html.index('id="reference"')]
        self.assertNotIn("ci.example.com", before_reference)
        self.assertNotIn("View run", before_reference)
        testing = between(html, 'id="testing"', "</section>")
        self.assertIn("<code>test</code>", testing)
        self.assertIn("CI passed", testing)
        reference = html[html.index('id="reference"'):]
        self.assertIn('<a href="https://ci.example.com/example-service/commit/%s/runs/88213">View run</a>' % sha,
                      reference)

    def test_logo_embedded_as_data_uri_and_missing_logo_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "docs"))
            with open(os.path.join(tmp, "docs", "logo.svg"), "w") as f:
                f.write('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>')
            self.facts["project"]["logo"] = "docs/logo.svg"
            html = render.build_html(self.facts, self.copy, template(), root=tmp)
            self.assertIn('src="data:image/svg+xml;base64,', html)
            self.facts["project"]["logo"] = "docs/missing.png"
            self.assertNotIn("<img", render.build_html(self.facts, self.copy, template(), root=tmp))


class Output(unittest.TestCase):
    def test_pdf_name(self):
        facts = load("facts_full.json")
        self.assertEqual(render.pdf_name(facts), "Example-Service-Release-PROD-2026-11-20.pdf")
        facts["project"]["title"] = "  Example / Service: Two  "
        self.assertEqual(render.pdf_name(facts), "Example-Service-Two-Release-PROD-2026-11-20.pdf")

    def test_print_document_is_standards_mode(self):
        page = render.build_html(load("facts_full.json"), load("copy_full.json"), template())
        self.assertTrue(page.startswith("<title>"))
        doc = render.print_document(page)
        self.assertTrue(doc.startswith("<!doctype html>"))
        self.assertEqual(doc.count("<body"), 1)
        self.assertIn('<html lang="en">', doc)
        self.assertIn('<meta name="viewport" content="width=device-width, initial-scale=1">', doc)
        head, body = doc.split("<body>")
        for part in ("<title>Example Service Release</title>", '<meta charset="utf-8">', "<style>", "</style>"):
            self.assertIn(part, head)
        self.assertIn('class="sheet page-one"', body)
        self.assertNotIn("<style>", body)
        self.assertTrue(doc.rstrip().endswith("</body>\n</html>"))

    def test_cli_prints_pdf_from_print_document(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(render, "to_pdf") as to_pdf, \
                mock.patch.object(render, "configured_chrome", return_value=None):
            code, _, err = self.run_cli(os.path.join(FIXTURES, "facts_full.json"),
                                        os.path.join(FIXTURES, "copy_full.json"), tmp)
            self.assertEqual(code, 0, err)
            printed = to_pdf.call_args[0][0]
            self.assertEqual(printed, os.path.join(tmp, "report.print.html"))
            with open(printed, encoding="utf-8") as f:
                self.assertTrue(f.read().startswith("<!doctype html>"))
            with open(os.path.join(tmp, "report.html"), encoding="utf-8") as f:
                self.assertTrue(f.read().startswith("<title>"))

    def test_cli_reads_and_writes_utf8_under_c_locale(self):
        with tempfile.TemporaryDirectory() as tmp:
            facts = load("facts_full.json")
            facts["scope"]["tickets"][0]["summary"] = "Caf\u00e9 r\u00e9sum\u00e9 \u00fcber \u65e5\u672c"
            copy = load("copy_full.json")
            copy["lines"]["EX-101"] = "Members in Malm\u00f6 and S\u00e3o Paulo can cancel their own bookings."
            for name, data in (("facts.json", facts), ("copy.json", copy)):
                with open(os.path.join(tmp, name), "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False)
            os.makedirs(os.path.join(tmp, ".claude"))
            with open(os.path.join(tmp, ".claude", "promote.json"), "w", encoding="utf-8") as f:
                json.dump({"chrome_path": os.path.join(tmp, "no-chrome")}, f)  # stop before printing
            env = {"PATH": os.environ.get("PATH", ""), "HOME": tmp, "LC_ALL": "C", "LANG": "C",
                   "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0"}
            r = subprocess.run([sys.executable, os.path.join(helpers.SCRIPTS, "render.py"), "facts.json",
                                "copy.json", "out"], cwd=tmp, env=env, capture_output=True)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertIn(b"no-chrome", r.stderr)
            for name in ("report.html", "report.print.html"):
                with open(os.path.join(tmp, "out", name), encoding="utf-8") as f:
                    page = f.read()
                self.assertIn("Caf\u00e9 r\u00e9sum\u00e9 \u00fcber \u65e5\u672c", page)
                self.assertIn("Malm\u00f6 and S\u00e3o Paulo", page)

    def fake_chrome(self, tmp, body):
        path = os.path.join(tmp, "fake-chrome")
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + body + "\n")
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        return path

    def test_to_pdf_raises_when_chrome_exits_non_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            chrome = self.fake_chrome(tmp, "exit 3")
            with self.assertRaises(render.PdfFailed) as caught:
                render.to_pdf(os.path.join(tmp, "r.html"), os.path.join(tmp, "r.pdf"), chrome)
            self.assertIn("exit 3", str(caught.exception))

    def test_to_pdf_removes_stale_pdf_and_raises_when_nothing_is_printed(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = os.path.join(tmp, "r.pdf")
            with open(pdf, "wb") as f:
                f.write(b"%PDF- from an earlier run")
            with self.assertRaises(render.PdfFailed):
                render.to_pdf(os.path.join(tmp, "r.html"), pdf, self.fake_chrome(tmp, "exit 0"))
            self.assertFalse(os.path.exists(pdf))

    def test_to_pdf_succeeds_when_chrome_writes_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = os.path.join(tmp, "r.pdf")
            chrome = self.fake_chrome(tmp, 'for a; do case "$a" in --print-to-pdf=*) '
                                           'printf "%%PDF-" > "${a#--print-to-pdf=}";; esac; done')
            render.to_pdf(os.path.join(tmp, "r.html"), pdf, chrome)
            with open(pdf, "rb") as f:
                self.assertEqual(f.read(), b"%PDF-")

    def test_to_pdf_raises_chrome_missing(self):
        with mock.patch.object(render, "MAC_CHROME", "/nonexistent/chrome"), \
                mock.patch.object(render.shutil, "which", return_value=None):
            with self.assertRaises(render.ChromeMissing):
                render.to_pdf("/tmp/report.html", "/tmp/report.pdf", None)
            with self.assertRaises(render.ChromeMissing):
                render.to_pdf("/tmp/report.html", "/tmp/report.pdf", "/nonexistent/configured")

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = render.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_cli_prints_each_problem_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = load("copy_full.json")
            del bad["lines"]["EX-101"]
            bad["lines"]["EX-102"] = "Two sentences. Like this."
            path = os.path.join(tmp, "copy.json")
            with open(path, "w") as f:
                json.dump(bad, f)
            out = os.path.join(tmp, "out")
            code, _, err = self.run_cli(os.path.join(FIXTURES, "facts_full.json"), path, out)
            self.assertEqual(code, 1)
            self.assertIn("EX-101", err)
            self.assertIn("EX-102", err)
            self.assertFalse(os.path.exists(os.path.join(out, "report.html")))

    def test_cli_removes_stale_outputs_before_validating(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = load("copy_full.json")
            del bad["lines"]["EX-101"]
            path = os.path.join(tmp, "copy.json")
            with open(path, "w") as f:
                json.dump(bad, f)
            out = os.path.join(tmp, "out")
            os.makedirs(out)
            stale = [os.path.join(out, n) for n in ("report.html", "report.print.html",
                                                    render.pdf_name(load("facts_full.json")))]
            for p in stale:
                with open(p, "w") as f:
                    f.write("from an earlier run")
            code, _, _ = self.run_cli(os.path.join(FIXTURES, "facts_full.json"), path, out)
            self.assertEqual(code, 1)
            self.assertEqual([p for p in stale if os.path.exists(p)], [])

    def test_cli_without_chrome_writes_html_and_exits_1(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(render, "to_pdf", side_effect=render.ChromeMissing("no Chrome found")), \
                mock.patch.object(render, "configured_chrome", return_value=None):
            code, _, err = self.run_cli(os.path.join(FIXTURES, "facts_full.json"),
                                        os.path.join(FIXTURES, "copy_full.json"), tmp)
            self.assertEqual(code, 1)
            self.assertIn("no Chrome found", err)
            self.assertTrue(os.path.isfile(os.path.join(tmp, "report.html")))

    def test_cli_usage(self):
        self.assertEqual(self.run_cli("only-one")[0], 2)

    @unittest.skipUnless(chrome(), "Chrome is not installed")
    def test_cli_writes_pdf_with_chrome(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(render, "configured_chrome", return_value=None):
            code, out, err = self.run_cli(os.path.join(FIXTURES, "facts_full.json"),
                                          os.path.join(FIXTURES, "copy_full.json"), tmp)
            self.assertEqual(code, 0, err)
            pdf = os.path.join(tmp, "Example-Service-Release-PROD-2026-11-20.pdf")
            with open(pdf, "rb") as f:
                self.assertEqual(f.read(5), b"%PDF-")
            self.assertIn(pdf, out)


if __name__ == "__main__":
    unittest.main()

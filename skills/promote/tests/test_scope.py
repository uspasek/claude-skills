import contextlib
import datetime
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

import helpers  # noqa: F401
from helpers import commit, git, make_repo, merge_pr

import collect
import config
import gitutil
import scope
import yaml_json

ENVS = [
    {"name": "TEST", "branch": "develop"},
    {"name": "UAT", "branch": "uat"},
    {"name": "STAGING", "branch": "master"},
    {"name": "PROD", "branch": "master"},
]
TITLES = {1: "EX-1 add thing", 2: "No key here", 3: "Fix EX-2 and EX-1", 4: "plumbing"}


CHART_PATHS = {"values_path": "chart.env", "secrets_path": "chart.envSecrets"}


def make_cfg(tmp, **extra):
    cfg = {"title": "T", "client_name": "C", "envs": ENVS, "out_dir": os.path.join(tmp, "out"),
           "jira": {"site": "j.example", "cloudId": "x", "project": "EX", "key_pattern": "EX-[0-9]+",
                    "tested_statuses": {"UAT": ["QA Approved"], "PROD": ["Done"]}},
           "ci": {"check_name": "test"}, "env": dict(CHART_PATHS)}
    extra = dict(extra)
    if "env" in extra:
        extra["env"] = dict(CHART_PATHS, **extra["env"])
    cfg.update(extra)
    return cfg


def meta(n):
    return {"title": TITLES[n], "url": "https://gh/pull/%d" % n}


def jira_row(key, status="QA Approved", fv=None, qa=None):
    return {"key": key, "summary": "sum " + key, "status": status, "fix_versions": fv or [],
            "qa_comment_url": qa}


class RepoCase(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = d.name
        self.repo = make_repo(self.tmp)
        self.base = commit(self.repo, {"a": "1"}, "init")

    def feature(self, branch, files, number):
        git(self.repo, "checkout", "-q", "-b", branch, "main")
        commit(self.repo, files, "work " + branch)
        git(self.repo, "checkout", "-q", "main")
        return merge_pr(self.repo, branch, number)


class PrsTest(RepoCase):
    def test_keys_from_title_then_branch_deduplicated(self):
        self.feature("feature/EX-3/x", {"x": "1"}, 1)
        self.feature("bugfix/EX-1/y", {"y": "1"}, 3)
        head = git(self.repo, "rev-parse", "HEAD")
        out, released = scope.prs(self.repo, make_cfg(self.tmp), self.base, head, meta)
        self.assertEqual(released, [])
        by = {p["number"]: p for p in out}
        self.assertEqual(by[1]["keys"], ["EX-1", "EX-3"])
        self.assertEqual(by[3]["keys"], ["EX-2", "EX-1"])
        self.assertEqual(by[3]["url"], "https://gh/pull/3")
        self.assertEqual([p["number"] for p in out], [3, 1])

    def test_pr_without_key_listed_in_no_ticket_prs(self):
        self.feature("feature/none", {"x": "1"}, 2)
        head = git(self.repo, "rev-parse", "HEAD")
        cfg = make_cfg(self.tmp)
        p, _ = scope.prs(self.repo, cfg, self.base, head, meta)
        sc, _ = scope.section(p, [], cfg, ["UAT"], None)
        self.assertEqual(sc["no_ticket_prs"], [2])
        self.assertEqual(sc["tickets"], [])

    def test_plumbing_prs_excluded(self):
        self.feature("sync-merge-master-develop", {"x": "1"}, 4)
        self.feature("feature/EX-1/y", {"y": "1"}, 1)
        head = git(self.repo, "rev-parse", "HEAD")
        out, _ = scope.prs(self.repo, make_cfg(self.tmp), self.base, head, meta)
        self.assertEqual([p["number"] for p in out], [1])


class BranchCase(RepoCase):
    """develop and uat cut from main, with helpers to merge PRs, promote and split the scope."""

    def setUp(self):
        super().setUp()
        git(self.repo, "branch", "uat")
        git(self.repo, "branch", "develop")

    def pr(self, into, branch, number, commits):
        """Merge a feature branch with one commit per {path: text} into `into`; return the commit SHAs."""
        git(self.repo, "checkout", "-q", "-b", branch, into)
        shas = [commit(self.repo, files, "work %s %d" % (branch, i)) for i, files in enumerate(commits)]
        git(self.repo, "checkout", "-q", into)
        merge_pr(self.repo, branch, number)
        return shas

    def promote(self, frm, to, number):
        git(self.repo, "checkout", "-q", to)
        git(self.repo, "merge", "--no-ff", "-q", "-m",
            "Merge pull request #%d from org/sync-merge-%s-%s" % (number, frm, to), frm)

    def split(self, target, source):
        shipping, released = scope.prs(self.repo, make_cfg(self.tmp), target, source,
                                       lambda n: {"title": "EX-%d thing" % n, "url": "https://gh/pull/%d" % n})
        return [p["number"] for p in shipping], released


class AlreadyReleasedTest(BranchCase):
    """A PR the target already has (by cherry-pick) is not part of this promotion."""

    def test_pr_cherry_picked_to_target_through_another_pr_is_already_released(self):
        # A develop merge is picked onto uat with -x -m 1 and released to main; the original
        # merge reaches uat later with the next develop promotion.
        self.pr("develop", "feature/one", 1, [{"one": "1"}])
        merge = git(self.repo, "rev-parse", "develop")
        git(self.repo, "checkout", "-q", "uat")
        git(self.repo, "cherry-pick", "-x", "-m", "1", merge)
        self.promote("uat", "main", 50)
        target = git(self.repo, "rev-parse", "main")
        self.promote("develop", "uat", 51)
        self.pr("uat", "feature/two", 2, [{"two": "1"}])
        numbers, released = self.split(target, git(self.repo, "rev-parse", "uat"))
        self.assertEqual(numbers, [2])
        self.assertEqual(released, [{"number": 1, "title": "EX-1 thing", "url": "https://gh/pull/1",
                                     "keys": ["EX-1"]}])

    def test_pr_patch_equivalent_on_target_is_already_released_partly_picked_stays(self):
        whole = self.pr("uat", "feature/whole", 3, [{"w1": "1"}, {"w2": "1"}])
        part = self.pr("uat", "feature/part", 4, [{"p1": "1"}, {"p2": "1"}])
        git(self.repo, "checkout", "-q", "main")
        for sha in whole + part[:1]:
            git(self.repo, "cherry-pick", sha)  # no -x: found by patch-id alone
        numbers, released = self.split(git(self.repo, "rev-parse", "main"), git(self.repo, "rev-parse", "uat"))
        self.assertEqual(numbers, [4])
        self.assertEqual([p["number"] for p in released], [3])

    def test_commit_trailer_covers_only_that_commit(self):
        part = self.pr("develop", "feature/part", 5, [{"q1": "1"}, {"q2": "1"}])
        git(self.repo, "checkout", "-q", "uat")
        git(self.repo, "cherry-pick", "-x", part[0])
        self.promote("uat", "main", 52)
        target = git(self.repo, "rev-parse", "main")
        self.promote("develop", "uat", 53)
        numbers, released = self.split(target, git(self.repo, "rev-parse", "uat"))
        self.assertEqual((numbers, released), ([5], []))

    def test_section_lists_already_released_and_leaves_them_out_of_tickets(self):
        released = [{"number": 9, "title": "EX-9 old", "url": "u", "keys": ["EX-9"]}]
        sc, tp = scope.section(SectionTest.PRS, [jira_row("EX-1"), jira_row("EX-2")], make_cfg("/x"),
                               ["UAT"], None, released)
        self.assertEqual(sc["already_released"], released)
        self.assertEqual([t["key"] for t in sc["tickets"]], ["EX-1", "EX-2"])
        self.assertEqual(tp["ticket_count"], 2)
        sc, _ = scope.section(SectionTest.PRS, [jira_row("EX-1"), jira_row("EX-2")], make_cfg("/x"),
                              ["UAT"], None)
        self.assertEqual(sc["already_released"], [])


class PickedPrsTest(BranchCase):
    """A develop commit cherry-picked onto uat (`-x`) and promoted uat to main is credited to the
    PR that brought it onto develop, and only that PR."""

    def pick_and_split(self, orig):
        self.pr("develop", "feature/later", 7, [{"later": "1"}])  # an unrelated PR merged afterwards
        git(self.repo, "update-ref", "refs/remotes/origin/develop", "develop")
        target = git(self.repo, "rev-parse", "main")
        git(self.repo, "checkout", "-q", "uat")
        git(self.repo, "cherry-pick", "-x", orig)
        return self.split(target, git(self.repo, "rev-parse", "uat"))

    def test_pick_of_a_pr_commit_credits_that_pr(self):
        (orig,) = self.pr("develop", "feature/six", 6, [{"six": "1"}])
        numbers, released = self.pick_and_split(orig)
        self.assertEqual((numbers, released), ([6], []))

    def test_pick_of_a_commit_pushed_straight_to_develop_credits_no_pr(self):
        git(self.repo, "checkout", "-q", "develop")
        orig = commit(self.repo, {"direct": "1"}, "fix: pushed straight")
        numbers, released = self.pick_and_split(orig)
        self.assertEqual((numbers, released), ([], []))

    def test_pick_of_a_squash_merge_credits_only_the_squashed_pr(self):
        git(self.repo, "checkout", "-q", "develop")
        orig = commit(self.repo, {"squash": "1"}, "fix: squashed (#12)")
        numbers, released = self.pick_and_split(orig)
        self.assertEqual((numbers, released), ([12], []))


class JiraTest(unittest.TestCase):
    def write(self, rows):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = os.path.join(d.name, "jira.json")
        with open(p, "w") as f:
            json.dump(rows, f)
        return p

    def test_load_jira_rejects_missing_needed_key(self):
        p = self.write([jira_row("EX-1")])
        with self.assertRaises(scope.JiraFileError) as cm:
            scope.load_jira(p, {"EX-1", "EX-2", "EX-9"})
        self.assertIn("EX-2, EX-9", str(cm.exception))

    def test_load_jira_rejects_row_missing_field(self):
        row = jira_row("EX-1")
        del row["fix_versions"]
        with self.assertRaises(scope.JiraFileError) as cm:
            scope.load_jira(self.write([row]), set())
        self.assertIn("fix_versions", str(cm.exception))

    def test_load_jira_summaries_are_plain_text(self):
        row = jira_row("EX-1")
        row["summary"] = "Sum with &lt;u32&gt; &amp; co \u2014 then\n   more \u2013 end &mdash;\tlast "
        rows = scope.load_jira(self.write([row]), {"EX-1"})
        self.assertEqual(rows[0]["summary"], "Sum with <u32> & co - then more - end - last")

    def test_load_jira_rejects_summary_that_is_not_text(self):
        row = jira_row("EX-1")
        row["summary"] = None
        with self.assertRaises(scope.JiraFileError) as cm:
            scope.load_jira(self.write([row]), {"EX-1"})
        self.assertIn("summary", str(cm.exception))

    def test_load_jira_ok(self):
        self.assertEqual(len(scope.load_jira(self.write([jira_row("EX-1")]), {"EX-1"})), 1)


class SectionTest(unittest.TestCase):
    PRS = [{"number": 1, "title": "t", "url": "u", "keys": ["EX-1", "EX-2"]},
           {"number": 2, "title": "t", "url": "u", "keys": ["EX-1"]}]

    def test_tested_uses_last_target_env_statuses(self):
        rows = [jira_row("EX-1", "QA Approved"), jira_row("EX-2", "done")]
        cfg = make_cfg("/x")
        sc, tp = scope.section(self.PRS, rows, cfg, ["STAGING", "PROD"], None)
        self.assertEqual([t["tested"] for t in sc["tickets"]], [False, True])
        self.assertEqual(sc["tickets"][0]["url"], "https://j.example/browse/EX-1")
        self.assertEqual((tp["tested_count"], tp["ticket_count"], tp["below_required"]), (1, 2, ["EX-1"]))
        sc, tp = scope.section(self.PRS, rows, cfg, ["UAT"], None)
        self.assertEqual([t["tested"] for t in sc["tickets"]], [True, False])

    def test_fix_version_mismatch_lists(self):
        rows = [jira_row("EX-1", fv=["v1"]), jira_row("EX-2", fv=["v0"]),
                jira_row("EX-9", fv=["v1"]), jira_row("EX-8", fv=["v0"])]
        sc, _ = scope.section(self.PRS, rows, make_cfg("/x"), ["UAT"], "v1")
        self.assertEqual(sc["shipped_not_tagged"], ["EX-2"])
        self.assertEqual(sc["tagged_not_shipped"], ["EX-9"])
        sc, _ = scope.section(self.PRS, rows, make_cfg("/x"), ["UAT"], None)
        self.assertEqual((sc["shipped_not_tagged"], sc["tagged_not_shipped"]), ([], []))


class PlatformTest(RepoCase):
    def test_platform_kinds_and_empty_when_untouched(self):
        cfg = make_cfg(self.tmp)
        self.assertEqual(scope.platform(self.repo, cfg, self.base, self.base),
                         {"changes": [], "chart_dependency_changes": []})
        head = commit(self.repo, {"charts/app/templates/d.yaml": "x", ".github/workflows/ci.yml": "x",
                                  "Dockerfile": "x", "docker-compose.yml": "x", "src/main.rs": "x",
                                  "charts/app/Chart.lock": "x"}, "plat")
        kinds = {c["path"]: c["kind"] for c in scope.platform(self.repo, cfg, self.base, head)["changes"]}
        self.assertEqual(kinds, {"charts/app/templates/d.yaml": "chart", ".github/workflows/ci.yml": "workflow",
                                 "Dockerfile": "docker", "docker-compose.yml": "docker",
                                 "charts/app/Chart.lock": "chart"})

    def test_basename_prefix_matches_nested_dockerfile(self):
        head = commit(self.repo, {"services/api/Dockerfile": "x", "services/api/docker-compose.dev.yml": "x",
                                  "services/api/notes.txt": "x"}, "nested")
        got = {c["path"]: c["kind"] for c in scope.platform(self.repo, make_cfg(self.tmp), self.base, head)["changes"]}
        self.assertEqual(got, {"services/api/Dockerfile": "docker", "services/api/docker-compose.dev.yml": "docker"})

    def test_target_only_changes_are_not_part_of_the_promotion(self):
        git(self.repo, "checkout", "-q", "-b", "src")
        src = commit(self.repo, {"Dockerfile": "x"}, "source change")
        git(self.repo, "checkout", "-q", "main")
        tgt = commit(self.repo, {".github/workflows/ci.yml": "x",
                                 "charts/app/Chart.yaml": "name: app\ndependencies:\n  - name: db\n    version: 2.0.0\n"},
                     "target only")
        p = scope.platform(self.repo, make_cfg(self.tmp), tgt, src)
        self.assertEqual([c["path"] for c in p["changes"]], ["Dockerfile"])
        self.assertEqual(p["chart_dependency_changes"], [])

    def test_chart_dependency_version_change(self):
        old = commit(self.repo, {"charts/app/Chart.yaml":
                                 "name: app\ndependencies:\n  - name: db\n    version: 1.0.0\n"
                                 "  - name: same\n    version: 2.0.0\n"}, "c1")
        new = commit(self.repo, {"charts/app/Chart.yaml":
                                 "name: app\ndependencies:\n  - name: db\n    version: 1.1.0\n"
                                 "  - name: same\n    version: 2.0.0\n"}, "c2")
        p = scope.platform(self.repo, make_cfg(self.tmp), old, new)
        self.assertEqual(p["chart_dependency_changes"], [{"name": "db", "before": "1.0.0", "after": "1.1.0"}])
        self.assertEqual(p["changes"][0]["id"], "plat-1")


class CollectTest(RepoCase):
    def setUp(self):
        super().setUp()
        self.target = self.base
        self.feature("feature/EX-1/a", {"a2": "1"}, 1)
        self.source = git(self.repo, "rev-parse", "HEAD")
        self.cfg = make_cfg(self.tmp)
        self.hop = gitutil.resolve_hop(self.cfg, "UAT")
        self.out = gitutil.out_dir(self.cfg, self.hop)
        for target, ctx in (
                (scope, mock.patch.object(scope, "pr_meta", side_effect=meta)),
                (collect.schema, mock.patch.object(collect.schema, "section",
                                                   return_value={"verified": True, "unverified_reason": None,
                                                                 "changes": [], "migrations": []})),
                (config, mock.patch.object(config, "main_checkout", return_value=self.tmp))):
            ctx.start()
            self.addCleanup(ctx.stop)

    def gate(self, passed=True, ci=None, drift="OK"):
        g = {"source_sha": self.source, "target_sha": self.target, "passed": passed, "gates": [
            {"name": "drift", "level": drift, "detail": "main has commits not on uat: fix: hot" if drift != "OK" else ""},
            {"name": "no_open_promotion", "level": "WARNING", "detail": "branch exists"},
            {"name": "ci", "level": "OK", "detail": "", "data": ci or
             {"check_name": "test", "verdict": "passed", "url": "https://ci/1"}}]}
        with open(os.path.join(self.out, "gate.json"), "w") as f:
            json.dump(g, f)

    def jira(self, rows):
        with open(os.path.join(self.out, "jira.json"), "w") as f:
            json.dump(rows, f)

    def test_collect_refuses_without_passed_gate(self):
        with self.assertRaises(collect.Refused):
            collect.build(self.repo, self.cfg, "UAT", None)
        self.gate(passed=False)
        with self.assertRaises(collect.Refused):
            collect.build(self.repo, self.cfg, "UAT", None)

    def test_gate_that_is_not_an_object_is_refused(self):
        with open(os.path.join(self.out, "gate.json"), "w") as f:
            json.dump([], f)
        with self.assertRaises(collect.Refused) as cm:
            collect.build(self.repo, self.cfg, "UAT", None)
        self.assertIn("gate.json", str(cm.exception))

    def test_invalid_regex_in_config_exits_4_naming_the_key(self):
        self.gate()
        self.jira([jira_row("EX-1")])
        bad_read = dict(self.cfg, env=dict(CHART_PATHS, read_patterns=['env::var\\("([']))
        bad_secret = dict(self.cfg, env=dict(CHART_PATHS, secret_pattern="TOKEN|(KEY"))
        bad_key = dict(self.cfg, jira=dict(self.cfg["jira"], key_pattern="EX-[0-9"))
        bad_down = mock.patch.object(collect.schema, "section", side_effect=gitutil.ConfigError(
            "config key schema.down_refuses_pattern is not a valid regex: missing ), unterminated subpattern"))
        for key, cfg, extra in (("env.read_patterns", bad_read, None),
                                ("env.secret_pattern", bad_secret, None),
                                ("jira.key_pattern", bad_key, None),
                                ("schema.down_refuses_pattern", self.cfg, bad_down)):
            err = io.StringIO()
            with mock.patch.object(config, "load", return_value=cfg), \
                    mock.patch.object(gitutil, "toplevel", return_value=self.repo), \
                    extra or contextlib.nullcontext(), \
                    contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(collect.main(["UAT"]), 4, key)
            self.assertIn(key, err.getvalue())
            self.assertNotIn("Traceback", err.getvalue())

    def test_collect_cli_exit_1_without_gate(self):
        with mock.patch.object(config, "load", return_value=self.cfg), \
                mock.patch.object(gitutil, "toplevel", return_value=self.repo), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(collect.main(["UAT"]), 1)

    def test_stale_facts_are_removed_when_collect_stops(self):
        stale = os.path.join(self.out, "facts.json")
        with open(stale, "w") as f:
            f.write('{"hop": {}}\n')
        with mock.patch.object(config, "load", return_value=self.cfg), \
                mock.patch.object(gitutil, "toplevel", return_value=self.repo), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(collect.main(["UAT"]), 1)  # no gate.json
        self.assertFalse(os.path.exists(stale))

    def test_report_gate_with_drift_warning_is_accepted_and_carried(self):
        self.gate(drift="WARNING")
        self.jira([jira_row("EX-1")])
        facts, _ = collect.build(self.repo, self.cfg, "UAT", None)
        self.assertEqual([(g["name"], g["level"]) for g in facts["gates"]],
                         [("drift", "WARNING"), ("no_open_promotion", "WARNING")])
        self.assertIn("fix: hot", facts["gates"][0]["detail"])

    def test_missing_jira_json_names_path_and_shape(self):
        self.gate()
        with self.assertRaises(collect.Refused) as cm:
            collect.build(self.repo, self.cfg, "UAT", None)
        self.assertIn(os.path.join(self.out, "jira.json"), str(cm.exception))
        self.assertIn("fix_versions", str(cm.exception))

    def test_collect_writes_all_top_level_keys(self):
        self.gate()
        self.jira([jira_row("EX-1", qa="https://j/c")])
        with mock.patch.object(config, "load", return_value=self.cfg), \
                mock.patch.object(gitutil, "toplevel", return_value=self.repo), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(collect.main(["UAT", "--fix-version", "v1"]), 0)
        with open(os.path.join(self.out, "facts.json")) as f:
            facts = json.load(f)
        self.assertEqual(sorted(facts), ["configuration", "data_model", "gates", "hop", "platform",
                                         "project", "scope", "testing"])
        self.assertEqual(facts["project"], {"title": "T", "client_name": "C", "logo": None})
        self.assertEqual(facts["hop"]["source_sha"], self.source)
        self.assertEqual(facts["hop"]["target_envs"], ["UAT"])
        self.assertEqual(facts["scope"]["tickets"][0]["qa_comment_url"], "https://j/c")
        self.assertEqual(facts["scope"]["shipped_not_tagged"], ["EX-1"])
        self.assertEqual(facts["testing"], {"ci": {"check_name": "test", "verdict": "passed",
                                                   "url": "https://ci/1"},
                                            "tested_count": 1, "ticket_count": 1, "below_required": []})
        self.assertEqual([g["name"] for g in facts["gates"]], ["no_open_promotion"])
        self.assertIsNone(facts["hop"]["previous_promotion_date"])

    def test_missing_tested_statuses_warns_and_no_tickets_ok_without_jira(self):
        self.cfg["jira"]["tested_statuses"] = {}
        self.gate()
        self.jira([jira_row("EX-1")])
        facts, _ = collect.build(self.repo, self.cfg, "UAT", None)
        self.assertIn("tested_statuses_missing", [g["name"] for g in facts["gates"]])
        self.assertFalse(facts["scope"]["tickets"][0]["tested"])

    def test_previous_promotion_date_and_gap(self):
        git(self.repo, "checkout", "-q", "-b", "sync-merge-develop-uat", "main")
        commit(self.repo, {"p": "1"}, "promo")
        git(self.repo, "checkout", "-q", "main")
        merge_pr(self.repo, "sync-merge-develop-uat", 9)
        head = git(self.repo, "rev-parse", "HEAD")
        d = collect.previous_promotion(self.repo, head, gitutil.plumbing_re(self.cfg))
        self.assertRegex(d, r"^\d{4}-\d\d-\d\d$")

    def test_a_back_merge_into_the_target_is_not_the_previous_promotion(self):
        hop = gitutil.resolve_hop(self.cfg, "UAT")
        own = "sync-merge-%s-%s" % (hop.source_branch, hop.target_branch)
        back = "sync-merge-master-%s" % hop.target_branch
        for branch, n, when in ((own, 9, "2026-11-01T12:00:00Z"), (back, 10, "2026-11-10T12:00:00Z")):
            with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": when}):
                git(self.repo, "checkout", "-q", "-b", branch, "main")
                commit(self.repo, {branch: "1"}, "work " + branch)
                git(self.repo, "checkout", "-q", "main")
                merge_pr(self.repo, branch, n)
        head = git(self.repo, "rev-parse", "HEAD")
        plumbing = gitutil.plumbing_re(self.cfg)
        self.assertEqual(collect.previous_promotion(self.repo, head, plumbing, hop), "2026-11-01")

    def test_zero_ticket_keys_without_jira_json_succeeds(self):
        self.gate()
        self.assertFalse(os.path.exists(os.path.join(self.out, "jira.json")))
        git(self.repo, "checkout", "-q", "-b", "nokey", "main")
        self.source = commit(self.repo, {"z": "1"}, "no ticket here")
        self.target = git(self.repo, "rev-parse", "main")
        self.gate()
        facts, _ = collect.build(self.repo, self.cfg, "UAT", None)
        self.assertEqual(facts["scope"]["tickets"], [])
        self.assertEqual(facts["testing"]["ticket_count"], 0)

    def test_gap_days_skips_non_plumbing_merge(self):
        with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": "2026-11-01T12:00:00Z"}):
            git(self.repo, "checkout", "-q", "-b", "sync-merge-develop-uat", "main")
            commit(self.repo, {"p": "1"}, "promo")
            git(self.repo, "checkout", "-q", "main")
            merge_pr(self.repo, "sync-merge-develop-uat", 9)
        with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": "2026-11-10T12:00:00Z"}):
            self.feature("feature/EX-1/later", {"later": "1"}, 1)
        self.target = git(self.repo, "rev-parse", "HEAD")
        self.source = commit(self.repo, {"top": "1"}, "no pr here")
        self.gate()
        facts, _ = collect.build(self.repo, self.cfg, "UAT", None, today=datetime.date(2026, 11, 21))
        self.assertEqual(facts["hop"]["previous_promotion_date"], "2026-11-01")
        self.assertEqual(facts["hop"]["gap_days"], 20)

    def test_already_released_pr_out_of_keys_tickets_and_counts(self):
        git(self.repo, "checkout", "-q", "-b", "feature/EX-2/old", "main")
        old = commit(self.repo, {"old": "1"}, "old work")
        git(self.repo, "checkout", "-q", "main")
        merge_pr(self.repo, "feature/EX-2/old", 2)
        self.source = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "checkout", "-q", "-b", "tgt", self.target)
        git(self.repo, "cherry-pick", old)
        self.target = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "checkout", "-q", "main")
        self.gate()
        self.jira([jira_row("EX-1")])  # no row for EX-2: it is not needed
        self.assertEqual(collect.keys_for(self.repo, self.cfg, "UAT"), ["EX-1"])
        facts, _ = collect.build(self.repo, self.cfg, "UAT", None)
        sc = facts["scope"]
        self.assertEqual(sc["already_released"], [{"number": 2, "title": "No key here",
                                                   "url": "https://gh/pull/2", "keys": ["EX-2"]}])
        self.assertEqual(([p["number"] for p in sc["prs"]], [t["key"] for t in sc["tickets"]]), ([1], ["EX-1"]))
        self.assertEqual((sc["no_ticket_prs"], facts["testing"]["ticket_count"]), ([], 1))

    def test_squash_merged_pr_takes_keys_from_title(self):
        head = commit(self.repo, {"sq": "1"}, "EX-5 squashed thing (#7)")
        out, _ = scope.prs(self.repo, make_cfg(self.tmp), self.source, head,
                           lambda n: {"title": "EX-5 squashed thing", "url": "https://gh/pull/%d" % n})
        self.assertEqual([(p["number"], p["keys"]) for p in out], [(7, ["EX-5"])])

    def test_duplicate_ids_refused(self):
        facts = {"data_model": {"changes": [{"id": "x"}]}, "configuration": {"changed": [{"id": "x"}],
                 "gaps": [], "confirm": []}, "scope": {"tickets": []}, "platform": {"changes": []}}
        with self.assertRaises(collect.Refused):
            collect.check_unique_ids(facts)


class MergeBaseTest(RepoCase):
    """With drift, schema and configuration compare from the merge base, not the target tip."""

    @staticmethod
    def values(**env):
        return "chart:\n  env:\n" + "".join('    %s: "%s"\n' % kv for kv in env.items())

    @staticmethod
    def fake_build(repo, sha, cfg, label):
        """One table whose columns are the migration files present at sha (real git, no Postgres)."""
        names = git(repo, "ls-tree", "--name-only", sha, "migrations/").split()
        cols = {os.path.basename(n).split(".")[0]: {"type": "text", "nullable": True, "default": None}
                for n in names}
        return {"tables": {"t": {"columns": cols}}, "views": {}, "checks": {}, "enums": {}}

    def setUp(self):
        super().setUp()
        self.merge_base = commit(self.repo, {"values.yaml": self.values(A="1"), "migrations/m1_a.sql": "x"}, "base")
        git(self.repo, "branch", "src")
        self.target = commit(self.repo, {"values.yaml": self.values(A="1", HOT="1"),
                                         "migrations/m9_hot.sql": "x"}, "fix: hot on the target")
        git(self.repo, "checkout", "-q", "src")
        git(self.repo, "checkout", "-q", "-b", "feature/EX-1/a")
        commit(self.repo, {"migrations/m2_feat.sql": "x"}, "work")
        git(self.repo, "checkout", "-q", "src")
        self.source = merge_pr(self.repo, "feature/EX-1/a", 1)
        envs = [dict(e, values_files=["values.yaml"]) for e in ENVS]
        self.cfg = make_cfg(self.tmp, envs=envs, schema={
            "migrate_cmd": "true", "postgres_url": "postgres://u:p@localhost/postgres", "migrations_path": "migrations"})
        out = gitutil.out_dir(self.cfg, gitutil.resolve_hop(self.cfg, "UAT"))
        with open(os.path.join(out, "gate.json"), "w") as f:
            json.dump({"source_sha": self.source, "target_sha": self.target, "passed": True, "gates": []}, f)
        with open(os.path.join(out, "jira.json"), "w") as f:
            json.dump([jira_row("EX-1")], f)
        for ctx in (mock.patch.object(scope, "pr_meta", side_effect=meta),
                    mock.patch.object(collect.schema, "build_snapshot", side_effect=self.fake_build),
                    mock.patch.object(config, "main_checkout", return_value=self.tmp)):
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_target_only_migration_and_variable_are_not_reported_as_removed(self):
        facts, _ = collect.build(self.repo, self.cfg, "UAT", None)
        dm = facts["data_model"]
        self.assertTrue(dm["verified"])
        self.assertEqual([(c["level"], c["kind"], c["table"], c["column"]) for c in dm["changes"]],
                         [("OK", "column_added", "t", "m2_feat")])
        self.assertEqual([m["name"] for m in dm["migrations"]], ["m2_feat.sql"])
        cfg = facts["configuration"]
        self.assertEqual((cfg["changed"], cfg["gaps"], cfg["unreadable"]), ([], [], []))
        self.assertEqual(facts["hop"]["base_sha"], self.merge_base)
        self.assertEqual((facts["hop"]["source_sha"], facts["hop"]["target_sha"]), (self.source, self.target))

    def test_missing_yaml_reader_exits_1_with_the_install_hint(self):
        err = io.StringIO()
        with mock.patch.object(config, "load", return_value=self.cfg), \
                mock.patch.object(gitutil, "toplevel", return_value=self.repo), \
                mock.patch.dict(sys.modules, {"yaml": None}), \
                mock.patch.object(yaml_json.shutil, "which", return_value=None), \
                contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(collect.main(["UAT"]), 1)
        self.assertIn("need PyYAML, yq or ruby to read YAML", err.getvalue())
        self.assertIn("pip3 install pyyaml", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())

    def test_without_drift_the_merge_base_is_the_target(self):
        git(self.repo, "checkout", "-q", "main")
        git(self.repo, "reset", "-q", "--hard", self.merge_base)
        self.target = self.merge_base
        out = gitutil.out_dir(self.cfg, gitutil.resolve_hop(self.cfg, "UAT"))
        with open(os.path.join(out, "gate.json"), "w") as f:
            json.dump({"source_sha": self.source, "target_sha": self.target, "passed": True, "gates": []}, f)
        facts, _ = collect.build(self.repo, self.cfg, "UAT", None)
        self.assertEqual(facts["hop"]["base_sha"], self.target)


if __name__ == "__main__":
    unittest.main()

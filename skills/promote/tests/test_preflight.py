import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from unittest import mock

import helpers
from helpers import commit, git, make_repo

import gitutil
import preflight

ENVS = [
    {"name": "TEST", "branch": "develop"},
    {"name": "UAT", "branch": "uat"},
    {"name": "STAGING", "branch": "master"},
    {"name": "PROD", "branch": "master"},
]
PLUMB = gitutil.plumbing_re({"envs": ENVS})


def cfg(tmp):
    return {"envs": ENVS, "ci": {"check_name": "test"}, "out_dir": os.path.join(tmp, "out")}


class HopTest(unittest.TestCase):
    def test_resolve_hop_shared_branch(self):
        hop = gitutil.resolve_hop({"envs": ENVS}, "prod")
        self.assertEqual((hop.source_env, hop.target_envs, hop.source_branch, hop.target_branch),
                         ("UAT", ["STAGING", "PROD"], "uat", "master"))

    def test_resolve_hop_unknown_env_exits_2(self):
        with self.assertRaises(SystemExit) as cm, contextlib.redirect_stderr(io.StringIO()):
            gitutil.resolve_hop({"envs": ENVS}, "NOPE")
        self.assertEqual(cm.exception.code, 2)

    def test_lowest_env_has_no_source_exits_2(self):
        with self.assertRaises(SystemExit) as cm, contextlib.redirect_stderr(io.StringIO()):
            gitutil.resolve_hop({"envs": ENVS}, "TEST")
        self.assertEqual(cm.exception.code, 2)

    def test_default_plumbing(self):
        self.assertTrue(PLUMB.search("sync-merge-develop-uat"))
        self.assertTrue(PLUMB.search("promote/x"))
        self.assertTrue(PLUMB.search("uat-master-sync"))
        self.assertFalse(PLUMB.search("feature/SG-1/x"))
        self.assertEqual(gitutil.plumbing_re({"plumbing": "^zz"}).pattern, "^zz")


class DriftTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = d.name
        self.repo = make_repo(self.tmp)
        commit(self.repo, {"a": "1"}, "init")
        git(self.repo, "branch", "src")
        git(self.repo, "branch", "tgt")

    def sha(self, b):
        return git(self.repo, "rev-parse", b)

    def test_drift_empty_after_promotion_merge(self):
        git(self.repo, "checkout", "-q", "src")
        commit(self.repo, {"b": "2"}, "feat: b")
        git(self.repo, "checkout", "-q", "tgt")
        git(self.repo, "merge", "--no-ff", "-q", "-m", "Merge pull request #1 from o/sync-merge-src-tgt", "src")
        self.assertEqual(gitutil.drift(self.repo, self.sha("src"), self.sha("tgt"), PLUMB), [])

    def test_drift_lists_hotfix(self):
        git(self.repo, "checkout", "-q", "tgt")
        commit(self.repo, {"h": "x"}, "fix: hot")
        self.assertEqual(gitutil.drift(self.repo, self.sha("src"), self.sha("tgt"), PLUMB), ["fix: hot"])

    def test_drift_ignores_cherry_pick_of_source_commit(self):
        git(self.repo, "checkout", "-q", "src")
        c = commit(self.repo, {"b": "2"}, "feat: b")
        git(self.repo, "checkout", "-q", "tgt")
        git(self.repo, "cherry-pick", c)
        self.assertEqual(gitutil.drift(self.repo, self.sha("src"), self.sha("tgt"), PLUMB), [])

    def test_merged_prs_lists_each_pr_number_once(self):
        base = self.sha("src")
        git(self.repo, "checkout", "-q", "-b", "feature/seven", "src")
        commit(self.repo, {"seven": "1"}, "work on seven")
        git(self.repo, "checkout", "-q", "src")
        helpers.merge_pr(self.repo, "feature/seven", 7)
        picked = commit(self.repo, {"seven-fix": "1"}, "EX-7 follow up (#7)")  # the same number again
        squashed = commit(self.repo, {"eight": "1"}, "EX-8 thing (#8)")
        again = commit(self.repo, {"eight-b": "1"}, "EX-8 thing (#8)")
        got = gitutil.merged_prs(self.repo, base, self.sha("src"), PLUMB)
        self.assertEqual([p["number"] for p in got], [8, 7])
        by = {p["number"]: p for p in got}
        self.assertEqual(sorted(by[8]["commits"]), sorted([squashed, again]))
        self.assertIn(picked, by[7]["commits"])
        self.assertEqual(by[7]["sha"], picked)

    def test_merged_prs_skips_plumbing(self):
        base = self.sha("src")
        for name, n in (("feature/x", 5), ("sync-merge-a-b", 6)):
            git(self.repo, "checkout", "-q", "-b", name, "src")
            commit(self.repo, {name: "1"}, "work " + name)
            git(self.repo, "checkout", "-q", "src")
            helpers.merge_pr(self.repo, name, n)
        got = gitutil.merged_prs(self.repo, base, self.sha("src"), PLUMB)
        self.assertEqual([(p["number"], p["branch"]) for p in got], [(5, "feature/x")])


class GatesTest(unittest.TestCase):
    """Real git against a local bare origin; gh is always patched."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = d.name
        self.repo = make_repo(self.tmp)
        commit(self.repo, {"a": "1"}, "init")
        self.origin = os.path.join(self.tmp, "origin.git")
        subprocess.run(["git", "init", "-q", "--bare", self.origin], check=True)
        git(self.repo, "remote", "add", "origin", self.origin)
        for b in ("develop", "uat", "master"):
            git(self.repo, "branch", b)
        git(self.repo, "push", "-q", "origin", "develop", "uat", "master")
        self.prs = []
        self.closed_prs = []
        self.gh_pr_error = False
        self.runs = [{"name": "test", "status": "completed", "conclusion": "success"}]
        p = [mock.patch.object(preflight, "gh_json", side_effect=self.fake_gh),
             mock.patch.object(preflight, "gh_authenticated", return_value=True)]
        for x in p:
            x.start()
            self.addCleanup(x.stop)

    def fake_gh(self, args):
        if args[0] == "pr":
            if self.gh_pr_error:
                raise gitutil.GhError("gh failed")
            state = args[args.index("--state") + 1]
            return self.prs if state == "open" else self.prs + self.closed_prs
        return {"check_runs": self.runs}

    def push_feature(self, branch="develop"):
        git(self.repo, "checkout", "-q", branch)
        commit(self.repo, {"f": branch}, "feat: f")
        git(self.repo, "push", "-q", "origin", branch)
        git(self.repo, "checkout", "-q", "master")

    def gates(self, target="UAT", mode="promote"):
        return preflight.run_gates(cfg(self.tmp), self.repo, target, mode)

    def level(self, result, name):
        return next(g["level"] for g in result["gates"] if g["name"] == name)

    def test_nothing_to_promote_is_fail(self):
        r = self.gates()
        self.assertEqual(self.level(r, "something_to_promote"), "FAIL")
        self.assertFalse(r["passed"])

    def test_nothing_to_promote_after_a_full_cycle_and_back_merge_is_fail(self):
        # feature into develop, develop to uat, uat to master, then master back into develop:
        # develop holds two merge commits uat lacks and no change of its own.
        self.push_feature()
        for into, frm in (("uat", "develop"), ("master", "uat"), ("develop", "master")):
            git(self.repo, "checkout", "-q", into)
            git(self.repo, "merge", "-q", "--no-ff", "-m", "Merge %s into %s" % (frm, into), frm)
        git(self.repo, "push", "-q", "origin", "develop", "uat", "master")
        git(self.repo, "checkout", "-q", "master")
        self.assertNotEqual(git(self.repo, "rev-list", "--count", "origin/uat..origin/develop"), "0")
        r = self.gates()
        self.assertEqual(self.level(r, "something_to_promote"), "FAIL")
        self.assertFalse(r["passed"])

    def test_nothing_to_promote_after_a_full_patch_is_fail(self):
        # One feature commit on develop, cherry-picked onto uat: develop has a commit uat lacks
        # by SHA, and nothing uat lacks by content.
        self.push_feature()
        git(self.repo, "checkout", "-q", "uat")
        git(self.repo, "cherry-pick", "-x", "develop")
        git(self.repo, "push", "-q", "origin", "uat")
        git(self.repo, "checkout", "-q", "master")
        self.assertEqual(git(self.repo, "rev-list", "--count", "--no-merges", "origin/uat..origin/develop"), "1")
        r = self.gates()
        self.assertEqual(self.level(r, "something_to_promote"), "FAIL")
        self.assertFalse(r["passed"])

    def test_source_change_after_a_partial_patch_is_ok(self):
        self.push_feature()
        git(self.repo, "checkout", "-q", "uat")
        git(self.repo, "cherry-pick", "-x", "develop")
        git(self.repo, "push", "-q", "origin", "uat")
        git(self.repo, "checkout", "-q", "develop")
        commit(self.repo, {"g": "1"}, "feat: g")
        git(self.repo, "push", "-q", "origin", "develop")
        git(self.repo, "checkout", "-q", "master")
        self.assertEqual(self.level(self.gates(), "something_to_promote"), "OK")

    def test_merge_conflict_counts_as_something_to_promote(self):
        for branch, text in (("uat", "target"), ("develop", "source")):
            git(self.repo, "checkout", "-q", branch)
            commit(self.repo, {"a": text}, "feat: a on " + branch)
            git(self.repo, "push", "-q", "origin", branch)
        git(self.repo, "checkout", "-q", "master")
        self.assertEqual(self.level(self.gates(mode="report"), "something_to_promote"), "OK")

    def test_all_ok_when_something_to_promote(self):
        self.push_feature()
        r = self.gates()
        self.assertEqual([g["name"] for g in r["gates"]],
                         ["clean_tree", "gh_auth", "fetch", "something_to_promote", "drift", "ci",
                          "no_open_promotion"])
        self.assertTrue(r["passed"], r["gates"])
        self.assertEqual(r["for"], "promote")
        self.assertEqual(r["source_sha"], git(self.repo, "rev-parse", "origin/develop"))

    def test_dirty_tree_is_fail(self):
        self.push_feature()
        with open(os.path.join(self.repo, "a"), "w") as f:
            f.write("changed")
        self.assertEqual(self.level(self.gates(), "clean_tree"), "FAIL")

    def test_drift_fail_says_back_merge_first(self):
        self.push_feature()
        git(self.repo, "checkout", "-q", "uat")
        commit(self.repo, {"h": "x"}, "fix: hot")
        git(self.repo, "push", "-q", "origin", "uat")
        git(self.repo, "checkout", "-q", "master")
        r = self.gates()
        g = next(g for g in r["gates"] if g["name"] == "drift")
        self.assertEqual(g["level"], "FAIL")
        self.assertIn("fix: hot", g["detail"])
        self.assertTrue(g["detail"].endswith("Back-merge first: sync-merge-uat-develop"))

    def test_drift_is_warning_for_a_report_and_fail_for_a_promotion(self):
        self.push_feature()
        git(self.repo, "checkout", "-q", "uat")
        commit(self.repo, {"h": "x"}, "fix: hot")
        git(self.repo, "push", "-q", "origin", "uat")
        git(self.repo, "checkout", "-q", "master")
        r = self.gates(mode="report")
        g = next(g for g in r["gates"] if g["name"] == "drift")
        self.assertEqual(g["level"], "WARNING")
        self.assertIn("fix: hot", g["detail"])
        self.assertTrue(g["detail"].endswith("Back-merge first: sync-merge-uat-develop"))
        self.assertTrue(r["passed"], r["gates"])
        self.assertEqual(self.level(self.gates(), "drift"), "FAIL")

    def test_ci_success_ok(self):
        self.push_feature()
        self.assertEqual(self.level(self.gates(), "ci"), "OK")

    def test_ci_running_fail(self):
        self.push_feature()
        self.runs = [{"name": "test", "status": "in_progress", "conclusion": None}]
        self.assertEqual(self.level(self.gates(), "ci"), "FAIL")

    def test_ci_failure_fail_and_other_checks_ignored(self):
        self.push_feature()
        self.runs = [{"name": "lint", "status": "completed", "conclusion": "success"},
                     {"name": "test", "status": "completed", "conclusion": "failure"}]
        self.assertEqual(self.level(self.gates(), "ci"), "FAIL")

    def test_ci_absent_warning(self):
        self.push_feature()
        self.runs = []
        g = next(g for g in self.gates()["gates"] if g["name"] == "ci")
        self.assertEqual(g["level"], "WARNING")
        self.assertIn("no verdict for this commit", g["detail"])

    def test_open_pr_fail_for_promote_warning_for_report(self):
        self.push_feature()
        self.prs = [{"number": 9, "url": "u"}]
        self.assertEqual(self.level(self.gates(), "no_open_promotion"), "FAIL")
        r = self.gates(mode="report")
        self.assertEqual(self.level(r, "no_open_promotion"), "WARNING")
        self.assertEqual(r["for"], "report")

    def test_report_takes_the_promotion_branch_tip_only_with_an_open_pr(self):
        self.push_feature()
        git(self.repo, "checkout", "-q", "-b", "sync-merge-develop-uat", "origin/develop")
        commit(self.repo, {"extra": "1"}, "chore: snapshot")
        git(self.repo, "push", "-q", "origin", "sync-merge-develop-uat")
        tip = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "checkout", "-q", "master")
        git(self.repo, "branch", "-q", "-D", "sync-merge-develop-uat")
        git(self.repo, "update-ref", "-d", "refs/remotes/origin/sync-merge-develop-uat")
        develop = git(self.repo, "rev-parse", "origin/develop")
        self.closed_prs = [{"number": 8, "url": "u"}]  # merged and never deleted: not this promotion
        r = self.gates(mode="report")
        self.assertEqual((r["source_sha"], self.level(r, "no_open_promotion")), (develop, "WARNING"))
        self.prs = [{"number": 9, "url": "u"}]
        self.assertEqual(self.gates(mode="report")["source_sha"], tip)
        self.assertEqual(self.level(self.gates(), "no_open_promotion"), "FAIL")

    def push_sync_at_source(self):
        git(self.repo, "push", "-q", "origin", "origin/develop:refs/heads/sync-merge-develop-uat")

    def test_pushed_branch_at_gated_sha_without_pr_is_warning_for_promote(self):
        self.push_feature()
        self.push_sync_at_source()
        r = self.gates()
        g = next(g for g in r["gates"] if g["name"] == "no_open_promotion")
        self.assertEqual((g["level"], g["detail"]),
                         ("WARNING", "promotion branch already pushed, PR not opened"))
        self.assertTrue(r["passed"], r["gates"])
        self.assertEqual(r["source_sha"], git(self.repo, "rev-parse", "origin/develop"))

    def test_pushed_branch_with_closed_pr_stays_fail(self):
        self.push_feature()
        self.push_sync_at_source()
        self.closed_prs = [{"number": 7, "url": "u"}]
        self.assertEqual(self.level(self.gates(), "no_open_promotion"), "FAIL")

    def test_pushed_branch_with_open_pr_stays_fail(self):
        self.push_feature()
        self.push_sync_at_source()
        self.prs = [{"number": 9, "url": "u"}]
        self.assertEqual(self.level(self.gates(), "no_open_promotion"), "FAIL")

    def test_pushed_branch_stays_fail_when_gh_cannot_list_prs(self):
        self.push_feature()
        self.push_sync_at_source()
        self.gh_pr_error = True
        self.assertEqual(self.level(self.gates(), "no_open_promotion"), "FAIL")

    def test_sync_branch_lookup_matches_exact_ref_only(self):
        self.push_feature()
        tip = git(self.repo, "rev-parse", "origin/develop")
        git(self.repo, "push", "-q", "origin", "origin/develop:refs/heads/old/sync-merge-develop-uat")
        r = self.gates(mode="report")
        self.assertEqual(r["source_sha"], tip)
        self.assertEqual(self.level(r, "no_open_promotion"), "OK")

    def test_stale_gate_is_removed_when_a_run_stops_before_writing_one(self):
        c = cfg(self.tmp)
        stale = os.path.join(gitutil.out_dir(c, gitutil.resolve_hop(c, "UAT")), "gate.json")
        with open(stale, "w") as f:
            f.write('{"passed": true, "for": "promote"}\n')
        with mock.patch.object(preflight.config, "load", return_value=c), \
                mock.patch.object(gitutil, "toplevel", return_value=self.repo), \
                mock.patch.object(preflight, "run_gates", side_effect=gitutil.GitError("git status failed")), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(preflight.main(["UAT"]), 1)
        self.assertFalse(os.path.exists(stale))

    def test_invalid_plumbing_regex_exits_4_naming_the_key(self):
        c = dict(cfg(self.tmp), plumbing="^(sync")
        err = io.StringIO()
        with mock.patch.object(preflight.config, "load", return_value=c), \
                mock.patch.object(gitutil, "toplevel", return_value=self.repo), \
                contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(preflight.main(["UAT"]), 4)
        self.assertIn("config key plumbing is not a valid regex", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())

    def test_fetch_failure_is_fail(self):
        self.push_feature()
        git(self.repo, "remote", "set-url", "origin", os.path.join(self.tmp, "missing.git"))
        r = self.gates()
        self.assertEqual(self.level(r, "fetch"), "FAIL")
        self.assertFalse(r["passed"])


if __name__ == "__main__":
    unittest.main()

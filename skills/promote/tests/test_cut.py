import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

import helpers  # noqa: F401
from helpers import commit, git, make_repo

import config
import cut
import gitutil

ENVS = [{"name": "TEST", "branch": "develop"}, {"name": "UAT", "branch": "uat"},
        {"name": "PROD", "branch": "master"}]
URL = "https://github.example/o/r/pull/9"


def facts_for(source_sha, target_sha):
    return {
        "project": {"title": "T", "client_name": "C", "logo": None},
        "hop": {"source_env": "UAT", "target_envs": ["PROD"], "source_branch": "uat",
                "target_branch": "master", "source_sha": source_sha, "target_sha": target_sha,
                "date": "2026-11-21", "previous_promotion_date": None, "gap_days": None},
        "gates": [],
        "data_model": {"verified": True, "unverified_reason": None, "migrations": [], "changes": [
            {"id": "dm-1", "level": "CRITICAL", "kind": "column_removed", "table": "users",
             "column": "email", "before": "text", "after": "", "action": "Update the warehouse model"}]},
        "configuration": {"changed": [], "gaps": [], "read_never_set": [], "set_never_read": [],
                          "confirm": [], "intentional": [], "unreadable": []},
        "scope": {"prs": [], "tickets": [{"id": "EX-1", "key": "EX-1", "url": "https://j/browse/EX-1",
                                          "summary": "s", "status": "Done", "tested": True,
                                          "qa_comment_url": None}],
                  "shipped_not_tagged": [], "tagged_not_shipped": [], "no_ticket_prs": []},
        "platform": {"changes": [], "chart_dependency_changes": []},
        "testing": {"ci": {"check_name": "test", "verdict": "passed", "url": ""},
                    "tested_count": 1, "ticket_count": 1, "below_required": []},
    }


class CutCase(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = d.name
        self.repo = make_repo(self.tmp)
        git(self.repo, "branch", "-m", "master")
        self.target = commit(self.repo, {"a": "1"}, "init")
        git(self.repo, "checkout", "-q", "-b", "uat")
        self.source = commit(self.repo, {"b": "1"}, "feature")
        self.origin = os.path.join(self.tmp, "origin.git")
        git(self.tmp, "init", "-q", "--bare", self.origin)
        git(self.repo, "remote", "add", "origin", self.origin)
        git(self.repo, "push", "-q", "origin", "master", "uat")
        git(self.repo, "fetch", "-q", "origin")
        self.cfg = {"title": "T", "envs": ENVS, "out_dir": os.path.join(self.tmp, "out")}
        self.hop = gitutil.resolve_hop(self.cfg, "PROD")
        self.out = gitutil.out_dir(self.cfg, self.hop)
        self.write("gate.json", {"source_sha": self.source, "target_sha": self.target, "passed": True,
                                 "for": "promote", "gates": [], "hop": {}})
        self.write("facts.json", facts_for(self.source, self.target))
        self.write("copy.json", {"summary": "One ticket ships.",
                                 "lines": {"EX-1": "Adds the thing."}})
        self.bodies = []

        def fake_gh(args):
            with open(args[args.index("--body-file") + 1], encoding="utf-8") as f:
                self.bodies.append(f.read())
            return URL + "\n"

        self.gh = mock.patch.object(cut, "run_gh", side_effect=fake_gh)
        self.run_gh = self.gh.start()
        self.addCleanup(self.gh.stop)

    def write(self, name, data):
        with open(os.path.join(self.out, name), "w") as f:
            json.dump(data, f)

    def cut(self, **kw):
        return cut.run(self.repo, self.cfg, "PROD", out=lambda s: None, **kw)

    def origin_tip(self, branch):
        r = subprocess.run(["git", "rev-parse", "--verify", "--quiet", "refs/heads/" + branch],
                           cwd=self.origin, text=True, capture_output=True)
        return r.stdout.strip()


class RefusalTest(CutCase):
    def refused(self, text):
        with self.assertRaises(cut.Refused) as cm:
            self.cut()
        self.assertIn(text, str(cm.exception))
        self.run_gh.assert_not_called()

    def test_refuses_without_gate(self):
        os.remove(os.path.join(self.out, "gate.json"))
        self.refused("gate.json")
        self.assertEqual(self.origin_tip("sync-merge-uat-master"), "")

    def test_refuses_failed_gate(self):
        self.write("gate.json", {"source_sha": self.source, "passed": False, "for": "promote"})
        self.refused("did not pass")

    def test_refuses_report_gate(self):
        self.write("gate.json", {"source_sha": self.source, "passed": True, "for": "report"})
        self.refused("not for a promotion")

    def test_refuses_when_source_moved(self):
        git(self.repo, "checkout", "-q", "uat")
        commit(self.repo, {"c": "1"}, "later")
        git(self.repo, "push", "-q", "origin", "uat")
        self.refused("Source moved since the gate. Run /promote again.")

    def test_refuses_when_target_moved(self):
        git(self.repo, "checkout", "-q", "master")
        commit(self.repo, {"h": "1"}, "hotfix on the target")
        git(self.repo, "push", "-q", "origin", "master")
        self.refused("Target moved since the gate. Run /promote again.")
        self.assertEqual(self.origin_tip("sync-merge-uat-master"), "")

    def test_refuses_when_facts_target_differs_from_the_gate(self):
        self.write("facts.json", facts_for(self.source, "0" * 40))
        self.refused("facts.json was collected against target 00000000, the gate approved %s" % self.target[:8])

    def test_refuses_when_facts_sha_differs(self):
        self.write("facts.json", facts_for("0" * 40, self.target))
        self.refused("collected at")

    def test_refuses_invalid_copy(self):
        self.write("copy.json", {"summary": "Ships. And more.", "lines": {}})
        self.refused("copy.json is invalid")

    def test_refuses_existing_remote_branch(self):
        git(self.repo, "push", "-q", "origin", "%s:refs/heads/sync-merge-uat-master" % self.target)
        self.refused("sync-merge-uat-master")
        self.assertEqual(self.origin_tip("sync-merge-uat-master"), self.target)

    def test_refuses_branch_at_gated_sha_that_already_has_a_pr(self):
        git(self.repo, "push", "-q", "origin", "%s:refs/heads/sync-merge-uat-master" % self.source)
        with mock.patch.object(gitutil, "gh_json", return_value=[{"number": 3, "url": "u"}]):
            self.refused("with a pull request")


    def test_malformed_files_are_refusals_naming_the_file(self):
        self.write("gate.json", {"passed": True, "for": "promote"})
        self.refused("gate.json is malformed")
        self.write("gate.json", {"source_sha": self.source, "passed": True, "for": "promote"})
        self.refused("gate.json is malformed")
        self.write("gate.json", {"source_sha": self.source, "target_sha": self.target, "passed": True,
                                 "for": "promote"})
        self.write("facts.json", {"hop": {}})
        self.refused("facts.json or copy.json is malformed")
        with open(os.path.join(self.out, "facts.json"), "w") as f:
            f.write("not json")
        self.refused("facts.json")

    def test_gate_that_is_not_an_object_is_a_refusal_naming_the_file(self):
        self.write("gate.json", ["not", "an", "object"])
        self.refused(os.path.join(self.out, "gate.json") + " is malformed")

    def test_main_malformed_facts_exits_1(self):
        self.write("facts.json", {"project": {}})
        with mock.patch.object(config, "load", return_value=self.cfg), \
                mock.patch.object(gitutil, "toplevel", return_value=self.repo), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cut.main(["PROD"]), 1)

    def test_refuses_branch_at_other_sha(self):
        git(self.repo, "push", "-q", "origin", "%s:refs/heads/sync-merge-uat-master" % self.target)
        self.refused("different commit")


class PushTest(CutCase):
    def test_pushes_gated_sha_to_sync_merge_branch(self):
        self.assertEqual(self.cut(), URL)
        self.assertEqual(self.origin_tip("sync-merge-uat-master"), self.source)
        self.assertEqual(git(self.repo, "rev-parse", "--abbrev-ref", "HEAD"), "uat")
        args = self.run_gh.call_args[0][0]
        self.assertEqual(args[:2], ["pr", "create"])
        self.assertIn("--repo", args)
        self.assertEqual(args[args.index("--repo") + 1], gitutil.slug(self.repo))
        self.assertEqual(args[args.index("--base") + 1], "master")
        self.assertEqual(args[args.index("--head") + 1], "sync-merge-uat-master")
        self.assertEqual(args[args.index("--title") + 1], "chore: promote uat to master (2026-11-21)")
        for flag in ("--draft", "--reviewer", "--label"):
            self.assertNotIn(flag, args)

    def test_body_file_passed_to_gh_is_pr_body(self):
        self.cut()
        facts = facts_for(self.source, self.target)
        copy = {"summary": "One ticket ships.", "lines": {"EX-1": "Adds the thing."}}
        self.assertEqual(self.bodies, [cut.pr_body(facts, copy)])

    def test_gh_failure_after_push_names_branch_and_keeps_it(self):
        self.run_gh.side_effect = cut.Refused("gh pr create failed: boom\nmore")
        with self.assertRaises(cut.Refused) as cm:
            self.cut()
        msg = str(cm.exception)
        self.assertEqual("sync-merge-uat-master was pushed but the PR could not be opened: "
                         "gh pr create failed: boom. Run the promotion again to retry, or open the PR by hand.", msg)
        self.assertNotIn("delete", msg)
        self.assertNotIn("more", msg)
        self.assertEqual(self.origin_tip("sync-merge-uat-master"), self.source)

    def test_resume_opens_pr_for_branch_at_gated_sha_without_pushing(self):
        git(self.repo, "push", "-q", "origin", "%s:refs/heads/sync-merge-uat-master" % self.source)
        with mock.patch.object(gitutil, "gh_json", return_value=[]), \
                mock.patch.object(gitutil, "git", wraps=gitutil.git) as g:
            self.assertEqual(self.cut(), URL)
        self.assertFalse(any(c.args[1] == "push" for c in g.call_args_list))
        self.run_gh.assert_called_once()

    def test_dry_run_pushes_nothing(self):
        printed = []
        cut.run(self.repo, self.cfg, "PROD", dry_run=True, out=printed.append)
        self.assertEqual(self.origin_tip("sync-merge-uat-master"), "")
        self.run_gh.assert_not_called()
        self.assertIn("git push origin %s:refs/heads/sync-merge-uat-master" % self.source, printed[0])
        self.assertIn("gh pr create", printed[1])

    def test_dry_run_on_resume_prints_no_push(self):
        git(self.repo, "push", "-q", "origin", "%s:refs/heads/sync-merge-uat-master" % self.source)
        printed = []
        with mock.patch.object(gitutil, "gh_json", return_value=[]):
            cut.run(self.repo, self.cfg, "PROD", dry_run=True, out=printed.append)
        self.assertFalse([p for p in printed if "git push" in p], printed)
        self.assertIn("sync-merge-uat-master is already on origin at the gated commit", printed[0])
        self.assertIn("gh pr create", printed[-1])
        self.run_gh.assert_not_called()

    def test_main_exit_codes(self):
        with mock.patch.object(config, "load", return_value=self.cfg), \
                mock.patch.object(gitutil, "toplevel", return_value=self.repo), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cut.main([]), 2)
            self.assertEqual(cut.main(["PROD", "--dry-run"]), 0)
            os.remove(os.path.join(self.out, "gate.json"))
            self.assertEqual(cut.main(["PROD"]), 1)


class BodyTest(CutCase):
    def test_pr_body_has_critical_list_and_no_attribution(self):
        facts = facts_for(self.source, self.target)
        body = cut.pr_body(facts, {"summary": "One ticket ships.", "lines": {"EX-1": "Adds the thing."}})
        self.assertTrue(body.startswith("One ticket ships.\n"))
        self.assertIn("**Critical for data team**\n\n- `users.email`: column removed. "
                      "Update the warehouse model\n", body)
        self.assertIn("- [EX-1](https://j/browse/EX-1): Adds the thing.", body)
        self.assertTrue(body.rstrip().endswith("Adds the thing."))
        self.assertNotRegex(body, r"[0-9a-f]{7,40}")
        for word in ("Claude", "Generated", "Co-Authored", "AI "):
            self.assertNotIn(word, body)
        self.assertNotIn("\u2014", body)
        self.assertNotIn("\u2013", body)

    def test_summary_table_is_padded_to_column_width(self):
        body = cut.pr_body(facts_for(self.source, self.target),
                           {"summary": "S.", "lines": {"EX-1": "L."}})
        table = [ln for ln in body.splitlines() if ln.startswith("|")]
        self.assertEqual(len(table), 7)  # header, divider, five rows
        self.assertEqual(len({len(ln) for ln in table}), 1)
        self.assertRegex(table[1], r"^\| -+ \| -+ \| -+ \|$")
        self.assertIn("| Data model    | CRITICAL | 1 critical", table[2])

    def test_no_critical_section_when_none(self):
        facts = facts_for(self.source, self.target)
        facts["data_model"]["changes"] = []
        body = cut.pr_body(facts, {"summary": "S.", "lines": {"EX-1": "L."}})
        self.assertNotIn("Critical", body)


if __name__ == "__main__":
    unittest.main()

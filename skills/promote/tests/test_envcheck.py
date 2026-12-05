import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

import helpers
from helpers import commit, git, make_repo

import envcheck
import gitutil

ENVS = [
    {"name": "STAGING", "branch": "uat", "values_files": ["values.yaml", "values-staging.yaml"]},
    {"name": "PRODUCTION", "branch": "master", "values_files": ["values.yaml", "values-production.yaml"]},
]
HOP = gitutil.Hop("STAGING", ["PRODUCTION"], "uat", "master")


def cfg(**env):
    return {"envs": ENVS, "env": dict({"example_file": ".env.example", "values_path": "chart.env",
                                   "secrets_path": "chart.envSecrets"}, **env)}


def values(env=None, secrets=None, block=True):
    if not block:
        return "replicas: 2\n"
    out = "chart:\n"
    for key, d in (("env", env), ("envSecrets", secrets)):
        if d is not None:
            out += "  %s:\n" % key + "".join('    %s: "%s"\n' % kv for kv in d.items())
    return out


def files(shared=None, staging=None, prod=None, example="", src='let a = env::var("A");\n',
          staging_secrets=None, prod_secrets=None):
    return {
        "values.yaml": values(shared if shared is not None else {}),
        "values-staging.yaml": values(staging or {}, staging_secrets),
        "values-production.yaml": values(prod or {}, prod_secrets),
        ".env.example": example,
        "src/main.rs": src,
    }


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.repo = make_repo(d.name)

    def run_hop(self, before, after, config=None, **kw):
        t = commit(self.repo, before, "base")
        s = commit(self.repo, after, "head")
        return envcheck.check_hop(self.repo, config or cfg(), HOP, s, t)


class HopTest(Base):
    def test_gap_set_in_staging_missing_in_production(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        r = self.run_hop(base, dict(base, **{"values-staging.yaml": values({"A": "1", "NEW": "x"})}))
        self.assertEqual(r["gaps"], [{"id": "gap-1", "name": "NEW", "set_in": ["STAGING"],
                                      "missing_in": ["PRODUCTION"]}])
        self.assertEqual(r["unreadable"], [])

    def test_gap_for_secret_only_in_source(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        r = self.run_hop(base, dict(base, **{"values-staging.yaml": values(
            {"A": "1"}, {"COOKIE": "<<VAULT>>/values/cookie"})}))
        self.assertEqual([g["name"] for g in r["gaps"]], ["COOKIE"])

    def test_gap_suppressed_by_intentional_difference_and_listed_in_intentional(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        after = dict(base, **{"values-staging.yaml": values({"A": "1", "APP_ENV": "staging"})})
        c = cfg(intentional_differences=[
            {"name": "APP_ENV", "envs": ["PRODUCTION"], "reason": "names the env"},
            {"name": "UNUSED", "envs": ["PRODUCTION"], "reason": "never differs"}])
        r = self.run_hop(base, after, c)
        self.assertEqual(r["gaps"], [])
        self.assertEqual(r["intentional"], [{"name": "APP_ENV", "envs": ["PRODUCTION"],
                                             "reason": "names the env"}])

    def test_intentional_naming_other_env_does_not_suppress(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        after = dict(base, **{"values-staging.yaml": values({"A": "1", "X": "1"})})
        r = self.run_hop(base, after, cfg(intentional_differences=[
            {"name": "X", "envs": ["STAGING"], "reason": "r"}]))
        self.assertEqual([g["name"] for g in r["gaps"]], ["X"])
        self.assertEqual(r["intentional"], [])

    def test_shared_values_files_give_no_gaps(self):
        base = files(shared={"A": "1"}, example="A=1\n")
        r = self.run_hop(base, dict(base, **{"values.yaml": values({"A": "1", "B": "2"})}),
                         config=None)
        self.assertEqual(r["gaps"], [])

    def test_changed_value_reported_per_env(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        after = dict(base, **{"values-staging.yaml": values({"A": "2"}),
                              "values-production.yaml": values({"A": "3"}), ".env.example": "A=9\n"})
        r = self.run_hop(base, after)
        rows = {(c["env"], c["name"]): (c["before"], c["after"]) for c in r["changed"]}
        self.assertEqual(rows[("PRODUCTION", "A")], ("1", "3"))
        self.assertEqual(rows[("example", "A")], ("1", "9"))
        self.assertEqual([c["id"] for c in r["changed"]], ["cfg-1", "cfg-2"])

    def test_changed_compares_each_target_env_not_the_source_env(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        after = dict(base, **{"values-staging.yaml": values({"A": "2"})})
        r = self.run_hop(base, after)
        self.assertEqual(r["changed"], [])

    def test_absent_side_is_empty_string(self):
        base = files(prod={"A": "1"}, example="A=1\n")
        after = dict(base, **{"values-production.yaml": values({"A": "1", "B": "2"})})
        r = self.run_hop(base, after)
        self.assertEqual((r["changed"][0]["before"], r["changed"][0]["after"]), ("", "2"))

    def test_secret_value_hidden(self):
        base = files(prod={"A": "1"}, example="A=1\n")
        after = dict(base, **{"values-production.yaml": values({"A": "1", "API_TOKEN": "s3cret"}),
                              ".env.example": "A=1\nAPI_TOKEN=s3cret\n"})
        r = self.run_hop(base, after)
        self.assertTrue(r["changed"])
        for row in r["changed"]:
            self.assertEqual((row["name"], row["after"], row["secret"]), ("API_TOKEN", "(hidden)", True))
        self.assertNotIn("s3cret", str(r))

    def test_url_credentials_are_redacted_in_facts_and_report(self):
        base = files(staging={"A": "1"}, prod={"A": "1", "REDIS_URL": "redis://:0ld-s3cret@cache:6379"},
                     example="A=1\nDATABASE_URL=postgres://dev:hunter2@localhost/db1\n")
        after = dict(base, **{
            "values-production.yaml": values({"A": "1", "REDIS_URL": "redis://:n3w-s3cret@cache:6379/0"}),
            ".env.example": "A=1\nDATABASE_URL=postgres://dev:hunter2@localhost/db2\n"})
        r = self.run_hop(base, after)
        rows = {(c["env"], c["name"]): (c["before"], c["after"], c["secret"]) for c in r["changed"]}
        self.assertEqual(rows[("PRODUCTION", "REDIS_URL")],
                         ("redis://***@cache:6379", "redis://***@cache:6379/0", False))
        self.assertEqual(rows[("example", "DATABASE_URL")],
                         ("postgres://***@localhost/db1", "postgres://***@localhost/db2", False))
        import render
        fixtures = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
        with open(os.path.join(fixtures, "facts_full.json")) as f:
            facts = json.load(f)
        facts["configuration"] = r
        with open(render.TEMPLATE) as f:
            page = render.build_html(facts, {"summary": "S.", "lines": {}}, f.read())
        for password in ("hunter2", "0ld-s3cret", "n3w-s3cret"):
            self.assertNotIn(password, json.dumps(r))
            self.assertNotIn(password, page)
        self.assertIn("postgres://***@localhost/db2", page.replace("<wbr>", ""))

    def test_credentials_only_change_reads_as_a_hidden_change(self):
        base = files(prod={"A": "1", "DB_URL": "postgres://app:one@db/app"}, example="A=1\n")
        after = dict(base, **{"values-production.yaml": values({"A": "1", "DB_URL": "postgres://app:two@db/app"})})
        r = self.run_hop(base, after)
        self.assertEqual([(c["name"], c["before"], c["after"], c["secret"]) for c in r["changed"]],
                         [("DB_URL", "(hidden)", "(hidden)", True)])

    def test_confirm_where_redacts_url_credentials(self):
        base = files(prod={"A": "1"}, example="A=1\n")
        after = dict(base, **{"values-production.yaml": values(
            {"A": "1"}, {"QUEUE": "amqp://svc:qu3ue-pw@mq/vh"})})
        r = self.run_hop(base, after)
        self.assertEqual([(c["name"], c["where"]) for c in r["confirm"]], [("QUEUE", "amqp://***@mq/vh")])
        self.assertNotIn("qu3ue-pw", str(r))

    def test_new_variable_with_an_empty_value_is_not_hidden(self):
        base = files(prod={"A": "1"}, example="A=1\n")
        after = dict(base, **{"values-production.yaml": values({"A": "1", "EMPTY_FLAG": ""})})
        r = self.run_hop(base, after)
        self.assertEqual([(c["name"], c["before"], c["after"], c["secret"]) for c in r["changed"]],
                         [("EMPTY_FLAG", "", "", False)])

    def test_secret_pattern_ignores_case(self):
        base = files(prod={"A": "1"}, example="A=1\n")
        after = dict(base, **{"values-production.yaml": values({"A": "1", "db_password": "plain-4471"})})
        r = self.run_hop(base, after)
        self.assertEqual([(c["name"], c["after"], c["secret"]) for c in r["changed"]],
                         [("db_password", "(hidden)", True)])
        self.assertNotIn("plain-4471", str(r))

    def test_new_secret_goes_to_confirm_with_vault_path(self):
        base = files(prod={"A": "1"}, example="A=1\n")
        after = dict(base, **{"values-production.yaml": values(
            {"A": "1"}, {"COOKIE": "<<VAULT>>/values/cookie_key"})})
        r = self.run_hop(base, after)
        self.assertEqual(r["confirm"], [{"id": "sec-1", "name": "COOKIE", "env": "PRODUCTION",
                                         "where": "<<VAULT>>/values/cookie_key", "owner": ""}])
        self.assertNotIn("VAULT", str([c for c in r["changed"] if not c["secret"]]))

    def test_changed_vault_path_of_an_existing_secret_is_confirmed_and_shown(self):
        base = files(prod={"A": "1"}, prod_secrets={"COOKIE": "<<VAULT>>/values/cookie_v1"}, example="A=1\n")
        after = dict(base, **{"values-production.yaml": values({"A": "1"}, {"COOKIE": "<<VAULT>>/values/cookie_v2"})})
        r = self.run_hop(base, after)
        self.assertEqual(r["confirm"], [{"id": "sec-1", "name": "COOKIE", "env": "PRODUCTION",
                                         "where": "<<VAULT>>/values/cookie_v2", "owner": ""}])

    def test_existing_secret_not_confirmed(self):
        sec = {"COOKIE": "<<VAULT>>/values/cookie_key"}
        base = files(prod={"A": "1"}, prod_secrets=sec, example="A=1\n")
        r = self.run_hop(base, dict(base))
        self.assertEqual(r["confirm"], [])

    def test_external_new_read_goes_to_confirm_as_platform(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        after = dict(base, **{"src/main.rs": 'env::var("A"); env::var("SMTP_HOST");\n'})
        r = self.run_hop(base, after, cfg(external=[{"name": "SMTP_HOST", "owner": "platform team"}]))
        self.assertEqual(r["confirm"], [{"id": "sec-1", "name": "SMTP_HOST", "env": "PRODUCTION",
                                         "where": "platform", "owner": "platform team"}])
        self.assertNotIn("SMTP_HOST", r["read_never_set"])

    def test_read_never_set(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        after = dict(base, **{"src/main.rs": 'env::var("A"); env::var( "ORPHAN" ); env!("B_2");\n'})
        r = self.run_hop(base, after)
        self.assertEqual(r["read_never_set"], ["B_2", "ORPHAN"])

    OPTIONAL = [{"name": "FEATURE_X", "reason": "off unless set"}]

    def test_optional_variable_leaves_read_never_set_and_is_listed(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        after = dict(base, **{"src/main.rs": 'env::var("A"); env::var("FEATURE_X"); env::var("ORPHAN");\n'})
        r = self.run_hop(base, after, cfg(optional=self.OPTIONAL))
        self.assertEqual(r["read_never_set"], ["ORPHAN"])
        self.assertEqual(r["optional"], [{"name": "FEATURE_X", "reason": "off unless set"}])
        self.assertEqual(self.run_hop(base, after)["read_never_set"], ["FEATURE_X", "ORPHAN"])

    def test_optional_variable_that_is_set_or_not_read_is_not_listed(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        after = dict(base, **{"values-staging.yaml": values({"A": "1", "FEATURE_X": "on"}),
                              "src/main.rs": 'env::var("A"); env::var("FEATURE_X");\n'})
        self.assertEqual(self.run_hop(base, after, cfg(optional=self.OPTIONAL))["optional"], [])
        self.assertEqual(self.run_hop(base, dict(base), cfg(optional=self.OPTIONAL))["optional"], [])

    def test_read_never_set_lists_only_reads_new_in_the_range(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n",
                     src='env::var("A"); env::var("OLD_ORPHAN");\n')
        after = dict(base, **{"src/main.rs": 'env::var("A"); env::var("OLD_ORPHAN"); env::var("NEW_ORPHAN");\n'})
        r = self.run_hop(base, after)
        self.assertEqual(r["read_never_set"], ["NEW_ORPHAN"])

    def test_set_never_read_lists_only_names_new_in_the_range(self):
        base = files(staging={"A": "1", "OLD": "1"}, prod={"A": "1", "OLD": "1"}, example="A=1\nOLD_EX=1\n")
        after = dict(base, **{"values-staging.yaml": values({"A": "1", "OLD": "1", "DEAD": "1"}),
                              ".env.example": "A=1\nOLD_EX=1\nNEW_EX=1\n"})
        r = self.run_hop(base, after)
        self.assertEqual(r["set_never_read"], ["DEAD", "NEW_EX"])

    def test_external_name_is_never_set_never_read(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        after = dict(base, **{"values-staging.yaml": values({"A": "1", "SMTP_HOST": "smtp"})})
        r = self.run_hop(base, after, cfg(external=[{"name": "SMTP_HOST", "owner": "platform team"}]))
        self.assertEqual(r["set_never_read"], [])
        self.assertEqual(self.run_hop(base, after)["set_never_read"], ["SMTP_HOST"])

    TEST_READS = {"tests/it.rs": 'env::var("TEST_ONLY"); env::var("TESTED");\n',
                  "test/x.rs": 'env::var("ALSO_TEST");\n',
                  "values-staging.yaml": values({"A": "1", "TESTED": "1"})}

    def test_reads_under_test_folders_do_not_count_by_default(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        r = self.run_hop(base, dict(base, **self.TEST_READS))
        self.assertEqual((r["read_never_set"], r["set_never_read"]), ([], ["TESTED"]))

    def test_read_exclude_is_configurable(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        r = self.run_hop(base, dict(base, **self.TEST_READS), cfg(read_exclude=["test/"]))
        self.assertEqual((r["read_never_set"], r["set_never_read"]), (["TEST_ONLY"], []))

    def test_env_unreadable_at_target_marks_none_of_its_names_new(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        base["values-production.yaml"] = "a: [unclosed\n"
        r = self.run_hop(base, dict(base, **{"values-production.yaml": values({"A": "1", "X": "1"})}))
        self.assertEqual(r["set_never_read"], [])

    def test_example_strips_a_leading_export(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        r = self.run_hop(base, dict(base, **{".env.example": "export A=1\nexport\tB=2\n"}))
        self.assertEqual([(c["env"], c["name"], c["before"], c["after"]) for c in r["changed"]],
                         [("example", "B", "", "2")])

    def test_invalid_read_pattern_is_a_config_error_naming_the_key(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        with self.assertRaises(gitutil.ConfigError) as cm:
            self.run_hop(base, dict(base), cfg(read_patterns=['env::var\\("([']))
        self.assertIn("env.read_patterns", str(cm.exception))

    def test_missing_values_path_is_a_config_error_naming_the_key(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        with self.assertRaises(gitutil.ConfigError) as cm:
            self.run_hop(base, dict(base), {"envs": ENVS, "env": {"example_file": ".env.example"}})
        self.assertIn("env.values_path", str(cm.exception))

    def test_a_project_with_no_secrets_path_reads_its_plain_variables(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        after = dict(base, **{"values-production.yaml": values({"A": "2"})})
        r = self.run_hop(base, after, cfg(secrets_path=""))
        self.assertEqual([(c["name"], c["after"]) for c in r["changed"]], [("A", "2")])
        self.assertEqual(r["unreadable"], [])

    def test_example_ignores_blanks_and_comments(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="# note\n\nA=1\n")
        r = self.run_hop(base, dict(base))
        self.assertEqual(r["set_never_read"], [])

    def test_missing_values_file_reported_unreadable_not_empty(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        after = {k: v for k, v in base.items() if k != "values-production.yaml"}
        after["values-staging.yaml"] = values({"A": "1", "NEW": "x"})
        t = commit(self.repo, base, "base")
        os.remove(os.path.join(self.repo, "values-production.yaml"))
        s = commit(self.repo, after, "head")
        r = envcheck.check_hop(self.repo, cfg(), HOP, s, t)
        self.assertEqual(r["gaps"], [])
        self.assertEqual(len(r["unreadable"]), 1)
        u = r["unreadable"][0]
        self.assertEqual((u["env"], u["file"]), ("PRODUCTION", "values-production.yaml"))
        self.assertIn("does not exist", u["reason"])
        self.assertEqual(r["changed"], [c for c in r["changed"] if c["env"] != "PRODUCTION"])

    def test_values_file_new_in_range_reports_all_vars_as_added(self):
        base = {k: v for k, v in files(staging={"A": "1"}, example="A=1\n").items()
                if k != "values-production.yaml"}
        after = dict(base, **{"values-production.yaml": values(
            {"P": "1"}, {"COOKIE": "<<VAULT>>/values/cookie"})})
        r = self.run_hop(base, after)
        self.assertEqual(r["unreadable"], [])
        added = {(c["name"], c["before"]) for c in r["changed"] if c["env"] == "PRODUCTION"}
        self.assertEqual(added, {("P", ""), ("COOKIE", "")})
        self.assertEqual([c["name"] for c in r["confirm"]], ["COOKIE"])

    def test_values_without_env_key_reported_unreadable(self):
        base = files(staging={"A": "1"}, example="A=1\n")
        base["values.yaml"] = values(block=False)
        base["values-production.yaml"] = values(block=False)
        r = self.run_hop(base, dict(base, **{"values-staging.yaml": values({"A": "1", "N": "1"})}))
        self.assertEqual(r["gaps"], [])
        self.assertEqual({(u["env"], u["file"]) for u in r["unreadable"]},
                         {("PRODUCTION", "values.yaml"), ("PRODUCTION", "values-production.yaml")})

    def test_values_block_that_is_not_a_map_is_unreadable(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        for text, path in (("chart:\n  env:\n    - name: NEW_ONE\n      value: x\n", "chart.env"),
                           ('chart:\n  env:\n    A: "1"\n  envSecrets: "<<VAULT>>/all"\n', "chart.envSecrets")):
            r = self.run_hop(base, dict(base, **{"values-production.yaml": text,
                                                 "values-staging.yaml": values({"A": "1", "NEW_ONE": "x"})}))
            self.assertEqual([(u["env"], u["file"], u["reason"]) for u in r["unreadable"]],
                             [("PRODUCTION", "values-production.yaml", "%s is not a map of name to value" % path)])
            self.assertEqual(r["gaps"], [])

    def test_empty_values_block_reads_as_no_variables(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        r = self.run_hop(base, dict(base, **{"values-production.yaml": "chart:\n  env:\n"}))
        self.assertEqual(r["unreadable"], [])
        self.assertEqual([(c["env"], c["name"], c["after"]) for c in r["changed"]], [("PRODUCTION", "A", "")])

    def test_layered_file_without_env_block_is_fine_when_another_has_one(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        base["values.yaml"] = values(block=False)
        r = self.run_hop(base, dict(base, **{"values-staging.yaml": values({"A": "1", "N": "1"})}))
        self.assertEqual(r["unreadable"], [])
        self.assertEqual([g["name"] for g in r["gaps"]], ["N"])

    def test_unparseable_file_reported_unreadable(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        base["values-production.yaml"] = "a: [unclosed\n"
        r = self.run_hop(base, dict(base, **{"values-staging.yaml": values({"A": "1", "N": "1"})}))
        self.assertEqual(r["gaps"], [])
        self.assertEqual([u["env"] for u in r["unreadable"]], ["PRODUCTION"])
        self.assertIn("cannot be parsed", r["unreadable"][0]["reason"])

    def test_unparseable_value_never_leaks_into_reason(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        base["values-production.yaml"] = "chart:\n  env:\n    API_TOKEN: \"s3cr3t-value oops\n"
        r = self.run_hop(base, dict(base))
        self.assertTrue(r["unreadable"])
        self.assertNotIn("s3cr3t", str(r))

    def test_pyyaml_error_text_never_leaks_into_reason(self):
        class FakeError(Exception):
            pass
        fake = mock.MagicMock(YAMLError=FakeError)
        fake.safe_load.side_effect = FakeError("while parsing: API_TOKEN: s3cr3t-value")
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        with mock.patch.dict("sys.modules", {"yaml": fake}):
            r = self.run_hop(base, dict(base))
        self.assertTrue(r["unreadable"])
        self.assertNotIn("s3cr3t", str(r))

    def test_env_broken_only_at_target_sha_gets_no_gaps(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        base["values-production.yaml"] = "a: [unclosed\n"
        after = dict(base, **{"values-staging.yaml": values({"A": "1", "NEW": "x"}),
                              "values-production.yaml": values({"A": "1"})})
        r = self.run_hop(base, after)
        self.assertEqual(r["gaps"], [])
        self.assertEqual([u["env"] for u in r["unreadable"]], ["PRODUCTION"])

    def test_unreadable_env_contributes_nothing_to_set_names(self):
        base = files(staging={"A": "1"}, example="A=1\n")
        base["values-production.yaml"] = "a: [unclosed\n"
        r = self.run_hop(base, dict(base))
        self.assertEqual(r["set_never_read"], [])

    def test_result_shape(self):
        base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        r = self.run_hop(base, dict(base))
        self.assertEqual(list(r), ["changed", "gaps", "read_never_set", "set_never_read", "optional",
                                   "confirm", "intentional", "unreadable"])


class RedactTest(unittest.TestCase):
    def test_url_userinfo_with_a_password_is_redacted(self):
        cases = {
            "postgres://dev:hunter2@localhost/db2": "postgres://***@localhost/db2",
            "redis://:s3cret@cache:6379": "redis://***@cache:6379",
            "jdbc:postgresql://app:p%40ss@db:5432/x?ssl=true": "jdbc:postgresql://***@db:5432/x?ssl=true",
            "redis://:a1@h1:6379,redis://:b2@h2:6379": "redis://***@h1:6379,redis://***@h2:6379",
            "amqp://user:pa:ss#1@mq/vhost": "amqp://***@mq/vhost",
            "redis://:p@ss@cache:6379": "redis://***@cache:6379",
            "postgres://app:a@b@c@db:5432/x": "postgres://***@db:5432/x",
            # nothing to hide: no password, no userinfo, an @ in the path or query, a reference
            "postgres://dev@localhost/db": "postgres://dev@localhost/db",
            "https://example.com:8443/path": "https://example.com:8443/path",
            "https://api.example.com:443/notify?to=ops@example.com": "https://api.example.com:443/notify?to=ops@example.com",
            "<<VAULT>>/values/db_url": "<<VAULT>>/values/db_url",
            "": "",
        }
        for value, shown in cases.items():
            self.assertEqual(envcheck.redact_url_credentials(value), shown, value)

    def test_a_map_or_list_value_is_shown_as_text_with_its_credentials_redacted(self):
        shown = envcheck.redact_url_credentials({"valueFrom": {"url": "redis://:s3cret@cache:6379"}})
        self.assertEqual(shown, '{"valueFrom": {"url": "redis://***@cache:6379"}}')
        self.assertEqual(envcheck.redact_url_credentials(["a", "b"]), '["a", "b"]')
        self.assertEqual(envcheck.redact_url_credentials(8080), 8080)


class BranchTest(Base):
    def setUp(self):
        super().setUp()
        self.base = files(staging={"A": "1"}, prod={"A": "1"}, example="A=1\n")
        self.b = commit(self.repo, self.base, "base")

    def head(self, **over):
        return commit(self.repo, dict(self.base, **over), "head")

    def test_check_branch_marks_missing_env(self):
        h = self.head(**{"values-staging.yaml": values({"A": "1", "NEW": "x"})})
        r = envcheck.check_branch(self.repo, cfg(), self.b, h, None)
        self.assertEqual(r["per_env"], [{"name": "NEW", "env": "STAGING", "state": "set"},
                                        {"name": "NEW", "env": "PRODUCTION", "state": "missing"}])
        self.assertEqual(r["changed"][0]["env"], "STAGING")

    def test_values_file_new_in_range_reports_all_vars_as_added(self):
        before = {k: v for k, v in self.base.items() if k != "values-production.yaml"}
        os.remove(os.path.join(self.repo, "values-production.yaml"))
        self.b = commit(self.repo, before, "base2")
        h = self.head(**{"values-production.yaml": values(
            {"A": "1", "P": "1"}, {"COOKIE": "<<VAULT>>/values/cookie"})})
        r = envcheck.check_branch(self.repo, cfg(), self.b, h, None)
        self.assertEqual(r["unreadable"], [])
        self.assertEqual({(c["name"], c["before"]) for c in r["changed"] if c["env"] == "PRODUCTION"},
                         {("A", ""), ("P", ""), ("COOKIE", "")})
        self.assertEqual([c["name"] for c in r["confirm"]], ["COOKIE"])

    def test_check_branch_value_change_of_existing_var_not_missing(self):
        self.b = commit(self.repo, dict(self.base, **{"values-staging.yaml": values(
            {"A": "1", "ONLY_STAGING": "x"})}), "base2")
        h = self.head(**{"values-staging.yaml": values({"A": "1", "ONLY_STAGING": "y"})})
        r = envcheck.check_branch(self.repo, cfg(), self.b, h, None)
        self.assertEqual([c["name"] for c in r["changed"]], ["ONLY_STAGING"])
        self.assertEqual(r["per_env"], [])

    def test_check_branch_confirms_a_changed_vault_path(self):
        self.b = commit(self.repo, dict(self.base, **{"values-production.yaml": values(
            {"A": "1"}, {"COOKIE": "<<VAULT>>/values/cookie_v1"})}), "base2")
        h = self.head(**{"values-production.yaml": values({"A": "1"}, {"COOKIE": "<<VAULT>>/values/cookie_v2"})})
        r = envcheck.check_branch(self.repo, cfg(), self.b, h, None)
        self.assertEqual([(c["name"], c["env"], c["where"]) for c in r["confirm"]],
                         [("COOKIE", "PRODUCTION", "<<VAULT>>/values/cookie_v2")])

    def test_check_branch_marks_intentional(self):
        h = self.head(**{"values-staging.yaml": values({"A": "1", "NEW": "x"})})
        c = cfg(intentional_differences=[{"name": "NEW", "envs": ["PRODUCTION"], "reason": "r"}])
        r = envcheck.check_branch(self.repo, c, self.b, h, None)
        self.assertEqual([p["state"] for p in r["per_env"]], ["set", "intentional"])

    def test_check_branch_only_env_filters(self):
        h = self.head(**{"values-staging.yaml": values({"A": "1", "NEW": "x"}),
                         "values-production.yaml": values({"A": "1", "NEW": "x"},
                                                          {"S": "<<VAULT>>/s"})})
        r = envcheck.check_branch(self.repo, cfg(), self.b, h, "production")
        self.assertEqual({p["env"] for p in r["per_env"]}, {"PRODUCTION"})
        self.assertEqual({c["env"] for c in r["changed"]}, {"PRODUCTION"})
        self.assertEqual([c["env"] for c in r["confirm"]], ["PRODUCTION"])

    def test_check_branch_read_never_set_only_for_new_reads(self):
        self.b = commit(self.repo, dict(self.base, **{"src/main.rs": 'env::var("OLD");\n'}), "base2")
        h = self.head(**{"src/main.rs": 'env::var("OLD"); env::var("FRESH");\n'})
        r = envcheck.check_branch(self.repo, cfg(), self.b, h, None)
        self.assertEqual(r["read_never_set"], ["FRESH"])

    def test_check_branch_optional_variable_is_not_read_never_set(self):
        h = self.head(**{"src/main.rs": 'env::var("A"); env::var("FEATURE_X"); env::var("FRESH");\n'})
        r = envcheck.check_branch(self.repo, cfg(optional=[{"name": "FEATURE_X", "reason": "r"}]), self.b, h, None)
        self.assertEqual(r["read_never_set"], ["FRESH"])

    def test_check_branch_reports_unreadable_env(self):
        h = self.head(**{"values-production.yaml": "a: [unclosed\n"})
        r = envcheck.check_branch(self.repo, cfg(), self.b, h, None)
        self.assertEqual([u["env"] for u in r["unreadable"]], ["PRODUCTION"])
        self.assertNotIn("PRODUCTION", [p["env"] for p in r["per_env"]])


class CliTest(BranchTest):
    def run_cli(self, argv, head, tip=None, config=None):
        git(self.repo, "update-ref", "refs/remotes/origin/uat", tip or self.b)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(envcheck.config, "load", return_value=config or cfg()), \
                mock.patch.object(envcheck.gitutil, "toplevel", return_value=self.repo), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = envcheck._cli(argv)
        self.err = err.getvalue()
        return code, out.getvalue()

    def merged_pr(self):
        """A PR adding NEW on staging merged into main, after main changed A on production."""
        git(self.repo, "checkout", "-q", "-b", "feat", self.b)
        self.head(**{"values-staging.yaml": values({"A": "1", "NEW": "x"})})
        git(self.repo, "checkout", "-q", "main")
        commit(self.repo, dict(self.base, **{"values-production.yaml": values({"A": "2"})}), "main moves")
        helpers.merge_pr(self.repo, "feat", 7)
        return git(self.repo, "rev-parse", "HEAD")

    def test_already_merged_ref_exits_2_with_range_hint(self):
        merge = self.merged_pr()
        code, out = self.run_cli(["branch", merge + "^2"], None, tip=merge)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("already merged: pass a range, for example <merge^1>..<merge^2>", self.err)

    def test_range_compares_head_with_its_merge_base(self):
        merge = self.merged_pr()
        code, out = self.run_cli(["branch", "%s^1..%s^2" % (merge, merge)], None, tip=merge)
        self.assertEqual(code, 1)
        changed = out[out.index("Changed variables"):out.index("Presence per environment")]
        self.assertIn("NEW", changed)
        self.assertNotIn("PRODUCTION", changed)  # main's own change to A is not the PR's
        self.assertIn("missing", out)
        code, out = self.run_cli(["branch", "%s^1...%s^2" % (merge, merge), "staging"], None, tip=merge)
        self.assertEqual(code, 0)
        self.assertNotIn("PRODUCTION", out)

    def test_invalid_read_pattern_exits_4_naming_the_key(self):
        h = self.head(**{"values-staging.yaml": values({"A": "1", "NEW": "x"})})
        code, _ = self.run_cli(["branch", h], h, config=cfg(read_patterns=["(unclosed"]))
        self.assertEqual(code, 4)
        self.assertIn("env.read_patterns", self.err)

    def test_invalid_secret_pattern_exits_4_naming_the_key(self):
        h = self.head(**{"src/main.rs": 'env::var("A");\n'})
        code, _ = self.run_cli(["branch", h], h, config=cfg(secret_pattern="TOKEN|(KEY"))
        self.assertEqual(code, 4)
        self.assertIn("env.secret_pattern", self.err)
        self.assertNotIn("Traceback", self.err)

    def test_missing_yaml_reader_exits_1_with_the_install_hint(self):
        h = self.head(**{"values-staging.yaml": values({"A": "1", "NEW": "x"})})
        with mock.patch.dict(sys.modules, {"yaml": None}), \
                mock.patch.object(envcheck.yaml_json.shutil, "which", return_value=None):
            code, out = self.run_cli(["branch", h], h)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("need PyYAML, yq or ruby to read YAML", self.err)
        self.assertIn("pip3 install pyyaml", self.err)
        self.assertNotIn("Traceback", self.err)

    def test_empty_range_and_bad_ref_exit_2_cleanly(self):
        merge = self.merged_pr()
        code, _ = self.run_cli(["branch", "%s..%s^2" % (merge, merge)], None, tip=merge)
        self.assertEqual(code, 2)
        self.assertIn("nothing to compare", self.err)
        code, _ = self.run_cli(["branch", "no-such-ref"], None)
        self.assertEqual(code, 2)
        self.assertIn("no-such-ref", self.err)
        self.assertNotIn("Traceback", self.err)

    def test_base_option_compares_with_the_named_branch(self):
        # origin/master already has NEW on both environments; the branch only changes A on staging.
        git(self.repo, "checkout", "-q", "-b", "on-master", self.b)
        both = commit(self.repo, dict(self.base, **{"values-staging.yaml": values({"A": "1", "NEW": "x"}),
                                                    "values-production.yaml": values({"A": "1", "NEW": "x"})}),
                      "NEW everywhere")
        git(self.repo, "update-ref", "refs/remotes/origin/master", both)
        h = commit(self.repo, dict(self.base, **{"values-staging.yaml": values({"A": "2", "NEW": "x"}),
                                                 "values-production.yaml": values({"A": "1", "NEW": "x"})}),
                   "A changes")
        code, out = self.run_cli(["branch", "--base", "master", h], h)
        changed = out[out.index("Changed variables"):out.index("Presence per environment")]
        self.assertEqual(code, 0, self.err)
        self.assertIn("A", changed)
        self.assertNotIn("NEW", changed)
        code, out = self.run_cli(["branch", h], h)  # default: the lowest rung (origin/uat)
        self.assertIn("NEW", out[out.index("Changed variables"):out.index("Presence per environment")])

    def test_base_option_usage_errors_exit_2(self):
        h = self.head(**{"values-staging.yaml": values({"A": "1", "NEW": "x"})})
        for argv in (["branch", "--base"], ["branch", "--base", "master", "%s..%s" % (self.b, h)],
                     ["branch", "--base", "master", h, "staging", "extra"]):
            code, _ = self.run_cli(argv, h)
            self.assertEqual(code, 2, argv)
        code, _ = self.run_cli(["branch", "--base", "no-such-branch", h], h)
        self.assertEqual(code, 2)
        self.assertIn("origin/no-such-branch", self.err)
        self.assertNotIn("Traceback", self.err)

    def test_exit_1_when_env_missing(self):
        h = self.head(**{"values-staging.yaml": values({"A": "1", "NEW": "x"})})
        code, out = self.run_cli(["branch", h], h)
        self.assertEqual(code, 1)
        self.assertIn("missing", out)

    def test_exit_0_when_clean_and_env_arg_only(self):
        h = self.head(**{"values-staging.yaml": values({"A": "1", "NEW": "x"})})
        code, out = self.run_cli(["branch", h, "staging"], h)
        self.assertEqual(code, 0)
        code, _ = self.run_cli(["branch", "staging"], h)
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()

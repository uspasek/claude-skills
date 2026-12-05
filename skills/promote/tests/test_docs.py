"""The skill's own documents: SKILL.md limits, and the example config matching config.md."""
import json
import os
import unittest

import helpers

SKILL_DIR = os.path.dirname(helpers.SCRIPTS)
DASHES = ("\u2014", "\u2013")


def read(name):
    with open(os.path.join(SKILL_DIR, name), encoding="utf-8") as f:
        return f.read()


class ExampleConfigTest(unittest.TestCase):
    def setUp(self):
        self.example = json.loads(read("examples/example.json"))
        self.doc = read("config.md")

    def test_example_leaves_plumbing_to_its_default_and_shows_the_optional_keys(self):
        self.assertNotIn("plumbing", self.example)
        self.assertEqual(self.example["env"]["read_exclude"], ["tests/", "test/"])
        self.assertEqual(self.example["schema"]["migrations_table"], "seaql_migrations")

    def test_every_example_key_is_documented(self):
        keys = [k for k in self.example if not k.startswith("$")]
        for section in ("jira", "ci", "schema", "env", "platform"):
            keys += list(self.example[section])
        keys += list(self.example["envs"][0])
        for key in keys:
            self.assertIn("`%s`" % key, self.doc, key)

    def test_envs_url_is_marked_informational(self):
        row = next(line for line in self.doc.splitlines() if line.startswith("| `url` |"))
        self.assertIn("not read by any script", row)


class SkillDocTest(unittest.TestCase):
    def test_skill_md_stays_under_200_lines(self):
        self.assertLess(len(read("SKILL.md").splitlines()), 200)

    def test_platform_lines_are_written_from_the_diff(self):
        skill = read("SKILL.md")
        self.assertIn("`git diff <base_sha>...<source_sha> -- <path>` (SHAs from `facts.hop`)", skill)
        self.assertIn('exactly "Deployment configuration changed."', skill)

    def test_no_em_or_en_dash_in_the_documents(self):
        for name in ("SKILL.md", "config.md", "examples/example.json", "template.html"):
            self.assertFalse([d for d in DASHES if d in read(name)], name)


if __name__ == "__main__":
    unittest.main()

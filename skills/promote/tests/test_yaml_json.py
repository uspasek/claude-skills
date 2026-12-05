import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import helpers  # noqa: F401  (sets sys.path)
import yaml_json


class YamlJsonTest(unittest.TestCase):
    def write(self, text):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = os.path.join(d.name, "values.yaml")
        with open(p, "w") as f:
            f.write(text)
        return p

    def test_loads_nested_map(self):
        p = self.write('chart:\n  env:\n    A: "1"\n    B: two\n')
        self.assertEqual(yaml_json.dig(yaml_json.load(p), "chart.env"), {"A": "1", "B": "two"})

    def test_missing_path_is_empty_dict(self):
        p = self.write("a:\n  b: 1\n")
        self.assertEqual(yaml_json.dig(yaml_json.load(p), "a.x.y"), {})

    def test_missing_file_raises_unreadable(self):
        with self.assertRaises(yaml_json.YamlUnreadable):
            yaml_json.load("/nonexistent/values.yaml")

    def test_list_root_raises_unreadable(self):
        with self.assertRaises(yaml_json.YamlUnreadable):
            yaml_json.load(self.write("- a\n- b\n"))

    def test_placeholder_values_survive(self):
        p = self.write('e:\n  X: "<<VAULT>>/values/x"\n  U: "https://a-<<BRANCH>>.b"\n')
        self.assertEqual(yaml_json.dig(yaml_json.load(p), "e"),
                         {"X": "<<VAULT>>/values/x", "U": "https://a-<<BRANCH>>.b"})

    def test_leaves_are_strings(self):
        p = self.write("e:\n  N: 5\n  T: true\n  Z: null\n")
        self.assertEqual(yaml_json.dig(yaml_json.load(p), "e"), {"N": "5", "T": "true", "Z": ""})

    def test_malformed_tool_output_raises_unreadable(self):
        fake = subprocess.CompletedProcess([], 0, stdout="not json", stderr="")
        with mock.patch.object(yaml_json.subprocess, "run", return_value=fake):
            with self.assertRaises(yaml_json.YamlUnreadable):
                yaml_json._run(["x"], "values.yaml")


_REAL_WHICH = shutil.which


@unittest.skipUnless(_REAL_WHICH("ruby"), "ruby not installed")
class RubyFallbackTest(unittest.TestCase):
    """Force the ruby reader: no PyYAML, no yq."""

    def setUp(self):
        for patcher in (mock.patch.dict(sys.modules, {"yaml": None}),
                        mock.patch.object(yaml_json.shutil, "which",
                                          lambda n: _REAL_WHICH(n) if n == "ruby" else None)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)

    def write(self, text, name="values.yaml"):
        p = os.path.join(self.d.name, name)
        with open(p, "w") as f:
            f.write(text)
        return p

    def test_object_tag_is_refused_not_instantiated(self):
        marker = os.path.join(self.d.name, "marker")
        p = self.write("a: !ruby/object:File\n  path: %s\n" % marker)
        with self.assertRaises(yaml_json.YamlUnreadable):
            yaml_json.load(p)

    def test_anchor_and_alias_still_load(self):
        p = self.write("base: &b\n  A: '1'\nother: *b\n")
        self.assertEqual(yaml_json.dig(yaml_json.load(p), "other"), {"A": "1"})

    def test_path_starting_with_dash_is_a_path(self):
        p = self.write("e:\n  A: x\n", name="-values.yaml")
        back = os.getcwd()
        os.chdir(self.d.name)
        self.addCleanup(os.chdir, back)
        self.assertEqual(yaml_json.dig(yaml_json.load("-values.yaml"), "e"), {"A": "x"})


if __name__ == "__main__":
    unittest.main()

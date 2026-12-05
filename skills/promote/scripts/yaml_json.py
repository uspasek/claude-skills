"""Read a YAML values file as a dict, with no hand-written parser.

    import yaml_json
    doc = yaml_json.load("values.yaml")        # dict, or raises
    env = yaml_json.dig(doc, "chart.env")      # {} when the path is absent

Tries PyYAML, then `yq`, then `ruby` (all of them read YAML properly). Placeholders
such as `<<VAULT>>/values/x` are plain strings and come back unchanged.
"""
import json
import shutil
import subprocess


TOOL_HINT = ("need PyYAML, yq or ruby to read YAML; install one (for example `pip3 install pyyaml` "
             "or `brew install yq`) and run again")


class YamlToolMissing(Exception):
    """No YAML reader (PyYAML, yq or ruby) is available. The message says how to install one."""


class YamlUnreadable(Exception):
    def __init__(self, path, reason):
        super().__init__(f"{path}: {reason}")
        self.path = path
        self.reason = reason


def _run(cmd, path):
    r = subprocess.run(cmd, text=True, capture_output=True)
    if r.returncode != 0:
        raise YamlUnreadable(path, "invalid YAML")
    try:
        return json.loads(r.stdout)
    except ValueError:
        raise YamlUnreadable(path, "invalid YAML")


def _parse(path):
    try:
        import yaml
    except ImportError:
        yaml = None
    if yaml:
        try:
            with open(path) as f:
                return yaml.safe_load(f)
        except yaml.YAMLError as e:
            raise YamlUnreadable(path, "invalid YAML")
    if shutil.which("yq"):
        return _run(["yq", "-o=json", ".", "--", path], path)
    if shutil.which("ruby"):
        return _run(["ruby", "-ryaml", "-rjson", "-e",
                     "puts JSON.generate(YAML.safe_load(File.read(ARGV[0]), aliases: true))",
                     "--", path], path)
    raise YamlToolMissing(TOOL_HINT)


def load(path):
    try:
        with open(path):
            pass
    except OSError as e:
        raise YamlUnreadable(path, "file cannot be read")
    doc = _parse(path)
    if not isinstance(doc, dict):
        raise YamlUnreadable(path, "not a mapping at the top level")
    return doc


def _leaf(v):
    if isinstance(v, dict):
        return {str(k): _leaf(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_leaf(x) for x in v]
    if v is None:
        return ""
    return json.dumps(v) if isinstance(v, bool) else str(v)


def dig(doc, dotted):
    cur = doc
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return {}
        cur = cur[part]
    return _leaf(cur) if isinstance(cur, dict) else {}

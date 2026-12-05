"""Shared test helpers: put scripts/ on sys.path and build throwaway git repos."""
import os
import subprocess
import sys

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

_IDENT = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid",
          "-c", "commit.gpgsign=false"]


def git(repo, *args):
    return subprocess.run(["git", *_IDENT, *args], cwd=repo, check=True, text=True,
                          capture_output=True).stdout.strip()


def make_repo(tmp):
    """Init an empty repo on branch `main` under tmp and return its path."""
    repo = os.path.join(tmp, "repo")
    os.makedirs(repo)
    git(repo, "init", "-q", "-b", "main")
    return repo


def commit(repo, files, msg):
    """Write files ({relative path: text}), commit them and return the SHA."""
    for rel, text in files.items():
        p = os.path.join(repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", msg)
    return git(repo, "rev-parse", "HEAD")


def merge_pr(repo, branch, number):
    """Merge `branch` into the current branch as `Merge pull request #N from org/branch`."""
    git(repo, "merge", "--no-ff", "-q", "-m",
        f"Merge pull request #{number} from org/{branch}", branch)
    return git(repo, "rev-parse", "HEAD")

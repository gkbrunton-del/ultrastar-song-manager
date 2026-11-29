#!/usr/bin/env python3
"""One command for the test suite.

    python run_tests.py              # quick suite (~10-20 s): everything except accuracy
    python run_tests.py full         # quick suite + accuracy on real songs (slow first time)
    python run_tests.py accuracy     # only the real-song accuracy regression
    python run_tests.py cov          # quick suite with a coverage report (pip install pytest-cov)
    python run_tests.py install-hook # git pre-commit hook: quick suite before every commit

Anything else on the line goes to pytest, e.g.  python run_tests.py -k lyrics -x
Exit code is pytest's (0 = all passed)."""
import os
import stat
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MODES = {
    "quick": [],
    "full": ["-m", "accuracy or not accuracy"],
    "accuracy": ["-m", "accuracy"],
    "cov": ["--cov=ultrastar", "--cov-report=term-missing:skip-covered"],
}
HOOK = """#!/bin/sh
# installed by: python run_tests.py install-hook   (skip once with: git commit --no-verify)
cd "$(git rev-parse --show-toplevel)" || exit 1
echo "pre-commit: running the quick test suite..."
"{python}" run_tests.py -q -x -p no:cacheprovider
status=$?
if [ $status -ne 0 ]; then
  echo "pre-commit: tests failed - commit stopped. Fix them (or git commit --no-verify)."
fi
exit $status
"""


def install_hook():
    git_dir = subprocess.run(["git", "rev-parse", "--git-dir"], cwd=HERE,
                             capture_output=True, text=True)
    if git_dir.returncode != 0:
        sys.exit("not a git repository yet (run: git init)")
    hooks = os.path.join(HERE, git_dir.stdout.strip(), "hooks")
    os.makedirs(hooks, exist_ok=True)
    path = os.path.join(hooks, "pre-commit")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(HOOK.format(python=sys.executable.replace("\\", "/")))
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    print(f"installed {path}\n  runs: {sys.executable} run_tests.py before every commit")
    return 0


def main(argv):
    mode = "quick"
    if argv and argv[0] in MODES:
        mode, argv = argv[0], argv[1:]
    elif argv and argv[0] == "install-hook":
        return install_hook()
    elif argv and argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd = [sys.executable, "-m", "pytest", *MODES[mode], *argv]
    return subprocess.call(cmd, cwd=HERE)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

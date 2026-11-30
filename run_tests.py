#!/usr/bin/env python3
"""One command for the test suite.

    python run_tests.py              # quick suite (about 1-2 min on Windows): all but accuracy
    python run_tests.py full         # quick suite + accuracy on real songs (slow first time)
    python run_tests.py accuracy     # only the real-song accuracy regression
    python run_tests.py cov          # quick suite with a coverage report (pip install pytest-cov)
    python run_tests.py precommit    # what the git hook runs: only what the staged files need
    python run_tests.py install-hook # git pre-commit hook (runs 'precommit' before every commit)

Anything else on the line goes to pytest, e.g.  python run_tests.py -k lyrics -x
Exit code is pytest's (0 = all passed)."""
import os
import re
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
"{python}" run_tests.py precommit
status=$?
if [ $status -ne 0 ]; then
  echo "pre-commit: tests failed - commit stopped. Fix them (or git commit --no-verify)."
fi
exit $status
"""


# Modules whose output is the chart itself: a change here can move accuracy,
# so the commit also runs the real-song accuracy check.
CHART_MODULES = {"align", "audio", "chart", "core", "fill", "lyrics", "metadata", "notes",
                 "pipeline", "pitch", "transcribe", "gpu", "force_align", "fastviterbi"}
ACCURACY_FILES = ("tests/baselines/accuracy.json", "tests/test_accuracy.py")
# Test setup / dependencies: anything could break, run the whole quick suite.
EVERYTHING = re.compile(r"(^|/)(conftest\.py|pytest\.ini|requirements[^/]*\.txt|run_tests\.py"
                        r"|ultrastar/__init__\.py|tests/baselines/.*)$")


def staged_files():
    r = subprocess.run(["git", "diff", "--cached", "--name-only", "--diff-filter=ACMRD"],
                       cwd=HERE, capture_output=True, text=True)
    return [f.strip().replace("\\", "/") for f in r.stdout.splitlines() if f.strip()]


def tests_using(modules):
    """Test files that import any of these ultrastar modules (by name)."""
    hits = []
    tdir = os.path.join(HERE, "tests")
    for fn in sorted(os.listdir(tdir)):
        if not (fn.startswith("test_") and fn.endswith(".py")):
            continue
        with open(os.path.join(tdir, fn), encoding="utf-8", errors="replace") as f:
            src = f.read()
        used = set(re.findall(r"ultrastar\.(\w+)", src))
        for names in re.findall(r"from ultrastar(?:\.sources)? import ([^\n(]+|\([^)]*\))",
                                src):
            used |= set(re.findall(r"\w+", names))
        if used & modules:
            hits.append("tests/" + fn)
    return hits


def plan(files):
    """-> (pytest args or None to skip, why)."""
    code = [f for f in files if f.endswith(".py") or EVERYTHING.search(f)]
    if not code:
        return None, "no code or test changes"
    mods = {os.path.splitext(f.split("/")[-1])[0] for f in code
            if f.startswith("ultrastar/")}
    if {"ultrastar_song_manager.py", "ultrastar_maker.py", "compare_ultrastar.py"} & set(code):
        mods |= {"cli", "compare"}
    # chart code or the accuracy check itself: always quick + accuracy, even
    # when test setup or baselines change in the same commit
    triggers = sorted(mods & CHART_MODULES) + [f for f in ACCURACY_FILES if f in files]
    if triggers:
        return ["-m", "accuracy or not accuracy"], (
            "chart-making code or accuracy check changed (" + ", ".join(triggers) +
            "): quick suite + accuracy")
    if any(EVERYTHING.search(f) for f in files):
        return [], "test setup or dependencies changed: quick suite"
    tests = set(tests_using(mods)) | {f for f in code if f.startswith("tests/test_")
                                      and os.path.exists(os.path.join(HERE, f))}
    if not tests:
        return [], "changed code has no direct tests: quick suite"
    return sorted(tests), "only these tests: " + ", ".join(
        os.path.basename(t) for t in sorted(tests))


def precommit():
    args, why = plan(staged_files())
    if args is None:
        print(f"pre-commit: {why} - tests skipped", flush=True)
        return 0
    print(f"pre-commit: {why}", flush=True)
    return subprocess.call([sys.executable, "-m", "pytest", "-q", "-x",
                            "-p", "no:cacheprovider", *args], cwd=HERE)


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
    elif argv and argv[0] == "precommit":
        return precommit()
    elif argv and argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd = [sys.executable, "-m", "pytest", *MODES[mode], *argv]
    return subprocess.call(cmd, cwd=HERE)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

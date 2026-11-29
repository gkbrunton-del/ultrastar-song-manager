"""run_tests.py: which tests the pre-commit hook picks for the staged files."""
import run_tests

ALL = ["-m", "accuracy or not accuracy"]


def picked_for(files):
    args, why = run_tests.plan(files)
    assert why
    return args


def test_docs_and_config_only_skip_the_tests():
    assert picked_for(["run.bat", "CLAUDE.md", ".gitattributes"]) is None


def test_ui_module_runs_only_the_tests_that_import_it():
    picked = picked_for(["ultrastar/preview.py"])
    assert picked == ["tests/test_editor_gui.py", "tests/test_preview_gui.py"]
    assert picked == sorted(run_tests.tests_using({"preview"}))


def test_sources_module_finds_its_tests():
    assert "tests/test_sources.py" in picked_for(["ultrastar/sources/cover.py"])


def test_chart_making_code_runs_quick_suite_and_accuracy():
    assert picked_for(["ultrastar/notes.py"]) == ALL
    assert picked_for(["ultrastar/core.py"]) == ALL
    assert picked_for(["ultrastar/force_align.py"]) == ALL


def test_chart_code_or_accuracy_baseline_always_runs_accuracy():
    assert picked_for(["ultrastar/fill.py", "tests/baselines/accuracy.json"]) == ALL
    assert picked_for(["tests/baselines/accuracy.json"]) == ALL
    assert picked_for(["ultrastar/notes.py", "tests/conftest.py"]) == ALL
    assert picked_for(["tests/test_accuracy.py"]) == ALL
    args, why = run_tests.plan(["ultrastar/fill.py", "tests/baselines/accuracy.json"])
    assert "fill" in why and "accuracy.json" in why


def test_test_setup_and_requirements_run_the_quick_suite():
    assert picked_for(["tests/conftest.py"]) == []
    assert picked_for(["requirements.txt"]) == []
    assert picked_for(["tests/baselines/pipeline_synthetic.txt"]) == []


def test_a_changed_test_file_runs_itself():
    assert "tests/test_fill.py" in picked_for(["tests/test_fill.py"])


def test_code_without_direct_tests_runs_the_quick_suite():
    assert picked_for(["ultrastar/__main__.py"]) == []


def test_hook_runs_precommit_mode():
    assert "run_tests.py precommit" in run_tests.HOOK


def test_entry_scripts_count_as_cli_code():
    for script in ("ultrastar_song_manager.py", "ultrastar_maker.py"):
        assert "tests/test_misc.py" in picked_for([script])      # tests that import cli

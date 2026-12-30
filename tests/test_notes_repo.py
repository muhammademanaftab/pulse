import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def check_repo(skill, command):
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        missing = root / "missing notes"
        env = dict(os.environ, NOTES_REPO=str(missing), PULSE_HOME=str(root / "config"))
        args = [sys.executable, str(REPO / "skills" / skill / (skill + ".py")), *command]
        failed = subprocess.run(args, env=env, cwd=root, capture_output=True, text=True, encoding="utf-8")
        output = (failed.stdout + failed.stderr).replace("\\\\", "\\")
        assert failed.returncode == (1 if skill == "rules" else 2), output
        assert str(missing) in output and "notes_repo" in output and "config.yaml" in output, output
        assert not missing.exists()
        missing.mkdir()
        empty = subprocess.run(args, env=env, cwd=root, capture_output=True, text=True, encoding="utf-8")
        assert empty.returncode == (1 if skill == "rules" else 0), empty.stdout + empty.stderr
        if skill == "rules":
            assert "No daily-note project blocks found" in empty.stderr, empty.stderr
        assert not (missing / "Pulse" / "Daily").exists()


def test_projects_missing_and_empty_repo():
    check_repo("projects", ["sync"])


def test_synth_missing_and_empty_repo():
    check_repo("synth", ["collect", "--week-end", "2026-06-14"])


def test_posts_missing_and_empty_repo():
    check_repo("posts", ["collect", "--week-end", "2026-06-14"])


def test_rules_missing_and_empty_repo():
    check_repo("rules", [])


if __name__ == "__main__":
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
        print("OK", test.__name__)
    print(len(tests), "passed")

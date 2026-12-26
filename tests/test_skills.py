#!/usr/bin/env python3
"""Checks on the SKILL.md runbooks. Run directly: python3 tests/test_skills.py"""
import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
RUNBOOKS = [p for folder in ("skills", "routines") for p in sorted((REPO / folder).rglob("*.md"))
            if p.parent.name != "setup"]


def test_no_fixed_temporary_file_names():
    for path in RUNBOOKS:
        text = path.read_text(encoding="utf-8")
        assert "/tmp/" not in text and "temporary draft path" not in text, path
        if "<tmp>" in text:
            assert text.index("mktemp -d") < text.index("<tmp>/"), path


def test_every_file_a_runbook_names_exists():
    for path in RUNBOOKS:
        for name in re.findall(r"skills/[a-z]+/[\w./-]*\.(?:py|md)\b", path.read_text(encoding="utf-8")):
            assert (REPO / name).is_file(), (path, name)


def test_installed_skills_name_their_files_from_the_clone_root():
    for skill in ("recall", "rules", "brag", "wrapped", "timesheet", "standup"):
        text = (REPO / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
        assert not re.search(r"\brepo(sitory)? root\b|from the pulse repo", text, re.I), skill
        assert f"python3 skills/{skill}/{skill}.py" in text, skill
        for match in re.finditer(r"[\w<>/.-]*\w\.py\b", text):
            assert text[:match.end()].endswith(f"python3 skills/{skill}/{skill}.py"), (skill, match[0])
        assert not re.search(r"(?<![\w/])(references|templates|shared)/", text), skill


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("ok:", name)

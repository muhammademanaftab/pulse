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


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("ok:", name)

#!/usr/bin/env python3
"""Checks on the SKILL.md runbooks. Run directly: python3 tests/test_skills.py"""
import importlib.util
import re
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
RUNBOOKS = [p for folder in ("skills", "routines") for p in sorted((REPO / folder).rglob("*.md"))]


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


def _load_common():
    spec = importlib.util.spec_from_file_location(
        "pulse_common", REPO / "skills" / "shared" / "common.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_readme_lists_every_config_setting():
    keys = set()
    for path in (REPO / "skills").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        keys.update(re.findall(r"cfg_get\(\s*cfg,\s*['\"]([a-z_]+)['\"]", text, re.S))
    assert keys, "no cfg_get calls found"
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert "## Configuration" in readme
    section = readme.split("## Configuration", 1)[1].split("\n## ", 1)[0]
    rows = {}
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 4 and re.fullmatch(r"`[a-z_]+`", cells[0]):
            key, default, env = cells[0][1:-1], cells[2], cells[3]
            assert default and default != "none", (key, line)
            if key == "project_labels":
                assert env == "none", line
            else:
                assert re.fullmatch(r"`[A-Z_]+`", env), (key, line)
            rows[key] = line
    missing = sorted(keys - set(rows))
    assert not missing, f"README Configuration table is missing: {missing}"


def test_project_names_example_loads():
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert "### Project names" in readme
    section = readme.split("### Project names", 1)[1].split("\n### ", 1)[0]
    match = re.search(r"```yaml\n(.*?)```", section, re.S)
    assert match, "Project names needs a complete YAML example"
    common = _load_common()
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "project-labels.yaml"
        path.write_text(match.group(1), encoding="utf-8")
        labels = common.load_labels(str(path))
    assert labels["mappings"] == {"my-app-backend": "My App", "my-app-frontend": "My App"}
    assert labels["fallback"] == "Misc"
    assert labels["path_patterns"] == [{"regex": "/work/infra/", "label": "Infra"}]
    assert labels["noise_patterns"] == [{"regex": "^(tmp|temp|scratch.*)$"}]
    assert common.canonical_project({"project": "my-app-backend"}, labels) == "My App"
    assert common.canonical_project({"cwd": "/work/infra/deploy"}, labels) == "Infra"
    assert common.is_noise_folder({"project": "scratch-notes"}, labels)
    assert not common.is_noise_folder({"project": "my-app-backend"}, labels)
    assert common.canonical_project({"project": "", "cwd": "/home/me/other"}, labels) == "Misc"


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("ok:", name)

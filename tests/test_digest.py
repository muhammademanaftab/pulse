#!/usr/bin/env python3
"""Tests for the digest's note structure (skills/digest/digest.py).

Stdlib only, no test framework: plain asserts, runnable directly.

    python3 tests/test_digest.py

Covers the typed-bullet lint, open-loop carry-forward, scratch-folder label
folding, the before-noon deferral, and finding days still to digest.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import socket
import sys
import tempfile
from datetime import datetime, timedelta, timezone, tzinfo
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


dg = load("digest", os.path.join(REPO, "skills", "digest", "digest.py"))
common = sys.modules["common"]

GOOD = """---
date: "2026-06-02"
tags: [pulse, daily]
source: claude-code
projects:
  - "[[Web App]]"
  - "Notifications"
---

# Tuesday, June 2, 2026

## Summary

Made the home page faster and fixed dropped alerts.

## Work log

### [[Web App]]

- Outcome: The home page opens in about 1 second instead of 4.
- Added a preview button. Deployed.
- Decided: keep sessions for 30 days. Why: logins were the top complaint. Rejected: 7 days.
- Open: Add the preview button to mobile.
- Refs: PR #41, `home.tsx`

### **Notifications**

- Outcome: Alerts no longer get lost.
- Bug: some alerts never arrived. Cause: two workers took one job. Fix: lock each job (PR #42).

## Open loops

- [ ] Add the preview button to mobile. (Web App, since Jun 2)
"""


def vault_with(notes: dict[str, str]) -> str:
    """A temp daily folder; notes maps YYYY-MM-DD to note text. Returns the root."""
    root = tempfile.mkdtemp()
    for date, text in notes.items():
        d = os.path.join(root, date[:7])
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, f"{date}.md"), "w", encoding="utf-8") as f:
            f.write(text)
    return root


def note_path(root: str, date: str) -> str:
    return os.path.join(root, date[:7], f"{date}.md")


def lint(text: str, root: str | None = None, date: str = "2026-06-02") -> list[str]:
    root = root or vault_with({})
    return dg.lint_structure(text, note_path(root, date))


def assert_fails(text: str, needle: str, **kw):
    problems = lint(text, **kw)
    assert any(needle in p for p in problems), (needle, problems)


def test_good_note_passes():
    assert lint(GOOD) == [], lint(GOOD)


def test_readme_example_passes_lint():
    readme = open(os.path.join(REPO, "README.md"), encoding="utf-8").read()
    example = re.search(r"```markdown\n(---\ndate:.*?)```", readme, re.S).group(1)
    assert lint(example) == [], lint(example)


def test_missing_outcome_fails():
    assert_fails(GOOD.replace("- Outcome: Alerts no longer get lost.\n", ""),
                 "first bullet must be `- Outcome: ...`")


def test_decided_needs_why():
    assert_fails(GOOD.replace(" Why: logins were the top complaint.", ""), "no `Why:`")


def test_bug_needs_cause_and_fix():
    assert_fails(GOOD.replace(" Cause: two workers took one job.", ""), "`Cause:` and `Fix:`")


def test_work_log_open_item_must_be_in_open_loops():
    assert_fails(GOOD.replace("- [ ] Add the preview button to mobile. (Web App, since Jun 2)",
                              "- None."), "is not an open `- [ ]` item")


def test_open_item_closed_in_loops_does_not_count():
    assert_fails(GOOD.replace("- [ ] Add the preview button to mobile. (Web App, since Jun 2)",
                              "- [x] Add the preview button to mobile. (Web App, since Jun 2, done Jun 2)"),
                 "is not an open `- [ ]` item")


def test_open_item_must_match_exactly_not_as_substring():
    assert_fails(GOOD.replace("- Open: Add the preview button to mobile.", "- Open: Add"),
                 "is not an open `- [ ]` item")


def test_checkbox_in_work_log_fails():
    assert_fails(GOOD.replace("- Open: Add the preview", "- [ ] Add the preview"),
                 "checkboxes live only in ## Open loops")


def test_unindented_continuation_and_rule_lines_fail():
    assert_fails(GOOD.replace("- Added a preview button. Deployed.", "- Added a preview button.\nDeployed."),
                 "one bullet per line")
    assert_fails(GOOD.replace("### **Notifications**", "---\n\n### **Notifications**"), "one bullet per line")


def test_items_after_a_rule_in_open_loops_are_not_hidden():
    prev = GOOD.replace("(Web App, since Jun 2)\n", "(Web App, since Jun 2)\n\n---\n\n"
                        "- [ ] Hidden follow-up. (Web App, since Jun 1)\n", 1)
    _, out = run_open_loops(note_path(vault_with({"2026-06-01": prev}), "2026-06-02"))
    assert "Hidden follow-up." in [c["text"] for c in out["carry"]], out
    assert_fails(prev, "is not a `- [ ]` / `- [x]` item")


def test_heading_inside_code_fence_does_not_split_a_section():
    text = GOOD.replace("- Refs: PR #41, `home.tsx`", "- Refs: PR #41\n```\n## not a heading\n```")
    assert not any("unexpected sections" in p for p in lint(text)), lint(text)


def test_wrapped_bullet_fails():
    assert_fails(GOOD.replace(" Fix: lock each job (PR #42).", "\n  Fix: lock each job (PR #42)."),
                 "one bullet per line")


def test_closed_item_needs_done_or_dropped():
    text = GOOD.replace("(Web App, since Jun 2)\n",
                        "(Web App, since Jun 2)\n- [x] Pick a font. (Web App, since May 30)\n", 1)
    assert_fails(text, "needs `done Mon D` or `dropped Mon D: reason`")
    ok = text.replace("(Web App, since May 30)", "(Web App, since May 30, done Jun 2)")
    assert lint(ok) == [], lint(ok)
    upper = ok.replace("- [x] Pick", "- [X] Pick")
    assert lint(upper) == [], lint(upper)


def test_frontmatter_projects_exact_order_no_extras():
    swapped = GOOD.replace('  - "[[Web App]]"\n  - "Notifications"', '  - "Notifications"\n  - "[[Web App]]"')
    assert_fails(swapped, "must list each block once, in order")
    extra = GOOD.replace('  - "Notifications"', '  - "Notifications"\n  - "Ghost"')
    assert_fails(extra, "must list each block once, in order")


def test_legacy_section_is_rejected():
    assert_fails(GOOD + "\n## Next\n\n- something\n", "unexpected sections")


def test_trailing_spaces_in_heading_ok():
    text = GOOD.replace("## Open loops\n", "## Open loops  \n")
    assert lint(text) == [], lint(text)


def test_open_loop_needs_tag():
    assert_fails(GOOD.replace(" (Web App, since Jun 2)", ""), "has no `(Project, since Mon D)` tag")


def test_open_loops_cannot_be_empty():
    assert_fails(GOOD.replace("- [ ] Add the preview button to mobile. (Web App, since Jun 2)\n", ""),
                 "## Open loops is empty")


def test_label_must_be_in_frontmatter():
    assert_fails(GOOD.replace('  - "Notifications"\n', ""), "must list each block once")


def test_sections_in_order():
    work = GOOD[GOOD.index("## Work log"):GOOD.index("## Open loops")]
    loops = GOOD[GOOD.index("## Open loops"):]
    swapped = GOOD[:GOOD.index("## Work log")] + loops + "\n" + work
    assert_fails(swapped, "sections out of order")


def test_refs_must_be_last():
    assert_fails(GOOD.replace("- Refs: PR #41, `home.tsx`\n", "")
                 .replace("- Added a preview button. Deployed.\n",
                          "- Refs: PR #41\n- Added a preview button. Deployed.\n"),
                 "`- Refs:` must be the last bullet")


def test_hand_typed_heading_fails():
    assert_fails(GOOD.replace("### **Notifications**", "### Notifications"), "Work log heading")


def test_banned_phrase_and_dash_fail_full_lint():
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as f:
        f.write(GOOD.replace("Added a preview button.", "Added a non-trivial preview button \u2014 nice."))
    args = type("A", (), {"notes": [f.name], "allow_legacy": False, "loops_json": None})
    with contextlib.redirect_stderr(io.StringIO()) as err:
        assert dg.cmd_lint(args) == 1
    os.unlink(f.name)
    assert "non-trivial" in err.getvalue() and "em/en dash" in err.getvalue(), err.getvalue()


def lint_errors(text: str, **kw) -> str:
    path = note_path(vault_with({**kw.get("earlier", {}), "2026-06-02": text}), "2026-06-02")
    args = type("A", (), {"notes": [path], "allow_legacy": kw.get("allow_legacy", False), "loops_json": None})
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
        assert dg.cmd_lint(args) == (1 if err.getvalue() else 0)
    return err.getvalue()


def test_project_names_may_hold_a_dash_or_a_banned_word():
    for name in ("delve", "Foo \u2013 Bar", "Leveraging (v2)"):
        note = GOOD.replace("Web App", name).replace("Notifications", f"{name} 2").replace(
            "- Refs: PR #41", f"- See [[{name}]] and [[{name}|the page]].\n- Refs: PR #41")
        assert lint_errors(note) == "", lint_errors(note)
        inline = re.sub(r'projects:\n  - ("[^"]*")\n  - ("[^"]*")', r"projects: [\1, \2]", note)
        assert "projects: [" in inline and lint_errors(inline) == "", lint_errors(inline)


def test_project_names_do_not_let_banned_words_into_the_prose():
    note = GOOD.replace("Web App", "delve")
    for old, new, line in (
        ("Made the home page", "We delve into the home page", 14),
        ("Made the home page", 'Projects: "delve"', 14),
        ("- Added a preview button.", "- Added a delve button.", 21),
        ("- Added a preview button.", "- **delve** (2 days): a button.", 21),
        ("[[delve]]\n\n- Outcome: The home page", "[[delve]]\n\n- Outcome: The delve page", 20),
        ("- [ ] Add the preview button to mobile. (delve, since Jun 2)",
         "- [ ] Add the preview button to mobile. (delve, since Jun 2; delve again)", 33),
        ("tags: [pulse, daily]", "tags: [pulse, delve]", 3),
        ("PR #41", "[[Web App|delve deeper]]", 24),
        ("PR #41", "[[delve|delve deeper]]", 24),
        ("PR #41", "[[delve#We delve in]]", 24),
        ("PR #41", "[[This delve works]]", 24),
        ("### [[delve]]", "### [[delve|We delve in]]", 18),
        ("(delve, since Jun 2)", "(We delve in, since Jun 2)", 33)):
        errors = lint_errors(note.replace(old, new))
        assert f"line {line}: AI-tell phrase 'delve'" in errors, (new, errors)
    assert "line 14: em/en dash" in lint_errors(GOOD.replace("Made the", "Made \u2013 the"))


def test_a_carried_item_may_name_a_project_that_only_the_previous_note_has():
    for name in ("delve", "Foo \u2013 Bar"):
        loop = f"- [ ] Call Sam. ({name}, since Jun 1)"
        today = GOOD + loop + "\n"
        worked_on = GOOD.replace("Web App", name)
        legacy = worked_on.split("## Open loops")[0] + "## Next\n\n- Call Sam.\n"
        carried = GOOD.replace("- [ ] Add the preview button to mobile. (Web App, since Jun 2)", loop)
        for earlier in (carried, legacy):
            errors = lint_errors(today, earlier={"2026-06-01": earlier})
            assert errors == "", errors
        assert "line 34" in lint_errors(today)


def test_allow_legacy_skips_structure_only_for_old_notes():
    legacy = "---\nx: 1\n---\n\n# Old\n\n## Summary\n\nS.\n\n## Work log\n\n## Next\n\n- Ship\n"
    root = vault_with({"2026-05-01": legacy, "2026-05-02": legacy.replace("Ship", "Ship \u2014 now")})
    run = lambda d, legacy_ok: dg.cmd_lint(type("A", (), {"notes": [note_path(root, d)],
                                                          "allow_legacy": legacy_ok, "loops_json": None}))
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        assert run("2026-05-01", True) == 0
        assert run("2026-05-01", False) == 1
        assert run("2026-05-02", True) == 1


def test_banned_phrase_inside_code_is_fine():
    code = "Added a preview button in `non-trivial-check.sh`.\n\n```\ndelve \u2014 deeper\n```\n"
    errors = lint_errors(GOOD.replace("Added a preview button. Deployed.\n", code))
    assert errors == "", errors


def test_writing_guide_names_every_banned_phrase_and_passes_the_lint():
    with open(os.path.join(REPO, "skills", "shared", "humanizer.md"), encoding="utf-8") as f:
        guide = f.read()
    listed = re.search(r"^- Banned phrases: (.*?)\.$", guide, re.M | re.S)
    assert listed, "humanizer.md has no `Banned phrases:` list"
    assert re.findall(r"`([^`]+)`", listed.group(1)) == sys.modules["common"].BANNED_WORDS
    assert not sys.modules["common"].DASH_RE.search(guide)
    assert not sys.modules["common"].BANNED_RE.search(dg.strip_code(guide))


PREV = GOOD.replace('date: "2026-06-02"', 'date: "2026-06-01"').replace(
    "- [ ] Add the preview button to mobile. (Web App, since Jun 2)",
    "- [ ] Add the preview button to mobile. (Web App, since Jun 2)\n"
    "- [ ] Write the release notes. (Web App, since May 20)\n"
    "- [x] Pick a session length. (Web App, since May 29, done Jun 1)")


def test_dropped_carry_item_fails():
    root = vault_with({"2026-06-01": PREV})
    assert_fails(GOOD, "open loop from 2026-06-01.md is missing", root=root)


def test_carry_check_is_not_a_substring_match():
    prev = GOOD.replace("- [ ] Add the preview button to mobile. (Web App, since Jun 2)",
                        "- [ ] Add the preview button. (Web App, since May 30)")
    root = vault_with({"2026-06-01": prev})
    assert_fails(GOOD, "open loop from 2026-06-01.md is missing", root=root)


def test_closed_in_existing_must_stay_closed():
    closed = ["- [x] Add the preview button to mobile. (Web App, since Jun 2, done Jun 2)"]
    problems = dg.lint_structure(GOOD, note_path(vault_with({}), "2026-06-02"), closed)
    assert any("must stay closed" in p for p in problems), problems


def test_carried_item_is_not_repeated_as_open_bullet():
    prev = GOOD.replace('date: "2026-06-02"', 'date: "2026-06-01"')
    root = vault_with({"2026-06-01": prev})
    assert_fails(GOOD, "carried items stay in ## Open loops only", root=root)


def test_prefix_must_be_exact():
    assert_fails(GOOD.replace("- Decided: keep", "- **Decided:** keep"), "write the prefix exactly as `- Decided:`")
    assert_fails(GOOD.replace("- Bug: some", "- bug: some"), "write the prefix exactly as `- Bug:`")


def test_previous_note_ignores_non_month_folders_and_undated_notes():
    root = vault_with({"2026-06-01": PREV})
    os.makedirs(os.path.join(root, "archive"))
    with open(os.path.join(root, "archive", "2026-06-01.md"), "w", encoding="utf-8") as f:
        f.write(PREV.replace("release notes", "archived notes"))
    assert dg.previous_note(note_path(root, "2026-06-02")).endswith(os.path.join("2026-06", "2026-06-01.md"))
    assert dg.previous_note(os.path.join(root, "2026-06", "draft.md")) is None


def test_carry_item_kept_or_closed_passes():
    root = vault_with({"2026-06-01": PREV})
    kept = GOOD.replace("- Open: Add the preview button to mobile.\n", "").replace(
        "(Web App, since Jun 2)\n", "(Web App, since Jun 2)\n- [ ] Write the release notes. (Web App, since May 20)\n", 1)
    assert lint(kept, root=root) == [], lint(kept, root=root)
    closed = kept.replace("- [ ] Write the release notes. (Web App, since May 20)",
                          "- [x] Write the release notes. (Web App, since May 20, dropped Jun 2: stale)")
    assert lint(closed, root=root) == [], lint(closed, root=root)


def run_open_loops(path: str) -> tuple[int, dict | None]:
    args = type("A", (), {"note": path})
    with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
        rc = dg.cmd_open_loops(args)
    return rc, json.loads(out.getvalue()) if rc == 0 else None


def lint_after_redo(before: str, after: str) -> str:
    """What lint reports for `after` when it replaces the existing note `before`."""
    root = vault_with({"2026-06-02": before})
    path, loops = note_path(root, "2026-06-02"), os.path.join(root, "loops.json")
    _, out = run_open_loops(path)
    with open(loops, "w", encoding="utf-8") as f:
        json.dump(out, f)
    with open(path, "w", encoding="utf-8") as f:
        f.write(after)
    args = type("A", (), {"notes": [path], "allow_legacy": False, "loops_json": loops})
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
        assert dg.cmd_lint(args) == (1 if err.getvalue() else 0)
    return err.getvalue()


def test_a_redone_note_must_keep_the_same_open_text_of_each_project():
    app = GOOD + "- [ ] Fix login. (App, since Jun 2)\n"
    errors = lint_after_redo(app + "- [ ] Fix login. (Site, since Jun 2)\n", app)
    assert errors.count("already open in this note is missing") == 1, errors
    assert "(Site, since Jun 2)" in errors and "(App, since Jun 2)" not in errors, errors


def test_a_redone_note_may_keep_an_open_item_of_a_project_without_a_block():
    name = "Foo \u2013 Bar"
    item = f"- [ ] Call Sam. ({name}, since Jun 1)\n"
    errors = lint_after_redo(GOOD.replace("Notifications", name) + item, GOOD + item)
    assert errors == "", errors


def test_open_loops_json():
    root = vault_with({"2026-05-31": GOOD, "2026-06-01": PREV})
    _, out = run_open_loops(note_path(root, "2026-06-02"))
    assert out["previous_note"].endswith("2026-06-01.md"), out
    texts = {c["text"]: c for c in out["carry"]}
    assert set(texts) == {"Add the preview button to mobile.", "Write the release notes."}, texts
    assert texts["Write the release notes."]["age_days"] == 13, texts
    assert texts["Write the release notes."]["project"] == "Web App", texts
    assert out["legacy_next"] == [] and out["closed_in_existing"] == [], out


def test_open_loops_keeps_closed_items_and_reads_legacy_next():
    legacy = "---\nx: 1\n---\n\n# Old\n\n## Summary\n\nS.\n\n## Work log\n\n## Next\n\n- Ship the beta\n"
    root = vault_with({"2026-06-01": legacy,
                       "2026-06-02": GOOD.replace("- [ ] Add the preview button to mobile. (",
                                                  "- [X] Add the preview button to mobile. (")})
    _, out = run_open_loops(note_path(root, "2026-06-02"))
    assert out["legacy_next"] == ["Ship the beta"], out
    assert out["carry"] == [], out
    assert out["closed_in_existing"] == ["- [X] Add the preview button to mobile. (Web App, since Jun 2)"], out
    assert run_open_loops(os.path.join(root, "2026-06", "draft.md")) == (1, None)


def test_a_redone_note_gets_its_own_open_items_back_and_must_keep_them():
    item = "- [ ] Add the preview button to mobile. (Web App, since Jun 2)"
    done = "- [x] Add the preview button to mobile. (Web App, since Jun 2, done Jun 3)"
    later = GOOD.replace("- Open: Add the preview button to mobile.\n", "").replace(item, done)
    root = vault_with({"2026-06-02": GOOD, "2026-06-03": later})
    path = note_path(root, "2026-06-02")
    _, out = run_open_loops(path)
    assert out["open_in_existing"] == [item] and out["closed_in_existing"] == [], out
    loops = os.path.join(root, "loops.json")
    with open(loops, "w", encoding="utf-8") as f:
        json.dump(out, f)
    run = lambda: dg.cmd_lint(type("A", (), {"notes": [path], "allow_legacy": False, "loops_json": loops}))
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
        assert run() == 0, err.getvalue()
        with open(path, "w", encoding="utf-8") as f:
            f.write(GOOD.replace("Add the preview button to mobile.", "Put the preview button on phones."))
        assert run() == 1
    assert "already open in this note is missing" in err.getvalue(), err.getvalue()
    with open(path, "w", encoding="utf-8") as f:
        f.write(GOOD)
    assert "CARRIED" not in carry_forward(path)
    assert dg.read_note(note_path(root, "2026-06-03")) == later


def test_since_age_wraps_the_year():
    assert dg.since_age("Dec 30", "2027-01-02") == 3
    assert dg.since_age("Jun 2", "2026-06-02") == 0
    assert dg.since_age("Foo 9", "2026-06-02") is None
    assert dg.since_age("Feb 29", "2029-01-03") == 309


def carry_forward(path: str) -> str:
    with contextlib.redirect_stdout(io.StringIO()) as out:
        assert dg.cmd_carry_forward(type("A", (), {"note": path})) == 0
    return out.getvalue()


def loop_states(root: str, date: str) -> dict[str, str]:
    return {i["text"]: i["state"] for i in dg.loop_items(dg.loops_of(note_path(root, date)))}


def test_carry_forward_after_backfill():
    later = GOOD.replace("- Open: Add the preview button to mobile.\n", "").replace(
        "- [ ] Add the preview button to mobile. (Web App, since Jun 2)", "- None.")
    closed = "- [x] Write the release notes. (Web App, since May 20, done Jun 4)"
    root = vault_with({"2026-06-01": PREV, "2026-06-03": later,
                       "2026-06-04": later.replace("- None.", closed),
                       "2026-06-05": later.replace("\n", "\r\n")})
    assert "CARRIED" in carry_forward(note_path(root, "2026-06-01"))
    items = lambda d: loop_states(root, d)
    assert items("2026-06-03") == {"Add the preview button to mobile.": "open", "Write the release notes.": "open"}
    assert items("2026-06-04") == {"Write the release notes.": "done", "Add the preview button to mobile.": "open"}
    assert items("2026-06-05") == {"Add the preview button to mobile.": "open"}
    with open(note_path(root, "2026-06-05"), encoding="utf-8", newline="") as f:
        raw = f.read()
    assert raw.count("\n") == raw.count("\r\n") > 0
    for d in ("2026-06-03", "2026-06-04", "2026-06-05"):
        problems = lint(dg.read_note(note_path(root, d)), root=root, date=d)
        assert problems == [], (d, problems)
    assert "CARRIED" not in carry_forward(note_path(root, "2026-06-01"))
    assert "no later note" in carry_forward(note_path(root, "2026-06-05"))


def test_backfill_that_closes_an_item_closes_it_in_later_notes():
    later = GOOD.replace("- Open: Add the preview button to mobile.\n", "")
    extra = later.replace("(Web App, since Jun 2)\n",
                          "(Web App, since Jun 2)\n- [ ] Call Sam. (Web App, since Jun 3)\n", 1)
    backfill = later.replace("- [ ] Add the preview button to mobile. (Web App, since Jun 2)",
                             "- [x] Add the preview button to mobile. (Web App, since Jun 2, done Jun 3)")
    root = vault_with({"2026-06-03": backfill, "2026-06-04": later, "2026-06-05": extra})
    out = carry_forward(note_path(root, "2026-06-03"))
    assert out.count("CLOSED 1 item(s)") == 2, out
    items = lambda d: loop_states(root, d)
    assert items("2026-06-04") == {} and "- None." in dg.loops_of(note_path(root, "2026-06-04"))
    assert items("2026-06-05") == {"Call Sam.": "open"}
    for d in ("2026-06-04", "2026-06-05"):
        problems = lint(dg.read_note(note_path(root, d)), root=root, date=d)
        assert problems == [], (d, problems)
    assert "CLOSED" not in carry_forward(note_path(root, "2026-06-03"))


def test_closing_a_carried_item_in_a_later_note_removes_it_from_the_notes_after():
    item = "- [ ] Add the preview button to mobile. (Web App, since Jun 2)"
    later = GOOD.replace("- Open: Add the preview button to mobile.\n", "").replace(item, "- None.")
    root = vault_with({"2026-06-02": GOOD, "2026-06-03": later, "2026-06-04": later, "2026-06-05": later})
    out = carry_forward(note_path(root, "2026-06-02"))
    assert out.count("CARRIED 1 item(s)") == 3 and out.count(f"\n  {item}") == 3, out
    done_on = note_path(root, "2026-06-04")
    text = dg.read_note(done_on)
    with open(done_on, "w", encoding="utf-8") as f:
        f.write(text.replace(item, item.replace("[ ]", "[x]").replace("Jun 2)", "Jun 2, done Jun 4)")))
    out = carry_forward(done_on)
    assert "CARRIED" not in out and out.count("CLOSED 1 item(s)") == 1, out
    states = [[(i["text"], i["state"]) for i in dg.loop_items(dg.loops_of(note_path(root, f"2026-06-0{d}")))]
              for d in (3, 4, 5)]
    text = "Add the preview button to mobile."
    assert states == [[(text, "open")], [(text, "done")], []], states
    for d in ("2026-06-02", "2026-06-03", "2026-06-04", "2026-06-05"):
        problems = lint(dg.read_note(note_path(root, d)), root=root, date=d)
        assert problems == [], (d, problems)
    assert carry_forward(note_path(root, "2026-06-02")) == ""


def with_loops(*loops: str, opened: dict[str, str] = {}) -> str:
    text = GOOD.replace("- Open: Add the preview button to mobile.\n", "")
    if "Web App" in opened:
        text = text.replace("- Refs: PR #41", f"- Open: {opened['Web App']}\n- Refs: PR #41")
    if "Notifications" in opened:
        text = text.replace("(PR #42).\n", f"(PR #42).\n- Open: {opened['Notifications']}\n")
    return text.split("## Open loops")[0] + "## Open loops\n\n" + "\n".join(loops or ["- None."]) + "\n"


APP = "Update the README. (Web App, since Jun 1"
ALERTS = "Update the README. (Notifications, since Jun 1"


def test_same_text_in_two_projects_is_two_open_loops():
    root = vault_with({"2026-06-01": with_loops(f"- [ ] {APP})", f"- [ ] {ALERTS})")})
    both = with_loops(f"- [x] {APP}, done Jun 2)", f"- [ ] {ALERTS})")
    assert lint(both, root=root) == [], lint(both, root=root)
    assert_fails(with_loops(f"- [x] {APP}, done Jun 2)"), "is missing", root=root)
    assert_fails(with_loops(f"- [ ] {APP})"), "(Notifications)", root=root)
    assert_fails(with_loops("- [ ] Update the README. (Web App, since Jun 2)"), "is missing",
                 root=vault_with({"2026-06-01": with_loops(f"- [ ] {ALERTS})")}))


def test_closed_item_may_be_open_in_another_project():
    path = note_path(vault_with({}), "2026-06-02")
    closed = [f"- [x] {APP}, done Jun 2)"]
    good = with_loops(f"- [ ] {ALERTS})", closed[0])
    assert dg.lint_structure(good, path, closed) == [], dg.lint_structure(good, path, closed)
    bad = with_loops(f"- [ ] {APP})", f"- [x] {ALERTS}, done Jun 2)")
    assert any("must stay closed" in p for p in dg.lint_structure(bad, path, closed))
    twice = [closed[0], "- [x] Update the README. (Web App, since Jun 2, done Jun 2)"]
    assert dg.lint_structure(with_loops(*twice), path, twice) == []


def test_new_open_bullet_may_repeat_the_text_of_another_projects_item():
    root = vault_with({"2026-06-01": with_loops(f"- [ ] {ALERTS})")})
    opened = {"Web App": "Update the README."}
    good = with_loops(f"- [ ] {ALERTS})", "- [ ] Update the README. (Web App, since Jun 2)", opened=opened)
    assert lint(good, root=root) == [], lint(good, root=root)
    assert_fails(with_loops(f"- [ ] {ALERTS})", opened=opened), "is not an open `- [ ]` item", root=root)
    assert_fails(with_loops(f"- [ ] {ALERTS})", opened={"Notifications": "Update the README."}),
                 "carried items stay in ## Open loops only", root=root)
    assert_fails(with_loops("- [ ] Update the README. (Web App, since Jun 2)",
                            opened={**opened, "Notifications": "Update the README."}), "'Notifications'")


def test_untagged_and_renamed_items_in_older_notes_still_match():
    untagged = vault_with({"2026-06-01": with_loops("- [ ] Update the README.")})
    assert lint(with_loops(f"- [ ] {APP})"), root=untagged) == []
    renamed = vault_with({"2026-06-01": with_loops("- [ ] Update the README. (web-app, since Jun 1)")})
    for loop in (f"- [ ] {APP})", "- [x] Update the README. (WEB-APP, since Jun 1, done Jun 2)"):
        assert lint(with_loops(loop), root=renamed) == [], loop
    closed = ["- [x] Update the README."]
    note = with_loops(f"- [ ] {ALERTS})", f"- [x] {APP}, done Jun 2)")
    assert dg.lint_structure(note, note_path(vault_with({}), "2026-06-02"), closed) == []


def test_backfill_changes_only_its_own_projects_item_in_later_notes():
    root = vault_with({"2026-06-02": with_loops(f"- [x] {APP}, done Jun 2)", f"- [ ] {ALERTS})"),
                       "2026-06-03": with_loops(f"- [ ] {APP})", f"- [ ] {ALERTS})"),
                       "2026-06-04": with_loops(f"- [ ] {APP})"),
                       "2026-06-05": with_loops("- [x] Update the README.")})
    out = carry_forward(note_path(root, "2026-06-02"))
    projects = lambda d: [(i["project"], i["state"]) for i in dg.loop_items(dg.loops_of(note_path(root, d)))]
    assert projects("2026-06-03") == [("Notifications", "open")], out
    assert projects("2026-06-04") == [], out
    assert projects("2026-06-05") == [(None, "done")], out
    reopened = with_loops(f"- [x] {APP}, done Jun 2)", "- [ ] Update the README. (Web App, since Jun 2)")
    root = vault_with({"2026-06-02": reopened, "2026-06-03": with_loops(f"- [ ] {APP})")})
    assert "CLOSED 1 item(s)" in carry_forward(note_path(root, "2026-06-02"))
    root = vault_with({"2026-06-02": with_loops(f"- [ ] {APP})", f"- [ ] {ALERTS})"),
                       "2026-06-03": with_loops(f"- [ ] {APP})")})
    carry_forward(note_path(root, "2026-06-02"))
    assert projects("2026-06-03") == [("Web App", "open"), ("Notifications", "open")]


def test_backfill_closes_an_item_whose_project_was_renamed_later():
    old, new = "Update the README. (web-app, since Jun 1", "Update the README. (Web App, since Jun 1"
    done, other = f"- [x] {old}, done Jun 2)", f"- [ ] {ALERTS})"
    for closed, later, left in (
        ([done], [f"- [ ] {new})"], []),
        ([f"- [x] {old}, dropped Jun 2: not needed)"], [f"- [ ] {new})"], []),
        ([done, other], [other, f"- [ ] {new})"], ["Notifications"]),
        ([done], ["- [ ] Update the README. (Web App, since Jun 2)"], ["Web App"]),
        ([done], [other, f"- [ ] {new})"], ["Notifications", "Web App"]),
        ([done], [f"- [x] {new}, done Jun 3)", other], ["Notifications"]),
        ([done, f"- [ ] {new})"], [f"- [ ] {new})"], ["Web App"]),
        ([done, "- [ ] Update the README. (alerts, since Jun 1)"], [other], ["Notifications", "alerts"])):
        backfilled = with_loops(*closed).replace("[[Web App]]", "[[web-app]]")
        root = vault_with({"2026-06-02": backfilled, "2026-06-03": with_loops(*later),
                           "2026-06-04": with_loops(*later)})
        out = carry_forward(note_path(root, "2026-06-02"))
        for date in ("2026-06-03", "2026-06-04"):
            projects = [i["project"] for i in dg.open_items(dg.loops_of(note_path(root, date)))]
            assert projects == left, (closed, later, projects, out)


def test_backfill_keeps_another_projects_item_with_the_same_text():
    done, open_alerts = "- [x] Update the README. (A, since Jun 1, done Jun 2)", f"- [ ] {ALERTS})"
    worked_on_alerts = with_loops(done)
    alerts_only_in_loops = with_loops(done, "- [ ] Call Sam. (Notifications, since Jun 1)").replace(
        "### **Notifications**", "### **A**")
    closed_twice = with_loops(done, done).replace("[[Web App]]", "[[A]]").replace("**Notifications**", "**B**")
    for backfilled, later in ((worked_on_alerts, [open_alerts]), (alerts_only_in_loops, [open_alerts]),
                              (closed_twice, [f"- [ ] {APP})", open_alerts])):
        root = vault_with({"2026-06-02": backfilled, "2026-06-03": with_loops(*later)})
        out = carry_forward(note_path(root, "2026-06-02"))
        left = [item["line"] for item in dg.open_items(dg.loops_of(note_path(root, "2026-06-03")))]
        assert set(later) <= set(left), (later, left, out)


def test_an_item_reopened_later_is_not_closed_by_a_backfill():
    backfill = GOOD.replace("- Open: Add the preview button to mobile.\n", "").replace(
        "- [ ] Add the preview button to mobile. (Web App, since Jun 2)",
        "- [x] Add the preview button to mobile. (Web App, since Jun 2, done Jun 3)")
    reopened = GOOD.replace("since Jun 2)", "since Jun 5)")
    root = vault_with({"2026-06-03": backfill, "2026-06-05": reopened})
    assert "CLOSED" not in carry_forward(note_path(root, "2026-06-03"))


def test_check_links_resolves_pages_outside_the_scanned_folder():
    root = tempfile.mkdtemp()
    os.makedirs(os.path.join(root, "Daily", "2026-06"))
    os.makedirs(os.path.join(root, "Projects"))
    with open(os.path.join(root, "Daily", "2026-06", "2026-06-02.md"), "w", encoding="utf-8") as f:
        f.write("See [[Web App]] and [[Daily/2026-06/other|x]].\n")
    with open(os.path.join(root, "Daily", "2026-06", "other.md"), "w", encoding="utf-8") as f:
        f.write("Back to [[2026-06-02]].\n")
    with open(os.path.join(root, "Projects", "Web App.md"), "w", encoding="utf-8") as f:
        f.write("# Web App\n\n[[Missing]]\n")
    run = lambda sub: dg.cmd_check_links(type("A", (), {"vault": root, "subfolder": sub}))
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        assert run("Daily") == 0
        assert run(None) == 1


def write_files(files: dict[str, str]) -> str:
    root = tempfile.mkdtemp()
    for rel, text in files.items():
        os.makedirs(os.path.dirname(os.path.join(root, rel)), exist_ok=True)
        with open(os.path.join(root, rel), "w", encoding="utf-8") as f:
            f.write(text)
    return root


def link_errors(files: dict[str, str]) -> str:
    args = type("A", (), {"vault": write_files(files), "subfolder": "Pulse"})
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
        assert dg.cmd_check_links(args) == (1 if err.getvalue() else 0)
    return err.getvalue()


def test_a_label_links_to_a_page_whose_name_differs_only_in_case():
    root = write_files({"Web App.md": "x", "Caf\u00e9.md": "x"})
    for label, want in (("web app", "[[Web App]]"), ("Web App", "[[Web App]]"), ("CAF\u00c9", "[[Caf\u00e9]]"),
                        ("web", "**web**"), ("../x", "**../x**")):
        assert common.render_label(label, root) == want, (label, common.render_label(label, root))
    assert common.render_label("web app", os.path.join(root, "missing")) == "**web app**"
    assert common.render_label("web app", None) == "**web app**"


def test_check_links_ignores_case_like_obsidian_does():
    files = {"Pulse/Projects/Web App.md": "# Web App\n", "Pulse/Daily/a.md": "[[web app]] [[pulse/projects/WEB APP]]\n"}
    assert link_errors(files) == ""
    assert "DEAD LINK  [[web apps]]" in link_errors({**files, "Pulse/Daily/a.md": "[[web apps]] [[a]]\n"})


def test_check_links_finds_images_and_other_attachments():
    files = {"Pulse/Daily/a.md": "![[shot.png]] ![[Shot.PNG|300]] [[report.pdf#page=2]] [[files/report.pdf]]\n",
             "attachments/shot.png": "x", "files/report.pdf": "x"}
    assert link_errors(files) == ""
    for missing in ("attachments/shot.png", "files/report.pdf"):
        errors = link_errors({k: v for k, v in files.items() if k != missing})
        assert f"DEAD LINK  [[{os.path.basename(missing)}]]" in errors, errors


def test_check_links_does_not_take_a_file_without_an_extension_for_a_page():
    files = {"Pulse/Daily/a.md": "[[web]] [[x/web]] [[a]]\n", "x/web": "x", "LICENSE": "x"}
    errors = link_errors(files)
    assert "DEAD LINK  [[web]]" in errors and "DEAD LINK  [[x/web]]" in errors, errors
    assert "DEAD LINK  [[LICENSE]]" in link_errors({**files, "Pulse/Daily/a.md": "[[LICENSE]] [[a]]\n"})
    assert link_errors({**files, "Pulse/Projects/web.md": "x", "x/web.md": "x"}) == ""


def test_labels_are_cleaned_and_a_bad_date_is_a_clean_error():
    assert dg.clean_label('say "hi" a*b') == "say hi a b"
    assert dg.clean_label("client/server: v2") == "client server v2"
    assert dg.clean_label("Web App (beta)") == "Web App (beta)"
    assert dg.clean_label("***") == "Misc"
    with contextlib.redirect_stderr(io.StringIO()) as err:
        assert dg.cmd_fetch(type("A", (), {"date": "2026-13-01", "include_today": False})) == 2
    assert "--date must be" in json.loads(err.getvalue())["error"]


def test_a_date_is_a_real_day_written_as_yyyy_mm_dd():
    assert common.parse_day("2028-02-29", "--date").isoformat() == "2028-02-29"
    for bad in ("2026-6-2", "2026-02-30", "20260602", "2026-06-02\n", "2026-06-02T00", "\u0662026-06-02"):
        for check in (common.parse_day, lambda value, name: dg.resolve_date(value, common.timezone.utc)):
            try:
                assert False, (bad, check(bad, "--date"))
            except ValueError as error:
                assert str(error) == f"--date must be a real date as YYYY-MM-DD, got {bad!r}", error


def test_section_headings_typed_with_other_capitals_still_count():
    by_hand = PREV.replace("## Open loops", "## Open Loops").replace("## Work log", "## Work Log")
    root = vault_with({"2026-06-01": by_hand})
    _, out = run_open_loops(note_path(root, "2026-06-02"))
    assert [c["text"] for c in out["carry"]] == ["Add the preview button to mobile.", "Write the release notes."], out
    assert_fails(GOOD, "open loop from 2026-06-01.md is missing", root=root)
    assert lint(by_hand, date="2026-06-01") == [], lint(by_hand, date="2026-06-01")
    root = vault_with({"2026-06-01": PREV, "2026-06-02": with_loops().replace("## Open loops", "## Open Loops")})
    assert "CARRIED 2 item(s)" in carry_forward(note_path(root, "2026-06-01"))
    assert list(loop_states(root, "2026-06-02").values()) == ["open", "open"]


def test_carry_forward_writes_past_an_inline_fence():
    for fence in ("```make x```", "```\n## Open loops\n```", "```make x``` and ```make y```"):
        note = with_loops().replace("- Refs: PR #41", f"- Refs: PR #41\n{fence}")
        root = vault_with({"2026-06-01": PREV, "2026-06-02": note})
        assert "CARRIED 2 item(s)" in carry_forward(note_path(root, "2026-06-01"))
        assert list(loop_states(root, "2026-06-02").values()) == ["open", "open"], fence
        assert fence in dg.read_note(note_path(root, "2026-06-02"))


def test_carry_forward_skips_legacy_notes_and_fenced_headings():
    legacy = "---\nx: 1\n---\n\n# Old\n\n## Summary\n\nS.\n\n## Work log\n\n## Next\n\n- Ship\n"
    fenced = GOOD.replace("- Refs: PR #41, `home.tsx`", "- Refs: PR #41\n```\n## Open loops\n```")
    root = vault_with({"2026-06-01": PREV, "2026-06-02": legacy, "2026-06-03": fenced})
    out = carry_forward(note_path(root, "2026-06-01"))
    assert "2026-06-02.md predates Open loops, skipped" in out, out
    assert dg.read_note(note_path(root, "2026-06-02")) == legacy
    assert "Write the release notes." in dg.loops_of(note_path(root, "2026-06-03"))
    assert "```\n## Open loops\n```" in dg.read_note(note_path(root, "2026-06-03"))


def test_fetch_reads_whole_day_and_marks_only_new_rows():
    rows = [{"_id": "a", "ts": 1780394400000, "message": "build the export", "response": "done",
             "project": "web", "projectPath": "/u/web", "sessionId": "s", "processed": True},
            {"_id": "b", "ts": 1780398000000, "message": "fix the cron", "response": "fixed",
             "project": "tmp", "projectPath": "/tmp", "sessionId": "s", "processed": False},
            {"_id": "c", "ts": 1780398100000, "message": "ok", "response": "", "project": "web",
             "projectPath": "/u/web", "sessionId": "s", "processed": False}]
    home = tempfile.mkdtemp()
    with open(os.path.join(home, "project-labels.yaml"), "w", encoding="utf-8") as f:
        f.write('mappings:\n  web: Web App\nnoise_patterns:\n  - regex: "^tmp$"\n')
    seen = {}

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout):
        seen["url"] = req.full_url
        return Resp(json.dumps({"rows": rows}).encode())

    env = {"PULSE_HOME": home, "CONVEX_URL": "https://x.example", "CONVEX_TOKEN": "t", "PULSE_TZ": "UTC"}
    old_env, old_open = {k: os.environ.get(k) for k in env}, dg.urlopen
    os.environ.update(env)
    dg.urlopen = fake_urlopen
    try:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            assert dg.cmd_fetch(type("A", (), {"date": "2026-06-02", "include_today": False})) == 0
    finally:
        dg.urlopen = old_open
        for k, v in old_env.items():
            os.environ.pop(k) if v is None else os.environ.__setitem__(k, v)
    got = json.loads(out.getvalue())
    assert "/all?" in seen["url"], seen
    assert got["row_ids"] == ["b", "c"] and got["new_row_count"] == 2, got
    assert got["event_count"] == 2 and [b["project"] for b in got["buckets"]] == ["Web App"], got


def with_fake_convex(fn, respond, **extra_env):
    """Run fn() with Convex creds set and urlopen replaced; returns the requests seen."""
    seen = []

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout):
        seen.append(req)
        return Resp(json.dumps(respond(req)).encode())

    env = {"PULSE_HOME": tempfile.mkdtemp(), "CONVEX_URL": "https://x.example",
           "CONVEX_TOKEN": "t", "PULSE_TZ": "UTC", **extra_env}
    old_env, old_open = {k: os.environ.get(k) for k in env}, dg.urlopen
    os.environ.update(env)
    dg.urlopen = fake_urlopen
    try:
        fn()
    finally:
        dg.urlopen = old_open
        for k, v in old_env.items():
            os.environ.pop(k) if v is None else os.environ.__setitem__(k, v)
    return seen


def run_pending(now, rows, days=14, limit=3, broken=None):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    def respond(req):
        url = urlparse(req.full_url)
        assert url.path == "/unprocessed" and req.get_header("Authorization") == "Bearer t", req.full_url
        q = parse_qs(url.query)
        start, end = int(q["startTs"][0]), int(q["endTs"][0])
        windows.append((start, end))
        if start in (broken or {}):
            raise broken[start]
        return {"rows": [{"_id": str(ts), "ts": ts} for ts in rows if start <= ts < end]}

    windows, result = [], {}
    out, err = io.StringIO(), io.StringIO()

    def run():
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            result["rc"] = dg.cmd_pending(type("A", (), {"days": days, "limit": limit}))

    old_datetime, old_tz = dg.datetime, dg.get_tz
    dg.datetime, dg.get_tz = Clock, lambda cfg: now.tzinfo
    try:
        with_fake_convex(run, respond)
    finally:
        dg.datetime, dg.get_tz = old_datetime, old_tz
    return result["rc"], out.getvalue().split("\n")[:-1], err.getvalue(), windows


def ms(*when, tz=timezone.utc) -> int:
    return int(datetime(*when, tzinfo=tz).timestamp() * 1000)


def test_pending_lists_missed_days_oldest_first_without_today():
    now = datetime(2026, 6, 10, 4, 7, tzinfo=timezone.utc)
    rows = [ms(2026, 6, 10, 1), ms(2026, 6, 9, 23, 59), ms(2026, 6, 7), ms(2026, 6, 7, 9), ms(2026, 5, 26, 12)]
    rc, dates, err, windows = run_pending(now, rows)
    assert (rc, dates, err) == (0, ["2026-06-07", "2026-06-09"], ""), (rc, dates, err)
    assert len(windows) == 14 and all(end - start == 86400000 for start, end in windows), windows
    assert run_pending(now, rows, days=15)[1] == ["2026-05-26", "2026-06-07", "2026-06-09"]


def test_pending_keeps_the_most_recent_days_when_over_the_limit():
    now = datetime(2026, 6, 10, 4, 7, tzinfo=timezone.utc)
    rows = [ms(2026, 6, d, 12) for d in range(1, 10)]
    assert run_pending(now, rows)[1] == ["2026-06-07", "2026-06-08", "2026-06-09"]
    assert run_pending(now, rows, limit=1)[1] == ["2026-06-09"]


def test_pending_prints_nothing_when_all_is_digested():
    now = datetime(2026, 6, 10, 4, 7, tzinfo=timezone.utc)
    assert run_pending(now, [ms(2026, 6, 10, 2)])[:3] == (0, [], "")


def test_pending_reports_a_day_it_cannot_check_and_still_lists_the_others():
    now = datetime(2026, 6, 10, 4, 7, tzinfo=timezone.utc)
    rows = [ms(2026, 6, 9, 12), ms(2026, 6, 7, 12)]
    refused = HTTPError("https://x.example", 500, "boom", {}, None)
    rc, dates, err, windows = run_pending(now, rows, broken={ms(2026, 6, 8): refused})
    assert (rc, dates, len(windows)) == (1, ["2026-06-07", "2026-06-09"], 14), (rc, dates, windows)
    assert json.loads(err) == {"error": "fetch failed: HTTP Error 500: boom", "date": "2026-06-08"}, err


def test_pending_stops_at_the_first_timeout_or_connection_error():
    now = datetime(2026, 6, 10, 4, 7, tzinfo=timezone.utc)
    rows = [ms(2026, 6, 9, 12), ms(2026, 6, 7, 12)]
    for error in (socket.timeout("timed out"), URLError("no route to host"), ConnectionResetError("reset")):
        rc, dates, err, windows = run_pending(now, rows, broken={ms(2026, 6, 8): error})
        assert (rc, dates, len(windows)) == (1, ["2026-06-09"], 2), (error, rc, dates, len(windows))
        assert json.loads(err)["date"] == "2026-06-08" and "older days were not checked" in err, err


def test_pending_refuses_days_or_limit_below_one():
    for option in ("--days", "--limit"):
        for value in ("0", "-3"):
            with patch.object(sys, "argv", ["digest.py", "pending", option, value]), \
                    patch.object(dg, "cmd_pending", lambda args: 0), \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                try:
                    dg.main()
                    raise AssertionError(f"{option} {value} was accepted")
                except SystemExit as e:
                    assert e.code == 2 and "must be 1 or more" in err.getvalue(), err.getvalue()


def test_pending_uses_local_days_of_23_and_25_hours():
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("Europe/Berlin")
    except Exception:
        print("   skipped: no timezone data on this machine")
        return
    hour = 3600000
    for day, hours in ((datetime(2026, 3, 29), 23), (datetime(2026, 10, 25), 25)):
        last, after = day + timedelta(hours=23, minutes=59), day + timedelta(days=1)
        now = (after + timedelta(hours=4)).replace(tzinfo=tz)
        rows = [int(t.replace(tzinfo=tz).timestamp() * 1000) for t in (last, after)]
        _, dates, _, windows = run_pending(now, rows)
        assert dates == [day.strftime("%Y-%m-%d")], dates
        assert windows[0][1] - windows[0][0] == hours * hour, windows[0]
        assert all(older[1] == newer[0] for newer, older in zip(windows, windows[1:])), windows


def test_pending_without_credentials_or_https_is_an_error():
    now = datetime(2026, 6, 10, 4, 7, tzinfo=timezone.utc)
    for creds, needle in (((None, None), "no CONVEX_URL"), (("http://x.example", "t"), "https://")):
        with patch.object(sys.modules["common"], "load_convex_env", lambda: creds):
            rc, dates, err, windows = run_pending(now, [ms(2026, 6, 9)])
        assert (rc, dates, windows) == (2, [], []) and needle in json.loads(err)["error"], (rc, err)


def test_install_probe_row_is_marked_but_never_digested():
    rows = [{"_id": "p", "ts": 1780394400000, "message": "pulse install verification probe",
             "project": "pulse-install", "projectPath": "/", "sessionId": "install-verify",
             "processed": False}]
    out = io.StringIO()

    def run():
        with contextlib.redirect_stdout(out):
            assert dg.cmd_fetch(type("A", (), {"date": "2026-06-02", "include_today": False})) == 0

    with_fake_convex(run, lambda req: {"rows": rows})
    got = json.loads(out.getvalue())
    assert got["event_count"] == 0 and got["buckets"] == [] and got["row_ids"] == ["p"], got


def fetch_day(days_ago: int, home: str, force: bool = False):
    date = (datetime.now(common.timezone.utc) - timedelta(days=days_ago)).strftime("%Y-%m-%d")
    out, err, codes = io.StringIO(), io.StringIO(), []

    def run():
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            codes.append(dg.cmd_fetch(type("A", (), {"date": date, "include_today": False, "force": force})))

    with open(os.path.join(home, "config.yaml"), "w", encoding="utf-8") as f:
        f.write(f"notes_repo: '{home}'\n")
    with_fake_convex(run, lambda req: {"rows": [], "retentionDays": None}, PULSE_HOME=home, PULSE_TZ="UTC",
                     NOTES_REPO="", PULSE_VAULT_SUBFOLDER="")
    return date, codes[0], out.getvalue(), err.getvalue()


def test_fetch_refuses_to_rebuild_an_old_day_that_has_a_note():
    home = tempfile.mkdtemp()
    old, code, out, _ = fetch_day(30, home)
    assert code == 0 and json.loads(out)["date"] == old
    recent, _, _, _ = fetch_day(29, home)
    for date in (old, recent):
        folder = os.path.join(home, "Pulse", "Daily", date[:7])
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, f"{date}.md"), "w", encoding="utf-8") as f:
            f.write(GOOD)
    _, code, out, err = fetch_day(30, home)
    assert code == 2 and not out, (code, out)
    message = json.loads(err)
    assert "Nothing was changed" in message["error"] and message["date"] == old, err
    assert "--force" not in message["error"] and "Only the user can" in message["error"], err
    assert fetch_day(30, home, force=True)[1] == 0
    assert fetch_day(29, home)[1] == 0
    assert fetch_day(31, home)[1] == 0


def test_a_day_is_old_30_days_after_it_started_whatever_the_clocks_did():
    class SpringForward(tzinfo):
        def utcoffset(self, moment):
            return timedelta(hours=2 if moment.replace(tzinfo=None) >= datetime(2026, 3, 29, 2) else 1)

        def dst(self, moment):
            return self.utcoffset(moment) - timedelta(hours=1)

    zone = SpringForward()
    assert not dg.rows_may_be_deleted("2026-03-10", datetime(2026, 4, 9, 0, 59, tzinfo=zone))
    assert dg.rows_may_be_deleted("2026-03-10", datetime(2026, 4, 9, 1, 0, tzinfo=zone))


def test_mark_processed_batches_by_500():
    ids = [f"id{i}" for i in range(1200)]
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump({"row_ids": ids}, f)
    out = io.StringIO()

    def run():
        with contextlib.redirect_stdout(out):
            assert dg.cmd_mark_processed(type("A", (), {"digest_json": f.name})) == 0

    seen = with_fake_convex(run, lambda req: {"ok": True})
    os.unlink(f.name)
    sent = [json.loads(r.data)["ids"] for r in seen]
    assert [len(b) for b in sent] == [500, 500, 200] and sum(sent, []) == ids, [len(b) for b in sent]
    assert all(r.full_url == "https://x.example/mark-processed" and r.get_method() == "POST"
               and r.get_header("Authorization") == "Bearer t" for r in seen)
    assert "marked 1200 row(s)" in out.getvalue(), out.getvalue()


def test_mark_processed_with_no_rows_sends_nothing():
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump({"row_ids": []}, f)

    def run():
        with contextlib.redirect_stdout(io.StringIO()):
            assert dg.cmd_mark_processed(type("A", (), {"digest_json": f.name})) == 0

    assert with_fake_convex(run, lambda req: {"ok": True}) == []
    os.unlink(f.name)


def test_mark_processed_stops_on_a_failed_batch():
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump({"row_ids": [f"id{i}" for i in range(600)]}, f)
    calls = []

    def respond(req):
        calls.append(1)
        if len(calls) == 2:
            raise OSError("boom")
        return {"ok": True}

    err = io.StringIO()

    def run():
        with contextlib.redirect_stderr(err):
            assert dg.cmd_mark_processed(type("A", (), {"digest_json": f.name})) == 1

    with_fake_convex(run, respond)
    os.unlink(f.name)
    assert "after 500 of 600" in err.getvalue(), err.getvalue()


def test_load_labels_reads_noise_patterns():
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as f:
        f.write('mappings:\n  web: Web App\nfallback: Misc\nnoise_patterns:\n'
                '  - regex: "^(tmp|scratch.*)$"\npath_patterns:\n'
                '  - regex: "/work/infra"\n    label: Infra\n')
    labels = dg.load_labels(f.name)
    os.unlink(f.name)
    assert labels["noise_patterns"] == [{"regex": "^(tmp|scratch.*)$"}], labels
    assert labels["path_patterns"] == [{"regex": "/work/infra", "label": "Infra"}], labels
    assert labels["mappings"] == {"web": "Web App"}, labels


def write_with_prefix(path: str, text: str, prefix: bytes) -> None:
    with open(path, "wb") as f:
        f.write(prefix + text.encode("utf-8"))


def test_load_labels_gives_the_same_result_with_a_bom():
    text = ('fallback: Misc\nmappings:\n  web: Web App\nnoise_patterns:\n'
            '  - regex: "^tmp$"\n')
    with tempfile.TemporaryDirectory() as root:
        plain, bom = os.path.join(root, "plain.yaml"), os.path.join(root, "bom.yaml")
        write_with_prefix(plain, text, b"")
        write_with_prefix(bom, text, b"\xef\xbb\xbf")
        assert dg.load_labels(bom) == dg.load_labels(plain) == {
            "mappings": {"web": "Web App"}, "fallback": "Misc",
            "path_patterns": [], "noise_patterns": [{"regex": "^tmp$"}]}


def test_read_config_gives_the_same_result_with_a_bom():
    text = 'timezone: Europe/Madrid\nnotes_repo: "/u/notes"\n'
    with tempfile.TemporaryDirectory() as root:
        plain, bom = os.path.join(root, "plain.yaml"), os.path.join(root, "bom.yaml")
        write_with_prefix(plain, text, b"")
        write_with_prefix(bom, text, b"\xef\xbb\xbf")
        assert common.read_config(bom) == common.read_config(plain) == {
            "timezone": "Europe/Madrid", "notes_repo": "/u/notes"}


def test_load_convex_env_reads_a_file_that_starts_with_a_bom():
    text = "CONVEX_URL=https://example.invalid\nCONVEX_TOKEN=fake\n"
    with tempfile.TemporaryDirectory() as home:
        write_with_prefix(os.path.join(home, ".env"), text, b"\xef\xbb\xbf")
        with patch.dict(os.environ, {"PULSE_HOME": home}, clear=True):
            assert common.load_convex_env() == ("https://example.invalid", "fake")


def test_noise_folder_takes_session_label():
    labels = {"mappings": {"web": "Web App"}, "fallback": "Misc",
              "noise_patterns": [{"regex": "^(tmp|scratch.*)$"}],
              "path_patterns": [{"regex": "/work/infra/", "label": "Infra"}]}
    ev = lambda ts, cwd, session: dg.normalize({"ts": ts, "projectPath": cwd, "sessionId": session,
                                                "project": re.split(r"[/\\]", cwd)[-1]})
    events = [
        ev(100, "/home/u/web", "s1"),
        ev(200, "/tmp", "s1"),
        ev(300, "/home/u/api", "s2"),
        ev(900, "/home/u/scratch-2", "s2"),
        ev(400, "/work/infra/tmp", "s3"),
        ev(500, "C:\\Users\\u\\tmp", "s4"),
    ]
    assert dg.resolve_labels(events, labels) == ["Web App", "Web App", "api", "api", "Infra", "Misc"]


def test_mapping_beats_noise_pattern_and_bad_regex_warns():
    labels = {"mappings": {"repo": "Pulse"}, "fallback": "Misc",
              "noise_patterns": [{"regex": "^(tmp|repo)$"}, {"regex": "("}], "path_patterns": []}
    events = [{"ts": 1, "cwd": "/u/repo", "project": "repo", "session": "s"}]
    with contextlib.redirect_stderr(io.StringIO()) as err:
        assert dg.resolve_labels(events, labels) == ["Pulse"]
        assert not common.is_noise_folder({"cwd": "/u/x", "project": "x"}, labels)
    assert "bad regex" in err.getvalue(), err.getvalue()


def test_config_values_keep_a_hash_inside_quotes_or_without_a_space():
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as f:
        f.write('# header\nnotes_repo: "/u/my notes #1"\nhub_prefix: Pulse  # trailing\n'
                "vault_subfolder: C#/Daily\nempty:\n")
    cfg = sys.modules["common"].read_config(f.name)
    os.unlink(f.name)
    assert cfg == {"notes_repo": "/u/my notes #1", "hub_prefix": "Pulse", "vault_subfolder": "C#/Daily"}, cfg


def test_read_config_reads_a_timezone_on_a_line_that_starts_with_a_bom():
    with tempfile.TemporaryDirectory() as root:
        path = os.path.join(root, "config.yaml")
        write_with_prefix(path, 'timezone: Europe/Madrid\nnotes_repo: "/u/notes"\n', b"\xef\xbb\xbf")
        assert common.read_config(path)["timezone"] == "Europe/Madrid"


def test_label_comments_keep_hash_in_values():
    assert common.strip_comment('  "C# Tools": Tools  # note') == '  "C# Tools": Tools  '
    assert common.strip_comment('  - regex: "^tmp#?$"') == '  - regex: "^tmp#?$"'
    assert common.strip_comment("# whole line") == ""
    assert common.strip_comment("  bobs-app: Bob's App  # personal") == "  bobs-app: Bob's App  "


def test_tag_allows_parentheses_in_project():
    line = "- [ ] Ship it. (Web App (beta), since Jun 2)"
    assert dg.LOOP_TAG_RE.search(line).group("project") == "Web App (beta)"
    assert dg.loop_text(line) == "Ship it."


def test_tag_allows_parentheses_and_full_month_names_after_since():
    for tag, project, since in (
        ("(Alerts, since Jun 2, done Jun 5 (PR #42))", "Alerts", "Jun 2"),
        ("(Alerts, since Jun 2; retried Jun 3 (failed), done Jun 5 (PR #42))", "Alerts", "Jun 2"),
        ("(Web App (beta), since June 2, dropped June 5: replaced (see #9))", "Web App (beta)", "Jun 2"),
        ("(Alerts, since May 12)", "Alerts", "May 12")):
        item = common.read_loop(f"- [x] Load test (staging). {tag}")
        assert item["text"] == "Load test (staging).", (tag, item)
        assert (item["project"], item["since"]) == (project, since), (tag, item)
    for line in ("- [ ] Load test. (Alerts, since Release 2)", "- [ ] Load test. (Alerts, since Jun 2) again"):
        item = common.read_loop(line)
        assert (item["text"], item["project"], item["since"]) == (line[6:], None, None), item
    assert common.read_loop("- None.") is None


def test_loop_state_tells_done_from_dropped():
    for mark, progress, state in (
        (" ", "", "open"), (" ", "; dropped the first plan", "open"),
        ("x", "", "done"), ("X", ", done Jun 5", "done"), ("x", "; dropped the cache, done Jun 5", "done"),
        ("x", ", dropped Jun 5: stale", "dropped"), ("x", ", dropped Jun 5: replaced, done by Sam", "dropped"),
        ("x", "; retried Jun 3 (failed), dropped June 5: not needed", "dropped"),
        ("x", "; retried, done with half, dropped Jun 2: replaced", "dropped"),
        ("x", "; retried, dropped the cache, done Jun 5", "done"),
        ("x", ", dropped: not needed", "dropped")):
        line = f"- [{mark}] Load test. (Alerts, since Jun 2{progress})"
        assert common.read_loop(line)["state"] == state, line
    assert common.read_loop("- [x] Load test, dropped")["state"] == "done"


def test_closed_item_with_parentheses_or_a_full_month_passes_lint():
    closed = GOOD.replace("- Open: Add the preview button to mobile.\n", "").replace(
        "- [ ] Add the preview button to mobile. (Web App, since Jun 2)",
        "- [x] Add the preview button to mobile. (Web App, since May 30, done Jun 2 (PR #42))")
    assert lint(closed) == [], lint(closed)
    closed = closed.replace("since May 30, done Jun 2 (PR #42)", "since May 30, done June 2")
    assert lint(closed) == [], lint(closed)


def test_full_month_name_has_an_age_and_closes_later_items():
    assert dg.since_age("June 2", "2026-06-09") == 7
    assert dg.since_age("September 30", "2026-10-01") == 1
    later = GOOD.replace("- Open: Add the preview button to mobile.\n", "")
    backfill = later.replace("- [ ] Add the preview button to mobile. (Web App, since Jun 2)",
                             "- [x] Add the preview button to mobile. (Web App, since June 2, done Jun 3)")
    root = vault_with({"2026-06-03": backfill, "2026-06-04": later})
    assert "CLOSED 1 item(s)" in carry_forward(note_path(root, "2026-06-03"))


def test_defer_today_before_noon_only():
    morning, evening = datetime(2026, 6, 2, 9), datetime(2026, 6, 2, 18)
    assert dg.defer_today("2026-06-02", morning, False)
    assert not dg.defer_today("2026-06-02", morning, True)
    assert not dg.defer_today("2026-06-02", evening, False)
    assert not dg.defer_today("2026-06-01", morning, False)


def test_fetch_and_pending_explain_refused_token_without_printing_it():
    token = "synthetic-" + "private-token"
    error = HTTPError("https://example.invalid/" + token, 401, token, {}, None)
    now = datetime(2026, 6, 10, 4, 7, tzinfo=timezone.utc)
    rc, _, pending_error, _ = run_pending(now, [], broken={ms(2026, 6, 8): error})
    pending_message = json.loads(pending_error)["error"]
    with patch.object(dg, "load_config", return_value={}), \
            patch.object(dg, "get_tz", return_value=timezone.utc), \
            patch.object(dg, "convex_creds", return_value=("https://example.invalid", token, None)), \
            patch.object(dg, "day_rows", side_effect=error), \
            contextlib.redirect_stderr(io.StringIO()) as err:
        fetch_rc = dg.cmd_fetch(type("A", (), {"date": "2026-06-08", "include_today": False}))
    fetch_message = json.loads(err.getvalue())["error"]
    assert rc == fetch_rc == 1
    assert pending_message == fetch_message
    assert "backend does not accept" in fetch_message
    assert "python3 skills/setup/install.py" in fetch_message
    assert token not in pending_error + err.getvalue()


def test_fetch_preserves_other_http_error_text():
    error = HTTPError("https://example.invalid", 500, "boom", {}, None)
    with patch.object(dg, "load_config", return_value={}), \
            patch.object(dg, "get_tz", return_value=timezone.utc), \
            patch.object(dg, "convex_creds", return_value=("https://example.invalid", "synthetic", None)), \
            patch.object(dg, "day_rows", side_effect=error), \
            contextlib.redirect_stderr(io.StringIO()) as err:
        assert dg.cmd_fetch(type("A", (), {"date": "2026-06-08"})) == 1
    assert json.loads(err.getvalue())["error"] == "fetch failed: HTTP Error 500: boom"


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"OK {t.__name__}")
    print(f"\n{len(tests)} passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Tests for the weekly synth (skills/synth/synth.py).

Stdlib only, no test framework: plain asserts, runnable directly.

    python3 tests/test_synth.py

Covers that the synth parses the digest's daily-note layout and reports each
open loop's latest state for the week.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
from unittest.mock import patch

from test_digest import GOOD, REPO, load, note_path

sy = load("synth", os.path.join(REPO, "skills", "synth", "synth.py"))


def test_synth_parses_new_layout():
    summary, blocks = sy.parse_note(GOOD)
    assert summary.startswith("Made the home page faster"), summary
    assert [(b["project"], b["bold"]) for b in blocks] == [("Web App", False), ("Notifications", True)]
    assert blocks[0]["bullets"][0].startswith("Outcome: "), blocks[0]["bullets"]
    assert len(blocks[1]["bullets"]) == 2, blocks[1]["bullets"]


def test_synth_reports_latest_loop_state_for_the_week():
    root = tempfile.mkdtemp()
    days = {"2026-06-08": "- [ ] Ship it. (Web App (beta), since Jun 8)\n- [ ] Call Sam. (Web App, since Jun 8)",
            "2026-06-09": "- [x] Ship it. (Web App (beta), since Jun 8, done Jun 9)\n"
                          "- [ ] Call Sam. (Web App, since Jun 8)",
            "2026-06-10": "- [ ] Call Sam. (Web App, since Jun 8; tried Jun 10)"}
    for date, loops in days.items():
        os.makedirs(os.path.join(root, date[:7]), exist_ok=True)
        with open(note_path(root, date), "w", encoding="utf-8") as f:
            f.write(GOOD.split("## Open loops")[0] + "## Open loops\n\n" + loops + "\n")
    week = os.path.join(root, "week.json")
    with open(week, "w", encoding="utf-8") as f:
        json.dump({"notes_repo_dir": root, "notes": [f"{d[:7]}/{d}.md" for d in days]}, f)
    with contextlib.redirect_stdout(io.StringIO()) as out:
        sy.cmd_buckets(type("A", (), {"week_json": week, "projects_dir": None}))
    assert json.loads(out.getvalue())["open_loops"] == [
        "- [x] Ship it. (Web App (beta), since Jun 8, done Jun 9)",
        "- [ ] Call Sam. (Web App, since Jun 8; tried Jun 10)"]


def buckets_of(notes: dict[str, str | bytes]) -> tuple[int, dict | None]:
    root = tempfile.mkdtemp()
    for date, text in notes.items():
        os.makedirs(os.path.join(root, date[:7]), exist_ok=True)
        with open(note_path(root, date), "wb") as f:
            f.write(text if isinstance(text, bytes) else text.encode("utf-8"))
    week = os.path.join(root, "week.json")
    with open(week, "w", encoding="utf-8") as f:
        json.dump({"notes_repo_dir": root, "notes": [f"{d[:7]}/{d}.md" for d in notes]}, f)
    with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
        code = sy.cmd_buckets(type("A", (), {"week_json": week, "projects_dir": None}))
    return code, json.loads(out.getvalue()) if code == 0 else None


def loops_in(*days: str) -> list[str]:
    notes = {f"2026-06-{8 + i:02d}": GOOD.split("## Open loops")[0] + "## Open loops\n\n" + loops + "\n"
             for i, loops in enumerate(days)}
    return buckets_of(notes)[1]["open_loops"]


def test_open_loops_keep_items_with_nested_parentheses_a_full_month_or_no_tag():
    progress = "- [ ] Load test. (Alerts, since Jun 8; retried Jun 9 (failed))"
    assert loops_in("- [ ] Load test. (Alerts, since Jun 8)", progress) == [progress]
    assert loops_in("- [ ] Review. (Alerts, since June 8)", "- [x] Review. (Alerts, since Jun 8, done Jun 9)") == [
        "- [x] Review. (Alerts, since Jun 8, done Jun 9)"]
    assert loops_in("- [ ] Call Sam. (since Jun 8)") == ["- [ ] Call Sam. (since Jun 8)"]


def test_open_loops_keep_the_same_text_in_two_projects_apart():
    alerts, web = "- [ ] Update the README. (Alerts, since Jun 8)", "- [ ] Update the README. (Web, since Jun 8)"
    done = "- [x] Update the README. (Web, since Jun 8, done Jun 9)"
    assert loops_in(f"{alerts}\n{web}") == [alerts, web]
    assert loops_in(f"{alerts}\n{web}", f"{alerts}\n{done}") == [alerts, done]
    assert loops_in(f"{alerts}\n{web}", done) == [alerts, done]


def test_open_loops_follow_an_item_that_got_its_tag_or_a_new_project_name_later():
    done = "- [x] Call Sam. (Web App, since Jun 8, done Jun 9)"
    assert loops_in("- [ ] Call Sam.", done) == [done]
    assert loops_in("- [ ] Call Sam. (web-app, since Jun 8)", done) == [done]


def test_buckets_ignores_fenced_code():
    fenced = GOOD.replace("- Added a preview button. Deployed.",
                          "- Added a preview button. Deployed.\n```\n### **Ghost**\n- ghost bullet\n"
                          "## Summary\nfake summary\n```")
    _, out = buckets_of({"2026-06-09": fenced})
    assert sorted(out["buckets"]) == ["Notifications", "Web App"], sorted(out["buckets"])
    assert out["daily_summaries"][0]["summary"] == "Made the home page faster and fixed dropped alerts."


def test_buckets_reads_a_note_with_bad_bytes():
    code, out = buckets_of({"2026-06-09": GOOD.encode("utf-8").replace(b"faster", b"fast\xe9r")})
    assert code == 0 and "Web App" in out["buckets"], out


def test_buckets_fails_when_a_listed_note_is_missing():
    root = tempfile.mkdtemp()
    week = os.path.join(root, "week.json")
    with open(week, "w", encoding="utf-8") as f:
        json.dump({"notes_repo_dir": root, "notes": ["2026-06/2026-06-09.md"]}, f)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
        assert sy.cmd_buckets(type("A", (), {"week_json": week, "projects_dir": None})) == 1
    assert "were not found" in err.getvalue(), err.getvalue()


def coverage(labels: list[str] | dict[str, dict], body: str) -> int:
    root = tempfile.mkdtemp()
    with open(os.path.join(root, "b.json"), "w", encoding="utf-8") as f:
        json.dump({"buckets": labels if isinstance(labels, dict) else {label: {} for label in labels}}, f)
    with open(os.path.join(root, "w.md"), "w", encoding="utf-8") as f:
        f.write("---\ntype: weekly\n---\n\n# Week\n\nHeadline about June.\n\n" + body +
                "\n## Sources\n\nx\n\n---\n\nPart of [[Pulse Weekly 2026-06|June 2026]]\n")
    args = type("A", (), {"buckets": os.path.join(root, "b.json"),
                          "weekly_note": os.path.join(root, "w.md"), "ignore": None})
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return sy.cmd_coverage(args)


def test_coverage_needs_the_project_at_the_start_of_a_bullet():
    worked = "## What you worked on\n\n- **Web App** (2 days): it now talks to the Billing API.\n"
    assert coverage(["Web App", "Billing API"], worked) == 1
    assert coverage(["Web App", "Pulse"], worked) == 1
    assert coverage(["Web App", "June"], worked) == 1
    skipped = worked + "\n## What I skipped (and why)\n\n- Billing API (1 day): one quiet mention\n"
    assert coverage(["Web App", "Billing API", "Misc"], skipped) == 0
    assert coverage(["Infra (Terraform)"], "## What you worked on\n\n- [[Infra (Terraform)]] (1 day): x\n") == 0


def test_projects_that_differ_only_by_case_are_one_bucket():
    first, second = GOOD.replace("[[Web App]]", "**web app**"), GOOD
    _, out = buckets_of({"2026-06-08": first, "2026-06-09": second})
    assert {k: v["days"] for k, v in out["buckets"].items()} == {
        "web app": ["2026-06-08", "2026-06-09"], "Notifications": ["2026-06-08", "2026-06-09"]}, out["buckets"]


def test_coverage_accepts_the_page_name_the_label_renders_as():
    body = "## What you worked on\n\n- [[Web App]] (2 days): x\n"
    assert coverage({"web app": {"rendered": "[[Web App]]"}}, body) == 0
    assert coverage({"web app": {"rendered": "**web app**"}}, body) == 1


def test_default_week_is_the_last_finished_one_even_on_a_sunday():
    import datetime as real
    common = sys.modules["common"]

    class FakeDatetime(real.datetime):
        today = None

        @classmethod
        def now(cls, tz=None):
            return cls.today

    old = common.datetime
    common.datetime = FakeDatetime
    try:
        for today, want in ((real.datetime(2026, 7, 5, 23), "2026-06-28"),
                            (real.datetime(2026, 7, 6, 8), "2026-07-05"),
                            (real.datetime(2026, 7, 9, 8), "2026-07-05")):
            FakeDatetime.today = today
            assert sy.resolve_week_end(None, None).isoformat() == want, (today, want)
    finally:
        common.datetime = old


WEEKLY = """---
type: weekly
---

# Week of Jun 8 to Jun 14, 2026

Fixed the alerts.

## What you worked on

- **Web App** (2 days): shipped a faster home page

## Sources

Daily notes read: [[Pulse/Daily/2026-06/2026-06-08|Jun 8]]

---

Part of [[Pulse Weekly 2026-06|June 2026]]
"""


def weekly_lint(text: str, daily: str = GOOD) -> str:
    repo = tempfile.mkdtemp()
    os.makedirs(os.path.join(repo, "Pulse", "Daily", "2026-06"))
    with open(note_path(os.path.join(repo, "Pulse", "Daily"), "2026-06-08"), "w", encoding="utf-8") as f:
        f.write(daily)
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as f:
        f.write(text)
    with patch.dict(os.environ, {"NOTES_REPO": repo}), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
        code = sy.cmd_lint(type("A", (), {"notes": [f.name]}))
    os.unlink(f.name)
    assert (code == 0) == (err.getvalue() == ""), err.getvalue()
    return err.getvalue()


def test_weekly_lint():
    assert weekly_lint(WEEKLY) == ""
    assert weekly_lint(WEEKLY.replace("alerts.", "alerts.\n\n```\nlong \u2014 dash\n```")) == ""
    for change, needle in (
        (("## Sources", "### Sources"), "missing section: ## Sources"),
        (("## Sources", "## Next week\n\n- plan\n\n## Sources"), "unexpected sections"),
        (("Fixed the alerts.", "Kept leveraging the alerts."), "AI-tell phrase"),
        (("Fixed the alerts.", "Fixed \u2014 the alerts."), "em/en dash"),
        (("[[Pulse/Daily/2026-06/2026-06-08|Jun 8]]", "Jun 8"), "## Sources must link"),
        (("\n---\n\nPart of [[Pulse Weekly 2026-06|June 2026]]\n", ""), "footer"),
        (("# Week of Jun 8 to Jun 14, 2026\n", ""), "title"),
    ):
        assert needle in weekly_lint(WEEKLY.replace(*change)), needle


def test_weekly_lint_skips_project_names_but_not_the_prose():
    for name in ("delve", "Foo \u2013 Bar"):
        for label in (f"**{name}**", f"[[{name}]]"):
            note = WEEKLY.replace("**Web App**", label).replace(
                "## Sources", f"## What I skipped (and why)\n\n- {label}: one quiet mention\n\n## Sources")
            errors = weekly_lint(note, GOOD.replace("Web App", name))
            assert errors == "", errors
            assert "line " in weekly_lint(note)
    for label in ("**Shipped seamlessly \u2014 finally**", "[[Shipped seamlessly \u2014 finally]]"):
        for days in ("", " (3 days)"):
            errors = weekly_lint(WEEKLY.replace("- **Web App** (2 days)", f"- {label}{days}"))
            assert "AI-tell phrase 'seamlessly'" in errors and "em/en dash" in errors, errors
    for old, new in (("shipped a faster home page", "a delve into the home page"),
                     ("Fixed the alerts.", "- **delve** (2 days): alerts."),
                     ("- **Web App** (2 days)", "- Web App and **delve** (2 days)")):
        errors = weekly_lint(WEEKLY.replace(old, new), GOOD.replace("Web App", "delve"))
        assert "AI-tell phrase 'delve'" in errors, new


def test_weekly_lint_allows_configured_names_in_links_only():
    env = {"PULSE_VAULT_SUBFOLDER": "Log \u2013 delve/Daily", "PULSE_HUB_PREFIX": "Me \u2013 delve"}
    daily, hub = "[[Log \u2013 delve/Daily/2026-06/2026-06-08|Jun 8]]", "[[Me \u2013 delve Weekly 2026-06|June 2026]]"
    note = WEEKLY.replace("[[Pulse/Daily/2026-06/2026-06-08|Jun 8]]", daily).replace(
        "[[Pulse Weekly 2026-06|June 2026]]", hub)
    assert "em/en dash" in weekly_lint(note)
    with patch.dict(os.environ, env):
        assert weekly_lint(note) == "", weekly_lint(note)
        for old, new in (("|Jun 8]]", "|We delve \u2013 in]]"), ("|June 2026]]", "|We delve \u2013 in]]"),
                         ("Fixed the alerts.", "Me \u2013 delve Weekly 2026-06"),
                         ("Fixed the alerts.", "[[Me \u2013 delve in]]"),
                         ("Fixed the alerts.", "[[Log \u2013 delve/Daily/we delve]]")):
            errors = weekly_lint(note.replace(old, new))
            assert "em/en dash" in errors and "AI-tell phrase 'delve'" in errors, (new, errors)


def test_week_end_must_be_a_sunday():
    assert sy.resolve_week_end("2026-06-14", None).isoformat() == "2026-06-14"
    with contextlib.redirect_stderr(io.StringIO()) as err:
        try:
            sy.resolve_week_end("2026-07-01", None)
            raise AssertionError("a Wednesday was accepted")
        except SystemExit:
            pass
    assert "ends 2026-07-05" in err.getvalue(), err.getvalue()


def test_collect_with_missing_notes_folder_errors():
    root = tempfile.mkdtemp()
    missing = os.path.join(root, "no-notes")
    env = {"NOTES_REPO": missing, "PULSE_HOME": tempfile.mkdtemp()}
    args = type("A", (), {"week_end": "2026-06-14"})
    with patch.dict(os.environ, env), contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(io.StringIO()) as err:
        assert sy.cmd_collect(args) == 2
    message = err.getvalue()
    assert missing in message and "notes folder not found" in message, message
    assert "notes_repo" in message and "~/.pulse/config.yaml" in message, message
    assert not os.path.exists(missing)
    os.makedirs(missing)
    with patch.dict(os.environ, env), contextlib.redirect_stdout(io.StringIO()) as out:
        assert sy.cmd_collect(args) == 0
    assert json.loads(out.getvalue())["notes"] == [], out.getvalue()


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"OK {t.__name__}")
    print(f"\n{len(tests)} passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

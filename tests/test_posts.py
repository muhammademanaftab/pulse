#!/usr/bin/env python3
"""Tests for the post writer (skills/posts/posts.py).

Stdlib only, no test framework: plain asserts, runnable directly.

    python3 tests/test_posts.py
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
from unittest.mock import patch

from test_digest import GOOD, REPO, dg, load

po = load("posts", os.path.join(REPO, "skills", "posts", "posts.py"))

DRAFT = """---
type: posts
week_start: "2026-06-08"
week_end: "2026-06-14"
status: draft
tags: [pulse, posts]
---

# Post drafts, week of Jun 8 to Jun 14, 2026

## LinkedIn

Some of our alerts were never arriving. No error, nothing in the logs.

The cause was two workers picking up the same job.

#buildinpublic

## X

1/ Some of our alerts were never arriving. No error, nothing in the logs.

2/ Cause: two workers took the same job. Fix: one lock per job.

## Devlog

Fixing missing alerts

I added a lock per job because two workers could pick up the same alert.
The change prevents them from overwriting each other's result.

Next I plan to check the retry path.

## Sources

Written from [[Pulse/Weekly/2026-06/2026-06-14|Week of Jun 14]].

---

Part of [[Pulse Posts 2026-06|June 2026]]
"""


def fails(text: str, needle: str):
    problems = po.lint_post(text)
    assert any(needle in p for p in problems), (needle, problems)


def test_good_draft_passes():
    assert po.lint_post(DRAFT) == [], po.lint_post(DRAFT)


def test_unfilled_template_fails_lint():
    template = open(os.path.join(REPO, "skills", "posts", "templates", "posts.md"), encoding="utf-8").read()
    problems = po.lint_post(template)
    assert not any("sections must be" in p or "status: draft" in p for p in problems), problems
    assert any("placeholder" in p for p in problems) and any("week_end" in p for p in problems), problems


def test_x_length_counts_links_and_wide_characters_like_x_does():
    assert po.x_length("a" * 280) == 280
    assert po.x_length("see https://example.com/" + "p" * 200) == 4 + 23
    assert po.x_length("\U0001F680\U0001F680") == 4 and po.x_length("\u65e5\u672c") == 4
    fails(DRAFT.replace("2/ Cause:", "2/ " + "a" * 215 + " \U0001F680\U0001F680 Cause:"), "as X counts them")
    long_link = DRAFT.replace("Fix: one lock per job.", "Fix: https://example.com/" + "p" * 300)
    assert po.lint_post(long_link) == [], po.lint_post(long_link)


def test_first_comment_line_is_not_counted_and_cannot_be_the_whole_post():
    body = DRAFT.replace("#buildinpublic", "x" * 2800 + "\n\nFirst comment: https://example.com/" + "y" * 300)
    assert po.lint_post(body) == [], po.lint_post(body)
    only = DRAFT[:DRAFT.index("Some of our")] + "First comment: https://example.com\n\n" + DRAFT[DRAFT.index("## X"):]
    fails(only, "## LinkedIn is empty")


def test_frontmatter_and_footer_are_checked():
    fails(DRAFT.replace("type: posts", "type: weekly"), "type: posts")
    fails(DRAFT.replace('week_end: "2026-06-14"\n', ""), "week_end")
    fails(DRAFT.replace("status: draft", "status: posted\nstatus: draft"), "exactly one `status: draft`")
    fails(DRAFT.replace("# Post drafts, week of Jun 8 to Jun 14, 2026\n", ""), "title")
    fails(DRAFT.replace("[[Pulse/Weekly/2026-06/2026-06-14|Week of Jun 14]]", "[[Pulse Index]]"), "## Sources must link")
    fails(DRAFT.replace("Part of [[Pulse Posts 2026-06|June 2026]]\n", ""), "footer")
    quoted = DRAFT.replace("status: draft", 'status: "draft"')
    assert po.lint_post(quoted) == [], po.lint_post(quoted)
    assert po.lint_post("\ufeff" + DRAFT) == []


def test_more_markdown_hype_and_hashtag_cases():
    for markup in ("*italic* words", "__bold__ words", "~~gone~~", "[a link](https://x.com)", "<b>bold</b>"):
        fails(DRAFT.replace("The cause was", markup + ". The cause was"), "plain text")
    fails(DRAFT.replace("The cause was", "> quoted\n\nThe cause was"), "plain text")
    for hype in ("I'm excited to share this.", "A real game-changer.", "Thoughts?", "It is 10x faster."):
        fails(DRAFT.replace("The cause was", hype + " The cause was"), "post-style.md bans")
    links = DRAFT.replace("#buildinpublic", " ".join(f"https://a.com/#s{i}" for i in range(6)) + " C# 5 * 3")
    assert po.lint_post(links) == [], po.lint_post(links)
    fails(DRAFT.replace("#buildinpublic", "#caf\u00e9 #\u00e9t\u00e9 #\u00fcber #\u65e5\u672c #\u00f1 #\u00df"), "hashtags")


def test_quiet_week_form_passes():
    quiet = DRAFT[:DRAFT.index("Some of our")] + "No post this week: only dependency bumps.\n\n## X\n\n" \
        "1/ No post this week.\n\n## Devlog\n\nNo devlog this week: only dependency bumps.\n\n" \
        + DRAFT[DRAFT.index("## Sources"):]
    assert po.lint_post(quiet) == [], po.lint_post(quiet)


def test_length_limits():
    fails(DRAFT.replace("The cause was", "x" * 3001 + " The cause was"), "characters (max 3000)")
    fails(DRAFT.replace("2/ Cause:", "2/ " + "y" * 280 + " Cause:"), "## X post 2 is")
    ok = DRAFT.replace("2/ Cause: two workers took the same job. Fix: one lock per job.", "2/ " + "y" * 277)
    assert po.lint_post(ok) == [], po.lint_post(ok)


def test_thread_must_be_numbered_in_order():
    fails(DRAFT.replace("2/ Cause", "3/ Cause"), "must start with `2/ `")
    fails(DRAFT.replace("1/ Some", "Some"), "must start with `1/ `")


def test_drafts_are_plain_text():
    fails(DRAFT.replace("two workers picking", "**two workers** picking"), "plain text")
    fails(DRAFT.replace("2/ Cause:", "2/ See [[Web App]]. Cause:"), "plain text")
    fails(DRAFT.replace("nothing in the logs.\n\nThe cause", "nothing in `app.log`.\n\nThe cause"), "plain text")


def test_dash_banned_phrase_hashtags_and_status():
    fails(DRAFT.replace("No error, nothing", "No error — nothing"), "em/en dash")
    fails(DRAFT.replace("The cause was", "After leveraging logs, the cause was"), "AI-tell phrase")
    fails(DRAFT.replace("#buildinpublic", "#a1 #b2 #c3 #d4 #e5 #f6"), "hashtags")
    fails(DRAFT.replace("status: draft", "status: posted"), "status: draft")
    fails(DRAFT.replace("[[Pulse/Weekly/2026-06/2026-06-14|Week of Jun 14]]", "the weekly note"), "## Sources must link")


def test_sections_exact_and_not_empty():
    fails(DRAFT.replace("## X", "## Twitter"), "sections must be exactly")
    fails(DRAFT + "\n## Notes\n\nx\n", "sections must be exactly")
    empty = DRAFT[:DRAFT.index("## LinkedIn")] + "## LinkedIn\n\n## X\n\n" + DRAFT[DRAFT.index("## Devlog"):]
    fails(empty, "## LinkedIn is empty")
    fails(empty, "## X is empty")


def test_devlog_is_required_and_cannot_be_empty_or_reordered():
    before = DRAFT[:DRAFT.index("## Devlog")]
    after = DRAFT[DRAFT.index("## Sources"):]
    fails(before + after, "sections must be exactly")
    fails(before + "## Devlog\n\n" + after, "## Devlog is empty")
    fails(before + after + "\n## Devlog\n\nFixed alerts.\n", "sections must be exactly")
    fails(DRAFT.replace("Fixing missing alerts", "## Changes\n\nFixing missing alerts"), "sections must be exactly")


def test_devlog_allows_markdown_and_has_no_social_post_length_limit():
    body = "Fixing missing alerts\n\n- I added **one lock** before `send()`.\n\n" + "The retry path is next. " * 160
    draft = DRAFT[:DRAFT.index("## Devlog")] + "## Devlog\n\n" + body + "\n\n" + DRAFT[DRAFT.index("## Sources"):]
    assert len(body) > 3000
    assert po.lint_post(draft) == [], po.lint_post(draft)


def test_devlog_links_and_code_are_checked_like_prose():
    for text in ("See [[We delve \u2013 in]].", "See [[We delve \u2013 in|the page]].", "Ran `delve \u2013 in`.",
                 "```\ndelve \u2013 in\n```", "```\n\nWe delve \u2013 in.\n\n```"):
        draft = DRAFT.replace("Next I plan to check the retry path.", text)
        fails(draft, "AI-tell phrase 'delve'")
        fails(draft, "em/en dash")
    fails(DRAFT.replace("Next I plan", "Next I delve in and plan"), "AI-tell phrase 'delve'")
    fails(DRAFT.replace("Next I plan", "### **Delve deeper**\n\nNext I plan"), "AI-tell phrase 'Delve'")


def test_lint_allows_configured_names_in_links_only():
    draft = DRAFT.replace("[[Pulse/Weekly/", "[[Log \u2013 delve/Weekly/").replace(
        "[[Pulse Posts", "[[Me \u2013 delve Posts")
    fails(draft, "em/en dash")
    with patch.dict(os.environ, {"PULSE_WEEKLY_SUBFOLDER": "Log \u2013 delve/Weekly",
                                 "PULSE_HUB_PREFIX": "Me \u2013 delve"}):
        assert po.lint_post(draft) == [], po.lint_post(draft)
        for old, new in (("|Week of Jun 14]]", "|We delve \u2013 in]]"), ("|June 2026]]", "|We delve \u2013 in]]"),
                         ("Next I plan", "Me \u2013 delve Posts 2026-06"), ("Next I plan", "[[Me \u2013 delve in]]")):
            fails(draft.replace(old, new), "AI-tell phrase 'delve'")
            fails(draft.replace(old, new), "em/en dash")


def test_devlog_rejects_placeholders_hype_and_banned_style():
    for text, error in (("<short title>", "## Devlog still has template placeholder"),
                        ("Excited to share a fix", "## Devlog uses a phrase post-style.md bans"),
                        ("After leveraging logs", "AI-tell phrase"),
                        ("Alerts\u2014fixed", "em/en dash")):
        fails(DRAFT.replace("Fixing missing alerts", text), error)


def vault() -> str:
    root = tempfile.mkdtemp()
    for rel, text in {
        "Pulse/Daily/2026-06/2026-06-09.md": GOOD.replace('"2026-06-02"', '"2026-06-09"'),
        "Pulse/Weekly/2026-06/2026-06-14.md": "---\ntype: weekly\n---\n\n# Week\n\nFixed alerts.\n\n"
                                              "## Sources\n\n[[Pulse/Daily/2026-06/2026-06-09|Jun 9]]\n",
        "Pulse/Projects/Web App.md": "---\ntype: project\n---\n\n# Web App\n\nThe customer site.\n\n"
                                     "## Open\n\n- None.\n\n## Days worked\n\n"
                                     "- [[Pulse/Daily/2026-06/2026-06-09|Jun 9, 2026]]\n",
    }.items():
        os.makedirs(os.path.dirname(os.path.join(root, rel)), exist_ok=True)
        with open(os.path.join(root, rel), "w", encoding="utf-8") as f:
            f.write(text)
    return root


def collect(root: str, week_end: str) -> dict:
    old = {k: os.environ.get(k) for k in ("NOTES_REPO", "PULSE_HOME")}
    os.environ.update({"NOTES_REPO": root, "PULSE_HOME": tempfile.mkdtemp()})
    try:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            assert po.cmd_collect(type("A", (), {"week_end": week_end})) == 0
    finally:
        for k, v in old.items():
            os.environ.pop(k) if v is None else os.environ.__setitem__(k, v)
    return json.loads(out.getvalue())


def test_collect_gathers_the_week():
    root = vault()
    got = collect(root, "2026-06-14")
    assert got["week_start"] == "2026-06-08" and got["weekly_note"] == "Pulse/Weekly/2026-06/2026-06-14.md", got
    assert "Fixed alerts." in got["weekly_note_text"], got
    assert got["daily_notes"] == ["Pulse/Daily/2026-06/2026-06-09.md"], got
    assert got["post_path"] == os.path.join(os.path.realpath(root), "Pulse/Posts", "2026-06", "2026-06-14.md") \
        or got["post_path"] == os.path.join(root, "Pulse/Posts", "2026-06", "2026-06-14.md"), got
    assert got["existing_status"] is None, got
    os.makedirs(os.path.dirname(got["post_path"]))
    with open(got["post_path"], "w", encoding="utf-8") as f:
        f.write(DRAFT.replace("status: draft", "status: posted"))
    assert collect(root, "2026-06-14")["existing_status"] == "posted"
    assert got["posts_hub_prefix"] == "Pulse Posts" and got["posts_index"] == "Pulse Posts Index.md", got
    assert got["projects"] == [
        {"project": "Web App", "page": "Pulse/Projects/Web App.md", "about": "The customer site."},
        {"project": "Notifications", "page": None, "about": ""}], got


def test_collect_finds_a_page_whose_name_differs_only_in_case():
    root = vault()
    with open(os.path.join(root, "Pulse/Daily/2026-06/2026-06-10.md"), "w", encoding="utf-8") as f:
        f.write(GOOD.replace("Web App", "web app"))
    os.remove(os.path.join(root, "Pulse/Daily/2026-06/2026-06-09.md"))
    pages = {p["project"]: p["page"] for p in collect(root, "2026-06-14")["projects"]}
    assert pages == {"web app": "Pulse/Projects/Web App.md", "Notifications": None}, pages


def test_collect_without_a_weekly_note():
    got = collect(vault(), "2026-06-21")
    assert got["weekly_note"] is None and got["weekly_note_text"] == "" and got["daily_notes"] == [], got


def test_post_links_is_idempotent_and_the_graph_is_whole():
    root = vault()
    got = collect(root, "2026-06-14")
    os.makedirs(os.path.dirname(got["post_path"]))
    with open(got["post_path"], "w", encoding="utf-8") as f:
        f.write(DRAFT)
    args = type("A", (), {"vault": root, "subfolder": got["posts_subfolder"], "date": "2026-06-14",
                          "hub_prefix": got["posts_hub_prefix"], "index": got["posts_index"]})
    with contextlib.redirect_stdout(io.StringIO()) as first:
        assert po.cmd_post_links(args) == 0
    with contextlib.redirect_stdout(io.StringIO()) as second:
        assert po.cmd_post_links(args) == 0
    assert "CREATED hub" in first.getvalue() and second.getvalue().strip() == "OK", second.getvalue()
    hub = open(os.path.join(root, "Pulse/Posts/2026-06/Pulse Posts 2026-06.md"), encoding="utf-8").read()
    assert "## Posts\n\n- [[Pulse/Posts/2026-06/2026-06-14|Week ending Jun 14]]" in hub, hub
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
        for kind, sub, prefix, index in (("daily", "Pulse/Daily", "Pulse", "Pulse Index.md"),
                                         ("weekly", "Pulse/Weekly", "Pulse Weekly", "Pulse Weekly Index.md")):
            dg.link_into_hubs(type("A", (), {"vault": root, "subfolder": sub, "date": "2026-06-14"
                                             if kind == "weekly" else "2026-06-09",
                                             "hub_prefix": prefix, "index": index}), kind)
        assert dg.cmd_check_links(type("A", (), {"vault": root, "subfolder": "Pulse"})) == 0, err.getvalue()


def test_collect_with_missing_notes_folder_errors():
    root = tempfile.mkdtemp()
    missing = os.path.join(root, "no-notes")
    env = {"NOTES_REPO": missing, "PULSE_HOME": tempfile.mkdtemp()}
    args = type("A", (), {"week_end": "2026-06-14"})
    with patch.dict(os.environ, env), contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(io.StringIO()) as err:
        assert po.cmd_collect(args) == 2
    message = err.getvalue()
    assert missing in message and "notes folder not found" in message, message
    assert "notes_repo" in message and "~/.pulse/config.yaml" in message, message
    assert not os.path.exists(missing)
    os.makedirs(missing)
    with patch.dict(os.environ, env), contextlib.redirect_stdout(io.StringIO()) as out:
        assert po.cmd_collect(args) == 0
    assert json.loads(out.getvalue())["daily_notes"] == [], out.getvalue()


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"OK {t.__name__}")
    print(f"\n{len(tests)} passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

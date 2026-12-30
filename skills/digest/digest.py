#!/usr/bin/env python3
"""Pulse digester (L3): the one script the digest skill calls.

Subcommands (run `digest.py <cmd> -h` for each):
  pending       print the past days that still have unprocessed rows, oldest first
  fetch         pull a whole day's rows from Convex, bucket by project, print JSON
  render-block  render one Work-log project heading + bullets (correct linking)
  month-links   wire the dated note into its month hub + folder index (idempotent)
  open-loops    list the previous note's open items to carry, and the items already in this one
  carry-forward after a backfill, bring every later note's Open loops in line with it
  lint          gate: note layout, typed bullets, open loops carried, no em dash
  coverage      gate: every digest bucket has a block in the note
  check-links   gate: no dead [[links]] and no orphan notes
  mark-processed  after the push is verified, mark the digested rows processed

Stdlib only. No LLM (the writing step lives in skills/digest/SKILL.md). Config
comes from ~/.pulse/config.yaml (env vars win); Convex creds from ~/.pulse/.env.
The daily note is regenerate-and-overwrite, so a project links as [[Project]]
only when its note exists in projects_dir, else plain **bold** (no dead links).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))
from common import (  # noqa: E402
    DATE_FILE_RE, DAY, LOOP_TAG_RE, TASK_RE, cfg_get, fold_name, get_tz, h2_body, is_one_of,
    link_into_hubs, list_dated_notes, load_config, loop_id, loop_items, loop_text, note_projects, notes_repo_dir,
    pair_loops, parse_day, parse_note, pulse_home, read_loop, read_note, short_day,
    render_label, strip_code, strip_code_blocks, style_problems, utf8_stdio,
    load_labels, convex_creds, convex_auth_hint, clean_label,
    resolve_labels, is_install_probe, row_id, normalize, fetch_convex_range)

TRIVIAL_PROMPTS = {
    "hi", "hello", "hey", "yo", "thanks", "thank you", "ty", "ok", "okay", "k",
    "yes", "no", "yep", "yup", "nope", "sure", "cool", "nice", "great", "go",
    "go ahead", "continue", "next", "done", "good", "perfect",
}
MARK_BATCH = 500
ROWS_ARE_KEPT_DAYS = 30
LINK_RE = re.compile(r"\[\[([^\]\|#]+)")
SKIP_DIRS = {".git", ".obsidian", "node_modules", "__pycache__", ".trash"}

SECTIONS = ["## Summary", "## Work log", "## Open loops"]
BLOCK_HEADING_RE = re.compile(
    r"^###\s+(?:\[\[(?P<link>[^\]#|]+)(?:[#|][^\]]*)?\]\]|\*\*(?P<bold>[^*]+)\*\*)\s*$")
PREFIX_RE = re.compile(r"^- (\*\*)?(outcome|decided|bug|rule|learned|open|refs)(\*\*)?:", re.I)
CLOSED_RE = re.compile(rf",\s*(?:done {DAY}|dropped {DAY}:)")


def resolve_date(arg: str | None, tz) -> str:
    now = datetime.now(tz)
    if not arg or arg == "yesterday":
        return (now - timedelta(days=1)).strftime("%Y-%m-%d")
    if arg == "today":
        return now.strftime("%Y-%m-%d")
    return parse_day(arg, "--date").isoformat()


def is_noise(prompt: str) -> bool:
    s = (prompt or "").strip().lower().rstrip("!.?")
    return s == "" or s in TRIVIAL_PROMPTS


def defer_today(date: str, now: datetime, include_today: bool) -> bool:
    """Before noon the day has barely started; leave its rows for the next run."""
    return not include_today and date == now.strftime("%Y-%m-%d") and now.hour < 12


def day_rows(url: str, token: str, endpoint: str, date: str, tz) -> list[dict]:
    start = datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=tz)
    start_ms, end_ms = int(start.timestamp() * 1000), int((start + timedelta(days=1)).timestamp() * 1000)
    data = fetch_convex_range(url, token, start_ms, end_ms, urlopen, endpoint)
    return data.get("rows", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])


def cmd_pending(args) -> int:
    url, token, error = convex_creds()
    if error:
        print(json.dumps({"error": error}), file=sys.stderr)
        return 2
    tz = get_tz(load_config())
    now = datetime.now(tz)
    dates, failed = [], False
    for back in range(1, args.days + 1):
        if len(dates) == args.limit:
            break
        date = (now - timedelta(days=back)).strftime("%Y-%m-%d")
        try:
            if day_rows(url, token, "unprocessed", date, tz):
                dates.append(date)
        except Exception as e:
            failed = True
            unreachable = isinstance(e, OSError) and not isinstance(e, HTTPError)
            stopped = "; older days were not checked" if unreachable else ""
            hint = convex_auth_hint(e.code) if isinstance(e, HTTPError) else None
            print(json.dumps({"error": f"fetch failed: {hint or str(e)}{stopped}", "date": date}), file=sys.stderr)
            if unreachable:
                break
    for date in reversed(dates):
        print(date)
    return 1 if failed else 0


def rows_may_be_deleted(date: str, now: datetime) -> bool:
    started = datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=now.tzinfo)
    return now.timestamp() - started.timestamp() >= ROWS_ARE_KEPT_DAYS * 24 * 60 * 60


def cmd_fetch(args) -> int:
    cfg = load_config()
    tz = get_tz(cfg)
    try:
        date = resolve_date(args.date, tz)
    except ValueError:
        print(json.dumps({"error": f"--date must be YYYY-MM-DD, today or yesterday, "
                                   f"got {args.date!r}"}), file=sys.stderr)
        return 2
    url, token, error = convex_creds()
    if error:
        print(json.dumps({"error": error, "date": date}), file=sys.stderr)
        return 2

    try:
        rows = day_rows(url, token, "all", date, tz)
    except Exception as e:
        hint = convex_auth_hint(e.code) if isinstance(e, HTTPError) else None
        print(json.dumps({"error": f"fetch failed: {hint or str(e)}", "date": date}), file=sys.stderr)
        return 1

    labels = load_labels(os.path.expanduser(
        cfg_get(cfg, "project_labels", None, os.path.join(pulse_home(), "project-labels.yaml"))))
    notes_repo = notes_repo_dir(cfg)
    vault_subfolder = cfg_get(cfg, "vault_subfolder", "PULSE_VAULT_SUBFOLDER", "Pulse/Daily")
    projects_subfolder = cfg_get(cfg, "projects_subfolder", "PULSE_PROJECTS_SUBFOLDER", "Pulse/Projects")
    hub_prefix = cfg_get(cfg, "hub_prefix", "PULSE_HUB_PREFIX", "Pulse")
    index_name = cfg_get(cfg, "index_name", "PULSE_INDEX", f"{hub_prefix} Index.md")

    deferred = defer_today(date, datetime.now(tz), args.include_today)
    if deferred:
        rows = []
    new_ids = [row_id(r) for r in rows if not r.get("processed") and row_id(r)]
    events = [e for e in (normalize(r) for r in rows)
              if not is_noise(e["prompt"]) and not is_install_probe(e)]
    events.sort(key=lambda e: (e.get("ts", 0), e.get("timestamp", "")))
    grouped: dict[str, list] = {}
    for e, label in zip(events, resolve_labels(events, labels)):
        grouped.setdefault(clean_label(label), []).append(
            {"ts": e["ts"], "timestamp": e["timestamp"], "prompt": e["prompt"],
             "response": e["response"], "id": e["id"]})

    note_dir = os.path.join(notes_repo, vault_subfolder, date[:7]) if notes_repo else ""
    note_path = os.path.join(note_dir, f"{date}.md") if notes_repo else ""
    if os.path.isfile(note_path) and rows_may_be_deleted(date, datetime.now(tz)) and not args.force:
        print(json.dumps({"error": f"a note for {date} already exists and that day started {ROWS_ARE_KEPT_DAYS} or "
                                   "more days ago, so the backend may have deleted some of its rows and a rebuilt "
                                   "note could lose work. Nothing was changed. Only the user can ask for a rebuild.",
                          "date": date}), file=sys.stderr)
        return 2
    out = {
        "date": date,
        "timezone": cfg_get(cfg, "timezone", "PULSE_TZ", "UTC"),
        "notes_repo_dir": notes_repo,
        "vault_subfolder": vault_subfolder,
        "projects_dir": os.path.join(notes_repo, projects_subfolder) if notes_repo else "",
        "hub_prefix": hub_prefix,
        "index_name": index_name,
        "note_path": note_path,
        "event_count": len(events),
        "new_row_count": len(new_ids),
        "deferred_today": deferred,
        "project_count": len(grouped),
        "buckets": [{"project": p, "events": evs} for p, evs in grouped.items()],
        "row_ids": new_ids,
    }
    print(json.dumps(out, ensure_ascii=False))
    return 0


def cmd_mark_processed(args) -> int:
    raw = open(args.digest_json, encoding="utf-8").read() if args.digest_json else sys.stdin.read()
    ids = json.loads(raw).get("row_ids", [])
    if not ids:
        print("OK nothing to mark")
        return 0
    url, token, error = convex_creds()
    if error:
        print(f"FAIL {error}", file=sys.stderr)
        return 2
    marked = 0
    for i in range(0, len(ids), MARK_BATCH):
        req = Request(f"{url.rstrip('/')}/mark-processed", method="POST",
                      data=json.dumps({"ids": ids[i:i + MARK_BATCH]}).encode("utf-8"),
                      headers={"Content-Type": "application/json",
                               "Authorization": f"Bearer {token}"})
        try:
            with urlopen(req, timeout=30) as resp:
                resp.read()
        except Exception as e:
            print(f"FAIL mark-processed after {marked} of {len(ids)} row(s): {e}. "
                  "Safe to rerun.", file=sys.stderr)
            return 1
        marked += len(ids[i:i + MARK_BATCH])
    print(f"OK marked {marked} row(s) processed")
    return 0


def cmd_render_block(args) -> int:
    bullets = (open(args.bullets_file, encoding="utf-8").read() if args.bullets_file
               else sys.stdin.read()).strip("\n")
    print(f"### {render_label(args.project, args.projects_dir)}")
    print()
    if bullets.strip():
        print(bullets)
    print()
    return 0


def cmd_month_links(args) -> int:
    return link_into_hubs(args, "daily")


def open_items(body: str) -> list[dict]:
    return [item for item in loop_items(body) if item["state"] == "open"]


def note_date(path: str) -> str | None:
    stem = os.path.splitext(os.path.basename(path))[0]
    return stem if DATE_FILE_RE.match(stem + ".md") else None


def dated_notes(path: str) -> list[str]:
    """Every dated note in the YYYY-MM folders next to this note's month, by date."""
    return list_dated_notes(os.path.dirname(os.path.dirname(os.path.abspath(path))))


def previous_note(path: str) -> str | None:
    date = note_date(path)
    earlier = [n for n in dated_notes(path) if note_date(n) < date] if date else []
    return earlier[-1] if earlier else None


def loops_of(path: str) -> str:
    return h2_body(strip_code_blocks(read_note(path)), "## Open loops") or ""


def since_age(since: str, date: str) -> int | None:
    """Tags carry no year: take the latest matching date on or before the note
    (up to 3 years back, so Feb 29 finds a leap year)."""
    nd = datetime.strptime(date, "%Y-%m-%d")
    for year in range(nd.year, nd.year - 4, -1):
        try:
            d = datetime.strptime(f"{short_day(since)} {year}", "%b %d %Y")
        except ValueError:
            continue
        if d <= nd:
            return (nd - d).days
    return None


def cmd_open_loops(args) -> int:
    date = note_date(args.note)
    if not date:
        print(f"ERROR: --note must be a dated note (YYYY-MM-DD.md), got {args.note!r}", file=sys.stderr)
        return 1
    prev = previous_note(args.note)
    out = {"previous_note": prev, "carry": [], "legacy_next": [],
           "open_in_existing": [], "closed_in_existing": []}
    if prev:
        text = strip_code_blocks(read_note(prev))
        loops = h2_body(text, "## Open loops")
        if loops is None:
            out["legacy_next"] = [ln[2:].strip() for ln in (h2_body(text, "## Next") or "").splitlines()
                                  if ln.startswith("- ")]
        for ln in (loops or "").splitlines():
            t = TASK_RE.match(ln)
            if t and t.group(1) == " ":
                tag = LOOP_TAG_RE.search(ln)
                out["carry"].append({
                    "text": loop_text(ln),
                    "project": tag.group("project").strip() if tag else None,
                    "since": tag.group("since") if tag else None,
                    "age_days": since_age(tag.group("since"), date) if tag else None})
    if os.path.isfile(args.note):
        for ln in loops_of(args.note).splitlines():
            if (t := TASK_RE.match(ln)):
                out["open_in_existing" if t.group(1) == " " else "closed_in_existing"].append(ln)
    print(json.dumps(out, ensure_ascii=False))
    return 0


def dated_loop_id(item: dict) -> tuple:
    return (*loop_id(item), item["since"])


def closed_under_an_old_label(items: list[dict], later: list[dict], projects: list[str]) -> set:
    ids, later_ids = set(map(loop_id, items)), set(map(loop_id, later))
    gone = [item for item in items if loop_id(item) not in later_ids]
    new = [item for item in later if loop_id(item) not in ids]
    closed = set()
    for item in new:
        def is_twin(other: dict) -> bool:
            return (other["text"], other["since"]) == (item["text"], item["since"])
        old_twins = list(filter(is_twin, gone))
        only_renames = (not is_one_of(item["project"] or "", projects)
                        and len(set(map(loop_id, old_twins))) >= len(list(filter(is_twin, new))))
        if only_renames and all(twin["state"] != "open" for twin in old_twins):
            closed.add(dated_loop_id(item))
    return closed


def edit_loops(path: str, add: list[str], closed: set) -> int:
    """Append `add` to a note's Open loops and drop its open items whose
    (project, text, since) is in `closed`. Skips code fences, keeps line endings.
    Returns how many items were dropped."""
    raw = open(path, encoding="utf-8", errors="replace", newline="").read()
    nl = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.splitlines()
    unfenced = strip_code_blocks("\n".join(lines)).split("\n")
    start = next(i for i, ln in enumerate(unfenced) if ln.rstrip().lower() == "## open loops")
    end = next((j for j in range(start + 1, len(lines)) if unfenced[j].startswith("## ")), len(lines))
    body = [ln for ln in lines[start + 1:end] if ln.strip() and ln.strip() != "- None."]
    kept = [ln for ln in body
            if not ((item := read_loop(ln)) and item["state"] == "open" and dated_loop_id(item) in closed)]
    if not add and len(kept) == len(body):
        return 0
    lines[start + 1:end] = [""] + (kept + add or ["- None."]) + ([""] if end < len(lines) else [])
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(nl.join(lines) + nl)
    return len(body) - len(kept)


def cmd_carry_forward(args) -> int:
    date = note_date(args.note)
    if not date or not os.path.isfile(args.note):
        print(f"ERROR: --note must be an existing dated note, got {args.note!r}", file=sys.stderr)
        return 1
    later = [n for n in dated_notes(args.note) if note_date(n) > date]
    projects = note_projects(read_note(args.note))
    loops = loops_of(args.note)
    items = loop_items(loops)
    pending = [item for item in items if item["state"] == "open"]
    every_item = [item for ln in loops.splitlines() if (item := read_loop(ln))]
    closed = {dated_loop_id(item) for item in every_item if item["state"] != "open"}
    for note in later:
        if h2_body(strip_code_blocks(read_note(note)), "## Open loops") is None:
            print(f"OK {os.path.basename(note)} predates Open loops, skipped")
            continue
        present = loop_items(loops_of(note))
        matches = pair_loops(items, present)
        pending = [item for item, match in zip(items, matches) if item in pending and not match]
        dropped = edit_loops(note, [item["line"] for item in pending],
                             closed | closed_under_an_old_label(every_item, present, projects))
        if pending:
            print(f"CARRIED {len(pending)} item(s) into {note}", *(item["line"] for item in pending), sep="\n  ")
        if dropped:
            print(f"CLOSED {dropped} item(s) in {note}")
    if not later:
        print("OK no later note")
    return 0


def lint_structure(text: str, path: str, closed: list[str] = (), opened: list[str] = ()) -> list[str]:
    """See skills/digest/references/note-structure.md."""
    problems = []
    text = strip_code_blocks(text.lstrip())
    as_written = {s.lower(): s for s in SECTIONS}
    h2s = [as_written.get(h.lower(), h) for h in (m.group(1).rstrip() for m in re.finditer(r"^(## .*)$", text, re.M))]
    for s in SECTIONS:
        if s not in h2s:
            problems.append(f"missing section: {s}")
    extra = [h for h in h2s if h not in SECTIONS]
    if extra:
        problems.append(f"unexpected sections {extra} (only Summary, Work log, Open loops)")
    elif [h for h in h2s if h in SECTIONS] != SECTIONS:
        problems.append("sections out of order or repeated (Summary, Work log, Open loops)")
    if not (h2_body(text, "## Summary") or "").strip():
        problems.append("## Summary is empty")

    fm = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    fm_block = re.search(r"^projects:(.*?)(?=^\S|\Z)", fm.group(1) + "\n", re.M | re.S) if fm else None
    if not fm_block:
        problems.append("frontmatter has no `projects:` list")
    fm_projects = re.findall(r'"([^"]+)"', fm_block.group(1)) if fm_block else []

    work = h2_body(text, "## Work log") or ""
    loops = h2_body(text, "## Open loops") or ""
    present = loop_items(loops)
    prev = previous_note(path)
    carried = open_items(loops_of(prev)) if prev else []
    kept = pair_loops(carried, present)

    blocks: list[tuple[str, str, list[str]]] = []
    for line in work.splitlines():
        m = BLOCK_HEADING_RE.match(line)
        if m:
            label = (m.group("link") or m.group("bold")).strip()
            blocks.append((label, f"[[{label}]]" if m.group("link") else label, []))
        elif line.startswith("### "):
            problems.append(f"Work log heading is not `### [[Project]]` or `### **Project**`: {line!r}")
        elif not line.strip():
            continue
        elif not line.startswith("- ") or not blocks:
            problems.append(f"## Work log: every line in a block is one `- ` bullet "
                            f"(one bullet per line, no wrapping): {line.strip()[:60]!r}")
        else:
            blocks[-1][2].append(line)
    if fm_block and fm_projects != [b[1] for b in blocks]:
        problems.append(f"frontmatter `projects:` must list each block once, in order, as written "
                        f"in its heading: expected {[b[1] for b in blocks]}, got {fm_projects}")
    open_bullets: list[dict] = []
    for label, _, lines in blocks:
        where = f"block {label!r}"
        if not lines or not lines[0].startswith("- Outcome: "):
            problems.append(f"{where}: first bullet must be `- Outcome: ...`")
        if sum(ln.startswith("- Outcome:") for ln in lines) > 1:
            problems.append(f"{where}: more than one `- Outcome:`")
        refs = [i for i, ln in enumerate(lines) if ln.startswith("- Refs:")]
        if refs and refs[-1] != len(lines) - 1:
            problems.append(f"{where}: `- Refs:` must be the last bullet")
        for ln in lines:
            if (p := PREFIX_RE.match(ln)) and p.group(0) != f"- {p.group(2).capitalize()}:":
                problems.append(f"{where}: write the prefix exactly as `- {p.group(2).capitalize()}:`: "
                                f"{ln[:70]!r}")
            if ln.startswith("- Decided:") and "Why:" not in ln:
                problems.append(f"{where}: Decided bullet has no `Why:`: {ln[:70]!r}")
            if ln.startswith("- Bug:") and not ("Cause:" in ln and "Fix:" in ln):
                problems.append(f"{where}: Bug bullet needs `Cause:` and `Fix:`: {ln[:70]!r}")
            if TASK_RE.match(ln):
                problems.append(f"{where}: use `- Open: ...` in the Work log; checkboxes live "
                                f"only in ## Open loops: {ln[:70]!r}")
            if ln.startswith("- Open:"):
                open_bullets.append({"line": ln, "text": ln[len("- Open:"):].strip(), "project": label,
                                     "since": None, "state": "open"})

    repeated = [item for item in open_bullets if loop_id(item) in map(loop_id, carried)]
    for item in repeated:
        problems.append(f"block {item['project']!r}: carried items stay in ## Open loops only, not as "
                        f"`- Open:`: {item['line'][:70]!r}")
    open_bullets = list({loop_id(item): item for item in open_bullets if item not in repeated}.values())
    new_loops = [item for item in present if item["state"] == "open" and item not in kept]
    for item, match in zip(open_bullets, pair_loops(open_bullets, new_loops)):
        if not match:
            problems.append(f"block {item['project']!r}: `- Open:` item is not an open `- [ ]` item in "
                            f"## Open loops (same text and project): {item['line'][:70]!r}")

    items = [ln for ln in loops.splitlines() if ln.strip()]
    if not items:
        problems.append("## Open loops is empty (write `- None.` if nothing is open)")
    for ln in items:
        if ln.strip() == "- None.":
            if len(items) > 1:
                problems.append("## Open loops has `- None.` next to real items")
        elif not (t := TASK_RE.match(ln)):
            problems.append(f"## Open loops line is not a `- [ ]` / `- [x]` item "
                            f"(one item per line, no indent): {ln[:70]!r}")
        elif not (tag := LOOP_TAG_RE.search(ln)):
            problems.append(f"## Open loops item has no `(Project, since Mon D)` tag: {ln[:70]!r}")
        elif t.group(1) != " " and not CLOSED_RE.search(tag.group(0)):
            problems.append(f"## Open loops closed item needs `done Mon D` or `dropped Mon D: reason` "
                            f"in its tag: {ln[:70]!r}")

    for item, match in zip(carried, kept):
        if not match:
            problems.append(f"open loop from {os.path.basename(prev)} is missing; carry it with "
                            f"its exact text (open, done, or dropped): {item['text'][:70]!r} "
                            f"({item['project'] or 'no project tag'})")
    already_open = loop_items("\n".join(opened))
    for item, match in zip(already_open, pair_loops(already_open, present)):
        if not match:
            problems.append(f"item already open in this note is missing; write it with its exact "
                            f"text (open, done, or dropped): {item['line'][:70]!r}")
    already_closed = loop_items("\n".join(closed))
    for item, match in zip(already_closed, pair_loops(already_closed, present)):
        if not match or match["state"] == "open":
            problems.append(f"item already closed in this note must stay closed: {item['line'][:70]!r}")
    return problems


def lint_style(raw: str, path: str, closed: list[str]) -> list[str]:
    prev = previous_note(path)
    names = [block["project"] for block in parse_note(strip_code_blocks(raw))[1]]
    names += note_projects(read_note(prev)) if prev else []
    names += [item["project"] for item in loop_items("\n".join(closed)) if item["project"]]
    return style_problems(without_project_labels(strip_code(strip_code_blocks(raw)), names), names)


def without_project_labels(text: str, names: list[str]) -> str:
    def without_name(quoted: re.Match) -> str:
        return "" if is_one_of(quoted.group(1), names) else quoted.group(0)

    fm = re.match(r"\s*---\n.*?\n---\n", text, re.S)
    listed = re.search(r"^projects:.*?(?=^\S)", fm.group(0), re.M | re.S) if fm else None
    if listed:
        text = (text[:listed.start()] + re.sub(r'"([^"\n]*)"', without_name, listed.group(0))
                + text[listed.end():])
    section, lines = "", []
    for line in text.splitlines():
        if line.startswith("## "):
            section = line.strip().lower()
        elif section == "## work log" and (heading := BLOCK_HEADING_RE.match(line)):
            start, end = heading.span(heading.lastgroup)
            line = line[:start] + line[end:]
        elif section == "## open loops" and (tag := LOOP_TAG_RE.search(line)) and is_one_of(tag["project"], names):
            line = line[:tag.start("project")] + line[tag.end("project"):]
        lines.append(line)
    return "\n".join(lines)


def cmd_lint(args) -> int:
    failed = False
    for note in args.notes:
        problems, closed, opened = [], [], []
        try:
            raw = open(note, encoding="utf-8").read()
        except Exception as e:
            problems = [f"cannot read: {e}"]
        else:
            if not raw.lstrip().startswith("---"):
                problems.append("missing YAML frontmatter")
            if not (args.allow_legacy and h2_body(raw, "## Open loops") is None):
                existing = json.load(open(args.loops_json, encoding="utf-8")) if args.loops_json else {}
                closed, opened = existing.get("closed_in_existing", []), existing.get("open_in_existing", [])
                problems += lint_structure(raw, note, closed, opened)
            problems += lint_style(raw, note, closed + opened)
        if problems:
            failed = True
            print(f"FAIL {note}", file=sys.stderr)
            for pr in problems:
                print(f"  - {pr}", file=sys.stderr)
        else:
            print(f"OK {note}")
    return 1 if failed else 0


def cmd_coverage(args) -> int:
    raw = open(args.digest_json, encoding="utf-8").read() if args.digest_json else sys.stdin.read()
    buckets = json.loads(raw).get("buckets", [])
    try:
        note = open(args.note, encoding="utf-8").read()
    except Exception as e:
        print(f"FAIL cannot read note: {e}", file=sys.stderr)
        return 1
    missing = [b["project"] for b in buckets
               if f"### {render_label(b['project'], args.projects_dir)}" not in note]
    if missing:
        print(f"FAIL coverage: {len(missing)} bucket(s) missing from {args.note}", file=sys.stderr)
        for mproj in missing:
            print(f"  - {mproj}", file=sys.stderr)
        return 1
    print(f"OK coverage: {len(buckets)} bucket(s) present in {args.note}")
    return 0


def cmd_check_links(args) -> int:
    vault = os.path.abspath(os.path.expanduser(args.vault))
    scan_root = os.path.join(vault, args.subfolder) if args.subfolder else vault
    prefix = os.path.relpath(scan_root, vault).replace("\\", "/") + "/" if args.subfolder else ""
    files, every_file = [], []
    for dirpath, dirnames, filenames in os.walk(vault):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            rel = os.path.relpath(os.path.join(dirpath, fn), vault).replace("\\", "/")
            every_file.append(rel)
            if fn.endswith(".md") and rel.startswith(prefix):
                files.append(rel)
    index: dict[str, str] = {}
    for spelling in (str, fold_name):
        for name in (str, os.path.basename):
            for rel in sorted(every_file):
                index.setdefault(spelling(name(rel)), rel)

    def resolve(target: str):
        t = target.replace("\\", "").strip()
        names = [f"{t}.md"] + ([t] if os.path.splitext(t)[1] else [])
        return next((index[key] for key in (*names, *map(fold_name, names)) if key in index),
                    next((name for name in names if os.path.isfile(os.path.join(vault, name))), None))

    outgoing, incoming, dead = {}, defaultdict(int), []
    for rel in files:
        targets = {t.strip() for t in LINK_RE.findall(
            strip_code(open(os.path.join(vault, rel), encoding="utf-8", errors="ignore").read()))}
        outgoing[rel] = targets
        for t in targets:
            r = resolve(t)
            if r is not None:
                incoming[r] += 1
            else:
                dead.append((rel, t))
    orphans = [rel for rel in files
               if not any(resolve(t) for t in outgoing[rel]) and incoming.get(rel, 0) == 0]

    if dead or orphans:
        print(f"VAULT HEALTH FAIL: {len(dead)} dead links, {len(orphans)} orphans", file=sys.stderr)
        for src, t in sorted(dead):
            print(f"  DEAD LINK  [[{t}]]  in  {src}", file=sys.stderr)
        for o in sorted(orphans):
            print(f"  ORPHAN     {o}", file=sys.stderr)
        return 1
    print(f"VAULT HEALTH OK: {len(files)} notes, 0 dead links, 0 orphans")
    return 0


def one_or_more(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def main() -> int:
    utf8_stdio()
    p = argparse.ArgumentParser(description="Pulse digester (L3).")
    sub = p.add_subparsers(dest="cmd", required=True)

    pe = sub.add_parser("pending", help="print the past days that still have unprocessed rows")
    pe.add_argument("--days", type=one_or_more, default=14, help="how many days back to look, not counting today")
    pe.add_argument("--limit", type=one_or_more, default=3, help="print at most this many, the most recent ones")
    pe.set_defaults(fn=cmd_pending)

    f = sub.add_parser("fetch", help="fetch a day's rows from Convex -> JSON")
    f.add_argument("--date", default="yesterday")
    f.add_argument("--include-today", action="store_true",
                   help="digest today even before noon (by default those rows wait)")
    f.add_argument("--force", action="store_true",
                   help="only when the user asked for it: rebuild a note whose day started 30 or more "
                        "days ago (some of its rows may be deleted)")
    f.set_defaults(fn=cmd_fetch)

    r = sub.add_parser("render-block", help="render one Work-log project block")
    r.add_argument("--project", required=True)
    r.add_argument("--bullets-file", default=None)
    r.add_argument("--projects-dir", default=None)
    r.set_defaults(fn=cmd_render_block)

    ml = sub.add_parser("month-links", help="wire the note into its month hub + index")
    ml.add_argument("--vault", required=True)
    ml.add_argument("--subfolder", required=True)
    ml.add_argument("--date", required=True)
    ml.add_argument("--hub-prefix", required=True)
    ml.add_argument("--index", required=True)
    ml.set_defaults(fn=cmd_month_links)

    ol = sub.add_parser("open-loops", help="open items to carry from the previous note")
    ol.add_argument("--note", required=True, help="the note being written (its note_path)")
    ol.set_defaults(fn=cmd_open_loops)

    cf = sub.add_parser("carry-forward", help="after a backfill: add its new open items to later notes, drop the ones it closed")
    cf.add_argument("--note", required=True)
    cf.set_defaults(fn=cmd_carry_forward)

    li = sub.add_parser("lint", help="gate: layout, typed bullets, open loops, no em dash")
    li.add_argument("notes", nargs="+")
    li.add_argument("--loops-json", default=None,
                    help="open-loops output: items already in the note must be kept, closed ones closed")
    li.add_argument("--allow-legacy", action="store_true",
                    help="only check frontmatter and dashes on notes written before Open loops")
    li.set_defaults(fn=cmd_lint)

    co = sub.add_parser("coverage", help="gate: every bucket present in the note")
    co.add_argument("--digest-json", default=None)
    co.add_argument("--note", required=True)
    co.add_argument("--projects-dir", default=None)
    co.set_defaults(fn=cmd_coverage)

    cl = sub.add_parser("check-links", help="gate: no dead links / orphans")
    cl.add_argument("--vault", required=True)
    cl.add_argument("--subfolder", default=None)
    cl.set_defaults(fn=cmd_check_links)

    mp = sub.add_parser("mark-processed", help="mark the digested rows processed (after the push)")
    mp.add_argument("--digest-json", default=None, help="the fetch output (reads its row_ids)")
    mp.set_defaults(fn=cmd_mark_processed)

    args = p.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())

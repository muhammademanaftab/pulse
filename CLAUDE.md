# Pulse: Claude Context

Orientation for Claude sessions. The code is the source of truth; this file is the
map. Eman drives the work directly in conversation.

## What this is

Pulse is an open-source memory engine for AI-assisted work, built around Claude Code. It
captures every Claude Code turn to the user's own Convex deployment, then a nightly
digest turns each day into an Obsidian-style daily note in the user's notes git repo.
A weekly synthesizer rolls the daily notes into one weekly note, and the posts and
standup skills draft from the notes. It is a
genericized public extraction of a private agent pipeline.

Built by Muhammad Eman Aftab (GitHub: muhammademanaftab). Solo project.

## Architecture (Convex-backed)

Distribution is the plugin or a clone of the repo, both followed by the setup script
(capture), and "a cloud routine that clones the repo and runs the digest SKILL" (notes).
The repo root is the plugin and its own marketplace (`.claude-plugin/`). The capture hook is
still installed by `install.py`, not by the plugin. Raise `version` in `plugin.json` with
every release.

- **Capture (L0):** `skills/setup/capture.py` runs as a `Stop` hook (and `StopFailure`, for
  turns that end in an API error while the session stays open, on Claude Code 2.1.78 or
  newer) in the user's
  `~/.claude/settings.json`, POSTing each turn to `{CONVEX_URL}/ingest`. Creds in
  `~/.pulse/.env`. Failed sends wait in `~/.pulse/outbox` and later turns retry them.
  No-ops if unconfigured, always exits 0 (never breaks a session).
  One adapter per tool (`ADAPTERS`, picked by `--source`) feeds a tool-blind core that
  redacts and sends; only `claude-code` exists so far (roadmap: issue #61).
- **Setup:** `skills/setup/SKILL.md` (agent-driven runbook) + `skills/setup/install.py`
  (re-runnable, stdlib only). install.py deploys the backend, writes `~/.pulse/.env`,
  copies capture.py to `~/.pulse/hooks/pulse-capture.py`, and safely merges the
  hooks into `settings.json`. The user only does the Convex browser login.
  `install.py status` checks that turns are still recorded; it only reads.
- **Backend (L1):** `backend/` is a per-user Convex deployment. A `prompts`
  table + HTTP API (`/ingest`, `/unprocessed`, `/all`, `/mark-processed`), Bearer
  auth via `INGEST_TOKEN`.
- **Digest (L3):** `skills/digest/digest.py` (subcommands `pending`, `fetch`, `render-block`,
  `month-links`, `open-loops`, `carry-forward`, `lint`, `coverage`, `check-links`, `mark-processed`) + `skills/digest/SKILL.md` (the
  LLM runbook, read by the routine; paths are repo-relative). Writes an Obsidian daily
  note to the user's notes repo, links it into a month hub + index, runs the three
  gates and a reviewer subagent, then commits/pushes and marks rows processed. With the
  argument `pending` (what the routine uses) it does this for each past day that still has
  unprocessed rows: 14 days back, the 3 most recent per run, the oldest of those first.
- **Projects:** `skills/projects/projects.py sync` builds one page per project from the
  daily notes (kept About paragraph, everything else regenerated) and relinks the daily
  notes to it. The digest runs it after each note.
- **Synth (L4):** `skills/synth/synth.py` (`collect`, `buckets`, `week-links`, `lint`,
  `coverage`) + `skills/synth/SKILL.md`. Reads the week's daily notes, never Convex.
- **Posts:** `skills/posts/posts.py` (`collect`, `post-links`, `lint`) + SKILL.md draft a
  LinkedIn post and an X thread from the weekly note. Drafts only, never posts.
- **Recall:** `skills/recall/recall.py search` + SKILL.md answer questions from the notes.
  `install.py` can install it, and rules, brag, wrapped, timesheet and standup, as
  `/pulse-<name>` skills in `~/.claude/skills/` (or under `CLAUDE_CONFIG_DIR`).
- **Run by hand:** `skills/rules`, `brag`, `wrapped`, `timesheet` and `standup`, each a
  script + SKILL.md. All read the notes, except timesheet, which reads Convex.
- **Routines:** `routines/` holds claude.ai cloud routines (`digest.md` nightly, in the early
  morning; `synth.md` and `posts.md` weekly, on Monday after it) that clone the repo at a pinned tag and run with the machine off.
- **Shared:** `skills/shared/common.py` holds what the skill scripts share (config,
  timezone, the linking rule, reading daily notes, hub + index wiring); `skills/shared/humanizer.md` is the
  one tone guide; `skills/shared/push.md` is what to do when a notes push is rejected. A new skill is one folder under `skills/` that imports `common`.
- **Tests:** `tests/test_*.py`, plain asserts, run each file directly with
  `python3`. CI runs every one of them on Linux, macOS and Windows.
- Scripts are stdlib only and must run on Python 3.9 (the macOS system `python3`).

Rules that are the product: the daily note is derived (regenerate-and-overwrite);
linking is existence-based (`[[Project]]` only if the note exists, so no dead links);
the month hub + index keep the graph whole; never mark a Convex row processed until
its note is confirmed pushed.

## Status

- **Done:** capture (milestone 1); digest + `routines/` + reviewer subagent
  (milestone 2); weekly synth (milestone 3): `skills/synth/` reads the week's daily
  notes and writes one weekly note (`Pulse/Weekly/`), with its own hub + index,
  gates, and reviewer subagent. Public repo is live. CI compiles the scripts and
  exercises the linking rule, gates, and the synth parser.
- **Done since:** project pages, recall, and the post writer (v0.3.0).
- **Not built yet:** skills tracking, semantic memory, and redaction beyond the pattern
  list in `capture.py` (nothing reviews a note for private details before it is pushed).
- **Biggest unknown:** claude.ai-sandbox git-push auth, proven on the first real
  routine run.
- Working branch: `develop`.

## HARD security rules (the repo is public-bound)

1. NEVER share git history with the private vault. Hand-copy file contents only.
2. Scrub before anything enters this repo: the author's employer and product names,
   person names, internal hostnames, Telegram/Convex identifiers, and private vault
   folder structure. (The specific denylist lives privately, not in this public repo.)
3. Before any push, grep the diff for that scrub list.
4. Captured data (`~/.pulse/`, `*.jsonl`, `.env`) is gitignored and must never be
   committed.

## Working rules

- **No comments in code.** Docstrings that double as CLI help are fine.
- **No em dashes** anywhere (docs, code, comments). Strong standing preference. Use
  commas, periods, colons, parentheses.
- Plain English, no hype words.
- Keep it concrete, not granular: few files, one script per skill, no unused code.
  Code two skills share goes in `skills/shared/common.py`, never copied.
- Assume every commit message and file will be read by strangers.

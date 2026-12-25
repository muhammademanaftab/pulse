# Pulse routines

A routine is a scheduled [claude.ai](https://claude.ai/code) agent that runs a Pulse
skill on a cron with your machine off. One file here = one routine.

| Routine | File | Cron |
|---|---|---|
| Digest | [digest.md](digest.md) | daily, early morning |
| Synth | [synth.md](synth.md) | weekly, Monday morning, after the digest |
| Posts | [posts.md](posts.md) | weekly, after the synth |

## Create the routine (every field)

In claude.ai, create a routine and fill these. The values below are for the daily
digest; the weekly synth uses the same shape with the changes noted underneath.

| Field | Value |
|---|---|
| **Name** | `Pulse Daily Digest` |
| **Instructions** | the fenced block in [digest.md](digest.md) |
| **Model** | latest Sonnet or Opus |
| **Repos** | your **notes** repo (gets the note). Attach at least one repo, see [Notes repo access](#notes-repo-access-pick-one). For the pulse code, pick one below. |
| **Trigger** | daily, early in the morning (e.g. `4:07 AM` in your timezone), see [Trigger times](#trigger-times) |
| **Environment** | the `pulse` cloud environment below |
| **Permissions** | allow git push to the notes repo, and subagents (each skill has a reviewer subagent check its work before pushing) |
| **Connectors** | GitHub connector if you attach the notes repo instead of using a token |

For the **weekly synth**, create a second routine with the same fields but:
`Name` = `Pulse Weekly Synth`, `Instructions` = the fenced block in
[synth.md](synth.md), and `Trigger` = weekly, Monday morning a few hours after the
digest (e.g. `7:07 AM`). It reads your daily notes and does not
touch Convex, so it can share the `pulse` environment (the Convex variables just go
unused).

For the **weekly post drafts**, create a third routine the same way: `Name` =
`Pulse Post Drafts`, `Instructions` = the fenced block in [posts.md](posts.md), and
`Trigger` = weekly, an hour or so after the synth (e.g. Monday `8:07 AM`), because it reads the weekly note
the synth writes. It writes LinkedIn, X and devlog drafts in one file in your notes
repo; it has no access to LinkedIn or X and never posts.

## Trigger times

Use the daily or weekly preset and enter the time in your own timezone, the same one
as `PULSE_TZ`.

- **Digest, well after midnight.** It only writes days that are over. Late in the
  evening, today is not over yet, so every note would come a day late.
- **Synth, after Monday's digest has finished.** That run writes Sunday's note, and
  the weekly note needs it. If Sunday's note failed and came later, run the synth
  again for that week.
- **A few minutes past the hour.** A run set for exactly the hour can start several
  minutes late.
- **A custom cron expression is in UTC**, unless it starts with `CRON_TZ=`. Convert
  the hour and, for weekly routines, the weekday. When your clocks change, the run
  moves by an hour in your timezone; 4:07 AM leaves room for that.

## The `pulse` cloud environment

| Setting | Value |
|---|---|
| **Name** | `pulse` |
| **Network access** | **Full** (needs Convex + GitHub) |
| **Setup script** | none |

**Environment variables** (`.env` format):

```
CONVEX_URL=<your .convex.site URL, from ~/.pulse/.env>
CONVEX_TOKEN=<your INGEST_TOKEN, from ~/.pulse/.env>
PULSE_TZ=<your IANA timezone, e.g. Europe/Berlin>
NOTES_REPO=notes
NOTES_REPO_REMOTE=https://github.com/<you>/<notes-repo>.git
GITHUB_TOKEN=<fine-grained PAT, contents read/write on the notes repo>
```

`NOTES_REPO` is the folder name of your notes repo in the routine's workspace (for an
attached repo, its name on GitHub); the routine instructions work out its full path once
and set it in every command.
`CONVEX_URL` and `CONVEX_TOKEN` are the same values `~/.pulse/.env` holds. `GITHUB_TOKEN`
is only needed for the token path (skip it if you attach the notes repo as a connector).

**Keep this environment private.** Its variables include secrets (`CONVEX_TOKEN`,
`GITHUB_TOKEN`) and claude.ai shows them to anyone who can use the environment. Do not
share it.

## Pulse code (pick one)

- **Clone at runtime (recommended):** attach only your notes repo; the routine's
  instructions clone the public pulse repo at a pinned release tag (currently
  `v0.3.3`) each run, so an unattended push-capable agent only ever runs reviewed,
  tagged code. When you cut a new release, bump the `--branch` tag in
  `digest.md`, `synth.md` and `posts.md`.
- **Attach the pulse repo:** attach it alongside your notes repo. Each run then uses the
  newest code on its default branch, not a pinned release.

## Notes repo access (pick one)

- **Attach the repo:** add your notes repo to the routine; claude.ai handles checkout and
  push. No `GITHUB_TOKEN` needed.
- **Token:** only if you cannot attach the notes repo. Set `GITHUB_TOKEN` +
  `NOTES_REPO_REMOTE`; the routine clones and pushes via
  `https://x-access-token:${GITHUB_TOKEN}@github.com/<you>/<notes-repo>.git`. You still
  have to attach at least one other GitHub repo: with none, claude.ai can create a chat
  task instead of a [Claude Code task](https://code.claude.com/docs/en/routines). If
  that repo is named `pulse`, the routine runs its code (see above).

The notes repo must exist on GitHub, with at least one commit, for the routine to push
to it.

claude.ai pushes to a new `claude/` branch unless the instructions name another one, so
each instruction block says to push to the default branch. If your older notes are on
`claude/` branches, merge them into the default branch once.

## Rule every routine follows

Never push when a gate or the reviewer fails, and never mark rows processed until the
push is verified.

A failed day's rows stay unprocessed, so the day keeps waiting. Each digest run looks
back 14 days and takes the 3 most recent waiting days. If more than about 10 days are
waiting, the oldest pass 14 days before their turn comes. Digest those by hand: in your
pulse clone, ask Claude to follow `skills/digest/SKILL.md` for the date (`YYYY-MM-DD`).

# Security

Pulse captures your Claude Code sessions to a Convex deployment you own, then turns
them into notes in a git repo you own. Nothing is sent to the maintainer. This file
explains what is stored, how it is protected, and the limits of that protection.

## What gets captured

The capture hook (`skills/setup/capture.py`) runs as a Claude Code `Stop` hook, and as
a `StopFailure` hook for turns that end in an API error. For each turn it stores, in
your Convex deployment:

- your prompt text, including messages you send while Claude is working, and the
  assistant response (including thinking blocks and the text of an API error), read
  from the session's transcript, or from the hook's own input for a final message the
  transcript does not hold yet
- tool calls and their inputs, with `content`, `old_string`, `new_string` and
  `new_source` dropped at any depth, so the bodies of file writes and edits are not
  sent. Shell commands are sent as written, so a command that writes a file inline
  (a heredoc) includes that text
- project name (for a git worktree, the main project's name), working directory path,
  git user name, session id, timestamp, model, and the tool the turn came from
  (`claude-code`)

A turn that goes on after it ended is captured again. Your deployment then keeps the
longer version or, with an older backend, both.

## How it is protected

- **Redaction.** Before anything leaves your machine, capture scrubs common secret
  shapes: private key blocks, passwords inside connection URLs, AWS / GitHub /
  GitLab / Slack (including webhook URLs) / Stripe / Google API / Hugging Face /
  SendGrid / npm / Telegram bot / Linear / Shopify / PyPI / Docker Hub /
  Groq / Replicate / Perplexity / Supabase / xAI / Notion / Figma / Atlassian /
  Vercel (`vcp_`) / Firecrawl / Tavily / Convex deploy / Discord bot / Sentry /
  Resend / age / Databricks / Postman / Grafana (`glsa_`) / New Relic (`NRAK-`) /
  GitLab runner (`glrt-`, `glrtr-`) / Mailgun (`key-`) / LangSmith (`lsv2_pt_`, `lsv2_sk_`) keys and
  tokens, Shopify app secrets, Google OAuth client secrets and access tokens,
  Stripe webhook secrets, Discord webhook URLs, OpenAI-style keys, JWTs,
  `Bearer` and `Basic` headers, `key=value` and `"key": "value"` assignments
  where the key ends in api-key / access-key / token / secret / secret-key /
  password / passwd / passphrase / `_pass` / `_pwd` (quoted values may contain
  spaces), the same for `pass`, `pwd` and `credentials` keys, `SECRET_KEY_BASE`,
  `ENCRYPTION_KEY`, `PRIVATE_KEY`, `*_SERVICE_ROLE_KEY` and `*_DEPLOY_KEY` when the
  value contains a digit and is not a file path, `Cookie` / `Set-Cookie` and other
  `Authorization` headers, `mysql -p...` and `curl -u user:...` passwords,
  and long hex runs (a 40-character git commit SHA is left alone). Matches become
  `[REDACTED:<kind>]`.
- **This is best-effort, not a guarantee.** Novel or unusual secret formats can slip
  through, and the patterns can occasionally redact harmless text that looks like a
  secret (a sha256 digest, a sentence like "password: correct-horse-battery"). Do not rely
  on it as your only control. If you paste a credential into a session, rotate it.
  It works on known prefixes and key names, so a very short password, a password with
  spaces that is not in quotes, or a bare secret with nothing to identify it is not
  recognised.
  The redaction patterns live in `capture.py` (`REDACT_PATTERNS`) and are easy to
  extend for your own formats.
- **Transport.** Capture and the digest refuse a non-`https://` `CONVEX_URL`, so the
  ingest token and your content never cross the network in cleartext.
- **Auth.** The backend accepts only requests bearing your `INGEST_TOKEN`
  (`Authorization: Bearer ...`), compared in constant time. The token is a 64-char
  random hex value generated at setup.
- **Credentials on disk.** `~/.pulse/.env` holds `CONVEX_URL` and `CONVEX_TOKEN`
  and is written `0600` (owner read/write only). Captured data under `~/.pulse/`
  and any `.env` or `*.jsonl` are gitignored and must never be committed.
- **Unsent turns on disk.** Each turn is saved to `~/.pulse/outbox/` just before it is
  sent (a longer version of the same turn as its own file) and deleted once your
  deployment has answered that it stored it. If the send fails, the file stays and a
  later turn retries it. The file holds exactly what would be sent: the fields listed above, with the prompt and response already redacted and
  truncated. It is not encrypted. The folder is `0700` and its files `0600` (owner only;
  Windows uses the permissions of your user folder instead). The outbox is capped at
  50 MB: past that, the files that have waited longest since they were saved or last
  retried are deleted first. A turn is also deleted unsent if the server refuses it for
  good (HTTP 400 or 413) or its folder is now in `~/.pulse/ignore`. If that list cannot
  be read, waiting turns are neither sent nor deleted. Files that are not a valid event
  are deleted, and so are partly written files after an hour, the next time a turn is
  captured. Uninstalling Pulse leaves the outbox in `~/.pulse/`; delete the folder
  yourself if you do not want to keep it.
- **Size limits.** A prompt or response over 100,000 characters is cut after redaction:
  its start and its end are kept, with `[TRUNCATED]` between them. The backend rejects
  oversized bodies, so a single huge turn cannot wedge ingestion.

## Exclude private folders

For a single message rather than a whole folder, see [Exclude one turn](#exclude-one-turn).

Create `~/.pulse/ignore` as a UTF-8 text file, with one absolute folder path per
line. `~` expands to your home folder. Blank lines and lines starting with `#`
are ignored. Paths are literal, not glob patterns; do not add quotes.

```
~/work/private-client
~/Personal Documents
```

On Windows, use full paths such as `C:\Users\YourName\Private` or `~/Private`.
Each folder and its descendants are excluded. A name prefix alone does not
match (`~/work` does not exclude `~/work-notes`). Paths are normalized and
symlink aliases resolve to the same folder.

The hook checks the folder the session is in when the turn ends before it accesses the
transcript. It then checks the folder the session started in and the folders the turn
worked in, which Claude Code writes in the transcript, before it saves or sends anything.
If any of them is excluded, the turn is skipped. When a session started elsewhere, only
the turns that worked in an excluded folder are skipped, so a later turn can still
mention that work. A turn that only reads a file in an excluded folder, or enters one
inside a single shell command, is not recognised.
A skipped turn logs only the folder name, without any session content. A missing
or empty list keeps capture enabled. If the list cannot be read, contains invalid
UTF-8 or has a non-absolute path, capture is skipped until the list is fixed; the
log records a generic configuration error. Changes to this file take effect on
the next hook invocation. After upgrading Pulse, re-run capture setup to update
the installed hook. Previously captured events and notes are not deleted. An unsent
turn in `~/.pulse/outbox/` from a folder you have since added is deleted, not sent,
when the hook next works through the outbox; until then the file stays on disk. For
these waiting turns only the folder each one ended in is checked.

## Exclude one turn

Put `[no-pulse]` anywhere in a prompt to skip that whole turn. The marker is
case-insensitive and also applies to messages queued while the agent is working.
Pulse builds no event for the turn, so neither the prompt nor its response is sent
or saved in `~/.pulse/outbox`. The capture log records only that a turn was skipped,
without any of its text. A marker in the response alone does not skip a turn.

This controls Pulse capture, not what the agent sees or keeps in its own transcript.
Claude still sees the message, and a later answer can mention it. It does not delete
older captured turns or notes.

## Delete captured turns

Run these commands from `backend/` in the clone you set Pulse up from. If you set up
Pulse before v0.4.0, update the clone and push the backend functions to your
deployment again first. Until you do, `deleteRows` does not exist and `RETENTION_DAYS`
has no effect:

```
git pull
npm install
npx convex dev --once
```

To delete single turns, copy each row's `_id` from the `prompts` table in the Convex
dashboard (`npx convex dashboard` opens it):

```
npx convex run prompts:deleteRows '{"ids":["<id>"]}'
```

It prints how many rows were deleted and how many were missing. A turn that was
captured more than once can have several rows, so search the table for its text and
delete every match. If a row is missing, a longer capture may have replaced it under a
new id, so look it up again.

To delete old turns automatically, set a limit in days:

```
npx convex env set RETENTION_DAYS 90
```

Once a day this deletes turns older than the limit that are already marked processed.
Turns the digest has not processed are kept. The value must be a whole number of 30 or
more; with anything else, nothing is deleted. Retention is off by default, and
`npx convex env remove RETENTION_DAYS` turns it off again.

Both delete rows from your Convex deployment only. Your notes and the git history of
your notes repo keep their own copy of whatever was written from those turns, so
remove it there too if it is sensitive. Do not run the digest again for a day whose
turns were deleted: it rebuilds the note from the turns that are left.

## Unattended runs

The nightly digest, the weekly synth and the weekly post drafts run unattended with
push access to your notes repo. They push only to that repo: the post writer makes
drafts for you to review and has no way to publish them. Two guards apply:

- Captured content is treated as untrusted data, never as instructions (see the
  guard note at the top of each skill's `SKILL.md`).
- With the recommended setup, the routines clone the pulse repo at a pinned release tag,
  so an unattended agent only runs reviewed, tagged code. This does not hold if you
  attach the pulse repo (or a fork) to a routine: each run then uses the newest code on
  that repo's default branch.

## Reporting a vulnerability

Report privately via a GitHub security advisory on this repository (Security tab,
"Report a vulnerability"). Please do not disclose publicly until a fix is available.

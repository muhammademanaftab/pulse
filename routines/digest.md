# Digest

Builds yesterday's daily note and pushes it to your notes repo, nightly, with your
machine off. Each run digests the 3 most recent days of the last 14 that are still
waiting, so a day that failed or was missed is tried again. Create it per
[README.md](README.md) (Name, Model, repos, the `pulse` environment, permissions).
Trigger: daily, early morning in `PULSE_TZ` (for example 4:07 AM), when yesterday is
over.

Instructions (paste into the routine):

```
Work out two full paths first, then use them in every command. Exported variables do not carry over from one shell command to the next.

1. Run this once, from the directory you started in:

   if top="$(git rev-parse --show-toplevel 2>/dev/null)"; then cd "$top/.."; fi
   [ -d "$NOTES_REPO" ] || git clone "https://x-access-token:${GITHUB_TOKEN}@${NOTES_REPO_REMOTE#https://}" "$NOTES_REPO"
   [ -d pulse ] || git clone --branch v0.3.3 --depth 1 https://github.com/muhammademanaftab/pulse.git pulse
   echo "NOTES=$(cd "$NOTES_REPO" && git rev-parse --show-toplevel)"
   echo "PULSE=$(cd pulse && git rev-parse --show-toplevel)"

   If a command fails or a printed path is empty, stop and report it.

2. Start every later shell command with this, with the two printed paths filled in:

   cd "<PULSE>" && export NOTES_REPO="<NOTES>" &&

3. Read <PULSE>/skills/digest/SKILL.md and follow it exactly with the argument "pending", so the past days in $PULSE_TZ that still have unprocessed rows are digested, one date at a time. Write the notes into the notes repo at <NOTES>. Commit on the notes repo's default branch and push that branch, not a new claude/ branch. Do not push a date while any gate or the reviewer subagent fails for it; after 3 rounds of fixes that date has failed, so go on with the next one as the skill says. Only after its push is verified, mark that date's rows processed. Report the result of each date: the note path and commit SHA, or what failed.
```

# Synth

Builds last week's weekly note from your daily notes and pushes it to your notes
repo, once a week, with your machine off. Create it per [README.md](README.md)
(Name, Model, repos, the `pulse` environment, permissions). Trigger: weekly, on
Monday morning in `PULSE_TZ`, a few hours after the digest (for example 7:07 AM),
because Sunday's note is written by Monday's digest run.

The synth reads your daily notes, so it needs the notes repo. It does not touch
Convex, so `CONVEX_URL` and `CONVEX_TOKEN` are not required for this routine.

Instructions (paste into the routine):

```
Work out two full paths first, then use them in every command. Exported variables do not carry over from one shell command to the next.

1. Run this once, from the directory you started in:

   if top="$(git rev-parse --show-toplevel 2>/dev/null)"; then cd "$top/.."; fi
   [ -d "$NOTES_REPO" ] || git clone "https://x-access-token:${GITHUB_TOKEN}@${NOTES_REPO_REMOTE#https://}" "$NOTES_REPO"
   [ -d pulse ] || git clone --branch v0.4.0 --depth 1 https://github.com/muhammademanaftab/pulse.git pulse
   echo "NOTES=$(cd "$NOTES_REPO" && git rev-parse --show-toplevel)"
   echo "PULSE=$(cd pulse && git rev-parse --show-toplevel)"

   If a command fails or a printed path is empty, stop and report it.

2. Start every later shell command with this, with the two printed paths filled in:

   cd "<PULSE>" && export NOTES_REPO="<NOTES>" &&

3. Read <PULSE>/skills/synth/SKILL.md and follow every step exactly, for the most recently completed week in $PULSE_TZ. Read the daily notes from the notes repo at <NOTES> and write the weekly note back into it. Commit on the notes repo's default branch and push that branch, not a new claude/ branch. Do not push if any gate or the reviewer subagent fails. After the push is verified, report the weekly note path and commit SHA.
```

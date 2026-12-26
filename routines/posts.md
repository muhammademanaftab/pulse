# Posts

Drafts a LinkedIn post, an X thread and a devlog about last week from your weekly
note and pushes the drafts file to your notes repo, once a week, with your machine
off.
Create it per [README.md](README.md) (Name, Model, repos, the `pulse` environment,
permissions). Trigger: weekly, after the synth routine has run (for example
Monday at 8:07 AM) in `PULSE_TZ`.

It only writes drafts for you to review. It never posts anything and needs no
LinkedIn or X access. It does not touch Convex, so `CONVEX_URL` and `CONVEX_TOKEN`
are not required for this routine.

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

3. Read <PULSE>/skills/posts/SKILL.md and follow every step exactly, for the most recently completed week in $PULSE_TZ. Read the notes from the notes repo at <NOTES> and write the drafts file back into it. Commit on the notes repo's default branch and push that branch, not a new claude/ branch. Do not post anything anywhere. Do not push if any gate or the reviewer subagent fails. After the push is verified, report the drafts file path and commit SHA.
```

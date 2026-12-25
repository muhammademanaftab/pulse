# Digest

Builds yesterday's daily note and pushes it to your notes repo, nightly, with your
machine off. Days that failed or were missed in the last 14 days are tried again, up
to 3 days per run. Create it per [README.md](README.md) (Name, Model, repos, the
`pulse` environment, permissions). Trigger: daily, early morning in `PULSE_TZ` (for
example 4:07 AM), when yesterday is over.

Instructions (paste into the routine):

```
If the pulse repo is not already checked out, clone the pinned release: git clone --branch v0.3.3 --depth 1 https://github.com/muhammademanaftab/pulse.git. Before running any command, make NOTES_REPO absolute: export NOTES_REPO="$(cd "$NOTES_REPO" && pwd)" from the directory you started in (clone $NOTES_REPO_REMOTE there first if it is not checked out). Read pulse/skills/digest/SKILL.md and follow it exactly with the argument "pending", so every past day in $PULSE_TZ that still has unprocessed rows is digested, one date at a time. Write the notes into the notes repo at $NOTES_REPO. Commit on the notes repo's default branch and push that branch, not a new claude/ branch. Do not push a date if any gate or the reviewer subagent fails for it. Only after its push is verified, mark that date's rows processed. Report the result of each date: the note path and commit SHA, or what failed.
```

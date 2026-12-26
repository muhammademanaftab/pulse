# When git rejects a push to the notes repo

Only for a push that git rejects because the remote has new commits: the output says
`[rejected]` with `fetch first` or `non-fast-forward`. For any other failure, stop now:
the push failed.

Do this up to 3 times. In every command, `<notes repo>` is the full path of the notes
repo, not of the Pulse clone, and `<branch>` is the branch you push to:

1. Merge the new commits:

   ```bash
   git -C "<notes repo>" pull --no-rebase --no-edit origin <branch>
   ```

   If it fails, stop: the push failed. Never resolve a conflict yourself. If a merge is in
   progress (`git -C "<notes repo>" rev-parse -q --verify MERGE_HEAD` prints a commit),
   first note the files that conflict, then undo the merge, and change nothing else:

   ```bash
   git -C "<notes repo>" diff --name-only --diff-filter=U
   git -C "<notes repo>" merge --abort
   ```

   Report those files, and say that the user has to merge the branch before the next push
   can work.
2. Run the skill's link health check again. If it fails only in files this skill wrote,
   fix them, commit, and check again. If it still fails, or fails in any other file, stop:
   the push failed. Report the file and the link.
3. Push again, the same way as before. If git rejects it for the same reason, start
   again at 1.

If the third push is rejected too, stop: the push failed. Never force push. After a push
that works, go on with the skill, which checks that the push landed. A failed push is
never treated as done: no rows are marked, and the report says that it failed.

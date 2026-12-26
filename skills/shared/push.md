# When git rejects a push to the notes repo

Only for a push that git rejects because the remote has new commits: the output says
`[rejected]` with `fetch first` or `non-fast-forward`. For any other failure, stop now:
the push failed.

Do this up to 3 times, in the notes repo:

1. Merge the new commits (`<branch>` is the branch you push to):

   ```bash
   git pull --no-rebase --no-edit origin <branch>
   ```

   If it fails, run `git merge --abort` if a merge is in progress
   (`git rev-parse -q --verify MERGE_HEAD` prints a commit), change nothing else, and
   stop: the push failed. Never resolve the conflict yourself.
2. Run the skill's link health check again. If it fails, fix the links, commit, and
   check again. Do not push while it fails.
3. Push again, the same way as before. If git rejects it for the same reason, start
   again at 1.

If the third push is rejected too, stop: the push failed. Never force push. After a push
that works, go on with the skill, which checks that the push landed. A failed push is
never treated as done: no rows are marked, and the report says that it failed.

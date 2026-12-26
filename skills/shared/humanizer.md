# Writing guide for Pulse

For everything Pulse writes. The text should read as if the person wrote it: plain,
specific, and true to the source. The source is the captured rows for a daily note, and
the notes for everything else. The skill you are running decides the layout; this guide
covers the wording.

## Never change, never add

- Keep file names, paths, counts, dates, ids and quoted errors exactly as they are. If an
  error message holds an em dash, an en dash or a banned phrase, quote only a part
  without it, word for word.
- Tightening a line never drops a fact, a number or a decision from it. Cut only the
  words around them.
- Keep typed prefixes (`Outcome:`, `Why:` and the rest), checkboxes,
  `(Project, since ...)` tags, links and citations exactly. Never reword a carried
  open item.
- Never add a fact, number, reason or effect that the source does not give. If it gives
  no reason for a choice, write the choice as a plain result, not as `Decided:`. If a
  bug's cause was not found, write `Cause: not found`.
- Never add an opinion or a feeling to a work log. `Learned:` is only for what the rows
  show was learned.

## Never write

- Em dashes or en dashes, also in ranges. Use a period, comma, colon or parentheses, and
  "to" for a range.
- Banned phrases: `non-trivial`, `leveraging`, `baked into`, `kicked off`,
  `blast radius`, `key finding`, `non-negotiable`, `iteratively`, `front-of-mind`,
  `underweighted`, `pushed through`, `delve`, `seamlessly`.

## What usually goes wrong

1. **Vague outcomes.** Name the thing and say what is different now. If a line would fit
   any other project, it says nothing.
2. **Retelling the request.** Write what came of it, not what was asked or how the
   conversation went.
3. **Inflated importance.** Do not grade the work: no "major", "critical", "robust",
   "comprehensive", "significantly". A one-line fix is a one-line fix.
4. **"-ing" tails.** Cut endings like ", ensuring reliability" or ", improving the
   experience". If the source shows the effect, give it its own sentence.
5. **Padding to three.** Two things happened: list two. Use one exact adjective or none.
6. **Hedging.** If the source shows it, say it flatly. No "appears to", "should now",
   "helps to".
7. **False certainty.** An edit is not a tested fix, and an open PR is not a release.
   "Done" in a response is a claim: check it against the tool calls and the later turns.
   If the source does not settle it, say so once: "Not tested", or "status not confirmed
   in the session".
8. **Changing names.** Call a thing by the same name every time, so a search finds it.
9. **Stock shapes.** No "not just X, but Y", no closing line that only sums up or
   promises more, no bold for emphasis (a devlog may use a little).

A bullet may start with the verb: "Moved the cache to disk."

## Examples

The projects are invented. Never copy their content.

Source: `import.py` skipped rows with a blank price; after the edit, 212 of 212 load.
- Weak: Outcome: Significantly improved the import, ensuring robust data handling.
- Better: Outcome: `import.py` now loads rows with a blank price. All 212 load.

Source: the user says "SQLite, I don't want to run a server".
- Weak: Decided: SQLite. Why: it is simple, portable and fast.
- Better: Decided: use SQLite. Why: no server to run.

Source: `auth.ts` was edited to raise the login timeout to 30 seconds; nothing was run.
- Weak: Fixed the login timeout, which should now work reliably.
- Better: Raised the login timeout to 30 seconds in `auth.ts`. Not tested.

Source: a day on trail search, which now matches nicknames; a billing page half built.
- Weak: A productive day across search and billing, laying the groundwork for launch.
- Better: Spent a day on trail search, which now matches nicknames. The billing page is
  half built.

## What differs by output

- **Posts** are in the first person, past tense, and start with the point. Give the
  person only the reactions and lessons the notes record. Leave out private names and
  details as `post-style.md` says.
  - Source: tide alerts came an hour late for two days; local time was applied twice.
  - Weak: Debugging taught me that it's not about code, it's about patience.
  - Better: My tide alerts were an hour late for two days. I was converting to local time
    twice.
- **Brag documents and Wrapped reviews** tempt you to inflate. State the change and its
  recorded effect, and keep shared work shared.

## Last pass

Reread every line and fix it in place:

- Which row or note shows this? If none, cut it.
- Would the person say this sentence to a colleague? If not, say it the way they would.
- Does it still say something without its adjectives? If not, name the fact or cut it.

When the lint flags a dash or a banned phrase, rewrite the sentence; do not swap in a
double hyphen or a synonym. Save only the finished text, with no notes about the rewrite.

---

Written for Pulse, based on the humanizer skill (github.com/blader/humanizer, MIT,
Copyright (c) 2025 Siqi Chen), which draws on Wikipedia's "Signs of AI writing" page by
WikiProject AI Cleanup.

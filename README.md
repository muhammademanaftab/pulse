# Pulse

A memory layer for your work with Claude Code. It quietly remembers every session and turns it into a knowledge base you own.

![Pulse records a week of Claude Code prompts, writes a note every night and a recap every week, and answers a question about past work](assets/demo.gif)

```
/plugin install pulse --marketplace muhammademanaftab/pulse
```

You finish a week of building and most of it is already gone. What did I ship on Tuesday? Why did I redo that whole feature? It is buried in old chat history you will never scroll through again.

Pulse fixes that. It records every Claude Code session to a database you own, and each night it writes up your day, grouped by project, ready to open in Obsidian. It writes the way you would write a journal, plain and clear, so it still makes sense to you months later. Your work stops disappearing.

Your data lives in your own [Convex](https://convex.dev) deployment (free tier) and your own notes repo. There is no Pulse server, and no account to create with us. For what is captured and how it is protected, see [SECURITY.md](SECURITY.md).

A day looks like this:

```markdown
---
date: "2026-06-02"
tags: [pulse, daily]
source: claude-code
projects:
  - "[[Web App]]"
  - "[[Notifications]]"
---

# Tuesday, June 2, 2026

## Summary

Made the app open much faster, fixed a bug that was dropping some notifications, and decided to keep people signed in for longer. The notification fix still needs a load test.

## Work log

### [[Web App]]

- Outcome: The home page opens in about 1 second instead of 4, and changes can be previewed before they go live.
- Added a "preview before you publish" button. Deployed.
- Decided: keep people signed in for 30 days. Why: being asked to log in every visit was the top complaint. Rejected: a 7 day session.
- Rule: anything that deletes data asks "are you sure?" first.
- Open: Add the preview button to the mobile app too.

### [[Notifications]]

- Outcome: Emails and alerts no longer get lost, and people choose which alerts they get.
- Bug: some alerts never arrived. Cause: two workers picked the same job and one dropped it. Fix: lock each job before sending (PR #42).
- Open: Load test the fix before turning it on for everyone.

## Open loops

- [ ] Add the preview button to the mobile app too. (Web App, since Jun 2)
- [ ] Load test the fix before turning it on for everyone. (Notifications, since Jun 2)
- [x] Pick a session length. (Web App, since May 29, done Jun 2)
```

![A sample Pulse vault: six months of daily and project notes, shown as an Obsidian graph](assets/graph.png)

*Every session becomes a linked note. Over months it builds a connected map of what you have built. This is a sample vault, shown as an Obsidian graph.*

## More than a journal

Pulse is built from small skills. The daily note is the first one: it reads your day and writes it up like you would.

Every other skill just reads those notes. These work today:

- A **weekly recap** of what you got done.
- **Wrapped**: a private month or year in review, with recorded activity counts and sourced highlights. Run `/pulse-wrapped`; it never publishes the draft.
- A **page per project** that collects its decisions, bugs, rules and open items, and links every day you worked on it.
- **Recall**: ask "when did I fix the alert bug?" or "why did we pick CSV?" from any project and get the answer with the date and the note it came from.
- **Post drafts**: a LinkedIn post, an X thread and a devlog about your week, written from your notes for you to review. Pulse never posts for you.
- **Standup**: a short Yesterday, Today and Blockers draft from your latest completed daily note. Run `/pulse-standup` when you need a team update; it never sends the draft.
- **Brag document**: a review draft for a date range, grouped by project, with outcomes, decisions and hard bugs fixed. Every claim links to its daily note. Run `/pulse-brag` and name the period; it never sends the draft.
- **Estimated timesheet**: captured Claude Code hours per project, with configurable gaps and rounding. Run `/pulse-timesheet` for a JSON, Markdown or CSV draft.
- **Rules suggestions**: turns the `Rule:` entries your notes hold for a project into proposed additions to that project's CLAUDE.md. Run `/pulse-rules` inside the project; nothing is written without your approval.

The skills named `/pulse-...` are installed one by one, see [On-demand skills](#on-demand-skills).

More can follow the same pattern: small skills that read your notes. They are all possible because your history is plain files you own, not locked inside an app.

## How it works

```
Your Claude Code work  ->  Pulse captures it  ->  your own database
                                                        |
                                  every night           |
                                                        v
              a clear daily note  ->  your notes folder  ->  open in Obsidian
```

- **It captures** every Claude Code session while you work. You do not lift a finger.
- **Every night it writes one clear note** for the day, grouped by project, in plain English so it still makes sense months later.
- **Your notes stay yours.** They are plain files in your own folder, easy to read, search, and reuse.

## What is in this repo

```
backend/          the Convex backend that stores your sessions
skills/
  setup/          install script and the capture hook
  digest/         writes the daily note
  projects/       keeps one page per project
  synth/          writes the weekly note
  wrapped/        counts a month or year and drafts a private review
  posts/          drafts a LinkedIn post, an X thread and a devlog
  standup/        drafts a team update from the latest completed daily note
  brag/           drafts a sourced review document for a date range
  timesheet/      estimates captured Claude Code hours per project
  recall/         answers questions from your notes
  rules/          proposes CLAUDE.md additions from your notes
  shared/         code and the writing guide the skills share
routines/        instructions for the nightly and weekly cloud runs
tests/           run with python3 tests/test_<name>.py
```

## Requirements

- Claude Code
- Python 3.9 or newer (nothing to pip install)
- Node.js 20 or newer (for the Convex CLI)
- A free Convex account
- A git repo for your notes (any GitHub repo works, and you can open it in Obsidian)

## Setup

Install the plugin in Claude Code (2.1.275 or newer):

```
/plugin install pulse --marketplace muhammademanaftab/pulse
```

Then say **"set up pulse"**.

Or clone the repo and ask Claude to set it up:

```
git clone https://github.com/muhammademanaftab/pulse.git
cd pulse
```

Either way, Claude follows the runbook
([skills/setup/SKILL.md](skills/setup/SKILL.md)) and walks you through three steps:

1. **Capture:** deploys your Convex backend, stores your credentials, wires the hook. You log in to Convex in your browser once, when Claude asks.
2. **Daily notes:** Claude asks where your notes should live (it can create `~/pulse-notes`, or use a path you give), writes the config for you, shows you a first note, and installs `/pulse-recall` (the plugin already has it as `/pulse:recall`).
3. **Nightly routine (optional):** Claude walks you through the cloud routine so notes build every night on their own.

If you would rather run the mechanical parts yourself:

```
python3 skills/setup/install.py                                       # capture
python3 skills/setup/install.py notes --repo ~/pulse-notes --create   # notes config
```

After setup, capture is on and every session is recorded. One exception: a turn that ends
in an API error is recorded only while the session stays open, so a one-shot `claude -p`
that ends in one is usually missing.

### Check that it still records

The hook never prints anything, so ask Claude "is Pulse working?", or run this from your clone:

```
python3 skills/setup/install.py status
```

It checks the hook, the backend, your ignore list and your notes repo, says when the last
turn was sent and how many are waiting, and prints the fix for each problem. It only reads,
never shows your token or a turn, and exits with 1 if a check fails.

### On-demand skills

The plugin already has them all, with a colon: `/pulse:recall`, `/pulse:standup` and so on.

From a clone, install the ones you want, then use them in Claude Code from any folder:

```
python3 skills/setup/install.py recall      # /pulse-recall
python3 skills/setup/install.py rules       # /pulse-rules
python3 skills/setup/install.py brag        # /pulse-brag
python3 skills/setup/install.py wrapped     # /pulse-wrapped
python3 skills/setup/install.py timesheet   # /pulse-timesheet
python3 skills/setup/install.py standup     # /pulse-standup
```

They run the scripts in your clone, so keep the clone and re-run the command if you move it.

### Where setup writes

The hook goes into `settings.json` and the skills into `skills/`, both in Claude Code's own
folder: `~/.claude`, or the folder in `CLAUDE_CONFIG_DIR` if you set that variable. If you
set or change it later, run the commands again.

`settings.json.bak`, next to your settings, holds your last settings without Pulse in them.
Upgrading and uninstalling do not replace it.
If Pulse v0.3.3 or older made the backup, it may already contain Pulse's hook.

## Upgrade

With the plugin, run `claude plugin update pulse@eman` in your terminal, restart
Claude Code and say "set up pulse" again. It asks for the Convex login again: choose the
existing project.

From your clone, run:

```
git pull
cd backend && npm install && npx convex dev --once
cd ..
python3 skills/setup/install.py
```

The second line updates your deployed backend. It is what lets a turn that continues after
it ended stay one row, and `install.py` checks for it, so keep this order. Without it,
capture works as before.

Then run the install command again for each `/pulse-...` skill you use, for example
`python3 skills/setup/install.py recall`.

If you use the cloud routines, open each one on claude.ai and replace its instructions
with the new block from [routines/](routines/) (`digest.md`, `synth.md`, `posts.md`).
Until you do, they keep working as before.

Earlier routine runs may have left notes on `claude/` branches of your notes repo. Merge
those branches into the default branch first, before the new instructions run. If a month
hub or an index conflicts, keep the lines from both sides. If a project page conflicts,
keep either side: the next digest rebuilds it.

If your digest runs late in the evening, also move its trigger to early morning (for
example 4:07 AM), so each day's note is ready the next morning. Keep the weekly synth on
Monday, a few hours after the digest. See
[Trigger times](routines/README.md#trigger-times).

## Uninstall

With the plugin, first ask Claude to "uninstall pulse", then run
`claude plugin uninstall pulse@eman` in your terminal. Removing only the plugin
leaves the capture hook on.

From a clone, run:

```
python3 skills/setup/install.py uninstall
```

This removes Pulse's hooks, the installed capture script and every `/pulse-...` skill, from
`~/.claude` and from `CLAUDE_CONFIG_DIR` if it is set. Other hooks are kept. If you added a
command of your own to Pulse's hook, only Pulse's part is taken out. An earlier `settings.json.bak`
is not changed. Running it again prints `nothing to remove`.

Your credentials, config, logs and any unsent turns in `~/.pulse/`, your Convex
deployment and your notes repo are kept. To remove that data too, delete the local folders manually
and delete the deployment in the Convex dashboard. Disable any cloud routines
you configured separately.

## Where the notes live

The digest writes into your notes repo, never into this one:

```
<your-notes-repo>/
|- Pulse/
   |- Daily/
   |  |- Pulse Index.md
   |  |- 2026-06/
   |     |- Pulse 2026-06.md   (month hub)
   |     |- 2026-06-25.md      (a daily note)
   |- Weekly/
   |  |- Pulse Weekly Index.md
   |  |- 2026-06/
   |     |- Pulse Weekly 2026-06.md  (month hub)
   |     |- 2026-06-28.md            (a weekly note, week ending Sunday)
   |- Projects/
   |  |- Web App.md                  (a project page)
   |- Posts/
      |- Pulse Posts Index.md
      |- 2026-06/
         |- Pulse Posts 2026-06.md   (month hub)
         |- 2026-06-28.md            (that week's post drafts)
```

The nightly digest, the weekly synth and the weekly post drafts all run as claude.ai
routines and work with your machine off. Each nightly run writes the 3 most recent days of
the last 14 that are still waiting, so a day that failed or was missed is tried again.
After an outage of more than about 10 days, digest the oldest days by hand: ask Claude to
follow `skills/digest/SKILL.md` for the date. See [routines/](routines/) for the routines and the exact
fields to fill in.

## Configuration

To exclude private folders from capture, list them in `~/.pulse/ignore`; see
[Exclude private folders](SECURITY.md#exclude-private-folders) for the format.

To leave one turn out, put `[no-pulse]` anywhere in your prompt (any letter case).
Pulse skips both the prompt and its response, including messages queued while the
agent is working. A marker in the response alone does not skip the turn. The agent
still sees your message, and a later answer can still mention it. See
[Exclude one turn](SECURITY.md#exclude-one-turn) for the boundary.

Setup writes `~/.pulse/config.yaml` for you from [`config.example.yaml`](config.example.yaml).
Edit it to change any setting below. An environment variable wins over the config file,
and the config file wins over the default.

| Key | Meaning | Default | Environment variable |
|---|---|---|---|
| `timezone` | your timezone, for grouping a day's work | `UTC` | `PULSE_TZ` |
| `notes_repo` | path to your notes git repo | none, setup asks for it | `NOTES_REPO` |
| `vault_subfolder` | folder inside it for daily notes | `Pulse/Daily` | `PULSE_VAULT_SUBFOLDER` |
| `weekly_subfolder` | folder for weekly notes | `Pulse/Weekly` | `PULSE_WEEKLY_SUBFOLDER` |
| `projects_subfolder` | folder for project pages | `Pulse/Projects` | `PULSE_PROJECTS_SUBFOLDER` |
| `posts_subfolder` | folder for post drafts | `Pulse/Posts` | `PULSE_POSTS_SUBFOLDER` |
| `brag_subfolder` | folder for brag documents | `Pulse/Brag` | `PULSE_BRAG_SUBFOLDER` |
| `wrapped_subfolder` | folder for Wrapped drafts | `Pulse/Wrapped` | `PULSE_WRAPPED_SUBFOLDER` |
| `hub_prefix` | name prefix for the month hubs | `Pulse` | `PULSE_HUB_PREFIX` |
| `index_name` | file name of the daily index | `<hub_prefix> Index.md` | `PULSE_INDEX` |
| `weekly_hub_prefix` | name prefix for weekly month hubs | `<hub_prefix> Weekly` | `PULSE_WEEKLY_HUB_PREFIX` |
| `weekly_index` | file name of the weekly index | `<weekly_hub_prefix> Index.md` | `PULSE_WEEKLY_INDEX` |
| `posts_hub_prefix` | name prefix for posts month hubs | `<hub_prefix> Posts` | `PULSE_POSTS_HUB_PREFIX` |
| `posts_index` | file name of the posts index | `<posts_hub_prefix> Index.md` | `PULSE_POSTS_INDEX` |
| `project_labels` | path of the label map | `~/.pulse/project-labels.yaml` | none |

### Project names

Setup also writes `~/.pulse/project-labels.yaml`. Use it to give a folder a nicer
project name in your notes, and to list scratch folders (`tmp`, `scratch...`) whose work
should count toward the real project of that session. A full example:

```yaml
mappings:
  my-app-backend: My App
  my-app-frontend: My App
fallback: Misc
path_patterns:
  - regex: "/work/infra/"
    label: Infra
noise_patterns:
  - regex: "^(tmp|temp|scratch.*)$"
```

- `mappings` maps a folder or project name to the name shown in your notes. The entry
  must be under `mappings:`; `my-app-backend: My App` at the top level of the file is
  ignored without a message.
- `fallback` is the name for work that matches nothing else (default `Misc`).
- `path_patterns` matches a regex against the full folder path and gives it `label`.
- `noise_patterns` lists regexes for scratch folder names. Work in those folders takes
  the label of the real project in the same session, or the fallback.

## Status

Pulse is early (0.x). Capture, the daily note, project pages, the weekly recap, Wrapped, recall, rules suggestions, the standup, the brag document, the estimated timesheet and post drafts (including a devlog) work today. Expect rough edges and breaking changes until 1.0.

## Contributing

PRs are welcome. Start with an issue labeled [good first issue](https://github.com/muhammademanaftab/pulse/labels/good%20first%20issue), and read [CONTRIBUTING.md](CONTRIBUTING.md) for how to run the tests and the house rules. The plan for Codex CLI and Cursor support is in the [roadmap](https://github.com/muhammademanaftab/pulse/issues/61), where help counts most. Questions and ideas go in [Discussions](https://github.com/muhammademanaftab/pulse/discussions).

## License

[MIT](LICENSE).

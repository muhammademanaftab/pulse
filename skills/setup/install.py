#!/usr/bin/env python3
"""Pulse setup.

  python3 skills/setup/install.py                         wire capture (default)
  python3 skills/setup/install.py notes --repo <path> --create   configure daily notes
  python3 skills/setup/install.py recall                  install the /pulse-recall skill
  (the same with rules, brag, wrapped, timesheet or standup in place of recall)
  python3 skills/setup/install.py status                  check that turns are still recorded
  python3 skills/setup/install.py uninstall               remove the hooks and installed skills

Pulse writes to Claude Code's own folder: CLAUDE_CONFIG_DIR when it is set, else ~/.claude.

Capture adds one hook command to settings.json there for two events: Stop (a turn
finished) and StopFailure (a turn ended in an API error). StopFailure needs Claude Code
2.1.78 or newer, because older versions ignore the whole settings file when they see it.
Re-run after updating Claude Code to add it.

Status only reads. It prints one line per check and exits 1 if one of them fails.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import Request, urlopen

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
BACKEND = os.path.join(REPO, "backend")
PULSE_HOME = os.path.expanduser("~/.pulse")
ENV_FILE = os.path.join(PULSE_HOME, ".env")
CONFIG_FILE = os.path.join(PULSE_HOME, "config.yaml")
CONFIG_EXAMPLE = os.path.join(REPO, "config.example.yaml")
DEFAULT_CLAUDE_DIR = os.path.expanduser("~/.claude")
CLAUDE_DIR = os.path.expanduser(os.environ.get("CLAUDE_CONFIG_DIR") or DEFAULT_CLAUDE_DIR)
HOOKS_DIR = os.path.join(PULSE_HOME, "hooks")
HOOK_DEST = os.path.join(HOOKS_DIR, "pulse-capture.py")
LEGACY_HOOK = os.path.join(DEFAULT_CLAUDE_DIR, "hooks", "pulse-capture.py")
SETTINGS = os.path.join(CLAUDE_DIR, "settings.json")
SKILLS = ("recall", "rules", "brag", "wrapped", "timesheet", "standup")
STOP_FAILURE_SINCE = (2, 1, 78)
if os.name == "nt":
    _exe = getattr(sys, "_base_executable", None) or sys.executable
    _py, _hook = (p.replace("\\", "/") for p in (_exe, HOOK_DEST))
    HOOK_PIECE = f'"{_py}" "{_hook}" --source claude-code'
else:
    HOOK_PIECE = 'python3 ~/.pulse/hooks/pulse-capture.py --source claude-code'
HOOK_COMMAND = f"{HOOK_PIECE} || true"


def shell_path(name: str) -> str:
    """Regex for a path ending in name, in quotes or not."""
    return (rf"""(?:"(?:[^"]*[/\\])?{name}"|'(?:[^']*[/\\])?{name}'|"""
            rf"""(?:(?:"[^"\s]*"|\\.|[^\s\\;&|()<>"'`])*[/\\])?{name})""")


EDGE = r"""\s;&|()<>"'`"""
HOOK_PIECE_RE = re.compile(
    rf"(?<![^{EDGE}])" + shell_path(r"(?:python|pypy)[\w.]*") + r"(?:\s+-[A-Za-z]+)*\s+"
    + shell_path(r"pulse-capture\.py") + r"(?:\s+--source claude-code)?"
    + rf"(?![^{EDGE}]|\s+--source)")
OUR_COMMAND_RE = re.compile(rf"\s*{HOOK_PIECE_RE.pattern}\s*(?:\|\|\s*true\s*)?")
SENT_LINE_RE = re.compile(
    r"^\[(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?\+00:00)\] sent prompt=\d+c response=\d+c status=\d+$", re.M)
RUN_SETUP = "run `python3 skills/setup/install.py`"


def die(msg: str) -> None:
    print(f"\n  STOP: {msg}\n", file=sys.stderr)
    sys.exit(1)


def have(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def run(args: list[str], cwd: str | None = None, timeout: int = 60) -> tuple[int, str, str]:
    resolved = shutil.which(args[0]) or args[0]
    try:
        p = subprocess.run([resolved, *args[1:]], cwd=cwd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, "", f"'{' '.join(args)}' timed out after {timeout}s"
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def check_prereqs() -> None:
    print("1. Checking prerequisites...")
    py = [] if os.name == "nt" else [("python3", "this script")]
    for cmd, why in py + [("node", "the Convex CLI"),
                     ("npx", "the Convex CLI"), ("git", "your notes repo")]:
        if not have(cmd):
            die(f"'{cmd}' not found (needed for {why}). Install it and re-run.")
    print(f"   ok: {'python' if os.name == 'nt' else 'python3'}, node, npx, git")


def ensure_backend_deps() -> None:
    print("2. Installing Convex backend deps (backend/)...")
    code, _, err = run(["npm", "install"], cwd=BACKEND, timeout=300)
    if code != 0:
        die(f"npm install failed in {BACKEND}:\n{err}")
    print("   ok")


def deployment_ready() -> bool:
    return os.path.isfile(os.path.join(BACKEND, ".env.local"))


def print_login_instructions() -> None:
    print(
        "\n3. Convex needs a one-time login (the only manual step).\n"
        "   Open a separate terminal window (it asks questions), run these, then re-run\n"
        "   this script:\n\n"
        f'     cd "{BACKEND}"\n'
        "     npx convex dev --once --configure --dev-deployment cloud\n\n"
        "   It logs you in through the browser, then asks for a project (and a team, if you\n"
        "   have several). If you already have a Pulse project, even from a try that stopped\n"
        "   halfway, choose the existing one. Otherwise create a new one and name it pulse.\n"
        "   Answer no if it offers to set up Convex AI files.\n")


def resolve_token() -> str:
    code, out, _ = run(["npx", "convex", "env", "get", "INGEST_TOKEN"], cwd=BACKEND)
    if code == 0 and out and "not found" not in out.lower():
        return out.strip().strip('"')
    token = secrets.token_hex(32)
    code, _, err = run(["npx", "convex", "env", "set", "INGEST_TOKEN", token], cwd=BACKEND)
    if code != 0:
        die(f"could not set INGEST_TOKEN on the deployment:\n{err}")
    return token


def resolve_site_url() -> str:
    code, out, _ = run(["npx", "convex", "run", "setup:siteUrl"], cwd=BACKEND)
    if code == 0 and out:
        url = out.strip().strip('"')
        if url.endswith(".convex.site"):
            return url
    envlocal = os.path.join(BACKEND, ".env.local")
    if os.path.isfile(envlocal):
        for line in open(envlocal, encoding="utf-8"):
            m = re.search(r"https://[\w-]+\.convex\.cloud", line)
            if m:
                return m.group(0).replace(".convex.cloud", ".convex.site")
    die("could not determine the .convex.site URL (run `npx convex run setup:siteUrl`)")


def ingest(url: str, token: str, probe: dict) -> str:
    payload = json.dumps({"project": "pulse-install", "projectPath": "/",
                          "sessionId": "install-verify", **probe}).encode()
    req = Request(url.rstrip("/") + "/ingest", data=payload, method="POST",
                  headers={"Content-Type": "application/json",
                           "Authorization": f"Bearer {token}"})
    with urlopen(req, timeout=15) as resp:
        return resp.read().decode()


def updates_turns(url: str, token: str) -> bool:
    """Send a longer version of a turn the backend already has, and see if it keeps it."""
    event_id = "pulse-install-updates-turns"

    def send(response: str) -> str:
        ingest(url, token, {"message": "pulse install probe", "event_id": event_id,
                            "timestamp": "1970-01-01T00:00:01Z", "response": response})
        req = Request(url.rstrip("/") + "/all?startTs=1&endTs=2000",
                      headers={"Authorization": f"Bearer {token}"})
        with urlopen(req, timeout=15) as resp:
            rows = json.loads(resp.read().decode())["rows"]
        return next(row["response"] for row in rows if row["eventId"] == event_id)

    try:
        longer = send("x") + "x"
        return send(longer) == longer
    except Exception:
        return False


def write_env(url: str, token: str, updates: bool) -> None:
    os.makedirs(PULSE_HOME, exist_ok=True)
    content = f"CONVEX_URL={url}\nCONVEX_TOKEN={token}\n"
    if updates:
        content += "CONVEX_UPDATES_TURNS=1\n"
    if os.path.isfile(ENV_FILE) and open(ENV_FILE, encoding="utf-8").read() == content:
        os.chmod(ENV_FILE, 0o600)
        print(f"4. Credentials already current at {ENV_FILE}")
        return
    with open(ENV_FILE, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    os.chmod(ENV_FILE, 0o600)
    print(f"4. Wrote credentials to {ENV_FILE}")


def save_settings(path: str, settings: dict) -> str:
    backup, note, temp = path + ".bak", "", None
    real = os.path.realpath(path)
    try:
        os.makedirs(os.path.dirname(real), exist_ok=True)
        if os.path.isfile(path):
            note = f" (kept the earlier backup at {backup})"
            if not os.path.isfile(backup) or not any(
                    map(our_hooks, read_settings(path).get("hooks", {}).values())):
                shutil.copy(path, backup)
                note = f" (backup at {backup})"
        fd, temp = tempfile.mkstemp(prefix="settings.", suffix=".tmp", dir=os.path.dirname(real))
        with open(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(settings, f, indent=2, ensure_ascii=False)
            f.write("\n")
        if os.path.isfile(real):
            shutil.copymode(real, temp)
        os.replace(temp, real)
    except (OSError, ValueError) as e:
        die(f"could not write {path} ({e}); it is unchanged.")
    finally:
        if temp and os.path.exists(temp):
            os.unlink(temp)
    return note


def read_settings(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            settings = json.load(f)
    except (OSError, ValueError) as e:
        die(f"{path} cannot be read as JSON ({e}); fix or move it, then re-run.")
    hooks = settings.get("hooks", {}) if isinstance(settings, dict) else None
    if not isinstance(hooks, dict) or not all(
            isinstance(hooks.get(event, []), list) for event in ("Stop", "StopFailure")):
        die(f"{path} has an unexpected shape (it must be an object whose `hooks` is an "
            "object and `hooks.Stop` and `hooks.StopFailure` lists); fix or move it, then re-run.")
    return settings


def with_hook_piece(command: str) -> str:
    """The command with our part brought up to date and the user's part as it was."""
    if OUR_COMMAND_RE.fullmatch(command):
        return HOOK_COMMAND
    return HOOK_PIECE_RE.sub(
        lambda m: m.group(0) if '"' in HOOK_PIECE and command[:m.start()].count('"') % 2
        else HOOK_PIECE, command)


def without_hook_piece(command: str) -> str:
    """The user's part of the command, empty when all of it is ours."""
    return "" if OUR_COMMAND_RE.fullmatch(command) else HOOK_PIECE_RE.sub("true", command)


def our_hooks(groups) -> list[dict]:
    return [h for group in (groups if isinstance(groups, list) else []) if isinstance(group, dict)
            for h in (group.get("hooks") if isinstance(group.get("hooks"), list) else [])
            if isinstance(h, dict) and isinstance(h.get("command"), str)
            and "pulse-capture.py" in h["command"]]


def removable(groups) -> bool:
    return any(without_hook_piece(h["command"]) != h["command"] for h in our_hooks(groups))


def remove_our_hooks(hooks: dict, event: str) -> None:
    kept_groups = []
    for group in hooks[event]:
        ours = our_hooks([group])
        if ours:
            for h in ours:
                h["command"] = without_hook_piece(h["command"])
            group["hooks"] = [h for h in group["hooks"] if h not in ours or h["command"]]
        if not ours or group["hooks"]:
            kept_groups.append(group)
    if kept_groups or event == "Stop":
        hooks[event] = kept_groups
    else:
        del hooks[event]


def claude_version() -> tuple[int, ...] | None:
    try:
        code, out, _ = run(["claude", "--version"], timeout=10)
    except OSError:
        return None
    found = re.search(r"(\d+)\.(\d+)\.(\d+) \(Claude Code\)", out)
    return tuple(int(n) for n in found.groups()) if code == 0 and found else None


def install_hook() -> None:
    settings = read_settings(SETTINGS) if os.path.isfile(SETTINGS) else {}
    hooks = settings.setdefault("hooks", {})

    os.makedirs(HOOKS_DIR, exist_ok=True)
    shutil.copy(os.path.join(HERE, "capture.py"), HOOK_DEST)
    os.chmod(HOOK_DEST, 0o755)
    print(f"5. Copied capture script to {HOOK_DEST}")

    version = claude_version()
    too_old = version is not None and version < STOP_FAILURE_SINCE
    changes = []
    if too_old and removable(hooks.get("StopFailure")):
        remove_our_hooks(hooks, "StopFailure")
        changes.append("removed the StopFailure hook (this Claude Code version ignores the "
                       "whole settings file because of it)")
    outdated = [h for groups in hooks.values() for h in our_hooks(groups)
                if h["command"] != with_hook_piece(h["command"])]
    for h in outdated:
        h["command"] = with_hook_piece(h["command"])
    if outdated:
        changes.append("updated the hook command")
    for event in ("Stop", "StopFailure") if version and not too_old else ("Stop",):
        if not our_hooks(hooks.get(event)):
            hooks.setdefault(event, []).append({"matcher": "", "hooks": [
                {"type": "command", "command": HOOK_COMMAND, "timeout": 30}]})
            changes.append(f"added the {event} hook")
    if changes:
        print(f"   {', '.join(changes)} in {SETTINGS}{save_settings(SETTINGS, settings)}")
    else:
        print(f"   hooks already present in {SETTINGS} (no change)")
    if not our_hooks(hooks.get("StopFailure")):
        reason, fix = ((f"Claude Code {'.'.join(map(str, version))} is older than 2.1.78",
                        "update Claude Code") if version else
                       ("could not read a version from `claude --version`", "make sure `claude` runs in this terminal"))
        print(f"   {reason}, so turns that end in an API error won't be recorded; "
              f"{fix} and run this again to add them")
    if os.path.isfile(LEGACY_HOOK) and not os.path.islink(LEGACY_HOOK):
        shutil.copy(os.path.join(HERE, "capture.py"), LEGACY_HOOK)
        print(f"   refreshed the older copy at {LEGACY_HOOK} (other settings files may still "
              "point at it; `install.py uninstall` removes it)")


def verify(url: str, token: str) -> None:
    print("6. Verifying with a probe record...")
    try:
        body = ingest(url, token, {"message": "pulse install verification probe",
                                   "event_id": "pulse-install-verify"})
        if '"ok":true' in body.replace(" ", ""):
            print("   ok: a record reached your Convex deployment")
        else:
            print(f"   warning: unexpected response: {body}")
    except Exception as e:
        die(f"probe POST failed: {e}\n  Check CONVEX_URL is the .site URL and the token matches.\n"
            "  If the Convex setup stopped halfway, finish it in a separate terminal window, then "
            f're-run:\n    cd "{BACKEND}"\n    npx convex dev --once')


def cmd_capture() -> int:
    print("Pulse capture setup\n")
    check_prereqs()
    ensure_backend_deps()
    if not deployment_ready():
        print_login_instructions()
        return 0
    token = resolve_token()
    url = resolve_site_url()
    updates = updates_turns(url, token)
    write_env(url, token, updates)
    print("   ok: a turn that continues stays one row in your database" if updates else
          "   could not confirm that your backend updates a turn that continues, so capture works "
          "as before; see Upgrade in README.md to update the backend")
    install_hook()
    verify(url, token)
    print("\nDone. Capture is live: every Claude Code turn now records to your Convex.\n"
          "Logs: ~/.pulse/capture.log\n")
    return 0


def detect_timezone() -> str:
    try:
        path = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in path:
            return path.split("zoneinfo/", 1)[1]
    except Exception:
        pass
    print("   could not detect your timezone, using UTC; re-run with "
          "--timezone Area/City (e.g. Europe/London) to fix", file=sys.stderr)
    return "UTC"


def cmd_notes(args) -> int:
    if not have("git"):
        die("'git' not found. Install it and re-run.")
    repo = os.path.abspath(os.path.expanduser(args.repo))
    if os.path.exists(repo) and not os.path.isdir(repo):
        die(f"{repo} is a file, not a folder.")
    if args.timezone:
        try:
            from zoneinfo import available_timezones
            known = available_timezones()
        except Exception:
            known = set()
        if known and args.timezone not in known:
            die(f"unknown timezone {args.timezone!r}. Use an IANA name such as Europe/London.")
    if not os.path.isdir(repo):
        if not args.create:
            die(f"{repo} does not exist. Check the path, or add --create to make it.")
        os.makedirs(repo)
    if not os.path.exists(os.path.join(repo, ".git")):
        code, _, err = run(["git", "init", repo])
        if code != 0:
            die(f"git init failed at {repo}:\n{err}")
        run(["git", "-C", repo, "symbolic-ref", "HEAD", "refs/heads/main"])
        print(f"   initialized notes repo at {repo}")
    else:
        print(f"   using existing notes repo at {repo}")

    if not os.path.isfile(CONFIG_EXAMPLE):
        die(f"missing {CONFIG_EXAMPLE}")
    old = open(CONFIG_FILE, encoding="utf-8-sig").read() if os.path.isfile(CONFIG_FILE) else None
    lines = (old or "").splitlines()
    key_of = lambda line: line.split(":", 1)[0].strip() if ":" in line and not line.startswith("#") else None
    have_keys = {key_of(line) for line in lines}
    wanted = {"notes_repo": f'notes_repo: "{repo}"'}
    if args.timezone or "timezone" not in have_keys:
        wanted["timezone"] = f"timezone: {args.timezone or detect_timezone()}"
    lines = [wanted.get(key_of(line), line) for line in lines]
    for line in open(CONFIG_EXAMPLE, encoding="utf-8").read().splitlines():
        if key_of(line) and key_of(line) not in have_keys:
            lines.append(wanted.get(key_of(line), line))
    content = "\n".join(lines) + "\n"

    os.makedirs(PULSE_HOME, exist_ok=True)
    labels = os.path.join(PULSE_HOME, "project-labels.yaml")
    if not os.path.isfile(labels):
        shutil.copy(os.path.join(REPO, "skills", "digest", "templates", "project-labels.yaml"), labels)
        print(f"   wrote a starter label map at {labels}")
    if old == content:
        print(f"   config already current at {CONFIG_FILE}")
        print(repo)
        return 0
    if old is not None:
        shutil.copy(CONFIG_FILE, CONFIG_FILE + ".bak")
    with open(CONFIG_FILE, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    print(f"   wrote {CONFIG_FILE} (notes_repo={repo}); your other settings are kept")
    print(repo)
    return 0


def cmd_skill(name: str) -> int:
    root = REPO.replace("\\", "/")
    python = f'"{_py}"' if os.name == "nt" else "python3"
    text = open(os.path.join(REPO, "skills", name, "SKILL.md"), encoding="utf-8").read()
    text = text.replace(f"name: {name}", f"name: pulse-{name}", 1)
    text = re.sub(r"python3 (skills/[\w./-]+\.py)", lambda m: f'{python} "{root}/{m.group(1)}"', text)
    text = re.sub(r"(?<![\w./-])skills/[\w./-]*\w", lambda m: f"{root}/{m.group(0)}", text)
    dest = os.path.join(CLAUDE_DIR, "skills", f"pulse-{name}", "SKILL.md")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print(f"   installed /pulse-{name} at {dest}\n"
          "   it runs the script in this clone, so re-run this if you move the repo")
    return 0


def hook_status() -> tuple[str, str | None]:
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            settings = json.load(f)
        hooks = settings.get("hooks", {})
        events = [event for event in ("Stop", "StopFailure") if our_hooks(hooks.get(event))]
    except FileNotFoundError:
        events = []
    except (OSError, ValueError, AttributeError):
        return f"{SETTINGS} cannot be read as Claude Code settings", f"correct settings.json, then {RUN_SETUP}"
    if "Stop" not in events:
        return f"not in {SETTINGS}", RUN_SETUP
    if settings.get("disableAllHooks"):
        return f"all hooks are turned off in {SETTINGS}", "remove `disableAllHooks` from that file"
    if any(h["command"] != with_hook_piece(h["command"]) for event in events for h in our_hooks(hooks[event])):
        return f"the command in {SETTINGS} is not the one setup would write now", RUN_SETUP
    if "StopFailure" not in events:
        return f"on in {SETTINGS}, but turns that end in an API error are not recorded", None
    return f"on in {SETTINGS}", None


def script_status() -> tuple[str, str | None]:
    try:
        with open(HOOK_DEST, "rb") as installed, open(os.path.join(HERE, "capture.py"), "rb") as current:
            if installed.read() == current.read():
                return "the installed hook is the one in this version of Pulse", None
    except OSError:
        return f"cannot read {HOOK_DEST}", RUN_SETUP
    return "the installed hook is not the one in this version of Pulse", RUN_SETUP


def sent_status() -> tuple[str, str | None]:
    for name in ("capture.log", "capture.log.1"):
        try:
            with open(os.path.join(PULSE_HOME, name), encoding="utf-8", errors="replace") as f:
                sent = SENT_LINE_RE.findall(f.read())
        except OSError:
            continue
        if sent:
            return f"last turn sent {datetime.fromisoformat(sent[-1]).astimezone():%Y-%m-%d %H:%M}", None
    return "no sent turn in ~/.pulse/capture.log", "finish a turn in Claude Code, then run this again"


def waiting_status() -> tuple[str, str | None]:
    try:
        waiting = sum(name.endswith(".json") for name in os.listdir(os.path.join(PULSE_HOME, "outbox")))
    except FileNotFoundError:
        waiting = 0
    except OSError:
        return "cannot read ~/.pulse/outbox", "make sure ~/.pulse/outbox is a folder you can open"
    if waiting:
        return f"{waiting} turn{'s' if waiting > 1 else ''} not sent yet, retried after your next turns", None
    return "no turns waiting to be sent", None


def backend_status(url: str | None, token: str | None, fetch) -> tuple[str, str | None]:
    """Ask for the rows of one millisecond in 1970, so the token is tried and no turn is read."""
    if not url or not token:
        return f"no usable CONVEX_URL and CONVEX_TOKEN in {ENV_FILE}", RUN_SETUP
    try:
        if isinstance(fetch(url, token, 1, 2, urlopen)["rows"], list):
            return "it answers and accepts the token", None
    except HTTPError as e:
        if e.code == 401:
            return "it does not accept the token", RUN_SETUP
        return f"it answered with HTTP {e.code}", f"try again in a few minutes; if it stays, {RUN_SETUP}"
    except (OSError, HTTPException) as e:
        return f"no answer ({type(getattr(e, 'reason', e)).__name__})", "check your internet connection, then run this again"
    except (ValueError, KeyError, TypeError):
        pass
    return "the answer is not from Pulse", f"check your internet connection; if it stays, {RUN_SETUP}"


def ignore_status(read_ignore_list) -> tuple[str, str | None]:
    try:
        folders = len(read_ignore_list())
    except (OSError, ValueError):
        return ("cannot read ~/.pulse/ignore, so nothing is recorded",
                "make it a UTF-8 text file with one absolute folder path per line")
    return f"{folders} folder{'' if folders == 1 else 's'} excluded", None


def notes_status(repo: str) -> tuple[str, str | None]:
    command = "`python3 skills/setup/install.py notes --repo <path> --create`"
    if not repo:
        return f"not set up; {command} does it", None
    if not os.path.exists(os.path.join(repo, ".git")):
        return f"no git repo at {repo}", f"put it back, or run {command}"
    return repo, None


def cmd_status() -> int:
    sys.dont_write_bytecode = True
    sys.path[:0] = [HERE, os.path.join(REPO, "skills", "shared")]
    import capture
    import common
    capture.LOG_FILE = os.devnull
    url, token, _ = capture.load_env()
    print("Pulse status\n")
    checks = (("hook", hook_status()), ("script", script_status()), ("sent", sent_status()),
              ("waiting", waiting_status()),
              ("backend", backend_status(url, token, common.fetch_convex_range)),
              ("ignore list", ignore_status(capture.read_ignore_list)),
              ("notes repo", notes_status(common.notes_repo_dir(common.read_config(CONFIG_FILE)))))
    console = sys.stdout.encoding or "utf-8"
    for name, (state, fix) in checks:
        line = f"   {'FAIL' if fix else 'ok'}  {name}: {state}" + (f". Fix: {fix}" if fix else "")
        print(line.encode(console, "backslashreplace").decode(console))
    return 1 if any(fix for _, (_, fix) in checks) else 0


def cmd_uninstall() -> int:
    removed, left = False, []
    claude_dirs = list(dict.fromkeys((CLAUDE_DIR, DEFAULT_CLAUDE_DIR)))
    try:
        found = [(path, read_settings(path)) for path in
                 (os.path.join(folder, "settings.json") for folder in claude_dirs)
                 if os.path.lexists(path)]
        for path, settings in found:
            hooks = settings.get("hooks", {})
            events = [event for event, groups in hooks.items() if removable(groups)]
            for event in events:
                remove_our_hooks(hooks, event)
            if events:
                removed = True
                print(f"Removed the Pulse hook ({', '.join(events)}) from "
                      f"{path}{save_settings(path, settings)}")
            for h in [h for groups in hooks.values() for h in our_hooks(groups)]:
                left.append(h)
                print(f"Left a hook in {path} that is not one Pulse wrote; its script is now empty and "
                      f"does nothing, so change or remove it yourself: {h['command']}")

        for hook in (HOOK_DEST, LEGACY_HOOK):
            if left and os.path.isfile(hook):
                if os.path.getsize(hook):
                    open(hook, "wb").close()
                    removed = True
                    print(f"Emptied {hook}")
            elif os.path.lexists(hook):
                os.unlink(hook)
                removed = True
                print(f"Removed {hook}")
        if os.path.isdir(HOOKS_DIR) and not os.listdir(HOOKS_DIR):
            os.rmdir(HOOKS_DIR)
        for skill in [os.path.join(folder, "skills", f"pulse-{name}") for folder in claude_dirs
                      for name in SKILLS]:
            if os.path.lexists(skill):
                if os.path.islink(skill) or os.path.isfile(skill):
                    os.unlink(skill)
                else:
                    shutil.rmtree(skill)
                removed = True
                print(f"Removed {skill}")
    except OSError as e:
        die(f"could not finish uninstall: {e}")
    if not removed:
        print("nothing to remove")
    print("Kept ~/.pulse/, the Convex deployment and the notes repo; remove the local folders "
          "manually and delete the deployment in the Convex dashboard if you want to remove that data.")
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("capture")
    n = sub.add_parser("notes")
    n.add_argument("--repo", required=True)
    n.add_argument("--create", action="store_true")
    n.add_argument("--timezone", default=None)
    for name in SKILLS:
        sub.add_parser(name)
    sub.add_parser("status")
    sub.add_parser("uninstall")
    args = p.parse_args()
    if args.cmd == "notes":
        return cmd_notes(args)
    if args.cmd in SKILLS:
        return cmd_skill(args.cmd)
    if args.cmd == "status":
        return cmd_status()
    if args.cmd == "uninstall":
        return cmd_uninstall()
    return cmd_capture()


if __name__ == "__main__":
    sys.path.insert(0, os.path.join(REPO, "skills", "shared"))
    from common import utf8_stdio

    utf8_stdio()
    sys.exit(main())

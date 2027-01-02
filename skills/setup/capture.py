#!/usr/bin/env python3
"""Pulse capture hook (L0).

Runs when a coding tool finishes a turn (for Claude Code, as a `Stop` hook, or a
`StopFailure` hook when an API error ended the turn) and POSTs one event to the
user's Convex deployment at `{CONVEX_URL}/ingest`.

It has two parts. An adapter knows one tool: it reads that tool's hook input and
returns the turn (prompt, response, model, session_id, and optionally turn_id, an id
that stays the same while the turn grows, and folders, the folder the session started in
and those the turn worked in). The core knows no tool: it skips ignored
folders, redacts, truncates, builds the event and sends it. An adapter never sends
anything, so every turn goes through the same redaction.

The hook command picks the adapter with `--source <name>`; without it the source
is `claude-code`. To support another tool, write its two functions (the folder of
a hook input, and the turn of a hook input), add them to `ADAPTERS`, and add a
fake hook input for it to `HOOK_INPUTS` in tests/test_capture.py. The folder
function must use the hook input only: it runs before the ignore list is checked,
so it must not open the session. The folders of the turn are checked once it is read,
before anything is saved or sent.

Claude Code writes its transcript late. If the turn's final message (or the text of the
API error that ended it) is in the hook input but not in the transcript yet, the hook
waits up to 2 seconds for it and then takes it from the hook input.

Credentials live in `~/.pulse/.env` (written by skills/setup/install.py):

    CONVEX_URL=https://<deployment>.convex.site   # the .site URL, not .cloud
    CONVEX_TOKEN=<the deployment's INGEST_TOKEN>
    CONVEX_UPDATES_TURNS=1   # only if the backend updates a row when a turn grows

A turn can end more than once, each time with a longer response. With the last line
all its events carry one event_id, so the backend keeps one row with the longest.
Without it, or if the response is truncated or the turn has no turn_id, each longer
version gets its own event_id and row.

Each event is saved to `~/.pulse/outbox/<event_id>.<content hash>.json` just before it
is sent and deleted once the server has answered that it stored it, so a turn is not
lost when the network or the server is down. Two versions of a turn never share a
file. The file is exactly what would be sent: already redacted and truncated. The folder is 0700 and its files 0600. After a successful
send the hook retries up to 5 waiting files; one that fails again moves to the back.
It deletes a file unsent if the server answers 400 or 413, if its folder is now in
the ignore list, if it is not a valid event, if it is a partly written file over an
hour old, or, from the front, when the outbox passes 50 MB. Uninstalling Pulse
leaves the outbox in place.

Local-first to install and dependency-free: standard library only, no pip
install. Never raises into the session: all work is wrapped, failures are logged
to ~/.pulse/capture.log, and the hook always exits 0 with no stdout. If the env
file is missing (capture not set up yet), it no-ops cleanly.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from contextlib import suppress
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ENV_FILE = os.path.expanduser("~/.pulse/.env")
IGNORE_FILE = os.path.expanduser("~/.pulse/ignore")
LOG_FILE = os.path.expanduser("~/.pulse/capture.log")
OUTBOX_DIR = os.path.expanduser("~/.pulse/outbox")
MAX_LOG_BYTES = 5 * 1024 * 1024
MAX_OUTBOX_BYTES = 50 * 1024 * 1024
MAX_BACKLOG_SENDS = 5
BACKLOG_SECONDS = 5
MAX_PARTIAL_FILE_SECONDS = 3600
POST_TIMEOUT_SECONDS = 5
TRANSCRIPT_WAIT_SECONDS = 2
NEVER_ACCEPTED_STATUSES = {400, 413}
MAX_FIELD_CHARS = 100_000
DEFAULT_SOURCE = "claude-code"
SYNTHETIC_MODEL = "<synthetic>"

FILTERED_TOOL_FIELDS = {"content", "old_string", "new_string", "new_source"}
COMMAND_NAME_RE = re.compile(r"<command-name>\s*(/?[^<\s]+)\s*</command-name>")
COMMAND_ARGS_RE = re.compile(r"<command-args>(.*?)</command-args>", re.S)
AUTO_INJECTED_PREFIXES = (
    "<task-notification>",
    "<user-prompt-submit-hook>",
    "<system-reminder>",
    "<command-message>",
    "<command-name>",
    "<local-command-stdout>",
    "[Image: source:",
    "[Request interrupted",
    "Caveat: The messages below were generated",
    "<bash-input>",
    "<bash-stdout>",
    "<bash-stderr>",
)

START = r"(?:(?<![A-Za-z0-9])|(?<=\\[nrt]))"
END = r"(?![A-Za-z0-9])"
HAS_UPPERCASE = r"(?=[A-Za-z0-9_-]{0,30}[A-Z])"
ESCAPED_QUOTE = r"\\{1,7}['\"]"
QUOTE = r"\\{0,7}['\"]"
SECRET_NAME = (
    r"(?:api[_-]?key|access[_-]?key|secret(?:[_-]?key)?|token|passwd|password|passphrase"
    r"|_pass|_pwd|-(?:pass|pwd)(?!:\s+(?!" + QUOTE + r")\S))")
SECRET_KEY_NAME = (
    r"(?:secret[_-]?key[_-]?base|encryption[_-]?key|private[_-]?key"
    r"|service[_-]?role[_-]?key|deploy[_-]?key)")
WRITTEN_BLANK = r"\\(?-i:[nrt])"
BLANKS = r"(?:\s|" + WRITTEN_BLANK + r")*"
NEXT_LINE_IS_A_KEY = (
    r"[ \t]*(?:[\r\n]|\\(?-i:[nr]))" + BLANKS +
    r"(?:#|" + QUOTE + r")?(?:[\w.-]+(?:" + QUOTE + r")?\s*:\s|(?-i:[A-Z0-9_]+|[a-z0-9_.-]+)\s*=(?!=))")
SEPARATOR = r"\s*[=:](?!" + NEXT_LINE_IS_A_KEY + r")(?:\s|\\[nrt])*?"
NOT_A_LOOKUP = (
    r"(?!(?:" + QUOTE + r")?(?:process\.env|os\.[a-z]|\$\{?[A-Za-z_]|undefined\b|null\b|None\b|\[REDACTED:)"
    r"|" + ESCAPED_QUOTE + r"(?:[$#]?\{[A-Za-z_]|\$\(|\\{1,7}\(|\(?\[|\(\?|<[A-Za-z]|['\"]))")
UNQUOTED_VALUE = (
    r"(?:(?!" + WRITTEN_BLANK + r"|" + ESCAPED_QUOTE + r"|(?:" + SECRET_NAME + r"|" + SECRET_KEY_NAME + r")\b(?:" + QUOTE +
    r")?\s*[=:])[^\s'\"]){8,}")
KEY_VALUE_CHAR = r"[^\s'\"`\\,;$(){}\[\]<>|]"
NOT_A_PATH_OR_CALL = (
    r"(?=" + KEY_VALUE_CHAR + r"{0,63}[0-9])"
    r"(?![~.]{1,2}/|[A-Za-z]:/|(?-i:/?(?:[a-z_.-]{3,40}|Users|Volumes)/)|[A-Za-z][A-Za-z0-9+.-]{1,20}://"
    r"|id_(?:rsa|dsa|ecdsa|ed25519)|" + KEY_VALUE_CHAR + r"{0,100}(?:[(\[{<]|\.(?:pem|key|p8|p12|pfx|json|txt)\b))")

REDACT_PATTERNS = (
    ("private-key", re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----.*?"
        r"(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|\Z)", re.S)),
    ("url-credentials", re.compile(r"(?<=://)[^\s:/@]*:[^\s@/]+(?=@)")),
    ("webhook", re.compile(r"https://hooks\.slack\.com/services/[A-Za-z0-9/_-]+")),
    ("aws-key", re.compile(START + r"(?:AKIA|ASIA)[0-9A-Z]{16}" + END)),
    ("github-token", re.compile(
        START + r"(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{20,})" + END)),
    ("slack-token", re.compile(START + r"(?:xox[baprs]|xapp)-[A-Za-z0-9-]{10,}" + END)),
    ("api-key", re.compile(START + r"sk-[A-Za-z0-9_-]{20,}")),
    ("stripe-key", re.compile(START + r"[sr]k_(?:live|test)_[A-Za-z0-9]{10,}" + END)),
    ("jwt", re.compile(
        r"(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]{13,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5})"
        r"([A-Za-z0-9_-]*?(?:(?<![A-Za-z0-9_])|(?<=\\[nrt])))"
        r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}")),
    ("token", re.compile(
        START + r"(?:glpat-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{35}|hf_[A-Za-z0-9]{30,}"
        r"|SG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}"
        r"|npm_[A-Za-z0-9]{36}" + END + r"|[0-9]{6,}:[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])"
        r"|lin_api_[A-Za-z0-9]{40}" + END + r"|shp(?:at|ca|pa|ss)_[A-Za-z0-9]{32}" + END +
        r"|pypi-[A-Za-z0-9_-]{85,}|dckr_pat_[A-Za-z0-9_-]{27}(?![A-Za-z0-9_-])"
        r"|(?:gsk_[A-Za-z0-9]{52}|r8_[A-Za-z0-9]{37}|pplx-[A-Za-z0-9]{48})" + END + r")")),
    ("webhook", re.compile(
        r"https?://(?:(?:canary|ptb)\.)?discord(?:app)?\.com/api/(?:v[0-9]{1,2}/)?webhooks/"
        r"[0-9]{17,20}/[A-Za-z0-9_-]{20,}")),
    ("token", re.compile(
        START + r"(?:sbp_(?:[a-z0-9]{1,10}_)?[A-Za-z0-9]{32,}"
        r"|sb_secret_" + HAS_UPPERCASE + r"[A-Za-z0-9_-]{28,}"
        r"|whsec_[A-Za-z0-9+/]{24,}={0,2}"
        r"|GOCSPX-" + HAS_UPPERCASE + r"[A-Za-z0-9_-]{20,}"
        r"|ya29\.(?:[A-Za-z0-9]{1,4}\.)?[A-Za-z0-9_-]{20,}"
        r"|xai-" + HAS_UPPERCASE + r"[A-Za-z0-9_-]{40,}"
        r"|ntn_[A-Za-z0-9]{40,}"
        r"|figd_" + HAS_UPPERCASE + r"[A-Za-z0-9_-]{36,}"
        r"|ATATT3[A-Za-z0-9+/=_-]{50,}"
        r"|vcp_" + HAS_UPPERCASE + r"[A-Za-z0-9_-]{40,}"
        r"|fc-[a-f0-9]{32}(?![A-Za-z0-9])"
        r"|tvly-(?:[A-Za-z0-9]{1,10}-){0,2}[A-Za-z0-9]{28,}"
        r"|(?:prod|dev|preview|project):[a-z0-9_-]{1,64}(?::[a-z0-9_-]{1,64})?\|"
        + HAS_UPPERCASE + r"[A-Za-z0-9+/_-]{20,}={0,2}"
        r"|(?:[MNO][DTjz][AEIMQUYcgk][w-z0-5]){5,6}[A-Za-z0-9]{0,3}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}"
        r"|AGE-SECRET-KEY-(?:PQ-)?1[A-Z0-9]{50,}"
        r"|sntry[a-z]_[A-Za-z0-9+/=_]{40,}"
        r"|re_" + HAS_UPPERCASE + r"[A-Za-z0-9]{8}_[A-Za-z0-9]{20,}(?![A-Za-z0-9_])"
        r"|(?:dapi[a-f0-9]{32}(?:-[0-9])?|PMAK-[A-Fa-f0-9]{24}-[A-Fa-f0-9]{34}"
        r"|glsa_[A-Za-z0-9]{32}_[A-Fa-f0-9]{8}|NRAK-[A-Za-z0-9]{27}"
        r"|lsv2_(?:pt|sk)_[a-f0-9]{32}_[a-f0-9]{10})" + END +
        r"|glrtr?-" + HAS_UPPERCASE + r"[A-Za-z0-9_-]{20,}(?:(?:\.[0-9a-z]{2})?\.[0-9a-z]{9}" + END + r")?"
        r"|(?<![_-])key-(?=[a-z]{0,31}[0-9])[a-z0-9]{32}(?![A-Za-z0-9_-]))")),
    ("assignment", re.compile(
        r"(" + SECRET_NAME + r"\b(?:" + QUOTE + r")?" + SEPARATOR + NOT_A_LOOKUP +
        r"(?:" + QUOTE + r")?)(?:(?=[^\s)\]},;+])(?:(?<=\")[^\"\r\n]{8,200}?(?<!\\)(?=\\{0,7}\")"
        r"|(?<=')[^'\r\n]{8,200}?(?<!\\)(?=\\{0,7}'))"
        r"|" + UNQUOTED_VALUE + r")", re.I)),
    ("assignment", re.compile(
        r"(" + SECRET_KEY_NAME.upper()
        + r"\b(?:=(?:" + QUOTE + r")?|(?:" + QUOTE + r")?\s*[=:]\s*" + QUOTE + r"))"
        + NOT_A_PATH_OR_CALL + KEY_VALUE_CHAR + r"{8,}(?<![.:!?])")),
    ("assignment", re.compile(
        r"(" + SECRET_KEY_NAME + r"\b(?:" + QUOTE + r")?" + SEPARATOR +
        r"(?:" + QUOTE + r"|(?!(?-i:[a-z]+[_-][a-z0-9_-]+)(?![\w-]))(?=[A-Za-z0-9+/=_-]{24})))"
        + NOT_A_PATH_OR_CALL + KEY_VALUE_CHAR + r"{16,}(?<![.:!?])", re.I)),
    ("password", re.compile(
        r"(" + START + r"(?:pass|pwd|credentials?)(?:[_-][A-Za-z0-9_]{1,40})?(?:" + QUOTE + r")?" + SEPARATOR + NOT_A_LOOKUP +
        r"(?!(?:" + QUOTE + r")?(?:[~.]{0,2}/|[A-Za-z]:[\\/]|[0-9]+\.[0-9]))"
        r"(?:" + QUOTE + r")?)(?=[^\s'\"]{0,63}[0-9])" + UNQUOTED_VALUE, re.I)),
    ("cli-password", re.compile(
        r"(" + START + r"(?:mysql|mariadb)[^\n]{0,200}?\s-p['\"]?)(?!\[REDACTED:)[^\s'\"]{8,}")),
    ("cli-password", re.compile(
        r"(" + START + r"curl\b[^\n]{0,200}?\s(?:-u\s*|--user[=\s]\s*)['\"]?[^\s:'\"]{0,100}:)"
        + NOT_A_LOOKUP + r"[^\s'\"]{8,}")),
    ("bearer", re.compile(START + r"Bearer\s+[A-Za-z0-9._~+/=-]{16,}", re.I)),
    ("basic-auth", re.compile(START + r"Basic\s+[A-Za-z0-9+/]{16,}={0,2}")),
    ("authorization", re.compile(
        r"(" + START + r"authorization['\"]?\s*:\s*['\"]?(?:(?!(?:bearer|basic)\b)[a-z][a-z0-9_-]{0,30}\s+)?)"
        + NOT_A_LOOKUP + r"[A-Za-z0-9._~+/=-]{16,}", re.I)),
    ("cookie", re.compile(
        r"(" + START + r"cookie['\"]?\s*:\s*['\"]?)(?=[^\s=;'\"]{1,256}=)"
        r"[^\r\n]+?(?=['\"](?:[\s,)}\]]|\Z)|[\r\n]|\Z)", re.I)),
    ("hex", re.compile(
        r"(?:\b|(?<=_)|(?<=\\[nrt]))(?![a-f0-9]{40}(?:\b|(?=_)))"
        r"[a-fA-F0-9]{40,}(?:\b|(?=_))")),
)


def redact(text: str) -> str:
    for kind, rx in REDACT_PATTERNS:
        text = rx.sub(lambda m, kind=kind: (m.group(1) if rx.groups else "") + f"[REDACTED:{kind}]", text)
    return text


def truncate(text: str) -> str:
    if len(text) > MAX_FIELD_CHARS:
        half = MAX_FIELD_CHARS // 2
        return text[:half] + "\n[TRUNCATED]\n" + text[-half:]
    return text


def make_event_id(*parts: str) -> str:
    """Stable id for a turn so a double-fired Stop hook does not duplicate rows.
    Built only from transcript content (never the clock), so two firings for the
    same turn produce the same id. The parts are the session id and the turn_id, or
    the session id, prompt and response: then a turn that grew gets a second id."""
    return hashlib.sha256(":".join(map(str, parts)).encode("utf-8")).hexdigest()[:32]


def log(msg: str) -> None:
    try:
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
        try:
            if os.path.getsize(LOG_FILE) > MAX_LOG_BYTES:
                os.replace(LOG_FILE, LOG_FILE + ".1")
        except OSError:
            pass
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now(timezone.utc).isoformat()}] {msg}\n")
    except Exception:
        pass


def normalized_folder(folder: str) -> str:
    if not isinstance(folder, str) or not folder or "\0" in folder:
        raise ValueError("folder must be a nonempty path without null bytes")
    expanded = os.path.expanduser(folder)
    if not os.path.isabs(expanded):
        raise ValueError("folder must be an absolute path")
    return os.path.normcase(os.path.realpath(expanded))


def read_ignore_list() -> list[str]:
    try:
        with open(IGNORE_FILE, encoding="utf-8-sig") as f:
            folders = [line.strip() for line in f
                       if line.strip() and not line.lstrip().startswith("#")]
    except FileNotFoundError:
        if not os.path.lexists(IGNORE_FILE):
            return []
        raise
    return [normalized_folder(folder) for folder in folders]


def is_listed(cwd: str, ignored: list[str]) -> bool:
    if not ignored:
        return False
    current = normalized_folder(cwd)
    for folder in ignored:
        try:
            matches = os.path.commonpath((current, folder)) == folder
        except ValueError:
            continue
        if matches:
            log(f"skipping ignored folder: {os.path.basename(current) or current!r}")
            return True
    return False


def is_ignored_folder(cwd: str) -> bool:
    try:
        return is_listed(cwd, read_ignore_list())
    except (OSError, ValueError):
        log("capture skipped: could not read or validate ~/.pulse/ignore")
        return True


def load_env() -> tuple[str | None, str | None, bool]:
    """Read CONVEX_URL, CONVEX_TOKEN and CONVEX_UPDATES_TURNS from ~/.pulse/.env. The
    first two are None if the file or the key is absent (capture not configured yet)."""
    if not os.path.isfile(ENV_FILE):
        return None, None, False
    url = token = None
    updates_turns = False
    try:
        with open(ENV_FILE, encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip().strip('"').strip("'")
                if k == "CONVEX_URL":
                    url = v
                elif k == "CONVEX_TOKEN":
                    token = v
                elif k == "CONVEX_UPDATES_TURNS":
                    updates_turns = v == "1"
    except Exception as e:
        log(f"env read error: {e}")
    if url and not url.startswith("https://"):
        log(f"refusing non-https CONVEX_URL: {url}")
        return None, None, False
    return url, token, updates_turns


def main_project_name(common_dir: str) -> str:
    """The project a linked git worktree belongs to, from the git folder they share."""
    parent, name = os.path.split(common_dir)
    if name in (".git", ".bare"):
        return os.path.basename(parent)
    return name[:-len(".git")] if name.endswith(".git") else name


def get_git_info(cwd: str) -> tuple[str, str]:
    repo_name = os.path.basename(cwd.rstrip("/\\")) or "unknown"
    username = os.environ.get("USER") or os.environ.get("USERNAME", "unknown")
    try:
        r = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--show-toplevel", "--git-dir", "--git-common-dir"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2,
        )
        if r.returncode == 0 and r.stdout.strip():
            toplevel, git_dir, common_dir = r.stdout.strip().rsplit("\n", 2)
            repo_name = os.path.basename(toplevel)
            git_dir, common_dir = (os.path.realpath(os.path.join(cwd, path)) for path in (git_dir, common_dir))
            if os.path.isdir(common_dir) and os.path.normcase(git_dir) != os.path.normcase(common_dir):
                repo_name = main_project_name(common_dir) or repo_name
    except Exception:
        pass
    try:
        r = subprocess.run(
            ["git", "-C", cwd, "config", "user.name"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2,
        )
        if r.returncode == 0 and r.stdout.strip():
            username = r.stdout.strip()
    except Exception:
        pass
    return repo_name, username


def is_user_typed_text(text: str) -> bool:
    s = text.strip()
    if not s:
        return False
    return not any(s.startswith(p) for p in AUTO_INJECTED_PREFIXES)


def message_of(entry: dict) -> dict:
    msg = entry.get("message")
    return msg if isinstance(msg, dict) else {}


def content_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content
                         if isinstance(b, dict) and isinstance(b.get("text"), str))
    return ""


def command_text(text: str) -> str | None:
    name = COMMAND_NAME_RE.search(text)
    if not name:
        return None
    args = COMMAND_ARGS_RE.search(text)
    command = name.group(1) if name.group(1).startswith("/") else "/" + name.group(1)
    return f"{command} {args.group(1).strip() if args else ''}".strip()


def extract_user_text(entry: dict) -> str | None:
    if entry.get("isMeta") or entry.get("isCompactSummary"):
        return None
    content = message_of(entry).get("content")
    if isinstance(content, str):
        return command_text(content) or (content if is_user_typed_text(content) else None)
    if isinstance(content, list):
        parts = []
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "text":
                continue
            text = block.get("text", "")
            if (command := command_text(text)):
                parts.append(command)
            elif is_user_typed_text(text):
                parts.append(text)
        return "\n".join(parts) if parts else None
    return None


def extract_queued_text(entry: dict) -> str | None:
    queued = entry.get("attachment")
    if not isinstance(queued, dict) or queued.get("type") != "queued_command" \
            or queued.get("commandMode") != "prompt":
        return None
    return extract_user_text({"isMeta": queued.get("isMeta"),
                              "message": {"content": queued.get("prompt")}})


def drop_filtered(value):
    if isinstance(value, dict):
        return {k: drop_filtered(v) for k, v in value.items() if k not in FILTERED_TOOL_FIELDS}
    if isinstance(value, list):
        return [drop_filtered(v) for v in value]
    return value


def render_assistant(parsed: list[dict], start: int) -> tuple[str, str | None]:
    parts: list[str] = []
    model: str | None = None
    last_was_task_noti = False

    for i in range(start + 1, len(parsed)):
        entry = parsed[i]
        et = entry.get("type", "")
        if et == "assistant":
            last_was_task_noti = False
            if model is None and message_of(entry).get("model") != SYNTHETIC_MODEL:
                model = message_of(entry).get("model")
            for b in message_of(entry).get("content") or []:
                if not isinstance(b, dict):
                    continue
                bt = b.get("type", "")
                if bt == "thinking":
                    parts.append(f"<thinking>\n{b.get('thinking', '')}\n</thinking>\n")
                elif bt == "text":
                    parts.append(f"{b.get('text', '')}\n")
                elif bt == "tool_use":
                    name = b.get("name", "")
                    parts.append(f'<tool_use name="{name}">')
                    inp = b.get("input", {})
                    if isinstance(inp, dict):
                        kept = [f"{k}: {v}" for k, v in drop_filtered(inp).items()]
                        if kept:
                            parts.append(", ".join(kept))
                    parts.append("</tool_use>\n")
        elif et == "user" or "permissionMode" in entry:
            if "<task-notification>" in content_text(message_of(entry).get("content")):
                last_was_task_noti = True

    if last_was_task_noti:
        return "", None
    return "\n".join(parts).strip(), model or "claude-code"


def read_transcript(path: str) -> list[dict]:
    parsed = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict):
                parsed.append(entry)
    return parsed


def recorded_folders(entries: list[dict]) -> list[str]:
    return list(dict.fromkeys(entry["cwd"] for entry in entries if isinstance(entry.get("cwd"), str)))


def extract_turn(parsed: list[dict], prompt_id: str | None = None
                 ) -> tuple[str | None, str | None, str | None, str | None, list[str]]:
    prompts = [(i, text) for i, entry in enumerate(parsed)
               if (entry.get("type") == "user" or "permissionMode" in entry)
               and (text := extract_user_text(entry))]
    if not prompts:
        return None, None, None, None, []
    matching = [n for n, (i, _) in enumerate(prompts)
                if prompt_id and parsed[i].get("promptId") == prompt_id]
    named = next((i for i, entry in enumerate(parsed) if prompt_id and entry.get("promptId") == prompt_id), len(parsed))
    current = matching[-1] if matching else max(sum(i < named for i, _ in prompts) - 1, 0)
    start, typed = prompts[current]
    if current + 1 < len(prompts):
        parsed = parsed[:prompts[current + 1][0]]

    response, model = render_assistant(parsed, start)
    if not response and (model is None or typed.startswith("/")):
        return None, None, None, None, []
    queued = [text for entry in parsed[start + 1:] if (text := extract_queued_text(entry))]
    folders = recorded_folders(parsed)[:1] + recorded_folders(parsed[start:])
    return "\n\n".join([typed, *queued]), response, model, parsed[start].get("uuid"), folders


def prompt_span(parsed: list[dict], prompt_id: str | None) -> tuple[int, int] | None:
    """Where the entries of one prompt start and end; None if the file has none."""
    ids = [(i, entry["promptId"]) for i, entry in enumerate(parsed) if entry.get("promptId")]
    own = [i for i, value in ids if value == prompt_id]
    if not own:
        return None
    return own[0], next((i for i, _ in ids if i > own[-1]), len(parsed))


def ends_with_message(entries: list[dict], message: str) -> bool:
    """Whether the last assistant message is `message`, whitespace aside. Claude Code
    writes each block as its own entry. Text the turn went on after does not count."""
    texts: list[str] = []
    message_id = None
    for entry in entries:
        queued = entry.get("attachment")
        if entry.get("type") == "user" or isinstance(queued, dict) and queued.get("type") == "queued_command":
            texts = []
        elif entry.get("type") == "assistant":
            msg = message_of(entry)
            blocks = [b for b in msg.get("content") or [] if isinstance(b, dict)]
            if msg.get("id") != message_id:
                texts, message_id = [], msg.get("id")
            texts += [content_text([block]) for block in blocks]
            if msg.get("stop_reason") == "tool_use" or any(b.get("type") == "tool_use" for b in blocks):
                texts = []
    wanted = "".join(message.split())
    return any("".join("".join(texts[i:]).split()) == wanted for i in range(len(texts)))


def read_finished_turn(path: str, prompt_id: str | None, last_message: str | None) -> list[dict]:
    """The transcript once it holds the turn's final message. Claude Code writes the
    file late, so wait for the message, and add it if it does not come in time."""
    deadline = time.monotonic() + TRANSCRIPT_WAIT_SECONDS
    while True:
        parsed = read_transcript(path)
        if not isinstance(last_message, str) or not last_message.strip():
            return parsed
        span = prompt_span(parsed, prompt_id)
        if ends_with_message(parsed[slice(*span)] if span else parsed, last_message):
            return parsed
        if time.monotonic() >= deadline:
            break
        time.sleep(0.1)
    if span:
        parsed.insert(span[1], {"type": "assistant", "message": {
            "model": SYNTHETIC_MODEL, "content": [{"type": "text", "text": last_message}]}})
    return parsed


def post_event(url: str, token: str, payload: dict) -> None:
    endpoint = url.rstrip("/") + "/ingest"
    req = Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    with urlopen(req, timeout=POST_TIMEOUT_SECONDS) as resp:
        try:
            stored = json.loads(resp.read()).get("ok") is True
        except (ValueError, AttributeError):
            stored = False
        if not stored:
            raise URLError("the reply did not come from Pulse")
        log(
            f"sent prompt={len(payload.get('message') or '')}c "
            f"response={len(payload.get('response') or '')}c status={resp.status}"
        )


def remove_file(path: str) -> None:
    with suppress(OSError):
        os.remove(path)


def outbox_files() -> list[tuple[int, str, int]]:
    files = []
    with suppress(OSError):
        for name in os.listdir(OUTBOX_DIR):
            path = os.path.join(OUTBOX_DIR, name)
            with suppress(OSError):
                info = os.stat(path)
                files.append((info.st_mtime_ns, path, info.st_size))
    return sorted(files)


def save_to_outbox(payload: dict) -> str:
    content = make_event_id(payload["message"], payload["response"])
    name = os.path.join(OUTBOX_DIR, f"{payload['event_id']}.{content}")
    path, partial = f"{name}.json", f"{name}.{os.getpid()}.tmp"
    try:
        os.makedirs(OUTBOX_DIR, mode=0o700, exist_ok=True)
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        os.replace(partial, path)
    except OSError as e:
        log(f"could not save the event to the outbox: {type(e).__name__} {e.strerror}")
        remove_file(partial)
    return path


def trim_outbox() -> None:
    for modified_ns, path, _ in outbox_files():
        if path.endswith(".tmp") and time.time() - modified_ns / 1e9 > MAX_PARTIAL_FILE_SECONDS:
            remove_file(path)
    files = outbox_files()
    excess = sum(size for _, _, size in files) - MAX_OUTBOX_BYTES
    for _, path, size in files:
        if excess <= 0:
            return
        log("outbox is full, deleted its oldest event")
        remove_file(path)
        excess -= size


def deliver(url: str, token: str, payload: dict, path: str) -> str:
    try:
        post_event(url, token, payload)
    except HTTPError as e:
        if e.code not in NEVER_ACCEPTED_STATUSES:
            log(f"POST failed: HTTP {e.code}")
            return "failed"
        log(f"POST refused for good: HTTP {e.code}, event dropped")
        remove_file(path)
        return "refused"
    except Exception as e:
        log(f"POST failed: {type(e).__name__} {getattr(e, 'reason', '')}".rstrip())
        return "unreachable"
    remove_file(path)
    return "delivered"


def send_backlog(url: str, token: str, started: float) -> None:
    try:
        ignored = read_ignore_list()
    except (OSError, ValueError):
        log("waiting turns not sent: could not read or validate ~/.pulse/ignore")
        return
    sends = 0
    for _, path, _ in outbox_files():
        if sends == MAX_BACKLOG_SENDS or time.monotonic() - started >= BACKLOG_SECONDS:
            return
        if not path.endswith(".json"):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                payload = json.load(f)
        except OSError:
            continue
        except (ValueError, RecursionError):
            payload = None
        if not isinstance(payload, dict):
            log("deleted an outbox file that is not a valid event")
            remove_file(path)
            continue
        try:
            listed = is_listed(payload.get("project_path"), ignored)
        except (OSError, ValueError):
            continue
        if listed:
            remove_file(path)
            continue
        sends += 1
        outcome = deliver(url, token, payload, path)
        if outcome in ("failed", "unreachable"):
            with suppress(OSError):
                os.utime(path)
        if outcome == "unreachable":
            return


def claude_code_folder(hook_input: dict) -> str:
    return hook_input.get("cwd", os.getcwd())


def claude_code_turn(hook_input: dict) -> dict | None:
    transcript_path = hook_input.get("transcript_path", "")
    if not transcript_path or not os.path.isfile(transcript_path):
        log(f"transcript not found: {transcript_path}")
        return None
    prompt_id = hook_input.get("prompt_id")
    prompt, response, model, uuid, folders = extract_turn(
        read_finished_turn(transcript_path, prompt_id, hook_input.get("last_assistant_message")), prompt_id)
    if not prompt:
        log("no real user prompt found, skipping")
        return None
    return {"prompt": prompt, "response": response or "", "model": model,
            "session_id": hook_input.get("session_id", ""), "turn_id": uuid, "folders": folders}


ADAPTERS = {
    "claude-code": (claude_code_folder, claude_code_turn),
}


def build_event(source: str, cwd: str, turn: dict, updates_turns: bool = False) -> dict:
    """The event for a turn. It keeps one id while the turn grows only if the backend
    would store the longer version: a truncated response no longer gets longer."""
    project, username = get_git_info(cwd)
    prompt, response = (turn[field].encode("utf-8", "replace").decode("utf-8")
                        for field in ("prompt", "response"))
    redacted, turn_id = redact(response), turn.get("turn_id")
    if updates_turns and turn_id and isinstance(turn_id, str) and len(redacted) <= MAX_FIELD_CHARS:
        event_id = make_event_id(turn["session_id"], turn_id)
    else:
        event_id = make_event_id(turn["session_id"], prompt, response)
    return {
        "username": username,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event_id": event_id,
        "message": truncate(redact(prompt)),
        "response": truncate(redacted),
        "project": project,
        "project_path": cwd,
        "session_id": turn["session_id"],
        "model": turn.get("model") or "unknown",
        "source": source,
    }


def capture(source: str, hook_input: dict, updates_turns: bool = False) -> dict | None:
    """The event for one hook input, or None when there is nothing to send. The ignore
    list is checked for the current folder before the adapter reads anything from the
    session, and for the folders the session recorded once the turn is read."""
    folder_of, turn_of = ADAPTERS[source]
    cwd = folder_of(hook_input)
    if is_ignored_folder(cwd):
        return None
    turn = turn_of(hook_input)
    if not turn or any(is_ignored_folder(folder) for folder in turn.get("folders", [])):
        return None
    if "[no-pulse]" in turn["prompt"].lower():
        log("turn skipped: [no-pulse]")
        return None
    return build_event(source, cwd, turn, updates_turns)


def source_arg(argv: list[str]) -> str:
    for i, arg in enumerate(argv):
        if arg == "--source":
            return argv[i + 1] if i + 1 < len(argv) else ""
        if arg.startswith("--source="):
            return arg[len("--source="):]
    return DEFAULT_SOURCE


def main(argv: list[str] | None = None) -> None:
    url, token, updates_turns = load_env()
    if not url or not token:
        if os.path.isfile(ENV_FILE):
            log(f"no usable CONVEX_URL/CONVEX_TOKEN in {ENV_FILE}, skipping "
                "(run skills/setup/install.py)")
        return

    try:
        hook_input = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except Exception as e:
        log(f"stdin parse error: {e}")
        return
    if not isinstance(hook_input, dict):
        log("stdin is not a JSON object, skipping")
        return

    source = source_arg(argv or [])
    if source not in ADAPTERS:
        log(f"unknown source {source!r}, skipping (known: {', '.join(sorted(ADAPTERS))})")
        return

    payload = capture(source, hook_input, updates_turns)
    if payload is None:
        return

    path = save_to_outbox(payload)
    trim_outbox()
    started = time.monotonic()
    if deliver(url, token, payload, path) == "delivered":
        send_backlog(url, token, started)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception as e:
        log(f"fatal: {e}")
    sys.exit(0)

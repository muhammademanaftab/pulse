#!/usr/bin/env python3
"""Tests for Pulse hook install and uninstall, using temporary installations only.

    python3 tests/test_install.py
"""
from __future__ import annotations

import contextlib
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("install", REPO / "skills" / "setup" / "install.py")
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)


@contextlib.contextmanager
def installation(version=(2, 1, 78)):
    with tempfile.TemporaryDirectory() as root:
        root = Path(root)
        claude = root / "a b" / ".claude"
        pulse = root / ".pulse"
        with patch.multiple(setup, CLAUDE_DIR=str(claude), DEFAULT_CLAUDE_DIR=str(claude),
                            HOOKS_DIR=str(pulse / "hooks"),
                            HOOK_DEST=str(pulse / "hooks" / "pulse-capture.py"),
                            LEGACY_HOOK=str(claude / "hooks" / "pulse-capture.py"),
                            SETTINGS=str(claude / "settings.json"),
                            PULSE_HOME=str(pulse), ENV_FILE=str(pulse / ".env"),
                            CONFIG_FILE=str(pulse / "config.yaml"),
                            claude_version=lambda: version):
            yield root


def write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def uninstall():
    with patch.object(sys, "argv", ["install.py", "uninstall"]), \
            contextlib.redirect_stdout(io.StringIO()) as out:
        assert setup.main() == 0
    return out.getvalue()


def install_hook():
    with contextlib.redirect_stdout(io.StringIO()) as out:
        setup.install_hook()
    return out.getvalue()


def read_settings():
    return json.loads(Path(setup.SETTINGS).read_text(encoding="utf-8"))


def commands(event):
    return [h["command"] for group in read_settings()["hooks"][event] for h in group["hooks"]]


def our_group(command=None):
    return {"matcher": "", "hooks": [
        {"type": "command", "command": command or setup.HOOK_COMMAND, "timeout": 30}]}


def test_hook_command_names_the_shared_copy_and_the_source():
    assert "pulse-capture.py" in setup.HOOK_COMMAND, setup.HOOK_COMMAND
    assert "/.pulse/hooks/" in setup.HOOK_COMMAND.replace("\\", "/"), setup.HOOK_COMMAND
    assert "/.claude/" not in setup.HOOK_COMMAND.replace("\\", "/"), setup.HOOK_COMMAND
    assert setup.HOOK_COMMAND.endswith(" --source claude-code || true"), setup.HOOK_COMMAND


def test_install_hook_on_a_fresh_machine_and_again():
    with installation():
        install_hook()
        assert Path(setup.HOOK_DEST).is_file()
        assert read_settings() == {"hooks": {"Stop": [our_group()], "StopFailure": [our_group()]}}
        assert not Path(setup.LEGACY_HOOK).exists()
        before = Path(setup.SETTINGS).read_bytes()
        assert "no change" in install_hook()
        assert Path(setup.SETTINGS).read_bytes() == before


def test_install_hook_upgrades_an_older_install_and_keeps_its_copy_working():
    for legacy in ("python3 ~/.claude/hooks/pulse-capture.py || true",
                   '"C:/Python/python.exe" "C:/Users/A B/.claude/hooks/pulse-capture.py" || true'):
        with installation():
            other = {"type": "command", "command": "notify", "timeout": 17}
            original = json.dumps({"theme": "dark", "hooks": {"Stop": [{"matcher": "", "hooks": [
                {"type": "command", "command": legacy, "timeout": 30}, other]}]}})
            write(setup.SETTINGS, original)
            write(setup.LEGACY_HOOK, "synthetic capture script from an older install")
            neighbor = Path(setup.LEGACY_HOOK).parent / "other.py"
            write(neighbor, "keep this")
            install_hook()
            assert commands("Stop") == [setup.HOOK_COMMAND, "notify"]
            assert commands("StopFailure") == [setup.HOOK_COMMAND]
            script = (REPO / "skills" / "setup" / "capture.py").read_bytes()
            assert Path(setup.HOOK_DEST).read_bytes() == script
            assert Path(setup.LEGACY_HOOK).read_bytes() == script
            assert neighbor.read_text(encoding="utf-8") == "keep this"
            assert Path(setup.SETTINGS + ".bak").read_text(encoding="utf-8") == original
            settings = json.loads(Path(setup.SETTINGS).read_text(encoding="utf-8"))
            assert settings["theme"] == "dark" and settings["hooks"]["Stop"][0]["hooks"][1] == other


def test_upgrade_adds_stop_failure_and_changes_nothing_else():
    for version in ((2, 1, 78), (2, 2, 0), (3, 0, 0)):
        with installation(version):
            ours = {"type": "command", "command": setup.HOOK_COMMAND, "timeout": 95}
            other = {"type": "command", "command": "notify"}
            theirs = {"matcher": "rate_limit", "hooks": [{"type": "command", "command": "alert"}]}
            settings = {"zeta": 1, "hooks": {
                "Stop": [{"matcher": "mine", "hooks": [other, ours]}],
                "StopFailure": [theirs],
                "PreToolUse": [{"matcher": "Bash", "hooks": [other]}]}, "alpha": "\u00e9"}
            write(setup.SETTINGS, json.dumps(settings))
            out = install_hook()
            assert "added the StopFailure hook" in out and "added the Stop hook" not in out, out
            settings["hooks"]["StopFailure"].append(our_group())
            assert json.dumps(read_settings()) == json.dumps(settings)
            before = Path(setup.SETTINGS).read_bytes()
            backup = Path(setup.SETTINGS + ".bak").read_bytes()
            assert "no change" in install_hook()
            assert Path(setup.SETTINGS).read_bytes() == before
            assert Path(setup.SETTINGS + ".bak").read_bytes() == backup


def test_stop_failure_is_not_added_for_an_old_or_unknown_version():
    for version, reason, fix in (((2, 1, 77), "older than 2.1.78", "update Claude Code"),
                                 ((2, 0, 99), "older than 2.1.78", "update Claude Code"),
                                 (None, "could not read a version from",
                                  "make sure `claude` runs in this terminal")):
        with installation(version):
            out = install_hook()
            assert read_settings() == {"hooks": {"Stop": [our_group()]}}
            assert reason in out and "API error" in out and f"{fix} and run this again" in out, out
            assert version or "update Claude Code" not in out, out
            before = Path(setup.SETTINGS).read_bytes()
            assert "no change" in install_hook()
            assert Path(setup.SETTINGS).read_bytes() == before


def test_old_version_drops_our_stop_failure_entry():
    theirs = {"matcher": "", "hooks": [{"type": "command", "command": "alert"}]}
    for before, after in (([our_group()], None), ([theirs, our_group()], [theirs])):
        with installation((2, 1, 77)):
            write(setup.SETTINGS, json.dumps(
                {"hooks": {"Stop": [our_group()], "StopFailure": before}, "theme": "dark"}))
            assert "removed the StopFailure hook" in install_hook()
            expected = {"Stop": [our_group()], **({"StopFailure": after} if after else {})}
            assert read_settings() == {"hooks": expected, "theme": "dark"}
            assert "no change" in install_hook()


def test_unknown_version_leaves_our_stop_failure_entry():
    with installation(None):
        original = json.dumps({"hooks": {"Stop": [our_group()], "StopFailure": [our_group()]}})
        write(setup.SETTINGS, original)
        out = install_hook()
        assert "no change" in out and "API error" not in out, out
        assert Path(setup.SETTINGS).read_text(encoding="utf-8") == original


def test_install_invalid_settings_writes_nothing():
    for original in ("not JSON", "[]", '{"hooks": []}', '{"hooks": {"Stop": {}}}',
                     '{"hooks": {"StopFailure": {}}}', '{"hooks": {"Stop": [], "StopFailure": null}}'):
        with installation():
            write(setup.SETTINGS, original)
            with contextlib.redirect_stderr(io.StringIO()) as err:
                try:
                    install_hook()
                except SystemExit as error:
                    assert error.code == 1, error.code
                else:
                    raise AssertionError("invalid settings must stop install")
            assert "fix or move it, then re-run" in err.getvalue(), err.getvalue()
            assert Path(setup.SETTINGS).read_text(encoding="utf-8") == original
            assert not Path(setup.PULSE_HOME).exists()
            assert not Path(setup.SETTINGS + ".bak").exists()


def test_claude_version_reads_only_a_clear_answer():
    for result, expected in (((0, "2.1.78 (Claude Code)", ""), (2, 1, 78)),
                             ((0, "a notice\n2.1.335 (Claude Code)", ""), (2, 1, 335)),
                             ((0, "node 20.1.3", ""), None), ((0, "", ""), None),
                             ((1, "2.1.78 (Claude Code)", ""), None),
                             ((124, "", "timed out"), None), (FileNotFoundError(), None),
                             (PermissionError(), None)):
        with patch.object(setup, "run", side_effect=[result]):
            assert setup.claude_version() == expected, result


def test_login_instructions_give_one_command_that_picks_a_project():
    with contextlib.redirect_stdout(io.StringIO()) as out:
        setup.print_login_instructions()
    assert f'cd "{setup.BACKEND}"' in out.getvalue(), out.getvalue()
    assert "npx convex dev --once --configure --dev-deployment cloud\n" in out.getvalue(), out.getvalue()


def test_installed_copy_is_the_capture_script_in_this_repo():
    with installation():
        install_hook()
        source = REPO / "skills" / "setup" / "capture.py"
        assert Path(setup.HOOK_DEST).read_bytes() == source.read_bytes()


def test_uninstall_preserves_other_hooks_and_backs_up_settings():
    commands = (
        setup.HOOK_COMMAND,
        "python3 ~/.claude/hooks/pulse-capture.py || true",
        '"C:/Python/python.exe" "C:/Users/A B/.claude/hooks/pulse-capture.py" || true',
    )
    for command in commands:
        with installation():
            other = {"type": "command", "command": "notify", "timeout": 17}
            unrelated = {"matcher": "other", "hooks": [{"type": "prompt", "prompt": "done?"}]}
            settings = {
                "permissions": {"allow": ["Read"]},
                "hooks": {
                    "Stop": [
                        {"matcher": "", "timeout": 40, "hooks": [
                            {"type": "command", "command": command}, other]},
                        {"matcher": "", "hooks": [{"type": "command", "command": command}]},
                        unrelated,
                    ],
                    "SessionStart": [{"hooks": [{"type": "command", "command": "hello"}]}],
                },
            }
            original = json.dumps(settings, indent=4) + "\n"
            write(setup.SETTINGS, original)
            out = uninstall()
            settings["hooks"]["Stop"] = [
                {"matcher": "", "timeout": 40, "hooks": [other]}, unrelated]
            assert json.loads(Path(setup.SETTINGS).read_text(encoding="utf-8")) == settings
            assert Path(setup.SETTINGS + ".bak").read_text(encoding="utf-8") == original
            assert "nothing to remove" not in out, out


def test_uninstall_removes_our_entry_from_every_event():
    theirs = {"matcher": "", "hooks": [{"type": "command", "command": "alert"}]}
    with installation():
        write(setup.SETTINGS, json.dumps({"hooks": {
            "Stop": [our_group()], "StopFailure": [our_group()], "Interrupt": [our_group()],
            "SessionEnd": [theirs, our_group("python3 ~/.claude/hooks/pulse-capture.py || true")]}}))
        out = uninstall()
        assert read_settings() == {"hooks": {"Stop": [], "SessionEnd": [theirs]}}
        assert "Stop, StopFailure, Interrupt, SessionEnd" in out, out
        assert "nothing to remove" in uninstall()


def test_uninstall_after_install_leaves_only_what_was_there():
    with installation():
        write(setup.SETTINGS, json.dumps({"theme": "dark", "hooks": {"Stop": []}}))
        install_hook()
        uninstall()
        assert read_settings() == {"theme": "dark", "hooks": {"Stop": []}}


def test_uninstall_removes_installed_files_and_keeps_user_data():
    with installation() as root:
        recall = Path(setup.CLAUDE_DIR) / "skills" / "pulse-recall"
        write(setup.HOOK_DEST, "synthetic capture script")
        write(setup.LEGACY_HOOK, "synthetic capture script from an older install")
        write(recall / "SKILL.md", "synthetic recall skill")
        write(recall / "nested" / "extra.txt", "installed extra")
        kept = [Path(setup.ENV_FILE), Path(setup.CONFIG_FILE),
                Path(setup.PULSE_HOME) / "capture.log", root / "notes" / "note.md",
                Path(setup.HOOKS_DIR) / "other.py",
                Path(setup.LEGACY_HOOK).parent / "other.py",
                Path(setup.CLAUDE_DIR) / "skills" / "other" / "SKILL.md"]
        for path in kept:
            write(path, "keep this")
        out = uninstall()
        assert not Path(setup.HOOK_DEST).exists()
        assert not Path(setup.LEGACY_HOOK).exists()
        assert not recall.exists()
        assert not Path(setup.SETTINGS).exists()
        assert all(path.read_text(encoding="utf-8") == "keep this" for path in kept)
        assert "Kept" in out and "Convex" in out and "manually" in out, out


def test_uninstall_twice_changes_nothing_the_second_time():
    with installation():
        original = json.dumps({"hooks": {"Stop": [{"hooks": [
            {"command": "python3 pulse-capture.py"}]}]}})
        write(setup.SETTINGS, original)
        write(setup.HOOK_DEST, "synthetic capture script")
        uninstall()
        assert not Path(setup.HOOKS_DIR).exists()
        paths = [Path(setup.SETTINGS), Path(setup.SETTINGS + ".bak")]
        before = [(p.read_bytes(), p.stat().st_mtime_ns) for p in paths]
        assert "nothing to remove" in uninstall()
        assert [(p.read_bytes(), p.stat().st_mtime_ns) for p in paths] == before


def test_uninstall_without_an_installation_creates_nothing():
    with installation() as root:
        assert "nothing to remove" in uninstall()
        assert list(root.iterdir()) == []


def test_uninstall_without_pulse_preserves_settings_bytes():
    for settings in ({"theme": "dark"}, {"hooks": {}}, {"hooks": {"Stop": []}},
                     {"hooks": {"Stop": ["unknown", {"hooks": "unknown"}, {"hooks": []}]}},
                     {"hooks": {"StopFailure": [], "SessionStart": "unknown"}}):
        with installation():
            original = json.dumps(settings, indent=4) + "\n"
            write(setup.SETTINGS, original)
            assert "nothing to remove" in uninstall()
            assert Path(setup.SETTINGS).read_text(encoding="utf-8") == original
            assert not Path(setup.SETTINGS + ".bak").exists()


def test_uninstall_invalid_settings_leaves_installation_intact():
    for original in ("not JSON", "[]", '{"hooks": []}', '{"hooks": {"Stop": {}}}',
                     '{"hooks": {"StopFailure": {}}}'):
        with installation():
            write(setup.SETTINGS, original)
            write(setup.HOOK_DEST, "synthetic capture script")
            with contextlib.redirect_stderr(io.StringIO()):
                try:
                    uninstall()
                except SystemExit as error:
                    assert error.code == 1, error.code
                else:
                    raise AssertionError("invalid settings must stop uninstall")
            assert Path(setup.SETTINGS).read_text(encoding="utf-8") == original
            assert Path(setup.HOOK_DEST).exists()
            assert not Path(setup.SETTINGS + ".bak").exists()


def test_uninstall_unlinks_recall_without_following_symlink():
    with installation() as root:
        target = root / "kept-skill"
        write(target / "SKILL.md", "keep this")
        recall = Path(setup.CLAUDE_DIR) / "skills" / "pulse-recall"
        recall.parent.mkdir(parents=True)
        try:
            recall.symlink_to(target, target_is_directory=True)
        except OSError:
            if os.name == "nt":
                return
            raise
        uninstall()
        assert not recall.is_symlink()
        assert (target / "SKILL.md").read_text(encoding="utf-8") == "keep this"


def test_uninstall_removes_every_installed_skill():
    with installation():
        skills = Path(setup.CLAUDE_DIR) / "skills"
        for name in setup.SKILLS:
            write(skills / f"pulse-{name}" / "SKILL.md", "synthetic skill")
        out = uninstall()
        assert list(skills.iterdir()) == [] and out.count("Removed") == len(setup.SKILLS), out


def test_settings_keep_their_symlink_and_mode():
    with installation() as root:
        real = root / "dotfiles" / "claude.json"
        write(real, json.dumps({"theme": "dark"}))
        real.chmod(0o640)
        mode = real.stat().st_mode
        Path(setup.CLAUDE_DIR).mkdir(parents=True)
        try:
            Path(setup.SETTINGS).symlink_to(real)
        except OSError:
            if os.name == "nt":
                return
            raise
        install_hook()
        assert Path(setup.SETTINGS).is_symlink()
        assert json.loads(real.read_text(encoding="utf-8"))["hooks"]["Stop"] == [our_group()]
        assert real.stat().st_mode == mode
        assert [p.name for p in real.parent.iterdir()] == ["claude.json"]


def test_a_failed_settings_write_changes_nothing():
    for broken in ("json.dump", "os.replace"):
        with installation():
            original = json.dumps({"theme": "dark"})
            write(setup.SETTINGS, original)
            with patch(broken, side_effect=OSError("disk full")), \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                try:
                    install_hook()
                except SystemExit as error:
                    assert error.code == 1, error.code
                else:
                    raise AssertionError("a failed write must stop install")
            assert "disk full" in err.getvalue() and setup.SETTINGS in err.getvalue(), err.getvalue()
            assert Path(setup.SETTINGS).read_text(encoding="utf-8") == original
            assert sorted(p.name for p in Path(setup.CLAUDE_DIR).iterdir()) == [
                "settings.json", "settings.json.bak"]


def test_backup_holds_the_last_settings_without_pulse():
    with installation((2, 1, 77)):
        backup = Path(setup.SETTINGS + ".bak")
        first = json.dumps({"theme": "dark"})
        write(setup.SETTINGS, first)
        assert "backup at" in install_hook()
        assert backup.read_text(encoding="utf-8") == first
        with patch.object(setup, "claude_version", lambda: (2, 1, 78)):
            out = install_hook()
        assert "added the StopFailure hook" in out and "kept the earlier backup" in out, out
        assert backup.read_text(encoding="utf-8") == first
        assert "kept the earlier backup" in uninstall()
        assert backup.read_text(encoding="utf-8") == first
        second = json.dumps({"theme": "light"})
        write(setup.SETTINGS, second)
        install_hook()
        assert backup.read_text(encoding="utf-8") == second


WINDOWS_OLD = '"C:/x y/python.exe" "C:/Users/A B/.claude/hooks/pulse-capture.py"'
WINDOWS_NEW = '"C:/x y/python3.12.exe" "C:/Users/A B/.pulse/hooks/pulse-capture.py" --source claude-code'
OUR_FORMS = ("python3 ~/.claude/hooks/pulse-capture.py",
             "python3 ~/.pulse/hooks/pulse-capture.py --source claude-code",
             "/usr/bin/python3.9 -u /home/a/.claude/hooks/pulse-capture.py",
             'python3 "$HOME"/.claude/hooks/pulse-capture.py',
             "python3 '/Users/A B/.claude/hooks/pulse-capture.py'",
             "python3 /Users/A\\ B/.claude/hooks/pulse-capture.py",
             "C:\\py\\python.exe C:\\Users\\a\\.claude\\hooks\\pulse-capture.py",
             WINDOWS_OLD, WINDOWS_OLD + " --source claude-code", WINDOWS_NEW)
CHAINS = ("{}; notify-send done", "{} || true; notify-send done", "{}&&notify", "{}  ||  echo 'a  b' ",
          "echo \"it's\" && {} 2>/dev/null || true", "(notify & {}) | tee log", "tee log | {} || true",
          "bash -c '{}; notify'", "timeout 5 {} || true", "{}; {} || true", "cd /x\n{}\nnotify")
NOT_OURS = ("~/bin/wrap.sh ~/.pulse/hooks/pulse-capture.py", "python3 ~/bin/my-pulse-capture.py",
            "python3 ~/bin/wrap.py --run pulse-capture.py", "cat ~/.pulse/hooks/pulse-capture.py",
            "python3 ~/.pulse/hooks/pulse-capture.py.old", "python3 ~/pulse-capture.py --source mine")


@contextlib.contextmanager
def hook_piece(piece):
    with patch.multiple(setup, HOOK_PIECE=piece, HOOK_COMMAND=piece + " || true"):
        yield


def test_upgrade_changes_only_our_part_of_a_command():
    for piece in (setup.HOOK_PIECE, WINDOWS_NEW):
        with hook_piece(piece):
            for form in OUR_FORMS:
                for alone in (form, f"{form} || true", f" {form}||true "):
                    assert setup.with_hook_piece(alone) == setup.HOOK_COMMAND, alone
                for chain in CHAINS:
                    command = chain.replace("{}", form)
                    if chain.startswith("bash") and "'" in form:
                        continue
                    updated = setup.with_hook_piece(command)
                    assert updated == chain.replace("{}", piece), (command, updated)
                    assert setup.with_hook_piece(updated) == updated, updated
            for command in NOT_OURS:
                assert setup.with_hook_piece(command) == command, command


def test_our_part_with_quotes_is_not_put_inside_a_quoted_command():
    command = 'bash -c "python3 ~/.claude/hooks/pulse-capture.py; notify"'
    with hook_piece(WINDOWS_NEW):
        assert setup.with_hook_piece(command) == command
    with hook_piece("python3 ~/.pulse/hooks/pulse-capture.py --source claude-code"):
        assert setup.with_hook_piece(command) == (
            'bash -c "python3 ~/.pulse/hooks/pulse-capture.py --source claude-code; notify"')


def test_uninstall_keeps_the_users_part_of_a_command():
    for form in OUR_FORMS:
        assert setup.without_hook_piece(form) == setup.without_hook_piece(f"{form} || true") == ""
        for chain in CHAINS:
            if not (chain.startswith("bash") and "'" in form):
                assert setup.without_hook_piece(chain.replace("{}", form)) == chain.replace("{}", "true")
    for command in NOT_OURS:
        assert setup.without_hook_piece(command) == command


def test_install_and_uninstall_with_a_chained_hook_and_a_wrapper():
    with installation():
        old = "python3 ~/.claude/hooks/pulse-capture.py"
        wrapper = NOT_OURS[0]
        write(setup.SETTINGS, json.dumps({"hooks": {
            "Stop": [our_group(f"{old}; notify-send done")], "StopFailure": [our_group(wrapper)]}}))
        install_hook()
        assert commands("Stop") == [f"{setup.HOOK_PIECE}; notify-send done"]
        assert commands("StopFailure") == [wrapper]
        before = Path(setup.SETTINGS).read_bytes()
        assert "no change" in install_hook()
        assert Path(setup.SETTINGS).read_bytes() == before
        out = uninstall()
        assert commands("Stop") == ["true; notify-send done"]
        assert commands("StopFailure") == [wrapper]
        assert "Left a hook" in out and wrapper in out and "nothing to remove" not in out, out
        assert Path(setup.HOOK_DEST).read_bytes() == b""
        before = Path(setup.SETTINGS).read_bytes()
        assert "nothing to remove" in uninstall()
        assert Path(setup.SETTINGS).read_bytes() == before


@contextlib.contextmanager
def fake_backend(updates=False, rows=None, status=200, answer=None):
    """A local /ingest and /all that keeps rows like the released backend or a newer one."""
    rows = {} if rows is None else rows

    class Handler(BaseHTTPRequestHandler):
        def reply(self, body):
            self.send_response(status)
            self.end_headers()
            self.wfile.write(answer if answer is not None else json.dumps(body).encode())

        def do_POST(self):
            assert self.path == "/ingest" and self.headers["Authorization"] == "Bearer fake-token"
            sent = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            stamp = datetime.fromisoformat(sent.get("timestamp", "2026-06-02T00:00:00Z").replace("Z", "+00:00"))
            old = rows.get(sent["event_id"])
            if old is None:
                rows[sent["event_id"]] = {"_id": str(len(rows)), "eventId": sent["event_id"],
                                          "ts": stamp.timestamp() * 1000, "project": sent["project"],
                                          "sessionId": sent["sessionId"], "response": sent.get("response", "")}
            elif updates and len(sent["response"]) > len(old["response"]):
                old["response"] = sent["response"]
            self.reply({"ok": True, "id": "1"})

        def do_GET(self):
            query = parse_qs(urlparse(self.path).query)
            start, end = int(query["startTs"][0]), int(query["endTs"][0])
            assert self.path.startswith("/all?")
            self.reply({"rows": [row for row in rows.values() if start <= row["ts"] < end]})

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


def test_a_backend_that_updates_turns_is_recognised_on_every_run():
    rows = {}
    for updates in (False, False, True, True, False, True):
        with fake_backend(updates, rows) as url:
            assert setup.updates_turns(url, "fake-token") is updates, rows
    probe, = rows.values()
    assert probe["ts"] == 1000 and probe["project"] == "pulse-install"
    assert probe["sessionId"] == "install-verify"


def test_a_backend_that_gives_no_clear_answer_does_not_count_as_updating_turns():
    for reply in ({"status": 401}, {"status": 500}, {"answer": b"<html>"}, {"answer": b"[]"},
                  {"answer": b"null"}, {"answer": b'{"rows": [1]}'}, {"answer": b'{"rows": null}'},
                  {"answer": b"\xff"}):
        with fake_backend(updates=True, **reply) as url:
            assert setup.updates_turns(url, "fake-token") is False, reply
    assert setup.updates_turns(url, "fake-token") is False
    assert setup.updates_turns("not a url", "fake-token") is False


def test_env_says_whether_the_backend_updates_turns():
    creds = "CONVEX_URL=https://a.convex.site\nCONVEX_TOKEN=fake-token\n"
    with installation():
        for updates, content in ((True, creds + "CONVEX_UPDATES_TURNS=1\n"), (False, creds)):
            for expected in ("Wrote credentials", "already current"):
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    setup.write_env("https://a.convex.site", "fake-token", updates)
                assert expected in out.getvalue(), out.getvalue()
                assert Path(setup.ENV_FILE).read_text(encoding="utf-8") == content


def test_capture_setup_checks_the_backend_before_writing_env():
    for updates, line in ((True, "stays one row"), (False, "README")):
        with installation(), fake_backend(updates) as url, \
                patch.multiple(setup, check_prereqs=lambda: None, ensure_backend_deps=lambda: None,
                               deployment_ready=lambda: True, resolve_token=lambda: "fake-token",
                               resolve_site_url=lambda: url), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            assert setup.cmd_capture() == 0
            env = Path(setup.ENV_FILE).read_text(encoding="utf-8")
            assert ("CONVEX_UPDATES_TURNS=1\n" in env) is updates, env
            assert line in out.getvalue(), out.getvalue()


def run_installer(home, *args, config_dir=None, io_encoding="utf-8"):
    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "PYTHONIOENCODING": io_encoding,
           "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("CLAUDE_CONFIG_DIR", None)
    if config_dir is not None:
        env["CLAUDE_CONFIG_DIR"] = config_dir
    done = subprocess.run([sys.executable, str(REPO / "skills" / "setup" / "install.py"), *args],
                          cwd=str(home), env=env, capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_notes_setup_keeps_one_timezone_when_the_config_starts_with_a_bom():
    with tempfile.TemporaryDirectory() as home:
        pulse = Path(home) / ".pulse"
        pulse.mkdir()
        config = pulse / "config.yaml"
        config.write_bytes(b"\xef\xbb\xbf" + b'timezone: Europe/Madrid\nnotes_repo: "/old/notes"\n')
        run_installer(home, "notes", "--repo", "notes", "--create")
        second = run_installer(home, "notes", "--repo", "notes", "--create")
        text = config.read_text(encoding="utf-8")
        lines = [line for line in text.splitlines() if line.startswith("timezone:")]
        assert lines == ["timezone: Europe/Madrid"], text
        assert "config already current" in second, second


def test_notes_setup_handles_a_home_outside_the_console_encoding():
    with tempfile.TemporaryDirectory() as root:
        home = Path(root) / "Łukasz"
        home.mkdir()
        out = run_installer(home, "notes", "--repo", "notes", "--create",
                            config_dir=str(home / ".claude"), io_encoding="cp1252")
        assert "Łukasz" in out, out
        config = (home / ".pulse" / "config.yaml").read_text(encoding="utf-8")
        assert str(home / "notes") in config, config


def test_claude_config_dir_is_where_skills_are_installed():
    for value, folder in (("~/my claude", "my claude"), ("", ".claude"), (None, ".claude")):
        with tempfile.TemporaryDirectory() as home:
            out = run_installer(home, "recall", config_dir=value)
            dest = Path(home) / folder / "skills" / "pulse-recall" / "SKILL.md"
            assert dest.is_file() and folder in out, out
            assert [p.name for p in Path(home).iterdir()] == [folder]


def test_installed_skills_work_from_another_folder():
    with tempfile.TemporaryDirectory() as home:
        run_installer(home, "notes", "--repo", "notes", "--create")
        elsewhere = Path(home) / "elsewhere"
        elsewhere.mkdir()
        for name in ("recall", "rules", "brag", "wrapped", "timesheet", "standup"):
            out = run_installer(home, name)
            assert f"/pulse-{name}" in out, out
            text = (Path(home) / ".claude" / "skills" / f"pulse-{name}" / "SKILL.md").read_text(encoding="utf-8")
            assert f"name: pulse-{name}\n" in text, text
            root = REPO.as_posix()
            assert not re.search(r"(?<![\w./-])skills/", text), text
            for path in re.findall(re.escape(root) + r"/skills/[\w./-]*\w", text):
                assert Path(path).is_file(), path
            commands = re.findall(r'(?:python3|"[^"]*") "[^"]*\.py"', text)
            assert commands, text
            for command in commands:
                done = subprocess.run([shutil.which("bash") or "bash", "-c", f"{command} --help"], cwd=str(elsewhere),
                                      env={**os.environ, "HOME": home, "USERPROFILE": home},
                                      capture_output=True, text=True, encoding="utf-8")
                assert done.returncode == 0 and "usage:" in done.stdout, (command, done.stderr)


def test_uninstall_cleans_the_default_folder_and_claude_config_dir():
    with tempfile.TemporaryDirectory() as home:
        folders = [Path(home) / ".claude", Path(home) / "work"]
        for folder in folders:
            write(folder / "settings.json", json.dumps({"hooks": {"Stop": [our_group()]}}))
            write(folder / "skills" / "pulse-rules" / "SKILL.md", "synthetic rules skill")
        write(folders[0] / "hooks" / "pulse-capture.py", "synthetic capture script")
        out = run_installer(home, "uninstall", config_dir=str(folders[1]))
        for folder in folders:
            settings = json.loads((folder / "settings.json").read_text(encoding="utf-8"))
            assert settings == {"hooks": {"Stop": []}}, folder
            assert (folder / "settings.json").as_posix() in out.replace("\\", "/"), out
            assert not (folder / "skills" / "pulse-rules").exists()
        assert not (folders[0] / "hooks" / "pulse-capture.py").exists()
        assert "nothing to remove" in run_installer(home, "uninstall", config_dir=str(folders[1]))


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for test in tests:
        test()
        print(f"OK {test.__name__}")
    print(f"\n{len(tests)} passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Tests for the Pulse capture hook (skills/setup/capture.py).

Stdlib only, no test framework: plain asserts, runnable directly.

    python3 tests/test_capture.py

Covers the two riskiest parts: the transcript parser (which re-implements
Claude Code's transcript shape) and the redaction / truncation pass.
"""
from __future__ import annotations

import atexit
import contextlib
import importlib.util
import io
import json
import ntpath
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError, URLError

FAKE_HOME = tempfile.mkdtemp()
FAKE_PROJECT = os.path.join(FAKE_HOME, "work", "app")
atexit.register(shutil.rmtree, FAKE_HOME, ignore_errors=True)
os.environ.update(HOME=FAKE_HOME, USERPROFILE=FAKE_HOME)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location(
    "capture", os.path.join(REPO, "skills", "setup", "capture.py"))
cap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cap)


def write_transcript(entries: list[dict]) -> str:
    fd, path = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    return path


def from_transcript(path, *prompt_id):
    return cap.extract_turn(cap.read_transcript(path), *prompt_id)[:3]


def user(text) -> dict:
    return {"type": "user", "message": {"content": text}}


def assistant(blocks, model="claude-test") -> dict:
    return {"type": "assistant", "message": {"model": model, "content": blocks}}


def test_extracts_last_prompt_and_response():
    path = write_transcript([
        user("first prompt"),
        assistant([{"type": "text", "text": "first answer"}]),
        user("second prompt"),
        assistant([{"type": "text", "text": "second answer"}]),
    ])
    prompt, response, model = from_transcript(path)
    os.unlink(path)
    assert prompt == "second prompt", prompt
    assert "second answer" in response, response
    assert model == "claude-test", model


def test_skips_auto_injected_prompts():
    path = write_transcript([
        user("real question"),
        assistant([{"type": "text", "text": "answer"}]),
        user("<system-reminder>background context</system-reminder>"),
    ])
    prompt, _, _ = from_transcript(path)
    os.unlink(path)
    assert prompt == "real question", prompt


def test_tool_use_filtering():
    path = write_transcript([
        user("do a thing"),
        assistant([
            {"type": "tool_use", "name": "Bash",
             "input": {"command": "ls -la", "content": "should be dropped"}},
            {"type": "tool_use", "name": "Edit",
             "input": {"file_path": "/x.py", "old_string": "a", "new_string": "b"}},
        ]),
    ])
    _, response, _ = from_transcript(path)
    os.unlink(path)
    assert "command: ls -la" in response, response
    assert "file_path: /x.py" in response, response
    assert "should be dropped" not in response, response
    assert "old_string" not in response and "new_string" not in response, response


def test_thinking_captured():
    path = write_transcript([
        user("q"),
        assistant([
            {"type": "thinking", "thinking": "let me reason"},
            {"type": "text", "text": "the answer"},
        ]),
    ])
    _, response, _ = from_transcript(path)
    os.unlink(path)
    assert "<thinking>" in response and "let me reason" in response, response


def queue(operation, content=None) -> dict:
    return {"type": "queue-operation", "operation": operation, "content": content}


def queued(prompt, mode="prompt", **extra) -> dict:
    return {"type": "attachment", "attachment": {
        "type": "queued_command", "commandMode": mode, "prompt": prompt, **extra}}


def tool_result(text) -> dict:
    return user([{"type": "tool_result", "content": text}])


def text(value) -> dict:
    return {"type": "text", "text": value}


NOTIFICATION = "<task-notification>\n<task-id>t1</task-id>\n</task-notification>"


def extract(entries, *prompt_id):
    path = write_transcript(entries)
    try:
        return from_transcript(path, *prompt_id)
    finally:
        os.unlink(path)


def test_turn_with_a_task_still_running_is_captured():
    prompt, response, model = extract([
        user("kick off background work"),
        queue("enqueue", "something else"),
        assistant([text("started")]),
    ])
    assert (prompt, response, model) == ("kick off background work", "started", "claude-test")


def test_message_queued_during_a_tool_call_joins_the_prompt():
    prompt, response, _ = extract([
        user("continue"),
        assistant([text("working"), {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]),
        queue("enqueue", "also fix the login page"),
        tool_result("ok"),
        queued("also fix the login page"),
        queue("remove", "also fix the login page"),
        assistant([text("still working")]),
        queued([text("and the footer"), {"type": "image", "source": {}}]),
        assistant([text("both done")]),
    ])
    assert prompt == "continue\n\nalso fix the login page\n\nand the footer", prompt
    assert "both done" in response and "login page" not in response, response


def test_queued_text_the_user_did_not_type_is_not_stored():
    prompt, response, _ = extract([
        user("run it in the background"),
        assistant([text("working")]),
        queue("enqueue", NOTIFICATION),
        queued(NOTIFICATION, mode="task-notification"),
        queued(NOTIFICATION),
        queued("sent by another mode", mode="other"),
        queued("injected by a hook", isMeta=True),
        {"type": "attachment", "attachment": {"type": "file", "prompt": "a file"}},
        {"type": "attachment"},
        assistant([text("all done")]),
    ])
    assert prompt == "run it in the background", prompt
    assert "all done" in response and "task-notification" not in response, response


def test_message_queued_during_the_final_answer_is_its_own_turn():
    first = [user("one"), queue("enqueue", "two"), assistant([text("answer one")])]
    assert extract(first)[:2] == ("one", "answer one")
    second = first + [queue("dequeue"), user("two"), assistant([text("answer two")])]
    assert extract(second)[:2] == ("two", "answer two")


def test_message_queued_in_an_earlier_turn_stays_out_of_the_current_one():
    prompt, _, _ = extract([
        user("one"), assistant([text("working")]), queued("also this"), assistant([text("answer one")]),
        user("two"), assistant([text("answer two")]),
    ])
    assert prompt == "two", prompt


def test_unanswered_task_notification_is_skipped_until_it_is_answered():
    entries = [
        user("run it in the background"),
        assistant([text("started")]),
        queue("enqueue", NOTIFICATION),
        queue("dequeue"),
        user(NOTIFICATION),
    ]
    assert extract(entries) == (None, None, None)
    prompt, response, _ = extract(entries + [assistant([text("finished")])])
    assert prompt == "run it in the background", prompt
    assert "started" in response and "finished" in response, response


API_ERROR = {"type": "assistant", "isApiErrorMessage": True, "message": {
    "model": "<synthetic>", "content": [{"type": "text", "text": "API Error: 529 overloaded"}]}}


def test_failed_turn_keeps_the_prompt_the_partial_work_and_the_real_model():
    partial = assistant([text("half of the work")], model="claude-real")
    for entries in ([partial, API_ERROR], [API_ERROR, partial]):
        prompt, response, model = extract([user("fix the bug")] + entries)
        assert prompt == "fix the bug", prompt
        assert "half of the work" in response and "529 overloaded" in response, response
        assert model == "claude-real", model


def test_turn_that_failed_before_any_answer_keeps_the_prompt():
    for typed in ("fix the bug", "<command-name>/review</command-name>"):
        prompt, response, model = extract([
            user("earlier"), assistant([text("earlier answer")]), user(typed), API_ERROR])
        assert prompt in ("fix the bug", "/review"), prompt
        assert response == "API Error: 529 overloaded", response
        assert model == "claude-code", model
    assert extract([user("fix the bug")])[:2] == ("fix the bug", "")


def typed(value, prompt_id) -> dict:
    return {**user(value), "promptId": prompt_id}


def test_failed_turn_is_found_by_its_id_when_the_next_prompt_is_already_written():
    failed = [typed("earlier", "p0"), assistant([text("earlier answer")]),
              typed("first", "p1"), queued("typed during a tool call"), API_ERROR]
    following = [typed("second", "p2"), queued("typed later"), assistant([text("second answer")])]
    expected = ("first\n\ntyped during a tool call", "API Error: 529 overloaded", "claude-code")
    assert extract(failed + following, "p1") == expected
    assert extract(failed + following[:1], "p1") == expected
    assert extract(failed + following, "p2")[:2] == ("second\n\ntyped later", "second answer")


def test_turn_with_its_own_id_on_later_entries_is_read_to_the_end():
    entries = [typed("run it", "p1"), assistant([text("started")]),
               {**tool_result("ok"), "promptId": "p1"}, typed(NOTIFICATION, "p2"),
               assistant([text("finished")])]
    for prompt_id in ("p1", "p2", "unknown", None):
        prompt, response, _ = extract(entries, prompt_id)
        assert prompt == "run it", (prompt_id, prompt)
        assert "started" in response and "finished" in response, (prompt_id, response)


def test_last_prompt_is_used_when_no_id_matches():
    entries = [user("one"), assistant([text("answer one")]), user("two"), assistant([text("answer two")])]
    for prompt_id in ("unknown", "", None):
        assert extract(entries, prompt_id)[:2] == ("two", "answer two"), prompt_id
    entries[2]["promptId"] = "p2"
    assert extract(entries, None)[:2] == ("two", "answer two")


def test_last_prompt_wins_when_two_share_an_id():
    entries = [typed("one", "p1"), assistant([text("answer one")]),
               typed("two", "p1"), assistant([text("answer two")])]
    assert extract(entries, "p1")[:2] == ("two", "answer two")


def test_hook_passes_its_prompt_id_to_the_transcript():
    path = write_transcript([typed("first", "p1"), API_ERROR, typed("second", "p2")])
    turn = cap.claude_code_turn({"transcript_path": path, "session_id": "s", "prompt_id": "p1"})
    os.unlink(path)
    assert turn["prompt"] == "first", turn


def test_non_ascii_transcript_on_non_utf8_locale():
    path = write_transcript([
        user("why \u201cquoted\u201d?"),
        assistant([{"type": "text", "text": "because \u2014 reasons \u2713"}]),
    ])
    real_open = open

    def cp1252_default_open(file, mode="r", *a, **kw):
        if "b" not in mode and "encoding" not in kw and not a:
            kw["encoding"] = "cp1252"
        return real_open(file, mode, *a, **kw)

    cap.open = cp1252_default_open
    try:
        prompt, response, _ = from_transcript(path)
    finally:
        del cap.open
        os.unlink(path)
    assert prompt == "why \u201cquoted\u201d?", prompt
    assert "\u2014 reasons \u2713" in response, response


def test_empty_transcript():
    path = write_transcript([])
    result = from_transcript(path)
    os.unlink(path)
    assert result == (None, None, None), result


def test_redaction_each_class():
    cases = {
        "private-key": "-----BEGIN RSA PRIVATE KEY-----\nMII\n-----END RSA PRIVATE KEY-----",
        "aws-key": "AKIAIOSFODNN7EXAMPLE",
        "github-token": "ghp_0123456789012345678901234567890123456",
        "slack-token": "xoxb-1234567890-abcdefghij",
        "api-key": "sk-abcdefghijklmnopqrstuvwxyz012345",
        "bearer": "Authorization: Bearer abcdef1234567890XYZ",
        "assignment": "export API_KEY=supersecretvalue123",
        "hex": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        "url-credentials": "postgres://admin:Pa55w0rdXyz@db.internal:5432/app",
        "webhook": "https://hooks.slack.com/services/T000/B000/abcdefghijklmnop",
        "stripe-key": "sk_live_abcdefghijklmnop1234",
        "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N",
        "token": "glpat-abcdefghij0123456789",
        "basic-auth": "Authorization: Basic dXNlcjpwYXNzd29yZDEyMw==",
    }
    for kind, sample in cases.items():
        out = cap.redact(sample)
        assert f"[REDACTED:{kind}]" in out, (kind, out)
        secret = sample.split()[-1]
        assert secret not in out, (kind, out)


def test_redaction_hex_next_to_underscores():
    for secret in ("a1b2c3d4" * 8, "a1B2c3D4" * 8,
                   "a1b2c3d4" * 5 + "a", "a1B2c3D4" * 5):
        for prefix, suffix in (("dop_v1_", ""), ("", "_suffix"),
                               ("prefix_", "_suffix")):
            text = "credential (" + prefix + secret + suffix + "), end"
            expected = "credential (" + prefix + "[REDACTED:hex]" + suffix + "), end"
            out = cap.redact(text)
            assert out == expected, out
            assert cap.redact(out) == out, out


def test_redaction_leaves_short_hex_and_commit_shas_next_to_underscores():
    for value in ("a1b2c3d4" * 5, "a1b2c3d4" * 4 + "a1b2c3d",
                  "a1B2c3D4" * 4 + "a1B2c3D"):
        for prefix, suffix in (("", ""), ("prefix_", ""),
                               ("", "_suffix"), ("prefix_", "_suffix")):
            text = prefix + value + suffix
            assert cap.redact(text) == text, text


def test_redaction_leaves_hex_inside_words():
    value = "a1b2c3d4" * 8
    for prefix, suffix in (("g", ""), ("", "g"),
                           ("\u00e9", ""), ("", "\u00e9")):
        text = prefix + value + suffix
        assert cap.redact(text) == text, text


def test_redaction_provider_tokens():
    samples = [
        "npm_" + "a1B2" * 9,
        "123456789:" + "AA" + "a1_B-" * 6 + "abc",
        "123456789:" + "AA" + "a1_B-" * 6 + "ab-",
        "lin_api_" + "a1B2c3D4" * 5,
        "pypi-" + "AgEIcHlwaS5vcmc" + "a1B2c3D4" * 9,
        "dckr_pat_" + "a1B2c3D4" * 3 + "a1B",
        "gsk_" + "a1B2" * 13,
        "r8_" + "a1B2c3D4" * 4 + "a1B2c",
        "pplx-" + "a1B2" * 12,
    ]
    samples.extend(prefix + "a1B2c3D4" * 4
                   for prefix in ("shpat_", "shpca_", "shppa_"))
    for sample in samples:
        out = cap.redact("credential (" + sample + "), end")
        assert sample not in out, out
        assert "[REDACTED:token]" in out, out
        assert out.endswith("), end"), out
        assert cap.redact(out) == out, out


def test_redaction_leaves_normal_numbers_and_colons():
    for text in (
        "Meeting starts at 12:30 and ends at 13:15.",
        "Order 123456789: ready for collection.",
        "npm_package_name and lin_api_examples are labels.",
        "pypi-package-name is just a package name.",
        "dckr_pat_short is not a token.",
        "gsk_example is a harmless label.",
    ):
        assert cap.redact(text) == text, text


def test_redaction_prefixed_env_vars():
    for sample in (
        "export GITHUB_TOKEN=ghsecretvalue99",
        "DB_PASSWORD=hunter2hunter2",
        "STRIPE_SECRET_KEY: sk_live_replaced",
        "AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMIabc",
    ):
        out = cap.redact(sample)
        assert "[REDACTED:assignment]" in out, (sample, out)


def test_redaction_more_shapes():
    for sample, secret in (
        ('{"password": "hunter2hunter2"}', "hunter2hunter2"),
        ('"api_key": "abcd1234abcd1234"', "abcd1234abcd1234"),
        ("github_pat_11ABCDEFG0abcdefghijklmn_opqrstuv", "github_pat_11ABCDEFG0"),
        ("ASIAIOSFODNN7EXAMPLE", "ASIAIOSFODNN7EXAMPLE"),
        ("xapp-1-A0123456789-abcdef", "xapp-1-A0123456789"),
        ("mongodb+srv://user:s3cretpw@cluster0.example.net", "s3cretpw"),
        ("-----BEGIN PGP PRIVATE KEY BLOCK-----\nabc\n-----END PGP PRIVATE KEY BLOCK-----", "abc"),
        ("0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF", "0123456789ABCDEF"),
    ):
        out = cap.redact(sample)
        assert "[REDACTED:" in out and secret not in out, (sample, out)


def test_redaction_keeps_the_variable_name_and_the_specific_kind():
    assert cap.redact("STRIPE_API_KEY=sk_test_abcdefghij1234 pytest") == \
        "STRIPE_API_KEY=[REDACTED:stripe-key] pytest"
    assert cap.redact("GH_TOKEN=github_pat_11ABCDEFG0abcdefghijklmn") == "GH_TOKEN=[REDACTED:github-token]"
    assert cap.redact('{"password": "hunter2hunter2"}') == '{"password": "[REDACTED:assignment]"}'
    assert cap.redact("DB_PASSWORD=hunter2hunter2") == "DB_PASSWORD=[REDACTED:assignment]"


def test_redaction_leaves_commit_shas_and_env_lookups():
    for harmless in (
        "git checkout 0123456789abcdef0123456789abcdef01234567",
        "password: process.env.DB_PASSWORD",
        'api_key = os.environ["API_KEY"]',
        "export TOKEN=$GITHUB_TOKEN",
        "The token=undefined bug",
        "see https://example.com/docs/page",
    ):
        assert cap.redact(harmless) == harmless, (harmless, cap.redact(harmless))


FAKE_PASSWORD = "Sup3r" + "SecretPw99"
FAKE_HEADER_TOKEN = "a1B2c3D4" * 4


def assert_redacts_to(sample, expected):
    out = cap.redact(sample)
    assert out == expected, (sample, out)
    assert cap.redact(out) == out, out


def test_redaction_quoted_values_with_spaces():
    phrase = "my secret " + "pass phrase"
    for sample, expected in (
        ('password: "' + phrase + '"', 'password: "[REDACTED:assignment]"'),
        ("password: '" + phrase + "'", "password: '[REDACTED:assignment]'"),
        ('{"password": "' + phrase + '"}', '{"password": "[REDACTED:assignment]"}'),
        ('DB_PASSWORD="' + phrase + '"', 'DB_PASSWORD="[REDACTED:assignment]"'),
        ('passphrase: "correct horse ' + 'battery staple"', 'passphrase: "[REDACTED:assignment]"'),
        ('api_key = "' + phrase + '"', 'api_key = "[REDACTED:assignment]"'),
    ):
        assert_redacts_to(sample, expected)


def test_redaction_short_password_key_names():
    for key, kind in (
        ("DB_PASS=", "assignment"), ("DB_PWD=", "assignment"), ("MYSQL_PWD=", "assignment"),
        ("--pass=", "assignment"), ("passphrase=", "assignment"), ("PWD_ADMIN=", "password"),
        ("PASS_ADMIN: ", "password"), ("pass=", "password"), ("pwd: ", "password"),
        ("credential=", "password"), ("credentials=", "password"), ("SMTP_CREDENTIALS: ", "password"),
        ('"pass": "', "password"), ("openssl enc -pass pass:", "password"),
    ):
        assert_redacts_to(key + FAKE_PASSWORD, key + "[REDACTED:" + kind + "]")
    assert_redacts_to("DB_PASS=" + "hunter" * 2, "DB_PASS=[REDACTED:assignment]")


def test_redaction_command_line_passwords():
    pw = FAKE_PASSWORD
    for sample, expected in (
        ("mysql -u root -p" + pw + " db", "mysql -u root -p[REDACTED:cli-password] db"),
        ("mysqldump -h db1 -u root -p'" + pw + "' app", "mysqldump -h db1 -u root -p'[REDACTED:cli-password]' app"),
        ("mariadb -p" + pw, "mariadb -p[REDACTED:cli-password]"),
        ("curl -u admin:" + pw + " https://x.test", "curl -u admin:[REDACTED:cli-password] https://x.test"),
        ("curl --user admin:" + pw + " https://x.test", "curl --user admin:[REDACTED:cli-password] https://x.test"),
        ("curl -sSL --user=admin:" + pw + " https://x.test",
         "curl -sSL --user=admin:[REDACTED:cli-password] https://x.test"),
        ('curl -u "admin:' + pw + '" https://x.test', 'curl -u "admin:[REDACTED:cli-password]" https://x.test'),
        ("curl -uadmin:" + pw + " https://x.test", "curl -uadmin:[REDACTED:cli-password] https://x.test"),
    ):
        assert_redacts_to(sample, expected)


def test_redaction_cookie_and_authorization_headers():
    tok = FAKE_HEADER_TOKEN
    for sample, expected in (
        ("Cookie: sessionid=" + tok, "Cookie: [REDACTED:cookie]"),
        ("Set-Cookie: sessionid=" + tok + "; Path=/; HttpOnly", "Set-Cookie: [REDACTED:cookie]"),
        ("curl -H 'Cookie: theme=dark; sessionid=" + tok + "' https://x.test",
         "curl -H 'Cookie: [REDACTED:cookie]' https://x.test"),
        ('{"cookie": "sessionid=' + tok + '"}', '{"cookie": "[REDACTED:cookie]"}'),
        ('Set-Cookie: sessionid="' + tok + '"; Path=/', "Set-Cookie: [REDACTED:cookie]"),
        ("'Set-Cookie: a=" + tok + "\\r\\nSet-Cookie: b=" + tok + "'", "'Set-Cookie: [REDACTED:cookie]'"),
        ("Authorization: token " + tok, "Authorization: token [REDACTED:authorization]"),
        ("authorization: Bot " + tok, "authorization: Bot [REDACTED:authorization]"),
        ("Proxy-Authorization: Digest " + tok, "Proxy-Authorization: Digest [REDACTED:authorization]"),
        ('"Authorization": "token ' + tok + '"', '"Authorization": "token [REDACTED:authorization]"'),
        ("Authorization: " + tok, "Authorization: [REDACTED:authorization]"),
        ("Authorization: Bearer " + tok, "Authorization: [REDACTED:bearer]"),
    ):
        assert_redacts_to(sample, expected)


def test_redaction_leaves_harmless_flags_paths_and_prose():
    for harmless in (
        "mkdir -p /tmp/a/b",
        "ssh -p 2222 host",
        "docker run -p 8080:80 img",
        "cp -pR src dst",
        "gcc -pedantic-errors main.c",
        "mysql -u root -p app_db",
        "mysql -h db1 -P 3306 -u root -p",
        "docker exec -u www-data:www-data app ls",
        "PWD=/Users/someone/project",
        "OLDPWD=/home/x/y",
        "PWD=/home/u1/proj2",
        "PASS_FILE=/run/secrets/db1",
        "GOOGLE_APPLICATION_CREDENTIALS=/home/me/key1.json",
        "CREDENTIALS_PATH=C:\\Users\\me\\creds1.json",
        "bypass=truevalue123",
        "compass: northwest-heading",
        "passive: voice123456",
        'password = os.environ["X"]',
        "curl -u",
        "curl -u admin https://x.test",
        'curl -u "$USER:$API_PASSWORD" https://x.test',
        "curl -sSL https://example.com/install.sh",
        "the pass was completed quickly",
        'git commit -m "pass: second attempt at it"',
        "First pass: refactoring everything",
        "if ok: pass",
        "pass_count=12",
        "pytest: 10 passed, 2 failed",
        "Password reset: check the email",
        "fetch(url, { credentials: 'same-origin' })",
        "Client(credentials=credentials)",
        "credential=DefaultAzureCredential()",
        "withCredentials: true",
        "has_credentials=True",
        'input("Password: ") + check("something long here")',
        'log("token: " + token_name + " suffix")',
        'print("password: ", pw, "and more text")',
        "Authorization: the process of granting access",
        "Authorization: Bearer short",
        "Authorization: Basic short",
        "Authorization: token $GITHUB_TOKEN",
        'headers = {"Authorization": f"token {tok}"}',
        'authorization = self.headers.get("authorization")',
        "authorization = authorization.split(':')",
        "the Cookie: header carries state",
        "Cookies: we use them sparingly",
        "document.cookie = 'a=b'",
    ):
        assert cap.redact(harmless) == harmless, (harmless, cap.redact(harmless))


def test_skill_turn_records_the_command_not_the_skill_body():
    path = write_transcript([
        user("earlier question"),
        assistant([{"type": "text", "text": "earlier answer"}]),
        user("<command-message>review</command-message>\n<command-name>/review</command-name>\n"
             "<command-args>the login bug</command-args>"),
        {"type": "user", "isMeta": True,
         "message": {"content": [{"type": "text", "text": "Base directory for this skill: /x\nSKILL BODY"}]}},
        assistant([{"type": "text", "text": "reviewing"}]),
    ])
    prompt, response, _ = from_transcript(path)
    os.unlink(path)
    assert prompt == "/review the login bug", prompt
    assert "reviewing" in response and "earlier answer" not in response, response


def test_compact_summary_is_not_a_prompt():
    path = write_transcript([
        user("real question"),
        assistant([{"type": "text", "text": "answer"}]),
        {"type": "user", "isCompactSummary": True,
         "message": {"content": "This session is being continued from a previous conversation"}},
    ])
    prompt, _, _ = from_transcript(path)
    os.unlink(path)
    assert prompt == "real question", prompt


def test_local_command_without_a_response_is_skipped():
    path = write_transcript([
        user("q1"),
        assistant([{"type": "text", "text": "a1"}]),
        user("<command-name>/cost</command-name>"),
        user("<local-command-stdout>$0.12</local-command-stdout>"),
    ])
    result = from_transcript(path)
    os.unlink(path)
    assert result == (None, None, None), result


def test_nested_edit_payloads_are_dropped():
    path = write_transcript([
        user("edit things"),
        assistant([
            {"type": "tool_use", "name": "MultiEdit",
             "input": {"file_path": "/c.py", "edits": [{"old_string": "OLDM", "new_string": "NEWM"}]}},
            {"type": "tool_use", "name": "NotebookEdit",
             "input": {"notebook_path": "/n.ipynb", "new_source": "NBSRC"}},
        ]),
    ])
    _, response, _ = from_transcript(path)
    os.unlink(path)
    assert "file_path: /c.py" in response and "notebook_path: /n.ipynb" in response, response
    assert not any(leak in response for leak in ("OLDM", "NEWM", "NBSRC")), response


def test_load_env_refuses_http():
    env_dir = tempfile.mkdtemp()
    env_path = os.path.join(env_dir, ".env")
    with open(env_path, "w", encoding="utf-8") as f:
        f.write("CONVEX_URL=http://evil.example\nCONVEX_TOKEN=abc123abc123\n")
    old_env, old_log = cap.ENV_FILE, cap.LOG_FILE
    cap.ENV_FILE = env_path
    cap.LOG_FILE = os.path.join(env_dir, "capture.log")
    try:
        assert cap.load_env() == (None, None, False)
    finally:
        cap.ENV_FILE, cap.LOG_FILE = old_env, old_log


def test_load_env_reads_a_file_that_starts_with_a_bom():
    with tempfile.TemporaryDirectory() as env_dir:
        env_path = os.path.join(env_dir, ".env")
        content = "CONVEX_URL=https://example.invalid\nCONVEX_TOKEN=fake\nCONVEX_UPDATES_TURNS=1\n"
        with open(env_path, "wb") as f:
            f.write(b"\xef\xbb\xbf" + content.encode("utf-8"))
        with patch.object(cap, "ENV_FILE", env_path), patch.object(cap, "log"):
            assert cap.load_env() == ("https://example.invalid", "fake", True)


def test_event_id_stable_across_refires():
    a = cap.make_event_id("sess-1", "do the thing", "did the thing")
    b = cap.make_event_id("sess-1", "do the thing", "did the thing")
    c = cap.make_event_id("sess-1", "do the thing", "did it differently")
    d = cap.make_event_id("sess-2", "do the thing", "did the thing")
    assert a == b
    assert len({a, c, d}) == 3
    assert len(a) == 32 and all(ch in "0123456789abcdef" for ch in a)
    assert cap.make_event_id(None, "p", "r") == cap.make_event_id("None", "p", "r")


def test_clean_text_passthrough():
    clean = "Refactored the parser and added a test for project foo."
    assert cap.redact(clean) == clean


def test_ignored_folder_matches_itself_and_descendants_only():
    with tempfile.TemporaryDirectory() as root:
        ignore = os.path.join(root, "ignore")
        private = os.path.join(root, "work")
        with open(ignore, "w", encoding="utf-8") as f:
            f.write("# Private projects\n\n" + private + os.sep + "\n")
        with patch.object(cap, "IGNORE_FILE", ignore), patch.object(cap, "log"):
            assert cap.is_ignored_folder(private)
            assert cap.is_ignored_folder(os.path.join(private, "project", "nested"))
            assert not cap.is_ignored_folder(private + "-notes")
            assert not cap.is_ignored_folder(root)


def test_ignored_folder_expands_home_and_normalizes_parent_segments():
    with tempfile.TemporaryDirectory() as root:
        ignore = os.path.join(root, "ignore")
        with open(ignore, "w", encoding="utf-8") as f:
            f.write("~/private project\n")
        with patch.object(cap, "IGNORE_FILE", ignore), patch.object(cap, "log"), \
                patch.object(cap.os.path, "expanduser", side_effect=lambda p:
                             os.path.join(root, p[2:]) if p.startswith("~/") else p):
            assert cap.is_ignored_folder(os.path.join(root, "private project", "child", ".."))
            assert not cap.is_ignored_folder(os.path.join(root, "public"))


def test_ignored_folder_windows_paths_and_different_drives():
    with tempfile.TemporaryDirectory() as root:
        ignore = os.path.join(root, "ignore")
        with open(ignore, "w", encoding="utf-8") as f:
            f.write("D:\\Private\nC:\\Users\\Example\\Work\n")
        with patch.object(cap, "IGNORE_FILE", ignore), patch.object(cap, "log"), \
                patch.object(cap, "os", SimpleNamespace(path=ntpath)):
            assert cap.is_ignored_folder("c:/users/example/WORK/project")
            assert cap.is_ignored_folder("D:/PRIVATE")
            assert not cap.is_ignored_folder("C:/Users/Example/Work-notes")
            assert not cap.is_ignored_folder("E:/Private")


def test_ignored_folder_resolves_symlink_aliases():
    with tempfile.TemporaryDirectory() as root:
        private = os.path.join(root, "private")
        alias = os.path.join(root, "alias")
        os.mkdir(private)
        try:
            os.symlink(private, alias, target_is_directory=True)
        except OSError:
            if os.name == "nt":
                return
            raise
        ignore = os.path.join(root, "ignore")
        for listed, cwd in ((private, alias), (alias, private)):
            with open(ignore, "w", encoding="utf-8") as f:
                f.write(listed + "\n")
            with patch.object(cap, "IGNORE_FILE", ignore), patch.object(cap, "log"):
                assert cap.is_ignored_folder(cwd)
                assert cap.is_ignored_folder(os.path.join(cwd, "child"))


def test_missing_or_empty_ignore_list_allows_capture():
    with tempfile.TemporaryDirectory() as root:
        ignore = os.path.join(root, "ignore")
        with patch.object(cap, "IGNORE_FILE", ignore), patch.object(cap, "log") as logged:
            assert not cap.is_ignored_folder(root)
            for text in ("", "\n  # comment\n\n"):
                with open(ignore, "w", encoding="utf-8") as f:
                    f.write(text)
                assert not cap.is_ignored_folder(root)
            logged.assert_not_called()


def test_ignore_file_with_a_bom_skips_only_the_listed_folders():
    with tempfile.TemporaryDirectory() as root:
        ignore = os.path.join(root, "ignore")
        private = os.path.join(root, "private")
        with open(ignore, "wb") as f:
            f.write(b"\xef\xbb\xbf" + ("# Private projects\n" + private + os.sep + "\n").encode("utf-8"))
        with patch.object(cap, "IGNORE_FILE", ignore), patch.object(cap, "log"):
            assert cap.is_ignored_folder(private)
            assert cap.is_ignored_folder(os.path.join(private, "nested"))
            assert not cap.is_ignored_folder(root)
            assert not cap.is_ignored_folder(private + "-notes")


def test_invalid_ignore_list_skips_capture_without_echoing_contents():
    with tempfile.TemporaryDirectory() as root:
        ignore = os.path.join(root, "ignore")
        for content in (b"relative/private", b"\xff", b"/private\x00folder"):
            with open(ignore, "wb") as f:
                f.write(content)
            with patch.object(cap, "IGNORE_FILE", ignore), patch.object(cap, "log") as logged:
                assert cap.is_ignored_folder(root)
                logged.assert_called_once_with("capture skipped: could not read or validate ~/.pulse/ignore")
        with patch.object(cap, "IGNORE_FILE", root), patch.object(cap, "log"):
            assert cap.is_ignored_folder(root)


def test_ignored_turn_never_reads_transcript_or_sends_event():
    with tempfile.TemporaryDirectory() as root:
        ignore = os.path.join(root, "ignore")
        with open(ignore, "w", encoding="utf-8") as f:
            f.write(root + "\n")
        hook = {"cwd": root, "session_id": "not-for-log", "transcript_path": "not-for-log.jsonl"}
        with patch.object(cap, "IGNORE_FILE", ignore), \
                patch.object(cap, "load_env", return_value=("https://example.invalid", "fake", False)), \
                patch.object(cap, "sys", SimpleNamespace(stdin=SimpleNamespace(
                    buffer=io.BytesIO(json.dumps(hook).encode("utf-8"))))), \
                patch.object(cap, "read_transcript") as extract, \
                patch.object(cap, "post_event") as post, \
                patch.object(cap, "get_git_info") as git, patch.object(cap, "log") as logged:
            cap.main()
            extract.assert_not_called()
            post.assert_not_called()
            git.assert_not_called()
            logged.assert_called_once_with(f"skipping ignored folder: {os.path.basename(root)!r}")


def test_turn_that_started_or_worked_in_an_ignored_folder_is_skipped():
    def at(folder, entry):
        return {**entry, "cwd": folder}

    def capture_from(root, entries, prompt_id="p2"):
        transcript = write_transcript(entries)
        hook = {"cwd": os.path.join(root, "open"), "session_id": "s", "transcript_path": transcript,
                "prompt_id": prompt_id}
        try:
            with patch.object(cap, "get_git_info", return_value=("project", "user")):
                return cap.capture("claude-code", hook)
        finally:
            os.unlink(transcript)

    done = assistant([text("done")])
    with tempfile.TemporaryDirectory() as root:
        ignore, private, public = (os.path.join(root, name) for name in ("ignore", "private", "open"))
        nested = os.path.join(private, "nested")
        started = [at(private, typed("one", "p1")), at(private, done), at(public, typed("two", "p2")), at(public, done)]
        visited = [at(public, typed("two", "p2")), at(nested, assistant([text("looking")])), at(public, done)]
        earlier = [at(public, typed("one", "p1")), at(private, done), at(public, typed("two", "p2")), at(public, done)]
        later = [at(public, typed("two", "p2")), at(public, done), at(private, typed("three", "p3")), at(private, done)]
        unrecorded = [typed("two", "p2"), {**done, "cwd": None}]
        with patch.object(cap, "IGNORE_FILE", ignore), patch.object(cap, "log") as logged:
            for entries in (started, visited, earlier, later, unrecorded):
                assert capture_from(root, entries)["message"] == "two", entries
            with open(ignore, "w", encoding="utf-8") as f:
                f.write(private + "\n")
            logged.reset_mock()
            for entries, name in ((started, "private"), (visited, "nested")):
                assert capture_from(root, entries) is None, entries
                assert logged.call_args.args == (f"skipping ignored folder: {name!r}",), logged.call_args
            for entries in (earlier, later, unrecorded):
                assert capture_from(root, entries)["message"] == "two", entries


def test_unlisted_turn_still_captures():
    with tempfile.TemporaryDirectory() as root:
        transcript = os.path.join(root, "transcript.jsonl")
        with open(transcript, "w", encoding="utf-8") as f:
            f.write(json.dumps(user("synthetic prompt")) + "\n")
            f.write(json.dumps(assistant([{"type": "text", "text": "synthetic reply"}])) + "\n")
        hook = {"cwd": root, "session_id": "fake-session", "transcript_path": transcript}
        with patch.object(cap, "IGNORE_FILE", os.path.join(root, "missing-ignore")), \
                patch.object(cap, "load_env", return_value=("https://example.invalid", "fake", False)), \
                patch.object(cap, "sys", SimpleNamespace(stdin=SimpleNamespace(
                    buffer=io.BytesIO(json.dumps(hook).encode("utf-8"))))), \
                patch.object(cap, "get_git_info", return_value=("project", "user")), \
                patch.object(cap, "post_event") as post:
            cap.main()
            post.assert_called_once()
            assert post.call_args.args[2]["message"] == "synthetic prompt"


EVENT_FIELDS = {"username", "timestamp", "event_id", "message", "response", "project",
                "project_path", "session_id", "model", "source"}
FAKE_SECRET = "npm_" + "a1B2" * 9


def claude_code_hook(root: str) -> dict:
    transcript = os.path.join(root, "transcript.jsonl")
    with open(transcript, "w", encoding="utf-8") as f:
        f.write(json.dumps(user("deploy with " + FAKE_SECRET)) + "\n")
        f.write(json.dumps(assistant([{"type": "text", "text": "used " + FAKE_SECRET}])) + "\n")
    return {"cwd": root, "session_id": "fake-session", "transcript_path": transcript}


HOOK_INPUTS = {"claude-code": claude_code_hook}


def test_every_adapter_returns_the_same_event_and_is_redacted():
    assert set(cap.ADAPTERS) == set(HOOK_INPUTS), "add a fake hook input for each adapter"
    for source, hook_input in HOOK_INPUTS.items():
        with tempfile.TemporaryDirectory() as root:
            with patch.object(cap, "IGNORE_FILE", os.path.join(root, "missing-ignore")), \
                    patch.object(cap, "get_git_info", return_value=("project", "user")):
                event = cap.capture(source, hook_input(root))
        assert set(event) == EVENT_FIELDS, (source, sorted(event))
        assert event["source"] == source, event
        assert all(isinstance(event[k], str) and event[k] for k in EVENT_FIELDS), (source, event)
        for field in ("message", "response"):
            assert FAKE_SECRET not in event[field], (source, field)
            assert "[REDACTED:token]" in event[field], (source, field, event[field])


def test_core_checks_the_ignore_list_before_an_adapter_reads_the_turn():
    with tempfile.TemporaryDirectory() as root:
        ignore = os.path.join(root, "ignore")
        with open(ignore, "w", encoding="utf-8") as f:
            f.write(root + "\n")
        calls = []
        fake = (lambda hook_input: root, lambda hook_input: calls.append(hook_input))
        with patch.object(cap, "IGNORE_FILE", ignore), patch.object(cap, "log"), \
                patch.dict(cap.ADAPTERS, {"fake": fake}):
            assert cap.capture("fake", {}) is None
        assert calls == [], calls


def test_adapter_without_a_turn_sends_nothing():
    with tempfile.TemporaryDirectory() as root:
        fake = (lambda hook_input: root, lambda hook_input: None)
        with patch.object(cap, "IGNORE_FILE", os.path.join(root, "missing-ignore")), \
                patch.dict(cap.ADAPTERS, {"fake": fake}), \
                patch.object(cap, "get_git_info") as git:
            assert cap.capture("fake", {}) is None
            git.assert_not_called()


def test_event_carries_the_source_it_was_captured_with():
    with tempfile.TemporaryDirectory() as root:
        turn = {"prompt": "fake prompt", "response": "", "model": None, "session_id": "fake"}
        fake = (lambda hook_input: root, lambda hook_input: turn)
        with patch.object(cap, "IGNORE_FILE", os.path.join(root, "missing-ignore")), \
                patch.dict(cap.ADAPTERS, {"fake": fake}), \
                patch.object(cap, "get_git_info", return_value=("project", "user")):
            event = cap.capture("fake", {})
    assert event["source"] == "fake" and event["model"] == "unknown", event
    assert event["event_id"] == cap.make_event_id("fake", "fake prompt", ""), event


def test_source_argument():
    assert cap.source_arg([]) == "claude-code"
    assert cap.source_arg(["--source", "codex"]) == "codex"
    assert cap.source_arg(["--source=codex"]) == "codex"
    assert cap.source_arg(["--other", "--source", "cursor"]) == "cursor"
    assert cap.source_arg(["--source"]) == ""
    assert cap.source_arg(["--source="]) == ""


def test_hook_run_as_a_process_reads_its_source_and_stays_silent():
    with tempfile.TemporaryDirectory() as home:
        os.makedirs(os.path.join(home, ".pulse"))
        with open(os.path.join(home, ".pulse", ".env"), "w", encoding="utf-8") as f:
            f.write("CONVEX_URL=https://example.invalid\nCONVEX_TOKEN=fake\n")
        env = {**os.environ, "HOME": home, "USERPROFILE": home}
        if sys.version_info < (3, 10):
            env.pop("PYTHONWARNINGS", None)
        script = os.path.join(REPO, "skills", "setup", "capture.py")
        for argv in (["--source", "nope"], ["--source=nope"]):
            result = subprocess.run([sys.executable, script, *argv], input=b"{}", env=env,
                                    capture_output=True, timeout=30)
            assert (result.returncode, result.stdout, result.stderr) == (0, b"", b""), result
        with open(os.path.join(home, ".pulse", "capture.log"), encoding="utf-8") as f:
            lines = f.read().splitlines()
        assert len(lines) == 2 and all("unknown source 'nope'" in line for line in lines), lines


def run_main(hook: dict, argv=None):
    with patch.object(cap, "load_env", return_value=("https://example.invalid", "fake", False)), \
            patch.object(cap, "sys", SimpleNamespace(stdin=SimpleNamespace(
                buffer=io.BytesIO(json.dumps(hook).encode("utf-8"))))), \
            patch.object(cap, "get_git_info", return_value=("project", "user")), \
            patch.object(cap, "post_event") as post, patch.object(cap, "log") as logged:
        cap.main() if argv is None else cap.main(argv)
    return post, logged


def test_hook_command_without_a_source_still_captures_as_claude_code():
    with tempfile.TemporaryDirectory() as root:
        with patch.object(cap, "IGNORE_FILE", os.path.join(root, "missing-ignore")):
            post, _ = run_main(claude_code_hook(root))
            explicit, _ = run_main(claude_code_hook(root), ["--source", "claude-code"])
    post.assert_called_once()
    assert post.call_args.args[2]["source"] == "claude-code"
    assert explicit.call_args.args[2]["source"] == "claude-code"
    assert post.call_args.args[2]["event_id"] == explicit.call_args.args[2]["event_id"]


def test_unknown_source_sends_nothing_and_says_so():
    with tempfile.TemporaryDirectory() as root:
        for argv in (["--source", "nope"], ["--source"]):
            post, logged = run_main(claude_code_hook(root), argv)
            post.assert_not_called()
            logged.assert_called_once()
            assert "unknown source" in logged.call_args.args[0], logged.call_args


def test_event_id_formula_is_pinned_and_uses_the_unredacted_turn():
    assert cap.make_event_id("fake-session", "first prompt", "first answer") == \
        "d892bdc5927022dc11b56c4ac4aa4643"
    with tempfile.TemporaryDirectory() as root:
        with patch.object(cap, "IGNORE_FILE", os.path.join(root, "missing-ignore")), \
                patch.object(cap, "get_git_info", return_value=("project", "user")):
            event = cap.capture("claude-code", claude_code_hook(root))
    assert event["event_id"] == cap.make_event_id(
        "fake-session", "deploy with " + FAKE_SECRET, "used " + FAKE_SECRET), event


def test_half_an_emoji_does_not_lose_the_turn():
    server = FakeServer(200)
    with pulse_home(server) as root:
        with contextlib.suppress(UnicodeEncodeError):
            run_turn(root, "half \ud83d prompt", "half \ude00 answer")
        assert len(server.sent) == 1, read_log()
    turn = {"prompt": "a \ud83d b", "response": "c \ude00 d", "model": None, "session_id": "fake"}
    with patch.object(cap, "get_git_info", return_value=("project", "user")):
        event = cap.build_event("fake", FAKE_PROJECT, turn)
    json.dumps(event, ensure_ascii=False).encode("utf-8")
    assert (event["message"], event["response"]) == ("a ? b", "c ? d"), event


class FakeServer:
    """Stands in for urlopen. Each answer is a status code, the body of a 200 or
    an exception; the last one repeats."""

    def __init__(self, *answers, on_request=lambda: None):
        self.answers = list(answers)
        self.on_request = on_request
        self.sent = []
        self.timeouts = []

    def __call__(self, request, timeout=None):
        self.sent.append(json.loads(request.data)["event_id"])
        self.timeouts.append(timeout)
        self.on_request()
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        body = b'{"ok": true, "id": "x"}'
        if isinstance(answer, bytes):
            answer, body = 200, answer
        if answer >= 300:
            raise HTTPError(request.full_url, answer, "refused", {}, None)
        return contextlib.nullcontext(SimpleNamespace(status=answer, read=lambda: body))


OFFLINE = URLError(ConnectionRefusedError("connection refused"))


@contextlib.contextmanager
def pulse_home(server, updates_turns=False):
    with tempfile.TemporaryDirectory() as root:
        with patch.object(cap, "OUTBOX_DIR", os.path.join(root, "outbox")), \
                patch.object(cap, "LOG_FILE", os.path.join(root, "capture.log")), \
                patch.object(cap, "IGNORE_FILE", os.path.join(root, "ignore")), \
                patch.object(cap, "load_env",
                             return_value=("https://example.invalid", "fake-ingest-token", updates_turns)), \
                patch.object(cap, "get_git_info", return_value=("project", "user")), \
                patch.object(cap, "urlopen", server):
            yield root


def run_turn(root, prompt="synthetic prompt", answer="synthetic reply") -> str:
    transcript = os.path.join(root, "transcript.jsonl")
    with open(transcript, "w", encoding="utf-8") as f:
        for entry in (user(prompt), assistant([text(answer)])):
            f.write(json.dumps(entry) + "\n")
    hook = {"cwd": root, "session_id": "fake-session", "transcript_path": transcript}
    with patch.object(cap.sys, "stdin", SimpleNamespace(
            buffer=io.BytesIO(json.dumps(hook).encode("utf-8")))):
        cap.main([])
    return cap.make_event_id("fake-session", prompt, answer)


def queue_files(*names, project_path=FAKE_PROJECT):
    os.makedirs(cap.OUTBOX_DIR, exist_ok=True)
    for age, name in enumerate(reversed(names)):
        path = os.path.join(cap.OUTBOX_DIR, name + ".json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"event_id": name, "message": "m", "response": "r", "project_path": project_path}, f)
        os.utime(path, (1_000_000 - age, 1_000_000 - age))


def outbox() -> list[str]:
    return [os.path.basename(path).split(".")[0] for _, path, _ in cap.outbox_files()]


def read_log() -> str:
    with open(cap.LOG_FILE, encoding="utf-8") as f:
        return f.read()


def test_failed_post_keeps_the_redacted_turn_and_the_next_one_resends_it():
    server = FakeServer(OFFLINE, 200)
    with pulse_home(server) as root:
        lost = run_turn(root, "deploy with " + FAKE_SECRET, "used " + FAKE_SECRET + " x" * cap.MAX_FIELD_CHARS)
        assert outbox() == [lost], outbox()
        with open(cap.outbox_files()[0][1], encoding="utf-8") as f:
            stored = f.read()
        assert FAKE_SECRET not in stored and "[REDACTED:token]" in stored
        assert set(json.loads(stored)) == EVENT_FIELDS
        assert "\n[TRUNCATED]\n" in json.loads(stored)["response"]
        current = run_turn(root)
        assert server.sent == [lost, current, lost], server.sent
        assert outbox() == [], outbox()
        assert set(server.timeouts) == {5}, server.timeouts


def test_turn_is_on_disk_while_it_is_being_sent():
    seen = []
    with pulse_home(FakeServer(200, on_request=lambda: seen.append(outbox()))) as root:
        current = run_turn(root)
        assert seen == [[current]] and outbox() == [], (seen, outbox())


def test_outbox_files_are_private_and_moved_into_place():
    moves = []
    real_replace = os.replace

    def replace(source, target):
        moves.append((os.path.basename(source), stat.S_IMODE(os.stat(source).st_mode)))
        with open(source, encoding="utf-8") as f:
            json.load(f)
        real_replace(source, target)

    with pulse_home(FakeServer(OFFLINE)) as root:
        with patch.object(cap.os, "replace", replace):
            current = run_turn(root)
        assert len(moves) == 1 and not moves[0][0].endswith(".json"), moves
        if os.name != "nt":
            assert moves[0][1] == 0o600, moves
            assert stat.S_IMODE(os.stat(cap.OUTBOX_DIR).st_mode) == 0o700
        assert outbox() == [current] and os.listdir(cap.OUTBOX_DIR)[0].endswith(".json")


def test_turn_is_sent_even_when_it_cannot_be_saved():
    server = FakeServer(200)
    with pulse_home(server) as root:
        with open(cap.OUTBOX_DIR, "w", encoding="utf-8"):
            pass
        assert server.sent == [] and run_turn(root) == server.sent[0]
    server = FakeServer(200)
    with pulse_home(server) as root:
        with patch.object(cap.json, "dump", side_effect=OSError(28, "No space left on device")):
            run_turn(root)
        assert len(server.sent) == 1 and os.listdir(cap.OUTBOX_DIR) == []


def test_backlog_sends_the_five_oldest_after_the_current_turn():
    server = FakeServer(200)
    with pulse_home(server) as root:
        queue_files("a", "b", "c", "d", "e", "f", "g")
        current = run_turn(root)
        assert server.sent == [current, "a", "b", "c", "d", "e"], server.sent
        assert outbox() == ["f", "g"], outbox()


def test_backlog_waits_when_the_current_turn_fails():
    for answer in (OFFLINE, 401, 404, 500, 503):
        server = FakeServer(answer)
        with pulse_home(server) as root:
            queue_files("a", "b")
            current = run_turn(root)
            assert server.sent == [current], (answer, server.sent)
            assert outbox() == ["a", "b", current], (answer, outbox())


def test_backlog_stops_at_an_event_that_gets_no_answer_and_moves_it_to_the_back():
    for answer in (OFFLINE, TimeoutError("timed out"), ConnectionResetError("reset")):
        server = FakeServer(200, answer)
        with pulse_home(server) as root:
            queue_files("a", "b")
            current = run_turn(root)
            assert server.sent == [current, "a"], server.sent
            assert outbox() == ["b", "a"], outbox()
            server.answers = [200]
            current = run_turn(root)
            assert server.sent[2:] == [current, "b", "a"], server.sent


def test_only_the_reply_of_ingest_counts_as_delivered():
    for body in (b"<html>Sign in</html>", b"", b"[]", b"null", b"\xff", b"{}", b'{"ok": false}', b'{"ok": 1}'):
        with pulse_home(FakeServer(body)) as root:
            current = run_turn(root)
            assert outbox() == [current], (body, outbox())
            assert "POST failed" in read_log() and "Sign in" not in read_log(), (body, read_log())
        server = FakeServer(200, body)
        with pulse_home(server) as root:
            queue_files("a", "b")
            run_turn(root)
            assert outbox() == ["b", "a"], (body, outbox())


def test_event_the_server_keeps_failing_moves_behind_the_others():
    server = FakeServer(200, 500, 200)
    with pulse_home(server) as root:
        queue_files("bad", "b", "c", "d", "e", "f", "g")
        current = run_turn(root)
        assert server.sent == [current, "bad", "b", "c", "d", "e"], server.sent
        assert outbox() == ["f", "g", "bad"], outbox()


def test_event_the_server_will_never_accept_is_deleted():
    for code in (400, 413):
        server = FakeServer(200, code, 200)
        with pulse_home(server) as root:
            queue_files("bad", "good")
            run_turn(root)
            assert server.sent[1:] == ["bad", "good"] and outbox() == [], (server.sent, outbox())
            assert str(code) in read_log(), read_log()
        with pulse_home(FakeServer(code)) as root:
            run_turn(root)
            assert outbox() == [], outbox()


def test_queued_event_from_a_folder_ignored_since_is_deleted_unsent():
    server = FakeServer(200)
    with pulse_home(server) as root:
        private = os.path.join(root, "private")
        queue_files("a", project_path=os.path.join(private, "app"))
        with open(cap.IGNORE_FILE, "w", encoding="utf-8") as f:
            f.write(private + "\n")
        current = run_turn(root)
        assert server.sent == [current] and outbox() == [], (server.sent, outbox())


def test_waiting_turns_are_kept_when_the_ignore_list_cannot_be_checked():
    for content in (b"relative/private", b"\xff", b"/private\x00folder", None):
        def break_ignore_list():
            if content is None:
                os.makedirs(cap.IGNORE_FILE, exist_ok=True)
            else:
                with open(cap.IGNORE_FILE, "wb") as f:
                    f.write(content)

        server = FakeServer(200, on_request=break_ignore_list)
        with pulse_home(server) as root:
            queue_files("a", "b")
            current = run_turn(root)
            assert server.sent == [current] and outbox() == ["a", "b"], (content, server.sent, outbox())
            assert "~/.pulse/ignore" in read_log(), read_log()


def test_waiting_turn_with_an_uncheckable_folder_is_kept_and_does_not_block():
    for folder in ("", os.path.join("work", "app")):
        server = FakeServer(200)
        with pulse_home(server) as root:
            queue_files("a", project_path=folder)
            queue_files("b")
            with open(cap.IGNORE_FILE, "w", encoding="utf-8") as f:
                f.write(os.path.join(root, "private") + "\n")
            current = run_turn(root)
            assert server.sent == [current, "b"] and outbox() == ["a"], (server.sent, outbox())


def test_broken_outbox_files_are_deleted_and_do_not_block():
    server = FakeServer(200)
    with pulse_home(server) as root:
        queue_files("a", "b", "c", "d", "good")
        for name, content in (("a", b'{"event_id": "a'), ("b", b"\xff\xfe"), ("c", b"[]"),
                              ("d", b'{"message": ' + b"[" * 200_000 + b"]" * 200_000 + b"}")):
            path = os.path.join(cap.OUTBOX_DIR, name + ".json")
            with open(path, "wb") as f:
                f.write(content)
            os.utime(path, (1, 1))
        current = run_turn(root)
        assert server.sent == [current, "good"] and outbox() == [], (server.sent, outbox())


def test_half_written_file_is_never_sent():
    server = FakeServer(200)
    with pulse_home(server) as root:
        queue_files("a")
        os.rename(os.path.join(cap.OUTBOX_DIR, "a.json"), os.path.join(cap.OUTBOX_DIR, "a.1.tmp"))
        os.utime(os.path.join(cap.OUTBOX_DIR, "a.1.tmp"))
        current = run_turn(root)
        assert server.sent == [current] and os.listdir(cap.OUTBOX_DIR) == ["a.1.tmp"], server.sent


def test_partial_files_older_than_an_hour_are_deleted():
    for answer in (200, OFFLINE):
        with pulse_home(FakeServer(answer)) as root:
            os.makedirs(cap.OUTBOX_DIR)
            for name, age in (("old.1.tmp", 3700), ("new.1.tmp", 3500)):
                path = os.path.join(cap.OUTBOX_DIR, name)
                with open(path, "w", encoding="utf-8") as f:
                    f.write("{")
                os.utime(path, (time.time() - age, time.time() - age))
            run_turn(root)
            left = os.listdir(cap.OUTBOX_DIR)
            assert "new.1.tmp" in left and "old.1.tmp" not in left, (answer, left)


def test_outbox_over_the_cap_deletes_the_oldest():
    with pulse_home(FakeServer(OFFLINE)) as root:
        queue_files("a", "b", "c")
        size = os.path.getsize(os.path.join(cap.OUTBOX_DIR, "a.json"))
        assert cap.MAX_OUTBOX_BYTES == 50 * 1024 * 1024
        first = run_turn(root)
        current_size = cap.outbox_files()[-1][2]
        with patch.object(cap, "MAX_OUTBOX_BYTES", current_size + size):
            assert run_turn(root) == first
        assert outbox() == ["c", first], outbox()


def test_no_backlog_send_starts_after_five_seconds():
    clock = [100.0]

    def three_seconds_pass():
        clock[0] += 3

    server = FakeServer(200, on_request=three_seconds_pass)
    with pulse_home(server) as root:
        queue_files("a", "b", "c")
        with patch.object(cap.time, "monotonic", lambda: clock[0]):
            current = run_turn(root)
        assert server.sent == [current, "a"] and outbox() == ["b", "c"], (server.sent, outbox())


def test_outbox_emptied_by_another_hook_does_not_raise():
    for answer in (200, 500, 400):
        def empty():
            for name in os.listdir(cap.OUTBOX_DIR):
                os.remove(os.path.join(cap.OUTBOX_DIR, name))

        server = FakeServer(200, answer, on_request=lambda: len(server.sent) == 2 and empty())
        with pulse_home(server) as root:
            queue_files("a", "b", "c")
            current = run_turn(root)
            assert server.sent == [current, "a"] and outbox() == [], (server.sent, outbox())


def test_log_holds_no_content_and_no_token():
    leaky = ValueError("Invalid header value b'Bearer fake-ingest-token'")
    for answer in (200, 400, 500, OFFLINE, leaky):
        with pulse_home(FakeServer(answer)) as root:
            run_turn(root)
            logged = read_log()
        for private in ("synthetic", "fake-ingest-token", "Bearer"):
            assert private not in logged, (answer, logged)
        assert logged.strip(), answer


def test_real_process_keeps_an_unsent_turn_and_queues_nothing_unconfigured():
    script = os.path.join(REPO, "skills", "setup", "capture.py")
    for env_text, expected in (("CONVEX_URL=https://127.0.0.1:1\nCONVEX_TOKEN=fake\n", 1),
                               ("CONVEX_URL=https://127.0.0.1:1\n", 0), (None, 0)):
        with tempfile.TemporaryDirectory() as home:
            os.makedirs(os.path.join(home, ".pulse"))
            if env_text:
                with open(os.path.join(home, ".pulse", ".env"), "w", encoding="utf-8") as f:
                    f.write(env_text)
            env = {**os.environ, "HOME": home, "USERPROFILE": home}
            if sys.version_info < (3, 10):
                env.pop("PYTHONWARNINGS", None)
            result = subprocess.run([sys.executable, script], env=env, capture_output=True, timeout=30,
                                    input=json.dumps(claude_code_hook(home)).encode("utf-8"))
            assert (result.returncode, result.stdout, result.stderr) == (0, b"", b""), result
            folder = os.path.join(home, ".pulse", "outbox")
            files = os.listdir(folder) if os.path.isdir(folder) else []
            assert len(files) == expected, (env_text, files)


def test_truncation_keeps_the_start_and_the_end():
    for extra in (1, 5000, 5001):
        big = "START" + "x" * (cap.MAX_FIELD_CHARS + extra - 8) + "END"
        out = cap.truncate(big)
        assert out.startswith("STARTx") and out.endswith("xEND"), (out[:20], out[-20:])
        assert out.count("\n[TRUNCATED]\n") == 1, extra
        assert len(out) == cap.MAX_FIELD_CHARS + len("\n[TRUNCATED]\n"), len(out)
    for fits in ("", "short", "x" * cap.MAX_FIELD_CHARS):
        assert cap.truncate(fits) == fits


def test_secret_across_a_truncation_cut_is_redacted_in_prompt_and_response():
    half = cap.MAX_FIELD_CHARS // 2
    for before, after in ((half - 10, half * 2), (half * 2, half - 10)):
        value = "- " * (before // 2) + FAKE_SECRET + " -" * (after // 2)
        turn = {"prompt": value, "response": value, "model": None, "session_id": "fake"}
        with patch.object(cap, "get_git_info", return_value=("project", "user")):
            event = cap.build_event("fake", FAKE_PROJECT, turn)
        for field in ("message", "response"):
            assert "[TRUNCATED]" in event[field] and "a1B2" not in event[field], field


def with_uuid(entry, uuid) -> dict:
    return {**entry, "uuid": uuid}


def event_of(entries, updates_turns=True, session="fake-session") -> dict:
    path = write_transcript(entries)
    try:
        with patch.object(cap, "get_git_info", return_value=("project", "user")), \
                patch.object(cap, "IGNORE_FILE", path + ".missing"):
            return cap.capture("claude-code", {"cwd": FAKE_PROJECT, "session_id": session,
                                               "transcript_path": path}, updates_turns)
    finally:
        os.unlink(path)


def test_turn_that_grows_keeps_its_id_when_the_backend_updates_turns():
    turn = [with_uuid(user("fix it"), "u1"), assistant([text("half")])]
    grown = turn + [queued("and this"), assistant([text("done")])]
    first, second = event_of(turn), event_of(grown)
    assert first["event_id"] == second["event_id"] == event_of(turn)["event_id"], (first, second)
    assert "done" in second["response"] and len(first["event_id"]) == 32
    again = event_of(grown + [with_uuid(user("fix it"), "u2"), assistant([text("half")])])
    assert again["event_id"] != first["event_id"]
    assert event_of(turn, session="other")["event_id"] != first["event_id"]


def test_event_id_is_the_old_hash_unless_an_update_would_be_stored():
    turn = [with_uuid(user("fix it"), "u1"), assistant([text("half")])]
    old = cap.make_event_id("fake-session", "fix it", "half")
    assert event_of(turn, updates_turns=False)["event_id"] == old
    assert event_of([user("fix it"), turn[1]])["event_id"] == old
    assert event_of([with_uuid(user("fix it"), 7), turn[1]])["event_id"] == old
    for length, is_old in ((cap.MAX_FIELD_CHARS, False), (cap.MAX_FIELD_CHARS + 1, True)):
        event = event_of([turn[0], assistant([text("x" * length)])])
        hashed = cap.make_event_id("fake-session", "fix it", "x" * length)
        assert (event["event_id"] == hashed) is is_old, length


def test_env_file_says_whether_the_backend_updates_turns():
    with tempfile.TemporaryDirectory() as root:
        env = os.path.join(root, ".env")
        for line, expected in (("", False), ("CONVEX_UPDATES_TURNS=1\n", True), ("CONVEX_UPDATES_TURNS=0\n", False)):
            with open(env, "w", encoding="utf-8") as f:
                f.write("CONVEX_URL=https://example.invalid\nCONVEX_TOKEN=fake\n" + line)
            with patch.object(cap, "ENV_FILE", env):
                assert cap.load_env() == ("https://example.invalid", "fake", expected), line


def grow_turn(root, *answers):
    path = os.path.join(root, "transcript.jsonl")
    with open(path, "w", encoding="utf-8") as f:
        for entry in (with_uuid(user("fix it"), "u1"), *(assistant([text(a)]) for a in answers)):
            f.write(json.dumps(entry) + "\n")
    hook = {"cwd": root, "session_id": "fake-session", "transcript_path": path}
    with patch.object(cap.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(json.dumps(hook).encode("utf-8")))):
        cap.main([])


def waiting_responses() -> list[str]:
    found = []
    for _, path, _ in cap.outbox_files():
        with open(path, encoding="utf-8") as f:
            found.append(json.load(f)["response"])
    return found


def test_send_of_a_short_turn_does_not_delete_its_longer_version():
    server = FakeServer(OFFLINE, 200, OFFLINE)
    with pulse_home(server, updates_turns=True) as root:
        def later_firing():
            if len(server.sent) == 1:
                grow_turn(root, "half", "done")

        server.on_request = later_firing
        grow_turn(root, "half")
        assert len(set(server.sent)) == 1, server.sent
        left = waiting_responses()
        assert len(left) == 1 and "done" in left[0], left


def test_both_versions_of_an_unsent_turn_wait_in_the_outbox():
    with pulse_home(FakeServer(OFFLINE), updates_turns=True) as root:
        grow_turn(root, "half")
        grow_turn(root, "half", "done")
        grow_turn(root, "half", "done")
        assert sorted(map(len, waiting_responses())) == [len("half"), len("half\n\ndone")], waiting_responses()
        assert len(set(outbox())) == 1, outbox()


class LaggingFile:
    """Stands in for the clock: each sleep adds the next lines to the transcript."""

    def __init__(self, path, *later):
        self.path, self.later, self.now, self.sleeps = path, list(later), 0.0, 0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        self.sleeps += 1
        if self.later:
            with open(self.path, "ab") as f:
                f.write(self.later.pop(0))


def lagging_turn(entries, last_message, *later, prompt_id="p1", **hook):
    path = write_transcript(entries)
    clock = LaggingFile(path, *(e if isinstance(e, bytes) else json.dumps(e).encode("utf-8") + b"\n" for e in later))
    try:
        with patch.object(cap, "time", clock), patch.object(cap, "log"):
            turn = cap.claude_code_turn({"transcript_path": path, "session_id": "s", "prompt_id": prompt_id,
                                         "last_assistant_message": last_message, **hook})
    finally:
        os.unlink(path)
    return turn, clock


def said(value, message_id=None, stop_reason=None) -> dict:
    entry = assistant([text(value)])
    entry["message"].update(id=message_id, stop_reason=stop_reason)
    return entry


BASH = {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}
RESULT = {**tool_result("ok"), "promptId": "p1"}


def test_turn_that_is_complete_in_the_transcript_does_not_wait():
    earlier = [typed("before", "p0"), said("an answer")]
    for entries, last_message in (
            ([said("all  done\n\nbye ")], "all done\nbye"),
            ([said("Done.", "m1"), assistant([BASH]), RESULT, said("Done.", "m2")], "Done."),
            ([assistant([text("part one"), text("part two")])], "part one\npart two"),
            ([said("part one", "m1"), said("part two", "m1")], "part two"),
            ([said("part one", "m1"), said("part two", "m1")], "part one\n\npart two"),
            ([said("all done"), {"type": "system"}, {"type": "attachment", "attachment": {"type": "hook"}}], "all done"),
            ([said("all done"), typed("next prompt", "p2")], "all done"),
            ([said("all done"), typed(NOTIFICATION, "p2"), said("noted")], "all done"),
            ([API_ERROR], "API Error: 529 overloaded"),
            ([said("half")], None), ([said("half")], ""), ([said("half")], " \n"), ([said("half")], ["x"])):
        turn, clock = lagging_turn(earlier + [typed("go", "p1")] + entries, last_message)
        assert clock.sleeps == 0, (entries, last_message)
        plain, _ = lagging_turn(earlier + [typed("go", "p1")] + entries, None)
        assert turn == plain, (turn, plain)


def test_final_message_that_arrives_late_is_waited_for():
    late = json.dumps({**said("caf\u00e9 is open"), "uuid": "a1"}, ensure_ascii=False).encode("utf-8") + b"\n"
    cut = late.index(b"\xc3") + 1
    for later in ((late,), (late[:cut], late[cut:]), (b"", b"", late)):
        turn, clock = lagging_turn([typed("go", "p1"), said("working"), assistant([BASH]), RESULT],
                                   "caf\u00e9 is open", *later)
        assert turn["response"].count("caf\u00e9 is open") == 1 and turn["response"].endswith("open"), turn
        assert clock.sleeps == len(later), (clock.sleeps, len(later))


def test_final_message_that_never_arrives_is_added():
    before = [typed("earlier", "p0"), said("Done.")]
    for entries in ([], [said("working"), assistant([BASH]), RESULT],
                    [said("Done.", "m1"), assistant([BASH]), RESULT],
                    [said("Done.", "m1", "tool_use")],
                    [said("Done.", "m1"), {"type": "assistant", "message": {"id": "m1", "content": [BASH]}}],
                    [said("Done.", "m1"), {"type": "assistant", "message": {
                        "id": "m2", "content": [{"type": "thinking", "thinking": "hm"}]}}],
                    [said("Done."), queued("one more thing")]):
        turn, clock = lagging_turn(before + [typed("go", "p1")] + entries, "Done.")
        assert turn["prompt"].startswith("go") and turn["response"].endswith("Done."), (entries, turn)
        assert turn["response"].count("Done.") == 1 + str(entries).count("Done."), (entries, turn)
        assert 1.9 <= clock.now <= 2.2, clock.now


def test_final_message_is_not_added_to_a_turn_the_hook_did_not_name():
    for prompt_id in (None, "", "p9"):
        turn, clock = lagging_turn([typed("one", "p1"), said("answer one")], "answer two", prompt_id=prompt_id)
        assert (turn["prompt"], turn["response"]) == ("one", "answer one"), (prompt_id, turn)
        assert clock.sleeps, prompt_id


def test_added_message_lands_in_its_own_turn():
    turn, _ = lagging_turn([typed("one", "p1"), said("working"), typed("two", "p2"), said("answer two")], "answer one")
    assert (turn["prompt"], turn["response"]) == ("one", "working\n\nanswer one"), turn
    turn, _ = lagging_turn([typed("one", "p1"), said("started"), typed(NOTIFICATION, "p2")], "finished", prompt_id="p2")
    assert (turn["prompt"], turn["response"]) == ("one", "started\n\nfinished"), turn
    turn, _ = lagging_turn([typed("one", "p1"), typed(NOTIFICATION, "p2"), said("half"), typed("two", "p3")],
                           "finished", prompt_id="p2")
    assert (turn["prompt"], turn["response"]) == ("one", "half\n\nfinished"), turn


def test_api_error_the_transcript_does_not_hold_yet_is_stored():
    error = "API Error: Rate limit reached"
    hook = {"hook_event_name": "StopFailure", "error": "rate_limit", "error_details": "429 Too Many Requests"}
    for typed_text, prompt in (("fix the bug", "fix the bug"), ("<command-name>/review</command-name>", "/review")):
        turn, _ = lagging_turn([typed("earlier", "p0"), said("earlier answer"), typed(typed_text, "p1")], error, **hook)
        assert (turn["prompt"], turn["response"], turn["model"]) == (prompt, error, "claude-code"), turn
    turn, _ = lagging_turn([typed("go", "p1"), said("half")], error, **hook)
    assert (turn["response"], turn["model"]) == ("half\n\n" + error, "claude-test"), turn


def test_added_message_is_redacted_and_an_ignored_folder_is_never_read():
    path = write_transcript([typed("go", "p1")])
    hook = {"cwd": os.path.dirname(path), "transcript_path": path, "session_id": "s", "prompt_id": "p1",
            "last_assistant_message": "used " + FAKE_SECRET}
    ignore = path + ".ignore"
    clock = LaggingFile(path)
    with patch.object(cap, "IGNORE_FILE", ignore), patch.object(cap, "log"), patch.object(cap, "time", clock), \
            patch.object(cap, "get_git_info", return_value=("project", "user")):
        assert cap.capture("claude-code", hook)["response"] == "used [REDACTED:token]"
        with open(ignore, "w", encoding="utf-8") as f:
            f.write(hook["cwd"] + "\n")
        with patch.object(cap, "read_transcript") as read:
            assert cap.capture("claude-code", hook) is None
            read.assert_not_called()
    os.unlink(path)
    os.unlink(ignore)


def git(folder, *args):
    subprocess.run(["git", "-C", folder, "-c", "user.name=Fake", "-c", "user.email=fake@example.com",
                    "-c", "protocol.file.allow=always", *args], check=True, capture_output=True, timeout=30)


def new_repo(*parts) -> str:
    path = os.path.join(*parts)
    os.makedirs(path)
    git(path, "init", "-q")
    git(path, "commit", "-q", "--allow-empty", "-m", "first")
    return path


def project_of(*parts) -> str:
    return cap.get_git_info(os.path.join(*parts))[0]


def test_worktree_is_recorded_under_its_main_project():
    with tempfile.TemporaryDirectory() as root:
        main = new_repo(root, "main-app")
        linked = os.path.join(root, "quiet-fox")
        nested = os.path.join(main, ".claude", "worktrees", "brave-owl")
        for path in (linked, nested):
            git(main, "worktree", "add", "-q", "--detach", path)
            os.mkdir(os.path.join(path, "src"))
            assert project_of(path) == project_of(path, "src") == "main-app", path
        assert project_of(main) == "main-app"


def test_worktree_of_a_bare_repo_is_recorded_under_the_project():
    with tempfile.TemporaryDirectory() as root:
        source = new_repo(root, "source")
        for bare, expected in ((("shop.git",), "shop"), (("store", ".bare"), "store"),
                               (("market", ".git"), "market"), (("plain",), "plain")):
            bare = os.path.join(root, *bare)
            git(root, "clone", "-q", "--bare", source, bare)
            linked = os.path.join(root, "trees", expected, "feature")
            git(bare, "worktree", "add", "-q", "--detach", linked)
            assert project_of(linked) == expected, (bare, project_of(linked))


def test_submodule_and_its_worktree_are_recorded_under_the_submodule():
    with tempfile.TemporaryDirectory() as root:
        library = new_repo(root, "library")
        main = new_repo(root, "main-app")
        git(main, "submodule", "add", "-q", library, "libs/parser")
        linked = os.path.join(root, "quiet-fox")
        git(os.path.join(main, "libs", "parser"), "worktree", "add", "-q", "--detach", linked)
        assert project_of(main, "libs", "parser") == "parser"
        assert project_of(main, "libs") == "main-app"
        assert project_of(linked) == "parser"


def test_other_folders_keep_their_project_name():
    with tempfile.TemporaryDirectory() as root:
        main = new_repo(root, "main-app")
        os.makedirs(os.path.join(main, "src", "deep"))
        assert project_of(main, "src", "deep") == "main-app"
        os.mkdir(os.path.join(root, "notes"))
        assert project_of(root, "notes") == "notes"
        apart = os.path.join(root, "apart")
        git(root, "init", "-q", "--separate-git-dir", os.path.join(root, "store.git"), apart)
        assert project_of(apart) == "apart"
        assert project_of(root, "missing") == "missing"


def fake_git(stdout):
    return patch.object(cap.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout=stdout))


def test_worktree_answers_of_older_git():
    with tempfile.TemporaryDirectory() as root:
        git_dir = os.path.join(root, "main-app", ".git")
        os.makedirs(os.path.join(git_dir, "worktrees", "fox"))
        os.makedirs(os.path.join(root, "main-app", "src"))
        for cwd, top, answers, expected in (
                ("fox", "fox", (os.path.join(git_dir, "worktrees", "fox"), "../main-app/.git"), "main-app"),
                ("main-app", "main-app", (".git", ".git"), "main-app"),
                ("main-app/src", "main-app", (git_dir, "../.git"), "main-app"),
                ("main-app/src", "main-app", (git_dir, ".git"), "main-app"),
                ("fox", "fox", (git_dir, "--git-common-dir"), "fox")):
            os.makedirs(os.path.join(root, cwd), exist_ok=True)
            with fake_git("\n".join((os.path.join(root, top), *answers)) + "\n"):
                assert project_of(root, *cwd.split("/")) == expected, (cwd, answers)


def test_worktree_with_windows_paths():
    path = SimpleNamespace(**{name: getattr(ntpath, name) for name in dir(ntpath)})
    path.isdir = lambda folder: True
    for git_dir, common, expected in (
            ("C:/Work/Main-App/.git/worktrees/fox", "C:/Work/Main-App/.git", "Main-App"),
            ("C:/Work/shop.git/worktrees/fox", "C:/Work/shop.git", "shop"),
            ("C:/Work/Fox/.git", "c:/work/fox/.git", "Fox"),
            ("C:/Work/shop/.bare/worktrees/fox", "..\\shop\\.bare", "shop")):
        with patch.object(cap, "os", SimpleNamespace(path=path, environ={})), \
                fake_git("C:/Work/Fox\n" + git_dir + "\n" + common + "\n"):
            assert project_of("C:\\Work\\Fox") == expected, (git_dir, common)


def test_no_pulse_is_checked_before_any_adapter_builds_an_event():
    for marker in ("[no-pulse]", "[NO-PULSE]", "[No-PuLsE]"):
        with tempfile.TemporaryDirectory() as root:
            turn = {"prompt": "private question " + marker, "response": "private answer", "session_id": "fake"}
            adapter = (lambda hook_input: root, lambda hook_input: turn)
            with patch.object(cap, "IGNORE_FILE", os.path.join(root, "missing-ignore")), \
                    patch.dict(cap.ADAPTERS, {"synthetic": adapter}), \
                    patch.object(cap, "build_event") as build, patch.object(cap, "log") as logged:
                assert cap.capture("synthetic", {}) is None
                build.assert_not_called()
                logged.assert_called_once_with("turn skipped: [no-pulse]")


def test_no_pulse_turn_is_never_sent_or_queued_even_when_offline():
    server = FakeServer(OFFLINE)
    with pulse_home(server) as root:
        run_turn(root, "private synthetic question [no-pulse]", "private synthetic answer")
        assert server.sent == [] and outbox() == []
        logged = read_log()
        assert len(logged.splitlines()) == 1
        assert "turn skipped: [no-pulse]" in logged
        assert "private synthetic" not in logged


def test_no_pulse_preserves_neighbors_and_response_only_markers():
    server = FakeServer(200)
    with pulse_home(server) as root:
        before = run_turn(root, "public before", "public answer")
        private = run_turn(root, "private [NO-PULSE] question", "private answer")
        after = run_turn(root, "public after", "reply contains [no-pulse]")
        assert server.sent == [before, after] and private not in server.sent
        assert outbox() == []


def test_no_pulse_in_a_queued_message_skips_the_whole_turn():
    server = FakeServer(200)
    with pulse_home(server) as root:
        prompt = "private queued [No-PuLsE] question"
        transcript = write_transcript([
            user("public start"),
            assistant([text("working"), {"type": "tool_use", "name": "Bash", "input": {"command": "true"}}]),
            queue("enqueue", prompt), tool_result("ok"), queued(prompt), queue("remove", prompt),
            assistant([text("private queued answer")]),
        ])
        try:
            hook = {"cwd": root, "session_id": "fake-session", "transcript_path": transcript}
            with patch.object(cap.sys, "stdin", SimpleNamespace(
                    buffer=io.BytesIO(json.dumps(hook).encode("utf-8")))):
                cap.main([])
        finally:
            os.unlink(transcript)
        assert server.sent == [] and outbox() == []
        assert "private queued" not in read_log()


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"OK {t.__name__}")
    print(f"\n{len(tests)} passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

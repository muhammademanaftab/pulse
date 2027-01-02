#!/usr/bin/env python3
"""Tests for vendor token redaction (skills/setup/capture.py).

Stdlib only, no test framework: plain asserts, runnable directly.
Every secret here is fake and built in code.

    python3 tests/test_redact.py
"""
from __future__ import annotations

import base64
import json
import os
import re
import time

from test_digest import REPO, load

cap = load("capture", os.path.join(REPO, "skills", "setup", "capture.py"))

MIXED = "a1B2c3D4"
HEX = "a1b2c3d4"
PAYLOAD = "eyJ" + MIXED * 5
BOT_ID = base64.b64encode(b"123456789012345678").decode()
SHA = HEX * 5

TOKENS = {
    "supabase access": "sbp_" + HEX * 5,
    "supabase oauth": "sbp_oauth_" + HEX * 5,
    "supabase scoped": "sbp_v0_" + HEX * 5,
    "supabase secret": "sb_secret_" + "a1B2c-" * 3 + "a1B2" + "_" + MIXED,
    "stripe webhook": "whsec_" + MIXED * 4,
    "standard webhook": "whsec_" + "a1B2+/D4" * 5 + "abc=",
    "google client secret": "GOCSPX-" + "a1B2-_D" * 4,
    "google access": "ya29." + "a0A" + "b1_C-d2" * 20,
    "google service account": "ya29.c." + "b0A" + "b1_C-d2" * 20,
    "xai": "xai-" + MIXED * 10,
    "notion": "ntn_" + "12345678901" + MIXED * 4 + "a1B",
    "figma": "figd_" + "a1B2_-D4" * 5,
    "atlassian": "ATATT3xFfGF0" + "a1_B2-c3" * 22 + "=" + "A1B2C3D4",
    "vercel": "vcp_" + MIXED * 7,
    "firecrawl": "fc-" + HEX * 4,
    "tavily": "tvly-" + MIXED * 4,
    "tavily dev": "tvly-dev-" + MIXED * 4,
    "tavily long": "tvly-a1B2c3-" + "a1B2c3" * 7,
    "convex prod": "prod:happy-animal-123|" + PAYLOAD + "0=",
    "convex dev": "dev:happy-animal-123|" + PAYLOAD + "0=",
    "convex preview": "preview:team-slug:project-slug|" + PAYLOAD + "0=",
    "convex project": "project:team-slug:project-slug|" + PAYLOAD + "0=",
    "discord bot": BOT_ID + ".a1B2c3." + "a1B2_-D" * 4,
    "discord bot long id": base64.b64encode(b"9876543210987654321").decode().rstrip("=")
                           + ".a1B2c3." + "a1B2_-D4" * 4 + "a1B2c3",
    "age": "AGE-SECRET-KEY-1" + "QPZRY9X8GF" * 5 + "2TVDW0S3",
    "age post quantum": "AGE-SECRET-KEY-PQ-1" + "QPZRY9X8GF" * 5 + "2TVDW0S3",
    "sentry org": "sntrys_" + PAYLOAD + "==_" + "a1B2+/D" * 6 + "a",
    "sentry user": "sntryu_" + HEX * 8,
    "resend": "re_" + MIXED + "_" + MIXED * 3,
    "databricks": "dapi" + HEX * 4,
    "databricks numbered": "dapi" + HEX * 4 + "-2",
    "postman": "PMAK-" + HEX * 3 + "-" + HEX * 4 + "a1",
    "grafana service account": "glsa_" + MIXED * 4 + "_" + HEX,
    "new relic user": "NRAK-" + "A1B2C3D4E" * 3,
    "gitlab runner": "glrt-" + "a1B2_-D4" * 2 + "a1B2",
    "gitlab runner routable": "glrt-t1_" + MIXED * 4 + ".01." + "a1b2c3d4e",
    "gitlab runner routable short": "glrt-t3_" + MIXED * 4 + "." + "a1b2c3d4e",
    "gitlab runner registered": "glrtr-" + "a1B2_-D4" * 2 + "a1B2",
    "mailgun": "key-" + HEX * 4,
    "mailgun older": "key-" + "z9y8x7w6" * 4,
    "shopify app secret": "shpss_" + HEX * 4,
    "langsmith personal": "lsv2_pt_" + HEX * 4 + "_" + "a1b2c3d4e5",
    "langsmith service": "lsv2_sk_" + HEX * 4 + "_" + "a1b2c3d4e5",
}
WEBHOOKS = [host + "/123456789012345678/" + "a1B2_-D4" * 8 + "a1B2" for host in (
    "https://discord.com/api/webhooks",
    "https://discordapp.com/api/webhooks",
    "https://canary.discord.com/api/v10/webhooks",
)]
ASSIGNED_NAMES = ("SECRET_KEY_BASE", "ENCRYPTION_KEY", "PRIVATE_KEY",
                  "SUPABASE_SERVICE_ROLE_KEY", "CONVEX_DEPLOY_KEY")


def assert_redacts_to(sample, expected):
    out = cap.redact(sample)
    assert out == expected, (sample, out)
    assert cap.redact(out) == out, out


def assert_untouched(text):
    assert cap.redact(text) == text, (text, cap.redact(text))


def test_vendor_tokens_are_replaced_whole_in_every_context():
    for name, token in TOKENS.items():
        for before, after in (
            ("", ""), ("use ", " now"), ("The key is ", ". Rotate it."), ("(", "), end"), ("`", "`"),
            ("export X=", "\nnext line"), ("export X='", "'"), ('X="', '"'), ("x: ", "\ny: 1"),
            ('{"x": "', '"}'), ("https://x.test/?k=", "&page=2"), ("first line\\n", "\\nlast line"),
        ):
            assert_redacts_to(before + token + after, before + "[REDACTED:token]" + after)


def test_vendor_tokens_inside_a_json_dumped_tool_input():
    for name, token in TOKENS.items():
        raw = json.dumps({"command": "cat > .env <<EOF\n" + token + "\nEOF"})
        out = cap.redact(raw)
        assert json.loads(out)["command"] == "cat > .env <<EOF\n[REDACTED:token]\nEOF", (name, out)


def test_vendor_tokens_keep_the_variable_name():
    assert_redacts_to("CONVEX_DEPLOY_KEY='" + TOKENS["convex prod"] + "' npx convex deploy",
                      "CONVEX_DEPLOY_KEY='[REDACTED:token]' npx convex deploy")
    assert_redacts_to("RESEND_API_KEY=" + TOKENS["resend"], "RESEND_API_KEY=[REDACTED:token]")
    assert_redacts_to("Authorization: Bot " + TOKENS["discord bot"], "Authorization: Bot [REDACTED:token]")
    assert_redacts_to("Authorization: Bearer " + TOKENS["vercel"], "Authorization: Bearer [REDACTED:token]")


def test_discord_webhook_urls():
    for url in WEBHOOKS:
        assert_redacts_to("curl -d x " + url + " # post", "curl -d x [REDACTED:webhook] # post")
        assert_redacts_to("It posts to " + url + ". Done.", "It posts to [REDACTED:webhook]. Done.")
        assert_redacts_to('{"url": "' + url + '"}', '{"url": "[REDACTED:webhook]"}')


def test_convex_admin_key():
    assert_redacts_to("happy-animal-123|" + HEX * 10, "happy-animal-123|[REDACTED:hex]")


def test_key_assignments():
    value = MIXED * 4
    for name in ASSIGNED_NAMES:
        for before, after in (
            (name + "=", ""), ("export " + name + "=", " && run"), (name + '="', '"'), (name + "='", "'"),
            (name + ": ", "\nPORT: 1"), (name + ' = "', '"'), ('{"' + name + '": "', '"}'),
            ('{\\"' + name + '\\": \\"', '\\"}'), ("Set " + name + "=", ". Then restart."),
            (name.lower() + ": ", ""), (name.lower() + ' = "', '"'), ("--" + name.lower().replace("_", "-") + "=", ""),
            ("X=1\\n" + name + "=", "\\nY=2"),
        ):
            assert_redacts_to(before + value + after, before + "[REDACTED:assignment]" + after)
    for name in ("encryptionKey", "privateKey", "serviceRoleKey", "deployKey", "secretKeyBase"):
        assert_redacts_to("{ " + name + ": '" + value + "' }", "{ " + name + ": '[REDACTED:assignment]' }")


def test_key_assignments_with_other_value_shapes():
    for value in ("hunter2" * 2, "base64:" + "a1B2+/D4" * 5 + "abc=", "0x" + HEX * 8, SHA, "p@ss!w0rd#" * 2):
        assert_redacts_to("ENCRYPTION_KEY=" + value, "ENCRYPTION_KEY=[REDACTED:assignment]")
        assert_redacts_to('"ENCRYPTION_KEY": "' + value + '"', '"ENCRYPTION_KEY": "[REDACTED:assignment]"')


def test_an_empty_value_does_not_hide_the_secret_on_the_next_line():
    value = "hunter2" * 2
    names = ("DB_PASS", "smtp_pwd", "passphrase", "password", "api_key", "PASS_ADMIN", "pwd",
             "AWS_SECRET_ACCESS_KEY", "credentials", "ENCRYPTION_KEY", "deploy_key")
    for empty in names:
        for separator in ("=", ":", " =", ": "):
            for name in ("DB_PASSWORD", "aws_secret_access_key", "#API_KEY", "config.db_password", "my-token"):
                for newline in ("\n", "\n  ", "\r\n", "\n\n", " ", "\\n"):
                    for before, after in (('="', '"'), (": ", ""), (" = '", "'"), ("=", "")):
                        sample = empty + separator + newline + name + before + value + after
                        out = cap.redact(sample)
                        assert value not in out, (sample, out)
                        assert cap.redact(out) == out, (sample, out)
    assert_redacts_to('DB_PASS=\nDB_PASSWORD="' + value + '"', 'DB_PASS=\nDB_PASSWORD="[REDACTED:assignment]"')
    assert_redacts_to("smtp_pass:\n  api_key: " + MIXED * 3, "smtp_pass:\n  api_key: [REDACTED:assignment]")
    assert_redacts_to("DB_PASS= DB_PASSWORD='" + value + "' ./run",
                      "DB_PASS= DB_PASSWORD='[REDACTED:assignment]' ./run")
    for empty, name in (("DB_PASSWORD=\n", "#ENCRYPTION_KEY"), ("DB_PASSWORD= ", "ENCRYPTION_KEY"),
                        ("DB_PASSWORD=\n", "privateKey"), ("DB_PASS=\n", "#SMTP_CREDENTIALS")):
        out = cap.redact(empty + name + '="' + MIXED * 3 + '"')
        assert MIXED not in out, out
    for joined in ("\\nDB_PASSWORD=", ";token = ", "&token=\"\"", ',secret="'):
        out = cap.redact("password=" + value + joined)
        assert value not in out, out
    for empty in ("DB_PASS=", "password=", "PASS_ADMIN="):
        assert_redacts_to(empty + value + "\\nDB_PASSWORD='" + value + "'",
                          empty + "[REDACTED:" + ("password" if empty == "PASS_ADMIN=" else "assignment")
                          + "]\\nDB_PASSWORD='[REDACTED:assignment]'")
    for header in ("Bearer", "Basic"):
        for name in ("AWS_SECRET_ACCESS_KEY", "stripeProductionSecretKey"):
            out = cap.redact(header + "\n" + name + '="' + value + '"')
            assert value not in out, out


def test_an_empty_value_leaves_the_next_key_alone():
    for empty in ("DB_PASS=", "DB_PASSWORD=", "smtp_pwd:", "passphrase:", "pass:", "ENCRYPTION_KEY="):
        for following in ("DB_HOST=localhost", "HOSTNAME=server2", "DB_PASSWORD=", "DB_HOST=\nDB_NAME=",
                          "smtp_port_2: 587", "#DB_HOST=localhost", "db_name = app2"):
            for newline in ("\n", "\n  ", "\r\n"):
                assert_untouched(empty + newline + following)


def test_a_value_on_the_line_after_its_key():
    for value in ("hunter2" * 2, "a1B2c3D4" * 3 + "a1==", "a1B2c3D4" * 3 + "a1b=", "user1:" + "hunter2" * 2,
                  "https://x.test/" + MIXED):
        for newline in ("\n", "\n  "):
            assert_redacts_to("password:" + newline + value, "password:" + newline + "[REDACTED:assignment]")
            assert_redacts_to("password:" + newline + '"' + value + '"',
                              "password:" + newline + '"[REDACTED:assignment]"')
    assert_redacts_to("ENCRYPTION_KEY:\n  " + MIXED * 4, "ENCRYPTION_KEY:\n  [REDACTED:assignment]")


def test_unquoted_base64url_keys():
    for value in ("Ab" + "Cdef-" + MIXED * 5, "aBcde_" + MIXED * 5, "abcd-" + MIXED * 5, "ABCD_" + MIXED * 5):
        assert_redacts_to("ENCRYPTION_KEY: " + value, "ENCRYPTION_KEY: [REDACTED:assignment]")
        assert_redacts_to("encryptionKey = " + value, "encryptionKey = [REDACTED:assignment]")
    for name, separator, words in (("encryption_key", "-", ("the", "key", "for", "the", "2024", "rollout")),
                                   ("private_key", "_", ("server", "key", "for", "region", "eu", "west", "1"))):
        assert_untouched(name + ": " + separator.join(words))


OLDER_TOKENS = {
    "aws-key": ("AKIA" + "A1B2" * 4, "ASIA" + "A1B2" * 4),
    "github-token": ("ghp_" + "a1B2" * 9, "gho_" + "a1B2" * 9, "github_pat_" + MIXED * 3),
    "slack-token": ("xoxb-" + "1234567890-" + MIXED, "xapp-1-" + "A0123456789-" + MIXED),
    "api-key": ("sk-" + MIXED * 4, "sk-ant-api03-" + "a1B2_-D4" * 4),
    "stripe-key": ("sk_live_" + MIXED * 2, "rk_test_" + MIXED * 2),
    "jwt": (PAYLOAD + "." + PAYLOAD + "." + MIXED * 2,),
    "token": ("glpat-" + MIXED * 3, "AIza" + "a1B2c" * 7, "hf_" + MIXED * 4, "npm_" + "a1B2" * 9,
              "SG." + MIXED * 2 + "." + MIXED * 2, "123456789:" + "AA" + "a1_B-" * 6 + "abc",
              "lin_api_" + MIXED * 5, "shpat_" + MIXED * 4, "pypi-" + MIXED * 11,
              "dckr_pat_" + MIXED * 3 + "a1B", "gsk_" + "a1B2" * 13, "r8_" + MIXED * 4 + "a1B2c",
              "pplx-" + "a1B2" * 12),
    "bearer": ("Bearer " + MIXED * 3,),
    "basic-auth": ("Basic " + MIXED * 3,),
}


def test_older_formats_after_a_written_out_newline_and_next_to_other_scripts():
    for kind, tokens in OLDER_TOKENS.items():
        for token in tokens:
            for before, after in (("", ""), ("first\\n", "\\nlast"), ("a\\t", "\\tb"), ("\\r\\n", "\\r\\n"),
                                  ("\u5bc6\u94a5", "\u5bc6"), ("\u043a\u043b\u044e\u0447", "\u0436"),
                                  ("\u00e9", "\u00e9")):
                assert_redacts_to(before + token + after, before + "[REDACTED:" + kind + "]" + after)


def test_older_formats_next_to_punctuation():
    for kind, tokens in OLDER_TOKENS.items():
        for token in tokens:
            for before in ("-", "+", ".", "/", "=", ":", ",", "(", "[", "'", '"', "`", "\\n", "\n-", "\n+", "\\n-",
                           "\\n+", "--jwt-", "word-", "two-words-", "snake_case-", "x.y-"):
                assert_redacts_to(before + token + " end", before + "[REDACTED:" + kind + "] end")


def test_jwt_boundaries():
    jwt = OLDER_TOKENS["jwt"][0]
    assert_redacts_to("eyJ-" + jwt + " word-" + jwt, "[REDACTED:jwt] word-[REDACTED:jwt]")
    assert_redacts_to("word-eyJabc." + jwt, "word-eyJabc.[REDACTED:jwt]")
    for text in ("word" + jwt, "word_" + jwt, "word-" + PAYLOAD + "." + PAYLOAD, "word-eyJabc." + PAYLOAD + "." + MIXED):
        assert "[REDACTED:jwt]" not in cap.redact(text), text


def test_older_formats_with_a_name_after_a_written_out_newline():
    value = "Sup3r" + "SecretPw99"
    for before, kind in (("curl -u admin:", "cli-password"), ("mysql -u root -p", "cli-password"),
                         ("Authorization: token ", "authorization"), ("pwd=", "password")):
        assert_redacts_to("cd x\\n" + before + value * 2, "cd x\\n" + before + "[REDACTED:" + kind + "]")
    assert_redacts_to("cd x\\nCookie: sid=" + value, "cd x\\nCookie: [REDACTED:cookie]")
    assert_redacts_to("cd x\\n" + HEX * 8 + "\\n", "cd x\\n[REDACTED:hex]\\n")
    assert_untouched("cd x\\n" + SHA + "\\n")


def test_leaves_prose_and_code_that_mention_a_pass():
    for text in (
        "first-pass: refactoring the parser",
        "Second-pass: tightening everything",
        "by-pass: disabled everywhere",
        "old_pwd = os.getcwd()",
        "pass_rate: 0.98765432",
        '"pass_ratio": 0.98765432',
        "Authorization: process.env.API_AUTH_TOKEN_NAME",
    ):
        assert_untouched(text)
    word = "correcthorse" + "battery"
    for before, after in (("DB_PASS=", ""), ("db_pass: ", ""), ("--pass=", ""), ("db-pass = ", ""),
                          ('"db-pass": "', '"'), ('db-pass: "', '"')):
        assert_redacts_to(before + word + after, before + "[REDACTED:assignment]" + after)
    assert_redacts_to("db-pass: " + word + "1", "db-pass: [REDACTED:password]")


def test_leaves_references_paths_and_code():
    for text in (
        "PRIVATE_KEY=path/to/key.pem",
        "PRIVATE_KEY=path/to/key2.pem",
        "PRIVATE_KEY=./keys/server1.pem",
        "PRIVATE_KEY=~/.ssh/id_ed25519",
        "PRIVATE_KEY=/run/secrets/key1",
        "PRIVATE_KEY=/Users/me/keys/key1",
        "PRIVATE_KEY=C:\\keys\\server1.pem",
        "PRIVATE_KEY=server-2024.pem",
        "DEPLOY_KEY=id_ed25519",
        "DEPLOY_KEY=op://vault1/item/field",
        "PRIVATE_KEY_PATH=keys/prod1/server.pem",
        "ENCRYPTION_KEY=${ENCRYPTION_KEY_V2}",
        "ENCRYPTION_KEY=$(openssl rand -hex 32)",
        "ENCRYPTION_KEY=${{ secrets.ENCRYPTION_KEY_2 }}",
        "ENCRYPTION_KEY=<32-byte-hex-string>",
        "ENCRYPTION_KEY=your-encryption-key",
        "ENCRYPTION_KEY: base64-encoded 32-byte value",
        "ENCRYPTION_KEY: a 32 byte key, base64 encoded",
        "process.env.PRIVATE_KEY",
        "const key = process.env.PRIVATE_KEY!;",
        "privateKey: process.env.PRIVATE_KEY_2024",
        "privateKey = import.meta.env.VITE_PRIVATE_KEY_2024",
        "encryptionKey: string",
        "privateKey: Uint8Array",
        "private_key: rsa.RSAPrivateKey",
        "privateKey = loadPrivateKey()",
        "privateKey = loadEd25519PrivateKeyFromSeed(seed)",
        'PRIVATE_KEY = os.environ["PRIVATE_KEY_2"]',
        "encryption_key = settings.encryption_key",
        'encryptionKey: "aes-256-gcm"',
        'secretKeyBase: "The 64 character secret"',
        "private_key_id: 12345678901234567890",
        "Set PRIVATE_KEY and ENCRYPTION_KEY before you deploy.",
        "The deploy key: see step 2 of the guide",
    ):
        assert_untouched(text)


def test_leaves_identifiers_that_share_a_prefix():
    for text in (
        "re_compile_all_patterns",
        "re_compiled_abcdefghijkmnopqrstuvwxyz",
        "re_exports_and_reexported_names_from_index2",
        "import re; re_words = re.compile(r're_[a-z]+')",
        "fc-list : family style", "fc-cache -fv",
        ".fc-daygrid-day-top .fc-event-title-container-2 { }",
        "fc-toolbar-chunk fc-button-primary fc-timegrid-slot-label",
        "ntn_page_id_for_the_quarterly_planning_database_2024",
        "ntn_index",
        "xai-grok-integration-tests-for-the-nightly-build-pipeline-v2",
        "tvly-search-integration-tests-for-python-client-v2",
        "tvly-YOUR_API_KEY",
        "whsec_test_secret_for_local_development",
        "vcp_controller_state_machine_transition_table_v2",
        "figd_theme_token_names_for_the_design_system_export",
        "sbp_monthly_transactions_by_region_and_currency_2024",
        "sb_secret_key_rotation_handler_for_projects",
        "GOCSPX-your-client-secret-goes-here",
        "ya29.example", "ATATTACGATTAGCATTACGATTAGCATTACGATTAGCATTACGATTAGCATTACGATTAG",
        "AGE-SECRET-KEY-1 is the prefix", "sntrys_ and sntryu_ are prefixes",
        "cache-key-" + HEX * 4, "idempotency_key-" + HEX * 4, "key-" + HEX * 4 + "-2024",
        "key-value-store-for-the-nightly-build-2024", "key-abcdefghijklmnopqrstuvwxyzabcdef",
        "glrt-" + "token-for-the-shared-runner-in-eu-west-1", "glrt-<your-runner-token>",
        "dapi_client_for_the_nightly_build_2024", "PMAK-your-postman-key", "NRAK-YOUR-USER-KEY",
        "glsa_your_service_account_token_goes_here", "shpss_your_app_secret",
        "lsv2_pt_your_langsmith_key_goes_here", "SK" + HEX * 4,
        "Never.before.has_anyone_written_such_code",
        "ManagedNavigationObserver.create.withDefaultNavigationOptions",
    ):
        assert_untouched(text)


def test_leaves_environment_words_and_pipes():
    for text in (
        "dev: started the server", "prod: everything is fine",
        "npm run dev:frontend && npm run dev:backend",
        "pnpm preview:build | tee preview-output-2024.log",
        "npm run dev:server|pino-pretty",
        "type Env = 'dev:local'|'prod:eu-west-1'|'preview:pull-request-1234'",
        "| project:alpha | status |", "project:web:api|project:web:worker-2",
        "CONVEX_DEPLOYMENT=dev:happy-animal-123",
    ):
        assert_untouched(text)


def test_leaves_public_values_ids_and_links():
    for text in (
        "sb_publishable_" + "a1B2c-" * 3 + "a1B2" + "_" + MIXED,
        "NEXT_PUBLIC_SUPABASE_URL=https://abcdefghijklmnopqrst.supabase.co",
        "NEXT_PUBLIC_CONVEX_URL=https://happy-animal-123.convex.cloud",
        "123e4567-e89b-12d3-a456-426614174000",
        "/usr/local/lib/python3.9/site-packages/re_utils/fc-list.py",
        "https://example.com/docs/prod:latest|stable",
        "https://discord.gg/a1B2c3D4", "https://discord.com/invite/a1B2c3D4",
        "https://discord.com/channels/123456789012345678/123456789012345678",
        "https://discord.com/api/webhooks/{webhook.id}/{webhook.token}",
        "https://discord.com/developers/docs/resources/webhook",
        "age1" + "qpzry9x8gf" * 5 + "2tvdw0s3",
        SHA, "commit " + SHA, "Merged as " + SHA + ".", "https://github.com/o/r/commit/" + SHA,
    ):
        assert_untouched(text)


ESCAPED_QUOTES = ('\\"', "\\'", '\\\\"', '\\\\\\"', "\\\\\\'", "\\" * 7 + '"')
ESCAPED_NAMES = ("password", "DB_PASSWORD", "token", "api_key", "client_secret", "db-pass", "pass", "pwd",
                 "credentials", "ENCRYPTION_KEY")


def assert_hides(sample, value, times=1):
    out = cap.redact(sample)
    assert value not in out and out.count("[REDACTED:") == times, (sample, out)
    assert re.sub(r"\[REDACTED:[a-z-]+\]", lambda m: value, out) == sample, (sample, out)
    assert cap.redact(out) == out, out


def test_keys_and_values_in_escaped_quotes():
    value = "hunter2" * 3
    assert_redacts_to('curl -d "{\\"password\\": \\"' + value + '\\"}" https://x.test',
                      'curl -d "{\\"password\\": \\"[REDACTED:assignment]\\"}" https://x.test')
    for q in ESCAPED_QUOTES:
        for name in ESCAPED_NAMES:
            for separator in (":", ": ", " : "):
                key = q + name + q + separator
                for before, after in (("{", "}"), ("{" + q + "user" + q + ": " + q + "bob" + q + ", ", ", " + q + "n" + q + ": 1}"),
                                      ("{" + q + "token" + q + ": " + q + q + ", ", "}"),
                                      ("{" + q + "pwd" + q + ":" + q + q + ",", "}")):
                    assert_hides(before + key + q + value + q + after, value)
                for other in ESCAPED_NAMES:
                    second = "," + q + other + q + separator + q + value + q
                    assert_hides("{" + key + q + value + q + second + "}", value, 2)
                    assert_hides("{" + key + q + q + second + "}", value)
            for opening in ("=", ": ", " = "):
                assert_hides("run \"" + name + opening + q + value + q + " next\"", value)


def test_values_with_spaces_in_escaped_quotes():
    for phrase in ("correct horse " + "battery staple", "it" + "'s my secret phrase"):
        for q in ('\\"', '\\\\"', '\\\\\\"'):
            for name in ("password", "api_key", "token"):
                assert_hides("{" + q + name + q + ": " + q + phrase + q + ", " + q + "n" + q + ": 1}", phrase)


def test_secrets_in_dumped_and_repr_tool_inputs():
    value = "hunter2" * 3
    body = {"token": "", "password": value, "note": "it's", "api_key": value}
    inner = json.dumps({"body": json.dumps(body)})
    for text in (json.dumps(body), inner, json.dumps(inner), repr({"command": inner + "'"}), repr(repr(body)),
                 json.dumps({"command": repr(body)}), json.dumps({"input": json.dumps(body, indent=2)})):
        assert_hides(text, value, 2)


def test_an_empty_value_before_an_escaped_key_on_the_next_line():
    value = "hunter2" * 3
    for q in ESCAPED_QUOTES:
        for newline in ("\n", "\n  ", "\\n", "\\n  "):
            for name in ("access_key", "DB_PASSWORD"):
                assert_hides("password:" + newline + q + name + q + ": " + q + value + q, value)


def test_leaves_code_that_prints_json_or_builds_regexes():
    for text in (
        'printf("{\\"password\\": \\"%s\\", \\"token\\": \\"%s\\"}", password, token);',
        'String s = "{\\"password\\": \\"" + user.getPassword() + "\\"}";',
        'String s = "{\\"password\\":\\"" + password123 + "\\", \\"token\\":\\"" + accessToken + "\\"}";',
        'print(f"{{\\"password\\": \\"{password}\\"}}")',
        'print(f"token=\\"{self.access_token}\\"")',
        'puts "{\\"password\\": \\"#{user.password}\\"}"',
        'let s = "{\\"password\\": \\"\\(user.password)\\"}"',
        'curl -d "{\\"password\\": \\"$DB_PASSWORD\\", \\"token\\": \\"${API_TOKEN}\\"}" https://x.test',
        'curl -d "{\\"password\\": \\"$(cat secret.txt)\\"}" https://x.test',
        'curl -d "{\\"password\\": \\"<your-password>\\"}" https://x.test',
        'console.log("{\\"password\\": null, \\"token\\": undefined, \\"pwd\\": true}")',
        're.compile("\\"password\\":\\\\s*\\"([^\\"]+)\\"")',
        're.compile("token=[\\"\']([A-Za-z0-9_-]{20,})[\\"\']")',
        're.compile("\\"api_key\\": \\"([A-Za-z0-9_-]+)\\"")',
        're.compile("\\"api_key\\": \\"[A-Za-z0-9_-]{20,}\\"")',
        json.dumps({"password": "seven77"}).replace('"', '\\"'),
        json.dumps("body = '{\"password\": \"' + load_password() + '\"}'"),
        'assert "\\"password\\": \\"\\"" in body and "\\"username\\"" in body',
        '{\\"password\\": \\"\\", \\"username\\": \\"administrator\\"}',
    ):
        assert_untouched(text)


def test_a_backslash_before_a_capital_letter_is_part_of_the_value():
    end = "ango" + "99xyz"
    for letter in "NRT":
        for value in ("Corp\\" + letter + end, "\\" + letter + end, "\\" + letter + "ango99", "C\\" + letter + "\\" + letter + end,
                      "hunter2hunter2\\" + letter + end, "\\" + letter + "abcde9="):
            for name, kind in (("password", "assignment"), ("DB_PASSWORD", "assignment"), ("api_key", "assignment"),
                               ("pwd", "password"), ("PASS_ADMIN", "password")):
                for separator in ("=", ": ", "=\n", "=\\n", ":\n  "):
                    for after in ("", " next", "\nnext", "\\nnext"):
                        assert_redacts_to(name + separator + value + after,
                                          name + separator + "[REDACTED:" + kind + "]" + after)


def test_a_capital_letter_escape_before_a_value_does_not_hide_it():
    value = "hunter2" * 2
    for letter in "NRT":
        for gap in ("\\" + letter + " ", " \\" + letter + "\n", "\\" + letter + "\\" + letter + "  "):
            for quote in ("", "'", '"', '\\"'):
                assert_hides("password=" + gap + quote + value + quote, value)
        assert_hides("password=\\" + letter + '"' + value + '"', value)
        assert_hides("x\\" + letter + "pwd=" + value, value)


def test_large_hostile_input_does_not_stall_the_hook():
    for unit in ("-eyJ" + "a" * 11, "\\neyJ" + "a" * 11 + ".", "password:\n", "password=\\n", "\n", "a1B2",
                 "curl -u a:", "mysql -p ", "cookie: ", "prod:a|", "private_key: ",
                 "\\", '\\"', '\\\\\\"', "\\" * 50 + '"', 'password\\": \\"', 'token\\":\\"\\",', 'pwd=' + "\\" * 30,
                 'pass\\":\\n\\"', 'api_key: \\"a b ',
                 "\\N", "\\n", "password=\\T"):
        start = time.process_time()
        cap.redact("password:" + unit * (200_000 // len(unit)))
        took = time.process_time() - start
        assert took < 5, (unit, took)


def test_long_runs_of_jwt_starts_do_not_stall_the_hook():
    unit = "-eyJ" + "a" * 11
    half = unit * (500_000 // len(unit))
    for text in (half * 2, (unit + ".") * (1_000_000 // len(unit)), half + "." + half, half + "." + half + ".a",
                 (unit * 50 + ".") * 1300, (unit + ".aaaa.") * 50_000):
        start = time.process_time()
        cap.redact(text)
        took = time.process_time() - start
        assert took < 5, (text[:40], took)


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"OK {t.__name__}")
    print(f"\n{len(tests)} passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

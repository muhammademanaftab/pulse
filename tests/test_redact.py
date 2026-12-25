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


def test_redaction_time_grows_in_line_with_the_input():
    units = ["a", "A", "0", "a1B2", "_", "-", ".", "|", "/", "=", " ", "a1B2 ", "a-", "a.b_", "MTIz", "MTIz.", "\\n",
             "prod:", "prod:a|", "project:a:", "https://discord.com/api/webhooks/1", "PRIVATE_KEY=", "PRIVATE_KEY: ",
             'private_key="', "private_key=1", "encryption-key:a/", "deploy_key=a1("]
    units += [token[:cut] for token in TOKENS.values() for cut in (4, 12)]
    for unit in units:
        for wrap in ("", "PRIVATE_KEY="):
            text = wrap + unit * (100_000 // len(unit))
            start = time.perf_counter()
            cap.redact(text)
            took = time.perf_counter() - start
            assert took < 3, (wrap, unit, took)


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"OK {t.__name__}")
    print(f"\n{len(tests)} passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

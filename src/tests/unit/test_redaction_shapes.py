"""Which secret shapes are redacted before anything reaches the model, a trace or a stored episode."""

import pytest

from core.evidence import redact

SECRETS = {
    "keyword=value": ("DB_PASSWORD=hunter2", "hunter2"),
    "keyword: value": ("password: hunter2", "hunter2"),
    "quoted value": ('password: "p@ss w0rd"', "p@ss w0rd"),
    "json log line": ('{"DB_PASSWORD": "hunter2", "user": "app"}', "hunter2"),
    "json single quotes": ("{'api_key': 'abcd1234efgh'}", "abcd1234efgh"),
    "aws secret": (
        "aws_secret_access_key=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        "wJalrXUtnFEMI",
    ),
    "aws access key id": ("key AKIAIOSFODNN7EXAMPLE used", "AKIAIOSFODNN7EXAMPLE"),
    "bearer header": ("Authorization: Bearer abcdef0123456789abcdef", "abcdef0123456789abcdef"),
    "jwt": ("eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJlMTIzNDU", "c2lnbmF0dXJlMTIzNDU"),
    "private key": (
        "-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----",
        "MIIabc",
    ),
    "openai key": ("using key sk-proj-abcdefghijklmnopqrstuvwx", "abcdefghijklmnopqrstuvwx"),
    "anthropic key": ("sk-ant-abcdefghijklmnopqrstuvwx", "abcdefghijklmnopqrstuvwx"),
    "github token": (
        "token ghp_abcdefghijklmnopqrstuvwxyz0123456789",
        "abcdefghijklmnopqrstuvwxyz",
    ),
    "slack token": ("webhook xoxb-123456789012-abcdefghijklmnop", "abcdefghijklmnop"),
    "cookie header": ("Cookie: session=abcdef0123456789abcdef", "abcdef0123456789abcdef"),
    "set-cookie header": (
        "Set-Cookie: sid=abcdef0123456789abcdef; Path=/",
        "abcdef0123456789abcdef",
    ),
    "password in url": ("postgresql://copilot:hunter2@db.internal:5432/app", "hunter2"),
    "email": ("contact alice@example.com", "alice@example.com"),
}


@pytest.mark.parametrize("name", SECRETS)
def test_secret_shapes_are_redacted(name):
    text, secret = SECRETS[name]
    clean, n = redact(text)
    assert secret not in clean and n >= 1, f"{name}: {clean!r}"


@pytest.mark.parametrize(
    "text",
    [
        "OOMKilled exit code 137",
        "pod web-1 restarted 7 times",
        "Back-off restarting failed container",
        "connecting to 10.0.0.5:5432",
        "task-queue-abcdefghijklmnopqrstuvwxyz is idle",  # 'sk-' inside a word is not a key
        "disk-abcdefghijklmnopqrstuvwxyz",
        "readiness probe failed: HTTP probe failed with statuscode: 503",
    ],
)
def test_ordinary_diagnostic_text_is_left_alone(text):
    assert redact(text) == (text, 0)


def test_redaction_keeps_the_key_name_so_the_evidence_is_still_useful():
    assert redact('{"DB_PASSWORD": "hunter2"}')[0].startswith('{"DB_PASSWORD"')
    assert redact("DB_PASSWORD=hunter2")[0] == "DB_PASSWORD=[REDACTED]"

import json
import subprocess

from app import claude_usage


def test_load_environment_credentials_calls_dotenv(monkeypatch):
    calls = []
    monkeypatch.setattr(
        claude_usage,
        "load_dotenv",
        lambda: calls.append("loaded"),
    )

    claude_usage._load_environment_credentials()

    assert calls == ["loaded"]


def test_parse_usage_extracts_session_and_week_stats():
    data = {
        "five_hour": {
            "utilization": 0,
            "resets_at": "2026-12-25T12:30:00Z",
        },
        "seven_day": {
            "utilization": 0,
            "resets_at": "2026-12-26T13:00:00Z",
        },
    }

    assert claude_usage.parse_usage(data) == {
        "session_percent": "0",
        "week_percent": "0",
        "session_reset": "2026-12-25T12:30:00Z",
        "week_reset": "2026-12-26T13:00:00Z",
    }


def test_parse_usage_reports_no_usage_limits():
    assert claude_usage.parse_usage({"five_hour": None, "seven_day": None}) == {
        "unavailable_reason": "no_usage_limits",
    }


def test_require_claude_login_accepts_logged_in_status(monkeypatch):
    monkeypatch.setattr(
        claude_usage,
        "_read_auth_status",
        lambda _cli_path: {"loggedIn": True},
    )

    claude_usage._require_claude_login("claude")


def test_require_claude_login_explains_expired_login(monkeypatch):
    monkeypatch.setattr(
        claude_usage,
        "_read_auth_status",
        lambda _cli_path: {
            "loggedIn": False,
            "loginExpiresAt": "2026-12-24T20:00:00Z",
        },
    )

    try:
        claude_usage._require_claude_login("claude")
    except RuntimeError as error:
        assert "login has expired" in str(error)
        assert "claude setup-token" in str(error)
    else:
        raise AssertionError("Expired login was accepted")


def test_read_auth_status_parses_json(monkeypatch):
    completed = subprocess.CompletedProcess(
        args=["claude", "auth", "status", "--json"],
        returncode=0,
        stdout=json.dumps({"loggedIn": True}),
        stderr="",
    )
    monkeypatch.setattr(claude_usage.subprocess, "run", lambda *_, **__: completed)

    assert claude_usage._read_auth_status("claude") == {"loggedIn": True}


def test_parse_usage_accepts_zero_percent():
    assert claude_usage.parse_usage(
        {"five_hour": {"utilization": 0}, "seven_day": {"utilization": 0}}
    ) == {"session_percent": "0", "week_percent": "0"}


def test_fetch_usage_endpoint_parses_rate_limit(monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "test-token")
    monkeypatch.setattr(claude_usage.shutil, "which", lambda _: "/usr/bin/curl")
    completed = subprocess.CompletedProcess(
        args=["curl"],
        returncode=0,
        stdout=(
            "HTTP/2 429\r\n"
            "retry-after: 60\r\n"
            "\r\n"
            '{"error":{"type":"rate_limit_error"}}'
            "\n429"
        ),
        stderr="",
    )
    monkeypatch.setattr(claude_usage.subprocess, "run", lambda *_, **__: completed)

    assert claude_usage._fetch_usage_endpoint(8) == {
        "status": 429,
        "retry_after": 60,
    }


def test_print_usage_no_limits_is_not_an_error(capsys):
    claude_usage._print_usage({"unavailable_reason": "no_usage_limits"})

    assert "usage unavailable" in capsys.readouterr().out.lower()

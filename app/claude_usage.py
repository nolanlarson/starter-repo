"""Show Claude subscription usage from environment credentials."""

import argparse
import json
import os
import shutil
import subprocess
import sys

from dotenv import load_dotenv

USAGE_ENDPOINT = "https://api.anthropic.com/api/oauth/usage?skip_spend=1"


def _claude_cli_path() -> str:
    override = os.getenv("CLAUDE_CLI_PATH")
    if override:
        return override
    cli_path = shutil.which("claude")
    if cli_path is None:
        raise RuntimeError("claude is not on PATH")
    return cli_path


def _load_environment_credentials() -> None:
    load_dotenv()


def _read_auth_status(cli_path: str) -> dict[str, object]:
    process = subprocess.run(
        [cli_path, "auth", "status", "--json"],
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    try:
        status = json.loads(process.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError("Claude auth status was not returned") from error
    if not isinstance(status, dict):
        raise RuntimeError("Claude auth status was not returned")
    return status


def _require_claude_login(cli_path: str) -> None:
    status = _read_auth_status(cli_path)
    if status.get("loggedIn") is True:
        return

    if status.get("loginExpiresAt") is not None:
        detail = "the login has expired"
    else:
        detail = "the Claude CLI is not logged in"
    raise RuntimeError(
        f"{detail}. Run `claude setup-token`, then update "
        "`CLAUDE_CODE_OAUTH_TOKEN` in `.env`."
    )


def _fetch_usage_endpoint(timeout: float) -> dict[str, object]:
    token = os.getenv("CLAUDE_CODE_OAUTH_TOKEN")
    if not token:
        raise RuntimeError("CLAUDE_CODE_OAUTH_TOKEN is not set")

    curl_path = shutil.which("curl")
    if curl_path is None:
        raise RuntimeError("curl is required to read Claude usage")

    config = (
        f'header = "Authorization: Bearer {token}"\n'
        'header = "anthropic-beta: oauth-2025-04-20"\n'
        'header = "User-Agent: claude-cli"\n'
    )
    process = subprocess.run(
        [
            curl_path,
            "--silent",
            "--show-error",
            "--dump-header",
            "-",
            "--write-out",
            "\n%{http_code}",
            "--config",
            "-",
            USAGE_ENDPOINT,
        ],
        input=config,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if process.returncode != 0:
        raise RuntimeError("Claude usage request failed")

    output, separator, status_text = process.stdout.rpartition("\n")
    if not separator:
        raise RuntimeError("Claude usage response was not returned")
    try:
        status = int(status_text)
    except ValueError as error:
        raise RuntimeError("Claude usage response was not returned") from error

    headers, separator, body = output.partition("\r\n\r\n")
    if not separator:
        headers, separator, body = output.partition("\n\n")
    if not separator:
        raise RuntimeError("Claude usage response was not returned")

    retry_after = None
    for line in headers.splitlines():
        name, separator, value = line.partition(":")
        if separator and name.strip().lower() == "retry-after":
            try:
                retry_after = int(value.strip())
            except ValueError:
                retry_after = None

    response: dict[str, object] = {"status": status}
    if retry_after is not None:
        response["retry_after"] = retry_after
    if status == 200:
        try:
            data = json.loads(body)
        except json.JSONDecodeError as error:
            raise RuntimeError("Claude usage response was not JSON") from error
        if not isinstance(data, dict):
            raise RuntimeError("Claude usage response was not an object")
        response["data"] = data
    return response


def _format_percent(value: object) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value == int(value):
        return str(int(value))
    return str(value)


def parse_usage(data: dict[str, object]) -> dict[str, str]:
    result: dict[str, str] = {}

    session = data.get("five_hour")
    if isinstance(session, dict):
        percent = _format_percent(session.get("utilization"))
        if percent is not None:
            result["session_percent"] = percent
        if isinstance(session.get("resets_at"), str):
            result["session_reset"] = session["resets_at"]

    week = data.get("seven_day")
    if isinstance(week, dict):
        percent = _format_percent(week.get("utilization"))
        if percent is not None:
            result["week_percent"] = percent
        if isinstance(week.get("resets_at"), str):
            result["week_reset"] = week["resets_at"]

    if "session_percent" not in result and "week_percent" not in result:
        result["unavailable_reason"] = "no_usage_limits"
    return result


def _print_usage(parsed: dict[str, str]) -> None:
    if parsed.get("unavailable_reason") == "no_usage_limits":
        print("Claude subscription usage unavailable")
        print("Claude returned no plan usage limits for this sign-in.")
        return

    print("Claude subscription usage")
    if parsed.get("session_percent") is not None:
        print(f"Current session: {parsed['session_percent']}% used")
    if parsed.get("session_reset"):
        print(f"Session resets: {parsed['session_reset']}")
    if parsed.get("week_percent") is not None:
        print(f"Current week (all models): {parsed['week_percent']}% used")
    if parsed.get("week_reset"):
        print(f"Week resets: {parsed['week_reset']}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Return Claude subscription usage from the Claude CLI."
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=8.0,
        help="seconds to wait for the usage response (default: 8)",
    )
    args = parser.parse_args()

    try:
        _load_environment_credentials()
        cli_path = _claude_cli_path()
        _require_claude_login(cli_path)
        response = _fetch_usage_endpoint(args.timeout)
        status = response["status"]
        if status == 200:
            data = response["data"]
            if not isinstance(data, dict):
                raise RuntimeError("Claude usage response was not an object")
            _print_usage(parse_usage(data))
        elif status == 429:
            retry_after = response.get("retry_after")
            print("Claude subscription usage unavailable")
            print("The usage endpoint is rate limited.")
            if isinstance(retry_after, int):
                print(f"Retry after: {retry_after} seconds")
        else:
            print("Claude subscription usage unavailable")
            print(f"The usage endpoint returned HTTP {status}.")
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Unable to read Claude usage: {error}", file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()

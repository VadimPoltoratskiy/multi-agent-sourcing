"""P04-T7: `relay serve-slack` startup checks (S04-AC-30)."""

import pytest

from relay_sourcing.bootstrap import slack
from relay_sourcing.config import PolicySettings, SlackSettings

BOT = "xoxb-planted-bot-token-1111"
APP = "xapp-planted-app-token-2222"
SECRET = "planted-signing-secret-3333"
ARGV = ["serve"]


@pytest.fixture(autouse=True)
def _forbid_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(**kwargs: object) -> object:
        raise AssertionError("open_runtime must not be called before the checks pass")

    monkeypatch.setattr(slack, "open_runtime", forbidden)


def set_env(monkeypatch: pytest.MonkeyPatch, **env: str) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)


@pytest.mark.parametrize(
    ("env", "setting"),
    [
        ({"RELAY_SLACK_MODE": "console", "RELAY_SLACK_BOT_TOKEN": BOT}, "RELAY_SLACK_MODE"),
        ({"RELAY_SLACK_MODE": "socket", "RELAY_SLACK_APP_TOKEN": APP}, "RELAY_SLACK_BOT_TOKEN"),
        ({"RELAY_SLACK_MODE": "socket", "RELAY_SLACK_BOT_TOKEN": BOT}, "RELAY_SLACK_APP_TOKEN"),
        (
            {"RELAY_SLACK_MODE": "http", "RELAY_SLACK_SIGNING_SECRET": SECRET},
            "RELAY_SLACK_BOT_TOKEN",
        ),
        (
            {"RELAY_SLACK_MODE": "http", "RELAY_SLACK_BOT_TOKEN": BOT},
            "RELAY_SLACK_SIGNING_SECRET",
        ),
        (
            {"RELAY_SLACK_MODE": "socket", "RELAY_SLACK_BOT_TOKEN": BOT,
             "RELAY_SLACK_APP_TOKEN": APP, "SLACK_API_URL": "https://example.invalid/api/"},
            "SLACK_API_URL",
        ),
    ],
)  # fmt: skip
def test_s04_ac30_serve_slack_refuses_bad_config(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    env: dict[str, str],
    setting: str,
) -> None:
    set_env(monkeypatch, **env)
    assert slack.main([]) == 2
    captured = capsys.readouterr()
    assert setting in captured.err
    for secret in (BOT, APP, SECRET, "example.invalid"):
        assert secret not in captured.out + captured.err  # names only, never values


def test_s04_ac30_usage_and_valid_config(monkeypatch: pytest.MonkeyPatch) -> None:
    assert slack.main(ARGV) == 2  # takes no arguments
    policy = PolicySettings(_env_file=None, slack_mode="socket")
    ok_socket = SlackSettings(_env_file=None, slack_bot_token=BOT, slack_app_token=APP)
    assert slack.check_config(policy, ok_socket, {}) is None
    http_policy = PolicySettings(_env_file=None, slack_mode="http")
    ok_http = SlackSettings(_env_file=None, slack_bot_token=BOT, slack_signing_secret=SECRET)
    assert slack.check_config(http_policy, ok_http, {}) is None
    assert slack.check_config(http_policy, ok_http, {"SLACK_API_URL": ""}) is not None
    assert slack.check_config(PolicySettings(_env_file=None), ok_http, {}) is not None


def test_s04_ac30_valid_config_reaches_the_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    set_env(
        monkeypatch,
        RELAY_SLACK_MODE="socket",
        RELAY_SLACK_BOT_TOKEN=BOT,
        RELAY_SLACK_APP_TOKEN=APP,
    )
    with pytest.raises(AssertionError, match="open_runtime must not be called"):
        slack.main([])  # the checks passed: the (forbidden) runtime is the next step

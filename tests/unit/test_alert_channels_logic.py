"""Alert channels without a network: which service a webhook URL is, the message each one
gets, the default webhook, offline mode, and which .env settings are offered."""

import json
from pathlib import Path
from typing import Any

import pytest

from lumida.alerting.notifier import (
    DISCORD_MAX_CHARS,
    AlertMessage,
    ConsoleNotifier,
    WebhookKind,
    WebhookNotifier,
    alert_destination,
    available_webhooks,
    notifier_for,
    webhook_kind,
    webhook_payload,
)
from lumida.config import get_settings
from lumida.graph.models import DataSource, SourceKind

MESSAGE = AlertMessage("Lumida: 2 new problems in shop (2 high)", ["[high] a", "[high] b"])


@pytest.fixture(autouse=True)
def _clean_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """Each test starts with no webhook configured and no developer .env in the way."""
    monkeypatch.chdir(tmp_path)
    for name in ("LUMIDA_ALERT_WEBHOOK_URL", "LUMIDA_SLACK_WEBHOOK_URL", "LUMIDA_OFFLINE",
                 "AIDE_SLACK_WEBHOOK_URL", "AIDE_ALERT_WEBHOOK_URL", "AIDE_OFFLINE"):  # fmt: skip
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LUMIDA_DATABASE_URL", "postgresql://x")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.parametrize(
    ("url", "kind"),
    [
        ("https://hooks.slack.com/services/T0/B0/x", WebhookKind.SLACK),
        ("https://prod-12.westus.logic.azure.com:443/workflows/abc/triggers/manual/paths/invoke",
         WebhookKind.TEAMS),
        ("https://default1.environment.api.powerplatform.com/powerautomate/automations/x",
         WebhookKind.TEAMS),
        ("https://contoso.webhook.office.com/webhookb2/abc", WebhookKind.TEAMS_CONNECTOR),
        ("https://discord.com/api/webhooks/123/abc", WebhookKind.DISCORD),
        ("https://discordapp.com/api/webhooks/123/abc", WebhookKind.DISCORD),
        ("https://discord.com/channels/123", WebhookKind.GENERIC),  # not a webhook path
        ("https://chat.googleapis.com/v1/spaces/AAA/messages?key=k", WebhookKind.GOOGLE_CHAT),
        ("https://ntfy.sh/data-alerts", WebhookKind.GENERIC),
        ("https://hooks.slack.com.evil.example/services/x", WebhookKind.GENERIC),
    ],
)  # fmt: skip
def test_the_service_is_read_from_the_url(url: str, kind: WebhookKind) -> None:
    assert webhook_kind(url) is kind


def test_each_service_gets_its_own_message() -> None:
    assert webhook_payload(WebhookKind.SLACK, MESSAGE) == {
        "text": "*Lumida: 2 new problems in shop (2 high)*\n• [high] a\n• [high] b"
    }
    teams = webhook_payload(WebhookKind.TEAMS, MESSAGE)
    card = teams["attachments"][0]
    assert card["contentType"] == "application/vnd.microsoft.card.adaptive"
    texts = [block["text"] for block in card["content"]["body"]]
    assert texts == ["Lumida: 2 new problems in shop (2 high)", "- [high] a", "- [high] b"]
    assert webhook_payload(WebhookKind.TEAMS_CONNECTOR, MESSAGE)["text"].startswith("**Lumida")
    discord = webhook_payload(WebhookKind.DISCORD, MESSAGE)
    assert discord["allowed_mentions"] == {"parse": []}  # a title can't ping @everyone
    assert discord["content"].splitlines()[1] == "- [high] a"
    generic = webhook_payload(WebhookKind.GENERIC, MESSAGE)
    assert generic == {"title": MESSAGE.title, "lines": MESSAGE.lines, "text": MESSAGE.as_text()}


def test_discord_messages_fit_its_limit() -> None:
    long = AlertMessage("t", [f"[high] problem number {i}" for i in range(500)])
    content = webhook_payload(WebhookKind.DISCORD, long)["content"]
    assert len(content) == DISCORD_MAX_CHARS
    assert content.endswith("…")


def test_https_only() -> None:
    with pytest.raises(ValueError, match="https"):
        WebhookNotifier("http://hooks.example/insecure")


def test_send_posts_json(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: dict[str, Any] = {}

    class _Reply:
        def __enter__(self) -> "_Reply":
            return self

        def __exit__(self, *args: object) -> None:
            return None

    def fake_urlopen(request: Any, timeout: float) -> _Reply:
        sent.update(url=request.full_url, body=json.loads(request.data), timeout=timeout)
        return _Reply()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    WebhookNotifier("https://discord.com/api/webhooks/1/x").send(MESSAGE)
    assert sent["url"] == "https://discord.com/api/webhooks/1/x"
    assert "content" in sent["body"]
    assert sent["timeout"] == 10


def test_a_source_without_a_webhook_uses_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    source = DataSource(name="shop", kind=SourceKind.POSTGRES)
    assert isinstance(notifier_for(source), ConsoleNotifier)
    assert alert_destination(source) == "the console"

    # The setting documented in .env.example is honoured (it used to be ignored).
    monkeypatch.setenv("LUMIDA_ALERT_WEBHOOK_URL", "https://hooks.slack.com/services/x")
    get_settings.cache_clear()
    notifier = notifier_for(source)
    assert isinstance(notifier, WebhookNotifier)
    assert notifier.kind is WebhookKind.SLACK
    assert "default webhook" in alert_destination(source)

    # The older name works too.
    monkeypatch.delenv("LUMIDA_ALERT_WEBHOOK_URL")
    monkeypatch.setenv("LUMIDA_SLACK_WEBHOOK_URL", "https://discord.com/api/webhooks/1/x")
    get_settings.cache_clear()
    older = notifier_for(source)
    assert isinstance(older, WebhookNotifier)
    assert older.kind is WebhookKind.DISCORD

    # A source's own webhook wins over the default.
    monkeypatch.setenv("TEAM_HOOK", "https://contoso.webhook.office.com/webhookb2/abc")
    source.alert_webhook_ref = "TEAM_HOOK"
    own = notifier_for(source)
    assert isinstance(own, WebhookNotifier)
    assert own.kind is WebhookKind.TEAMS_CONNECTOR
    assert alert_destination(source) == "the webhook in TEAM_HOOK"

    # Offline mode sends nothing, whatever is configured.
    monkeypatch.setenv("LUMIDA_OFFLINE", "true")
    get_settings.cache_clear()
    assert isinstance(notifier_for(source), ConsoleNotifier)
    assert "offline" in alert_destination(source)


def test_only_webhook_settings_are_offered(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    env = tmp_path / "offered.env"
    env.write_text(
        "SHOP_DB_URL=postgresql+psycopg://u:p@db/shop\n"
        "DATA_SLACK=https://hooks.slack.com/services/x\n"
        "TEAMS_CHANNEL=https://prod-1.westus.logic.azure.com/workflows/x\n"
        "PAGER_ALERTS=https://events.example.com/v2/enqueue\n"
        "PIP_INDEX_URL=https://pypi.example.com/simple\n"
        "LUMIDA_LLM_BASE_URL=https://api.example.com/v1\n"
        "LUMIDA_ALERT_WEBHOOK_URL=https://hooks.slack.com/services/default\n"
        "INSECURE_HOOK=http://hooks.example/x\n",
        encoding="utf-8",
    )
    assert available_webhooks(env_file=env) == {
        "DATA_SLACK": "slack",
        "PAGER_ALERTS": "webhook",
        "TEAMS_CHANNEL": "teams",
    }

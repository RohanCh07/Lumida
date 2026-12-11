"""Where alerts go: a chat webhook, or the console. Uses only the standard library (no new
dependency).

One kind of setting covers every channel: the *name* of a ``.env`` entry holding a webhook
URL (per source), or ``LUMIDA_ALERT_WEBHOOK_URL`` for every source that names none. The
URL itself says which service it is, so the message is shaped for it:

- **Slack**: incoming webhooks (``hooks.slack.com``)
- **Microsoft Teams**: a Workflows webhook ("Post to a channel when a webhook request is
  received", ``*.logic.azure.com`` / ``*.powerplatform.com``) or an old connector
  (``*.webhook.office.com``)
- **Discord**: channel webhooks (``discord.com/api/webhooks/...``)
- **Google Chat**: space webhooks (``chat.googleapis.com``)
- **anything else**: a plain JSON POST (``{"title", "lines", "text"}``) for ntfy, n8n,
  Zapier, an incident tool's generic webhook, an internal endpoint, ...

Only https URLs are accepted, and in offline mode (``LUMIDA_OFFLINE``) nothing is sent.
"""

import json
import os
import urllib.request
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

from dotenv import dotenv_values
from pydantic import ValidationError

from lumida.config import get_settings, is_offline
from lumida.graph.models import DataSource
from lumida.ingestion.connections import DEFAULT_ENV_FILE, resolve_connection_url

WEBHOOK_TIMEOUT_SECONDS = 10
SLACK_TIMEOUT_SECONDS = WEBHOOK_TIMEOUT_SECONDS  # older name
DISCORD_MAX_CHARS = 2000  # Discord refuses longer messages
# Read when a source names no webhook of its own (the older name second).
DEFAULT_WEBHOOK_SETTINGS = ("LUMIDA_ALERT_WEBHOOK_URL", "LUMIDA_SLACK_WEBHOOK_URL")


@dataclass(frozen=True)
class AlertMessage:
    title: str
    lines: list[str] = field(default_factory=list)

    def as_text(self) -> str:
        return "\n".join([self.title, *self.lines])


class Notifier(Protocol):
    def send(self, message: AlertMessage) -> None: ...


class ConsoleNotifier:
    """Prints alerts; used when no webhook is set up (and in the lab)."""

    def send(self, message: AlertMessage) -> None:
        print(message.as_text())


class WebhookKind(StrEnum):
    SLACK = "slack"
    TEAMS = "teams"  # Teams Workflows (Power Automate): an Adaptive Card
    TEAMS_CONNECTOR = "teams-connector"  # the older Office 365 connector: {"text": ...}
    DISCORD = "discord"
    GOOGLE_CHAT = "google-chat"
    GENERIC = "webhook"


DISCORD_HOSTS = frozenset({"discord.com", "discordapp.com", "ptb.discord.com",
                           "canary.discord.com"})  # fmt: skip


def webhook_kind(url: str) -> WebhookKind:
    """Which service a webhook URL belongs to, from its host (and path for Discord)."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host == "hooks.slack.com":
        return WebhookKind.SLACK
    if host.endswith((".logic.azure.com", ".powerplatform.com", ".powerautomate.com")):
        return WebhookKind.TEAMS
    if host.endswith(".webhook.office.com") or host == "outlook.office.com":
        return WebhookKind.TEAMS_CONNECTOR
    if host in DISCORD_HOSTS and parts.path.startswith("/api/webhooks/"):
        return WebhookKind.DISCORD
    if host == "chat.googleapis.com":
        return WebhookKind.GOOGLE_CHAT
    return WebhookKind.GENERIC


def slack_text(message: AlertMessage) -> str:
    """Slack mrkdwn: bold title, one bullet per line."""
    return "\n".join([f"*{message.title}*", *(f"• {line}" for line in message.lines)])


def markdown_text(message: AlertMessage) -> str:
    """Standard Markdown (Teams connectors, Discord): bold title, one bullet per line."""
    return "\n".join([f"**{message.title}**", *(f"- {line}" for line in message.lines)])


def _teams_card(message: AlertMessage) -> dict[str, Any]:
    body: list[dict[str, Any]] = [
        {"type": "TextBlock", "text": message.title, "weight": "Bolder", "size": "Medium",
         "wrap": True},
        *({"type": "TextBlock", "text": f"- {line}", "wrap": True, "spacing": "Small"}
          for line in message.lines),
    ]  # fmt: skip
    card = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": body,
    }
    return {
        "type": "message",
        "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive",
                         "content": card}],
    }  # fmt: skip


def webhook_payload(kind: WebhookKind, message: AlertMessage) -> dict[str, Any]:
    """The JSON body each service expects."""
    if kind is WebhookKind.SLACK:
        return {"text": slack_text(message)}
    if kind is WebhookKind.TEAMS:
        return _teams_card(message)
    if kind is WebhookKind.TEAMS_CONNECTOR:
        return {"text": markdown_text(message)}
    if kind is WebhookKind.DISCORD:
        text = markdown_text(message)
        if len(text) > DISCORD_MAX_CHARS:
            text = text[: DISCORD_MAX_CHARS - 1] + "…"
        # A finding's title must never ping @everyone or a role.
        return {"content": text, "allowed_mentions": {"parse": []}}
    if kind is WebhookKind.GOOGLE_CHAT:
        return {"text": slack_text(message)}  # Google Chat uses the same *bold* syntax
    return {"title": message.title, "lines": list(message.lines), "text": message.as_text()}


class WebhookNotifier:
    """Posts each alert to one webhook, shaped for the service the URL belongs to."""

    def __init__(self, webhook_url: str, kind: WebhookKind | None = None) -> None:
        if not webhook_url.startswith("https://"):
            raise ValueError("the alert webhook URL must start with https://")
        self._url = webhook_url
        self.kind = kind or webhook_kind(webhook_url)

    def send(self, message: AlertMessage) -> None:
        request = urllib.request.Request(  # noqa: S310 - https enforced in __init__
            self._url,
            data=json.dumps(webhook_payload(self.kind, message)).encode(),
            headers={"Content-Type": "application/json", "User-Agent": "lumida-alerts"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=WEBHOOK_TIMEOUT_SECONDS):  # noqa: S310
            pass


class SlackNotifier(WebhookNotifier):
    """A Slack incoming webhook (kept for callers that name Slack explicitly)."""

    def __init__(self, webhook_url: str) -> None:
        super().__init__(webhook_url, WebhookKind.SLACK)


def default_webhook_url() -> str | None:
    """``LUMIDA_ALERT_WEBHOOK_URL`` (or the older ``LUMIDA_SLACK_WEBHOOK_URL``): where the
    alerts of a source without a webhook of its own go."""
    try:
        settings = get_settings()
    except ValidationError:  # e.g. a command run without a metadata store configured
        for name in DEFAULT_WEBHOOK_SETTINGS:
            if value := os.environ.get(name, "").strip():
                return value
        return None
    for secret in (settings.alert_webhook_url, settings.slack_webhook_url):
        if secret is not None and (value := secret.get_secret_value().strip()):
            return value
    return None


def alert_destination(source: DataSource) -> str:
    """Where this source's alerts go, in words (never the URL: it is a secret)."""
    if is_offline():
        return "the console (offline mode)"
    if source.alert_webhook_ref:
        return f"the webhook in {source.alert_webhook_ref}"
    if default_webhook_url():
        return "the default webhook (LUMIDA_ALERT_WEBHOOK_URL)"
    return "the console"


def notifier_for(source: DataSource) -> Notifier:
    """The source's own webhook if it names one, else the default webhook, else the
    console. In offline mode (``LUMIDA_OFFLINE``) always the console: nothing leaves the
    network."""
    if is_offline():
        return ConsoleNotifier()
    if source.alert_webhook_ref:
        return WebhookNotifier(resolve_connection_url(source.alert_webhook_ref))
    if url := default_webhook_url():
        return WebhookNotifier(url)
    return ConsoleNotifier()


def sample_alert(source: DataSource) -> AlertMessage:
    """What "send a test alert" sends."""
    return AlertMessage(
        title=f"Lumida: test alert for {source.name}",
        lines=["If you can read this, this database's alerts reach this channel."],
    )


def available_webhooks(*, env_file: Path = DEFAULT_ENV_FILE) -> dict[str, str]:
    """Settings that hold an https webhook URL, by name, with the service it belongs to:
    what an admin can pick from in the web app. Only names and kinds leave this function,
    never a URL. Database URLs aren't https, so they never show up here."""
    from_file = dotenv_values(env_file) if env_file.exists() else {}
    found: dict[str, str] = {}
    for name, value in [*from_file.items(), *os.environ.items()]:
        if name in DEFAULT_WEBHOOK_SETTINGS or not value or not value.startswith("https://"):
            continue
        if name.startswith(("LUMIDA_", "AIDE_")):
            continue  # Lumida's own settings (e.g. an AI service's address)
        kind = webhook_kind(value)
        # Any https address could be a generic webhook; offer one only when its name says
        # so, so unrelated settings (a package index, a proxy) stay out of the list.
        if kind is WebhookKind.GENERIC and not any(
            word in name.upper() for word in ("HOOK", "ALERT", "NOTIF")
        ):
            continue
        found[name] = kind.value
    return dict(sorted(found.items()))

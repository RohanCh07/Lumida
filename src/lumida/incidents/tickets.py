"""Open a ticket for an incident in the team's own tracker: GitHub Issues or Jira.

Off by default (``LUMIDA_TICKETS=none``). When a person asks for a ticket, this is the
third place in Lumida that may open an outbound connection (after alerts and the AI
provider), only to the tracker the customer configured, and never in offline mode.

What the ticket says: the incident's title, severity, database, its problems' titles and
tables, and what changed just before. The same names and numbers an alert carries; no
row values.
"""

import base64
import json
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any
from urllib.parse import quote, urlsplit

from sqlalchemy.orm import Session

from lumida.alerting.router import SEVERITY_RANK
from lumida.changes.timeline import changes_for
from lumida.config import Settings, is_offline
from lumida.graph.models import ACTIVE_FINDING_STATUSES, Asset, DataSource, Incident
from lumida.incidents.grouping import _note, incident_findings

TICKET_TIMEOUT_SECONDS = 15
MAX_PROBLEMS_LISTED = 25
MAX_CHANGES_LISTED = 8


class TicketError(RuntimeError):
    """The tracker isn't set up, or refused / couldn't be reached."""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A token must only ever go to the address the customer configured."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER: Any = urllib.request.build_opener(_NoRedirects)  # tests replace it with a fake


def ticket_service(settings: Settings) -> str | None:
    """ "github" or "jira" when tickets can be opened, else None."""
    if settings.tickets == "none" or is_offline():
        return None
    return settings.tickets


def ticket_text(session: Session, incident: Incident, public_url: str | None) -> tuple[str, str]:
    """The ticket's title and body (Markdown, also readable as plain text in Jira)."""
    source = session.get_one(DataSource, incident.data_source_id)
    findings = incident_findings(session, incident)
    active = [f for f in findings if f.status in ACTIVE_FINDING_STATUSES] or findings
    active.sort(key=lambda f: (SEVERITY_RANK[f.severity], f.title))
    lines = [
        f"Lumida found {len(active)} related problem{'s' if len(active) != 1 else ''} "
        f"in the database `{source.name}` (severity: {incident.severity.value}).",
        "",
        "Problems:",
    ]
    for f in active[:MAX_PROBLEMS_LISTED]:
        where = ""
        if f.asset_key is not None:
            asset = session.get_one(Asset, f.asset_key)
            where = f" (`{asset.schema_name}.{asset.name}`)"
        lines.append(f"- [{f.severity.value}] {f.title}{where}")
    if len(active) > MAX_PROBLEMS_LISTED:
        lines.append(f"- ... and {len(active) - MAX_PROBLEMS_LISTED} more")
    changes = changes_for(session, active)
    if changes and changes.changes:
        lines += ["", "What changed just before:"]
        for c in changes.changes[:MAX_CHANGES_LISTED]:
            lines.append(f"- {c.at:%Y-%m-%d %H:%M} UTC: {c.title}")
    if public_url:
        lines += ["", f"Open in Lumida: {public_url.rstrip('/')}/#/i/{incident.number}"]
    lines += ["", "Sent by Lumida. Only names and numbers; no row values leave your database."]
    return f"[Lumida] {incident.title}"[:250], "\n".join(lines)


def open_ticket(
    session: Session, incident: Incident, settings: Settings, *, by: str, now: datetime
) -> str:
    """Open the ticket, remember its key and address on the incident, return the address."""
    service = ticket_service(settings)
    if service is None:
        reason = "offline mode is on" if is_offline() else "LUMIDA_TICKETS is not set"
        raise TicketError(f"tickets are off ({reason}); see .env.example")
    if incident.ticket_url:
        raise TicketError(f"incident {incident.number} already has a ticket: {incident.ticket_url}")
    title, body = ticket_text(session, incident, settings.public_url)
    if service == "github":
        key, url = _github(settings, title, body)
    else:
        key, url = _jira(settings, title, body)
    incident.ticket_key, incident.ticket_url = key, url
    _note(incident, now, by, "ticket", f"{key} {url}")
    session.flush()
    return url


def _https(url: str, setting: str) -> str:
    if urlsplit(url).scheme != "https":
        raise TicketError(f"{setting} must start with https://")
    return url.rstrip("/")


def _send(request: urllib.request.Request, service: str) -> dict[str, Any]:
    try:
        with _OPENER.open(request, timeout=TICKET_TIMEOUT_SECONDS) as response:
            reply = json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raise TicketError(
            f"{service} refused the ticket (HTTP {exc.code}: {_detail(exc)})"
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TicketError(f"{service} could not be reached: {exc}") from exc
    if not isinstance(reply, dict):
        raise TicketError(f"{service} gave an answer Lumida doesn't understand")
    return reply


def _detail(exc: urllib.error.HTTPError) -> str:
    try:
        body = json.loads(exc.read())
    except (ValueError, OSError):
        return str(exc.reason)
    if isinstance(body, dict):
        message = body.get("message") or body.get("errorMessages") or body.get("errors")
        return str(message)[:300]
    return str(exc.reason)


def _secret(value: Any, setting: str) -> str:
    text = value.get_secret_value().strip() if value is not None else ""
    if not text:
        raise TicketError(f"{setting} is not set")
    return str(text)


def _github(settings: Settings, title: str, body: str) -> tuple[str, str]:
    repo = (settings.github_repo or "").strip().strip("/")
    if repo.count("/") != 1:
        raise TicketError("LUMIDA_GITHUB_REPO must be owner/name, e.g. acme/data-platform")
    token = _secret(settings.github_token, "LUMIDA_GITHUB_TOKEN")
    api = _https(settings.github_api_url, "LUMIDA_GITHUB_API_URL")
    owner, name = repo.split("/")
    request = urllib.request.Request(  # noqa: S310 - https enforced above
        f"{api}/repos/{quote(owner)}/{quote(name)}/issues",
        data=json.dumps({"title": title, "body": body, "labels": ["lumida"]}).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": "lumida",
        },
        method="POST",
    )
    reply = _send(request, "GitHub")
    if "html_url" not in reply or "number" not in reply:
        raise TicketError("GitHub didn't say which issue it created")
    return f"{repo}#{reply['number']}", str(reply["html_url"])


def _jira(settings: Settings, title: str, body: str) -> tuple[str, str]:
    base = _https(settings.jira_url or "", "LUMIDA_JIRA_URL")
    project = (settings.jira_project or "").strip()
    if not project:
        raise TicketError("LUMIDA_JIRA_PROJECT is not set (the project key, e.g. DATA)")
    token = _secret(settings.jira_api_token, "LUMIDA_JIRA_API_TOKEN")
    if settings.jira_email:  # Jira Cloud: email + API token
        pair = f"{settings.jira_email.strip()}:{token}".encode()
        auth = f"Basic {base64.b64encode(pair).decode()}"
    else:  # Jira Server / Data Center: a personal access token
        auth = f"Bearer {token}"
    fields = {
        "project": {"key": project},
        "summary": title,
        "description": body,
        "issuetype": {"name": settings.jira_issue_type},
        "labels": ["lumida"],
    }
    request = urllib.request.Request(  # noqa: S310 - https enforced above
        f"{base}/rest/api/2/issue",
        data=json.dumps({"fields": fields}).encode(),
        headers={
            "Authorization": auth,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "lumida",
        },
        method="POST",
    )
    reply = _send(request, "Jira")
    if "key" not in reply:
        raise TicketError("Jira didn't say which issue it created")
    return str(reply["key"]), f"{base}/browse/{reply['key']}"

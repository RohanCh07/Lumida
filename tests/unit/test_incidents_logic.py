"""0.5 without a database: grouping problems by table and link, tickets to GitHub and Jira
(a fake tracker, no real calls), and the audit report's rendering (names escaped)."""

import base64
import io
import json
import urllib.error
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from lumida.audit.render import to_html, to_markdown
from lumida.audit.report import AuditReport, Link, PersonalData, Problem, TableScore
from lumida.config import Settings
from lumida.graph.models import Finding, Severity
from lumida.incidents import grouping, tickets
from lumida.incidents.grouping import DATABASE_WIDE, _groups
from lumida.incidents.tickets import TicketError, _github, _jira, ticket_service

T0 = datetime(2026, 12, 1, 3, tzinfo=UTC)
ORDERS, CUSTOMERS, PRODUCTS, AUDIT_LOG = (uuid.UUID(int=n) for n in (10, 20, 30, 40))


def _finding(table: uuid.UUID | None, minutes: int = 0) -> Finding:
    return Finding(id=uuid.uuid4(), asset_key=table, severity=Severity.HIGH,
                   first_detected_at=T0 + timedelta(minutes=minutes))  # fmt: skip


class FakeLinks:
    """orders <-> customers are linked; products and the audit log stand alone."""

    def of(self, table: uuid.UUID) -> set[uuid.UUID]:
        return {ORDERS: {CUSTOMERS}, CUSTOMERS: {ORDERS}}.get(table, set())


def test_problems_on_linked_tables_group_together() -> None:
    orders_1, orders_2 = _finding(ORDERS, 0), _finding(ORDERS, 1)
    customers = _finding(CUSTOMERS, 2)
    products = _finding(PRODUCTS, 3)
    database = _finding(None, 4)
    groups = _groups([products, orders_1, customers, database, orders_2], FakeLinks())  # type: ignore[arg-type]

    as_sets = [(tables, {f.id for f in members}) for tables, members in groups]
    assert ({ORDERS, CUSTOMERS}, {orders_1.id, orders_2.id, customers.id}) in as_sets
    assert ({PRODUCTS}, {products.id}) in as_sets
    assert ({DATABASE_WIDE}, {database.id}) in as_sets
    assert len(groups) == 3
    # Oldest problem first, so incident numbers follow the order problems appeared.
    assert groups[0][1][0] is orders_1


def test_grouping_summary_reads_well() -> None:
    result = grouping.GroupingResult()
    assert result.summary() == "no change to incidents"
    result.joined, result.resolved = 2, 1
    assert result.summary() == "0 new incidents, 2 problems joined open ones, 1 resolved"


# --- tickets ---------------------------------------------------------------------------------


def _settings(**values: Any) -> Settings:
    base = {"database_url": "postgresql://x", "offline": False, "tickets": "none",
            "github_token": None, "jira_api_token": None, "jira_email": None}  # fmt: skip
    return Settings.model_validate({**base, **values})


class FakeTracker:
    def __init__(self, reply: dict[str, Any] | None = None, status: int = 201) -> None:
        self.reply = reply or {}
        self.status = status
        self.sent: dict[str, Any] = {}

    def open(self, request: Any, timeout: float) -> Any:
        self.sent = {"url": request.full_url, "headers": dict(request.header_items()),
                     "body": json.loads(request.data), "method": request.get_method()}  # fmt: skip
        if self.status >= 400:
            body = io.BytesIO(json.dumps({"message": "Bad credentials"}).encode())
            raise urllib.error.HTTPError(request.full_url, self.status, "no", None, body)  # type: ignore[arg-type]
        return io.BytesIO(json.dumps(self.reply).encode())


def test_tickets_are_off_unless_set_and_never_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    assert ticket_service(_settings()) is None
    assert ticket_service(_settings(tickets="github")) == "github"
    monkeypatch.setattr(tickets, "is_offline", lambda: True)
    assert ticket_service(_settings(tickets="github")) is None


def test_a_github_issue(monkeypatch: pytest.MonkeyPatch) -> None:
    tracker = FakeTracker({"number": 45, "html_url": "https://github.com/acme/data/issues/45"})
    monkeypatch.setattr(tickets, "_OPENER", tracker)
    settings = _settings(tickets="github", github_repo="acme/data", github_token="ghp_secret")

    key, url = _github(settings, "[Lumida] 3 problems around shop.orders", "body")

    assert (key, url) == ("acme/data#45", "https://github.com/acme/data/issues/45")
    assert tracker.sent["url"] == "https://api.github.com/repos/acme/data/issues"
    assert tracker.sent["headers"]["Authorization"] == "Bearer ghp_secret"
    assert tracker.sent["body"] == {"title": "[Lumida] 3 problems around shop.orders",
                                    "body": "body", "labels": ["lumida"]}  # fmt: skip


def test_github_settings_and_refusals_are_explained(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(TicketError, match="owner/name"):
        _github(_settings(github_repo="acme", github_token="t"), "t", "b")
    with pytest.raises(TicketError, match="LUMIDA_GITHUB_TOKEN"):
        _github(_settings(github_repo="acme/data"), "t", "b")
    with pytest.raises(TicketError, match="https"):
        _github(_settings(github_repo="acme/data", github_token="t",
                          github_api_url="http://ghe.local/api/v3"), "t", "b")  # fmt: skip
    monkeypatch.setattr(tickets, "_OPENER", FakeTracker(status=401))
    with pytest.raises(TicketError, match="HTTP 401: Bad credentials"):
        _github(_settings(github_repo="acme/data", github_token="t"), "t", "b")


def test_a_jira_issue_on_cloud_and_on_server(monkeypatch: pytest.MonkeyPatch) -> None:
    tracker = FakeTracker({"key": "DATA-12"})
    monkeypatch.setattr(tickets, "_OPENER", tracker)
    cloud = _settings(tickets="jira", jira_url="https://acme.atlassian.net/", jira_project="DATA",
                      jira_email="ops@acme.example", jira_api_token="tok")  # fmt: skip

    key, url = _jira(cloud, "[Lumida] title", "body")

    assert (key, url) == ("DATA-12", "https://acme.atlassian.net/browse/DATA-12")
    assert tracker.sent["url"] == "https://acme.atlassian.net/rest/api/2/issue"
    expected = base64.b64encode(b"ops@acme.example:tok").decode()
    assert tracker.sent["headers"]["Authorization"] == f"Basic {expected}"
    fields = tracker.sent["body"]["fields"]
    assert fields["project"] == {"key": "DATA"}
    assert fields["issuetype"] == {"name": "Bug"}

    server = _settings(jira_url="https://jira.acme.internal", jira_project="DATA",
                       jira_api_token="pat")  # fmt: skip
    _jira(server, "t", "b")
    assert tracker.sent["headers"]["Authorization"] == "Bearer pat"
    with pytest.raises(TicketError, match="LUMIDA_JIRA_PROJECT"):
        _jira(_settings(jira_url="https://x.example", jira_api_token="t"), "t", "b")


def test_a_tracker_that_cannot_be_reached(monkeypatch: pytest.MonkeyPatch) -> None:
    def unreachable(request: Any, timeout: float) -> Any:
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(tickets, "_OPENER", SimpleNamespace(open=unreachable))
    with pytest.raises(TicketError, match="could not be reached"):
        _github(_settings(github_repo="acme/data", github_token="t"), "t", "b")


# --- the audit report ------------------------------------------------------------------------


def _report() -> AuditReport:
    evil = "<script>alert(1)</script>"
    return AuditReport(
        source="shop", kind="postgres", generated_at=T0, last_run_at=T0,
        last_run_status="succeeded",
        runs=4, first_run_at=T0 - timedelta(days=3), tables=12, views=1, columns=90,
        schemas=["legacy", "shop"], health=71.5, previous_health=80.0,
        schema_health={"shop": 64.0, "legacy": 82.0},
        worst_tables=[TableScore(f"shop.{evil}", 40.0, 3)],
        by_severity={"high": 2, "medium": 1}, by_category={"Structure": 3}, problems_total=3,
        problems=[Problem("high", "Structure", f"Column {evil} was removed", "desc | with pipe",
                          f"shop.{evil}", T0, "open")],
        declared_links=4, found_links_total=1,
        found_links=[Link("shop.orders(cust_no)", "shop.customers(id)", "found", "proposed", 0.93)],
        no_primary_key=["legacy.INV_LINE_TAX"], no_primary_key_total=1,
        personal_data=[PersonalData("shop.customers.email", {"email": 0.99})],
        personal_data_unexpected=1,
    )  # fmt: skip


def test_takeaways_lead_with_what_matters() -> None:
    takeaways = _report().takeaways
    assert takeaways[0] == "Overall health is 72 out of 100 (-8.5 since the run before)."
    assert "2 problems rated high or critical" in takeaways[1]
    assert "1 link between tables" in takeaways[2]
    assert "1 table has no unique ID (primary key)" in " ".join(takeaways)
    assert AuditReport("x", "postgres", T0).takeaways == [
        "No problems found in the data Lumida has measured so far."
    ]


def test_html_report_escapes_names_and_loads_nothing() -> None:
    page = to_html(_report())
    assert "<script>" not in page
    assert "&lt;script&gt;" in page
    assert "src=" not in page  # self-contained: loads nothing
    assert "<link" not in page
    assert "93%" in page  # a found link's confidence
    assert "email (99%)" in page


def test_markdown_report_keeps_tables_intact() -> None:
    md = to_markdown(_report())
    assert "desc | with pipe" not in md  # descriptions stay out of the Markdown table
    row = next(line for line in md.splitlines() if "was removed" in line)
    assert row.count("|") - row.count("\\|") == 5


# --- who can read personal data (0.6) --------------------------------------------------------


def test_who_can_read_follows_roles_owner_public_and_column_grants() -> None:
    from lumida.ingestion.base import GrantReading, RoleInfo, TableGrants
    from lumida.semantic.access import who_can_read

    reading = GrantReading(
        roles=[
            RoleInfo("root", can_login=True, superuser=True),
            RoleInfo("owner", can_login=True, superuser=False),
            RoleInfo("team", can_login=False, superuser=False, member_of=("readers",)),
            RoleInfo("readers", can_login=False, superuser=False),
            RoleInfo("ana", can_login=True, superuser=False, member_of=("team",)),
            RoleInfo("app", can_login=True, superuser=False),
            RoleInfo("bob", can_login=True, superuser=False),
        ],
        tables=[],
    )
    grants = TableGrants("s.t", owner="owner", readers=("readers",),
                         column_readers={"email": ("app",)})  # fmt: skip
    how = {r.name: r.via for r in who_can_read(reading, grants, "email")}
    assert how == {"root": "superuser", "owner": "owner", "ana": "through role readers",
                   "app": "granted on this column"}  # fmt: skip
    assert "app" not in {r.name for r in who_can_read(reading, grants, "city")}
    public = TableGrants("s.t", owner="owner", readers=("PUBLIC",))
    assert {r.name: r.via for r in who_can_read(reading, public, "x")}["bob"] == (
        "everyone (PUBLIC)"
    )

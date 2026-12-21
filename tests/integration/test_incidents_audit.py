"""0.5 against real Postgres: the lab's "quick" plan run night by night through the whole
pipeline, then what the new features make of it: incidents grouped from related problems,
"what changed just before" a problem, recorded deploys, the audit report, and all of it
through the API as a reviewer."""

import json
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from lumida.accounts.store import create_user
from lumida.alerting.notifier import AlertMessage
from lumida.alerting.router import SEVERITY_RANK
from lumida.api.app import create_app
from lumida.audit.render import to_html, to_markdown
from lumida.audit.report import build_audit
from lumida.changes.store import ChangeError, record_change
from lumida.changes.timeline import changes_before, recent_changes
from lumida.db import create_db_engine
from lumida.discovery.catalog import load_catalog
from lumida.discovery.map import (
    TableNotFoundError,
    column_history,
    database_map,
    find_table,
    to_mermaid,
)
from lumida.discovery.store import current_relationships
from lumida.graph.models import (
    ACTIVE_FINDING_STATUSES,
    DataSource,
    Finding,
    FindingStatus,
    Incident,
    IncidentStatus,
    RelationshipStatus,
    Role,
    Severity,
    SourceKind,
    utcnow,
)
from lumida.incidents.grouping import group_findings
from lumida.incidents.store import IncidentError, assign, reopen, resolve
from lumida.ingestion.postgres import PostgresAdapter
from lumida.ingestion.settings import ScanSettings
from lumida.ingestion.sources import add_source, get_source, remove_source
from lumida.lab.runner import lab_scan_time, run_plan
from lumida.pipeline import run_pipeline
from lumida.service.migrate import upgrade_to_head

PASSWORD = "a long test password"
REVIEWER = "rita@shop.example"
MEDIUM_OR_WORSE = {Severity.MEDIUM, Severity.HIGH, Severity.CRITICAL}


class Inbox:
    def __init__(self) -> None:
        self.messages: list[AlertMessage] = []

    def send(self, message: AlertMessage) -> None:
        self.messages.append(message)


@pytest.fixture(scope="module")
def store(make_database: Callable[[], str]) -> Iterator[Engine]:
    """A store with the lab registered as ``shop``, run every simulated night of the quick
    plan (3 clean days, the problems planted, 1 more day)."""
    store_url, lab_url = make_database(), make_database()
    upgrade_to_head(store_url)
    engine = create_db_engine(store_url)
    lab = create_db_engine(lab_url)
    with Session(engine) as session:
        source = add_source(session, name="shop", kind=SourceKind.POSTGRES,
                            connection_ref="SHOP_DB_URL",
                            settings={"exclude_schemas": ["aide_lab"]})  # fmt: skip
        create_user(session, tenant_id=source.tenant_id, email=REVIEWER, name="Rita",
                    role=Role.REVIEWER, password=PASSWORD, by="test")  # fmt: skip
        session.commit()

        def factory(_s: DataSource) -> Any:
            return PostgresAdapter(lab_url, ScanSettings(exclude_schemas=("aide_lab",)))

        def nightly(day: date) -> None:
            result = run_pipeline(session, source, observed_at=lab_scan_time(day),
                                  notifier=Inbox(), adapter_factory=factory)  # fmt: skip
            assert result.ok, result.summary()

        run_plan(lab, "quick", seed=11, size="tiny", on_day_end=nightly)
        session.commit()
    lab.dispose()
    yield engine
    engine.dispose()


@pytest.fixture
def db(store: Engine) -> Iterator[Session]:
    """A session on the shared store whose changes are thrown away afterwards."""
    with store.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()
            transaction.rollback()


def _active(session: Session) -> list[Finding]:
    return list(session.scalars(select(Finding).where(Finding.status.in_(ACTIVE_FINDING_STATUSES))))


def _finding(session: Session, check: str, text: str) -> Finding:
    return next(f for f in _active(session) if f.check_name == check and text in f.title)


# --- incidents -------------------------------------------------------------------------------


def test_related_problems_become_one_incident_each(db: Session) -> None:
    active = _active(db)
    grouped = [f for f in active if f.severity in MEDIUM_OR_WORSE]
    assert grouped
    assert all(f.incident_id is not None for f in grouped)
    # Low ones (unindexed columns, ...) stay on their own.
    assert all(f.incident_id is None for f in active if f.severity not in MEDIUM_OR_WORSE)

    incidents = db.scalars(select(Incident)).all()
    numbers = sorted(i.number for i in incidents)
    assert numbers == list(range(1, len(numbers) + 1))  # 1, 2, 3, ... per tenant
    assert len(incidents) < len(grouped)  # grouping did something
    # One table's problems are in one incident.
    by_table: dict[Any, set[Any]] = {}
    for f in grouped:
        if f.asset_key is not None:
            by_table.setdefault(f.asset_key, set()).add(f.incident_id)
    assert all(len(ids) == 1 for ids in by_table.values()), by_table
    for i in incidents:
        members = [f for f in grouped if f.incident_id == i.id]
        if members:
            worst = min(members, key=lambda f: SEVERITY_RANK[f.severity])
            assert i.severity == worst.severity
        assert i.history[0]["action"] == "opened"
        assert i.created_by == "lumida"


def test_grouping_again_changes_nothing(db: Session) -> None:
    source = get_source(db, "shop")
    before = {(i.number, i.title) for i in db.scalars(select(Incident))}
    result = group_findings(db, source, utcnow())
    assert (result.created, result.joined) == ([], 0)
    assert {(i.number, i.title) for i in db.scalars(select(Incident))} == before


def test_incident_resolves_when_its_problems_do_and_reopens(db: Session) -> None:
    removed = _finding(db, "column_removed", "weight_grams")
    incident = db.get_one(Incident, removed.incident_id)
    now = utcnow()
    assign(db, incident, "Owner@Shop.Example", by=REVIEWER, now=now)
    assert incident.owner == "owner@shop.example"
    with pytest.raises(IncidentError):
        assign(db, incident, "not an email", by=REVIEWER, now=now)

    resolved = resolve(db, incident, by=REVIEWER, now=now, note="rolled back")
    assert resolved >= 1
    assert removed.status is FindingStatus.RESOLVED
    assert incident.status is IncidentStatus.RESOLVED
    with pytest.raises(IncidentError):
        resolve(db, incident, by=REVIEWER, now=now)

    reopened = reopen(db, incident, by=REVIEWER, now=now)
    assert reopened == resolved
    assert db.get_one(Finding, removed.id).status is FindingStatus.OPEN
    assert db.get_one(Incident, incident.id).status is IncidentStatus.OPEN
    assert [h["action"] for h in incident.history][-3:] == ["assigned", "resolved", "reopened"]


# --- what changed just before ------------------------------------------------------------------


def test_a_retyped_column_is_named_as_the_change_before_its_problem(db: Session) -> None:
    channel = _finding(db, "type_changed", "channel")
    found = changes_before(db, channel)
    titles = [c.title for c in found.changes]
    assert any("shop.orders.channel changed type" in t and "varchar" in t.replace(
        "character varying", "varchar") for t in titles), titles  # fmt: skip
    change = next(c for c in found.changes if "channel changed type" in c.title)
    assert change.scope == "this table"
    assert change.at == channel.first_detected_at  # seen by the same scan
    assert found.since < change.at <= found.until


def test_recorded_deploys_show_up_and_are_checked(db: Session) -> None:
    source = get_source(db, "shop")
    channel = _finding(db, "type_changed", "channel")
    at = channel.first_detected_at - timedelta(hours=2)
    record_change(db, source, title="deployed checkout 4.2", kind="deploy", at=at,
                  by="ci@shop.example", details={"commit": "a1b2c3"})  # fmt: skip
    found = changes_before(db, channel)
    deploy = next(c for c in found.changes if c.kind == "deploy")
    assert deploy.title == "deployed checkout 4.2"
    assert deploy.details["commit"] == "a1b2c3"
    assert deploy.scope == "database"
    with pytest.raises(ChangeError):
        record_change(db, source, title="  ", by="x")
    with pytest.raises(ChangeError):
        record_change(db, source, title="x", kind="party", by="x")
    with pytest.raises(ChangeError):
        record_change(db, source, title="x", at=at.replace(tzinfo=None), by="x")

    recent = recent_changes(db, source, channel.first_detected_at, days=7)
    assert any(c.kind == "deploy" for c in recent.changes)


# --- the audit report --------------------------------------------------------------------------


def test_audit_report_tells_the_story_without_row_values(db: Session) -> None:
    source = get_source(db, "shop")
    report = build_audit(db, source, utcnow())
    assert report.source == "shop"
    assert report.tables > 0
    assert report.columns > report.tables
    assert report.health is not None
    assert report.problems_total == len(_active(db))
    assert sum(report.by_severity.values()) == report.problems_total
    assert report.found_links_total > 0  # the lab hides foreign keys
    assert report.incidents
    assert report.takeaways[0].startswith("Overall health is")
    assert "shop.orders" in " ".join(
        report.no_primary_key + [p.table or "" for p in report.problems]
    )

    page = to_html(report)
    assert page.startswith("<!doctype html>")
    assert "<script" not in page
    assert "http://" not in page.replace("http://www.w3.org", "")
    assert "Database health audit" in page
    assert "Hidden links between tables" in page
    md = to_markdown(report)
    assert md.startswith("# Database health audit: shop")
    assert "## Where personal data lives" in md


def test_removing_a_source_removes_its_incidents_and_changes(db: Session) -> None:
    source = get_source(db, "shop")
    record_change(db, source, title="x", by="x")
    counts = remove_source(db, source)
    assert counts["incident"] > 0
    assert counts["change_event"] == 1


# --- through the API ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def api(store: Engine) -> Iterator[TestClient]:
    with TestClient(create_app(store)) as client:
        reply = client.post("/api/v1/auth/login", json={"email": REVIEWER, "password": PASSWORD})
        assert reply.status_code == 200, reply.text
        client.headers.update({"Authorization": f"Bearer {reply.json()['token']}"})
        yield client


def _ok(response: Any, code: int = 200) -> Any:
    assert response.status_code == code, response.text
    return response.json()


def test_incidents_through_the_api(api: TestClient) -> None:
    listed = _ok(api.get("/api/v1/incidents"))
    assert listed
    assert all(i["status"] == "open" for i in listed)
    assert [i["number"] for i in listed] == sorted((i["number"] for i in listed), reverse=True)
    assert _ok(api.get("/api/v1/incidents", params={"source": "shop"})) == listed
    big = max(listed, key=lambda i: i["problems"])
    assert big["tables"]
    assert big["source"] == "shop"

    detail = _ok(api.get(f"/api/v1/incidents/{big['number']}"))
    assert len(detail["findings"]) == big["problems"]
    assert all(f["incident"] == big["number"] for f in detail["findings"])
    assert detail["history"][0]["action"] == "opened"
    assert detail["changes_before"] is not None

    n = big["number"]
    path = f"/api/v1/incidents/{n}"
    owned = _ok(api.post(path, json={"action": "assign", "owner": "dana@shop.example"}))
    assert owned["owner"] == "dana@shop.example"
    renamed = _ok(api.post(path, json={"action": "rename", "title": "Checkout load broke"}))
    assert renamed["title"] == "Checkout load broke"
    done = _ok(api.post(f"/api/v1/incidents/{n}", json={"action": "resolve", "note": "fixed"}))
    assert done["status"] == "resolved"
    assert done["active_problems"] == 0
    again = api.post(f"/api/v1/incidents/{n}", json={"action": "resolve"})
    assert again.status_code == 409
    back = _ok(api.post(f"/api/v1/incidents/{n}", json={"action": "reopen"}))
    assert back["status"] == "open"
    assert back["active_problems"] == big["active_problems"]
    assert api.get("/api/v1/incidents/99999").status_code == 404

    # Tickets are off unless configured: a clear refusal, not a crash.
    refused = api.post(f"/api/v1/incidents/{n}/ticket")
    assert refused.status_code == 502
    assert "tickets are off" in refused.json()["detail"]


def test_reviewing_the_last_problem_resolves_its_incident(api: TestClient) -> None:
    listed = _ok(api.get("/api/v1/incidents"))
    single = next(i for i in listed if i["active_problems"] == 1)
    finding = _ok(api.get(f"/api/v1/incidents/{single['number']}"))["findings"][0]
    detail = _ok(api.get(f"/api/v1/findings/{finding['id']}"))
    assert detail["incident"] == single["number"]
    assert detail["changes_before"]["until"] is not None

    _ok(api.post(f"/api/v1/findings/{finding['id']}/review", json={"action": "reject"}))
    after = _ok(api.get(f"/api/v1/incidents/{single['number']}"))
    assert after["status"] == "resolved"
    _ok(api.post(f"/api/v1/findings/{finding['id']}/review", json={"action": "reopen"}))
    assert _ok(api.get(f"/api/v1/incidents/{single['number']}"))["status"] == "open"


def test_changes_and_audit_through_the_api(api: TestClient) -> None:
    deploy = {"title": "deployed billing 2.3", "kind": "deploy", "details": {"version": "2.3"}}
    sent = _ok(api.post("/api/v1/sources/shop/changes", json=deploy), 201)
    assert sent["id"]
    recent = _ok(api.get("/api/v1/sources/shop/changes", params={"days": 1}))
    assert recent["changes"][0]["title"] == "deployed billing 2.3"
    bad = api.post("/api/v1/sources/shop/changes", json={"title": "x", "kind": "party"})
    assert bad.status_code == 422

    page = api.get("/api/v1/sources/shop/audit")
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert "attachment" in page.headers["content-disposition"]
    assert "default-src 'none'" in page.headers["content-security-policy"]
    assert "Database health audit" in page.text
    md = api.get("/api/v1/sources/shop/audit", params={"format": "md"})
    assert md.text.startswith("# Database health audit: shop")
    assert _ok(api.get("/api/v1/about"))["tickets"] is None


# --- the database map and column history (0.6) -----------------------------------------------


def test_map_has_every_table_and_link(db: Session) -> None:
    source = get_source(db, "shop")
    found = database_map(db, source)
    catalog = load_catalog(db, source)
    assert {n.table for n in found.nodes if n.in_source} == set(catalog.tables)
    links = [r for r in current_relationships(db, catalog)
             if r.status is not RelationshipStatus.REJECTED]  # fmt: skip
    assert len(found.edges) == len(links)
    kinds = {e.kind for e in found.edges}
    assert kinds == {"declared", "inferred"}  # the lab hides some links
    tables = {n.table for n in found.nodes}
    assert all(e.child in tables and e.parent in tables for e in found.edges)
    assert any(n.problems for n in found.nodes)
    assert all(n.rows is not None for n in found.nodes if n.in_source)
    mermaid = to_mermaid(found)
    assert mermaid.startswith("flowchart LR")
    assert "-.->" in mermaid


def test_column_history_shows_the_planted_null_spike(db: Session) -> None:
    source = get_source(db, "shop")
    points = column_history(db, source, "shop.addresses", "postal_code", days=365, now=utcnow())
    rates = [p.null_rate for p in points if p.null_rate is not None]
    assert len(rates) >= 4
    assert max(rates[:3]) == 0  # complete on the clean nights
    assert rates[-1] > 0.05  # then the planted spike
    with pytest.raises(TableNotFoundError):
        column_history(db, source, "shop.addresses", "nope", days=30, now=utcnow())
    with pytest.raises(TableNotFoundError):
        find_table(db, source, "shop.nope")


def test_map_and_table_pages_through_the_api(api: TestClient) -> None:
    found = _ok(api.get("/api/v1/sources/shop/map"))
    assert found["nodes"]
    assert found["edges"]
    page = _ok(api.get("/api/v1/sources/shop/tables/shop.addresses"))
    assert any(c["name"] == "postal_code" for c in page["columns"])
    assert page["links"]
    assert page["rows"]
    history = _ok(api.get("/api/v1/sources/shop/tables/shop.addresses/columns/postal_code/history",
                          params={"days": 365}))  # fmt: skip
    assert len(history["points"]) >= 4
    assert api.get("/api/v1/sources/shop/tables/shop.nope").status_code == 404


# --- plain-English questions (0.6) -----------------------------------------------------------


class FakeLLM:
    provider, model = "fake", "fake-1"

    def __init__(self, reply: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        self.reply = reply
        self.seen: list[str] = []

    def complete_json(self, system: str, prompt: str) -> Any:
        from lumida.reasoning.llm import LLMReply

        self.seen.append(prompt)
        return LLMReply(json.dumps(self.reply(json.loads(prompt)["summary"])), "fake", "fake-1")


def test_questions_are_answered_from_what_lumida_knows(db: Session) -> None:
    from lumida.reasoning.answers import ask_llm, search
    from lumida.reasoning.llm import LLMError

    source = get_source(db, "shop")
    found = search(db, source, "anything wrong with addresses?")
    assert any(c.kind == "table" and c.ref == "shop.addresses" for c in found.cites)
    assert any(c.kind == "problem" for c in found.cites)

    def good(summary: dict[str, Any]) -> dict[str, Any]:
        p = next(p for p in summary["problems"] if p["table"] == "shop.addresses")
        t = next(t for t in summary["tables"] if t["id"] == "t:shop.addresses")
        return {"answer": f"shop.addresses has {t['open_problems']} open problems: {p['title']}",
                "cites": [p["id"], t["id"], "p:nonexist"]}  # fmt: skip

    llm = FakeLLM(good)
    answer = ask_llm(db, source, "what's wrong with addresses?", llm)  # type: ignore[arg-type]
    assert answer.by == "fake/fake-1"
    assert [c.kind for c in answer.cites] == ["problem", "table"]  # the made-up one dropped
    assert len(answer.cites[0].ref) == 36  # the full finding id
    assert "_problem_ids" not in llm.seen[0]  # bookkeeping isn't sent

    def invented(summary: dict[str, Any]) -> dict[str, Any]:
        return {"answer": "About 98765 rows are broken.", "cites": []}

    with pytest.raises(LLMError, match="98765"):
        ask_llm(db, source, "how many rows are broken?", FakeLLM(invented))  # type: ignore[arg-type]


def test_asking_through_the_api_without_ai_searches(api: TestClient) -> None:
    reply = _ok(api.post("/api/v1/sources/shop/ask", json={"question": "orders problems"}))
    assert reply["mode"] == "search"
    assert reply["answer"]["cites"]
    assert api.post("/api/v1/sources/shop/ask", json={"question": ""}).status_code == 422

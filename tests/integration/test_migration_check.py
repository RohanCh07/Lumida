"""0.6 against real databases: the migration check finds every planted difference by key
(rows lost, rows added, values changed even when totals still match, NULL vs empty text)
and nothing else, across Postgres to Postgres with different column types, and Postgres to
MySQL."""

import os
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from lumida.db import create_db_engine
from lumida.graph.models import DataSource, SourceKind
from lumida.ingestion.postgres import PostgresAdapter
from lumida.ingestion.scan import scan_source
from lumida.ingestion.settings import ScanSettings
from lumida.ingestion.sources import add_source
from lumida.ingestion.sql import SqlAdapter
from lumida.migration.check import MigrationSettings, run_migration_check
from lumida.reconcile.run import add_pair
from lumida.service.migrate import upgrade_to_head

ROWS = 2000
OLD = """
CREATE TABLE orders (id int PRIMARY KEY, customer_id int, amount numeric(10,2), status char(12),
                     created_at timestamptz, paid boolean, note text);
INSERT INTO orders SELECT i, i % 97, (i % 500) + 0.25, 'shipped',
       timestamptz '2026-01-01 00:00:00+00' + i * interval '37 minutes', i % 3 = 0,
       CASE WHEN i % 10 = 0 THEN NULL ELSE 'n' || i END
FROM generate_series(1, 2000) i;
"""
# Wider types, timestamps without a zone (in UTC), the same rows; then the planted changes.
NEW_PG = """
CREATE TABLE orders (id bigint PRIMARY KEY, customer_id bigint, amount numeric(14,4),
                     status varchar(20), created_at timestamp, paid boolean, note text);
INSERT INTO orders SELECT i, i % 97, (i % 500) + 0.25, 'shipped',
       timestamp '2026-01-01 00:00:00' + i * interval '37 minutes', i % 3 = 0,
       CASE WHEN i % 10 = 0 THEN NULL ELSE 'n' || i END
FROM generate_series(1, 2000) i;
DELETE FROM orders WHERE id IN (5, 600, 1999);
INSERT INTO orders VALUES (5001, 1, 1, 'new', now(), false, NULL),
                          (5002, 1, 1, 'new', now(), true, 'x');
UPDATE orders SET amount = amount + 5 WHERE id = 11;
UPDATE orders SET amount = amount - 5 WHERE id = 12;
UPDATE orders SET note = '' WHERE id = 20;
"""


def _run(url: str, script: str) -> None:
    engine = create_engine(url, isolation_level="AUTOCOMMIT")
    with engine.connect() as c:
        for statement in script.split(";"):
            if statement.strip():
                c.execute(text(statement))
    engine.dispose()


def _check(
    store_url: str, adapters: dict[str, Callable[[], Any]], settings: MigrationSettings
) -> Any:
    engine = create_db_engine(store_url)
    with Session(engine) as session:
        sources = {
            name: add_source(session, name=name, kind=kind, connection_ref=f"{name.upper()}_URL")
            for name, kind in (("old", SourceKind.POSTGRES), ("new", adapters["kind"]()))
        }  # fmt: skip

        def factory(s: DataSource) -> Any:
            return adapters[s.name]()

        for s in sources.values():
            scan_source(session, s, adapter_factory=factory)
        mapping = adapters["schema_map"]()
        pair = add_pair(session, "cutover", sources["old"], sources["new"],
                        {"schema_map": mapping} if mapping else {})  # fmt: skip
        record, result = run_migration_check(session, pair, by="test", settings=settings,
                                             adapter_factory=factory)  # fmt: skip
        session.commit()
        status = record.status
    engine.dispose()
    return status, result


@pytest.mark.parametrize("split_until_rows", [500, 2])  # 2 = forces buckets to be split
def test_postgres_to_postgres(make_database: Callable[[], str], split_until_rows: int) -> None:
    store, old, new = make_database(), make_database(), make_database()
    upgrade_to_head(store)
    _run(old, OLD)
    _run(new, NEW_PG)
    adapters: dict[str, Callable[[], Any]] = {"old": lambda: PostgresAdapter(old, ScanSettings()),
                "new": lambda: PostgresAdapter(new, ScanSettings()),
                "kind": lambda: SourceKind.POSTGRES, "schema_map": lambda: None}  # fmt: skip
    status, result = _check(store, adapters, MigrationSettings(split_until_rows=split_until_rows))
    [t] = result.tables
    assert (t.rows_left, t.rows_right) == (ROWS, ROWS - 3 + 2)
    assert sorted(t.sample_missing) == ["1999", "5", "600"]
    assert sorted(t.sample_extra) == ["5001", "5002"]
    assert sorted(t.sample_changed) == ["11", "12", "20"]  # 11 and 12 cancel out in a sum
    assert t.matched == ROWS - 6
    assert not result.safe
    assert status == "done"
    assert "3 missing, 2 extra, 3 changed" in result.summary()


@pytest.fixture(scope="module")
def mysql_url() -> Iterator[str]:
    from testcontainers.community.mysql import MySqlContainer

    try:
        container = MySqlContainer("mysql:8.0", dialect="pymysql")
        container.start()
    except Exception as exc:
        if os.environ.get("CI"):
            raise
        pytest.skip(f"MySQL container not available ({exc.__class__.__name__})")
    try:
        yield container.get_connection_url()
    finally:
        container.stop()


def test_postgres_to_mysql(make_database: Callable[[], str], mysql_url: str) -> None:
    store, old = make_database(), make_database()
    upgrade_to_head(store)
    _run(old, OLD)
    engine = create_engine(mysql_url, isolation_level="AUTOCOMMIT")
    with engine.connect() as c:
        c.execute(text("DROP TABLE IF EXISTS orders"))
        c.execute(text("CREATE TABLE orders (id INT PRIMARY KEY, customer_id INT, "
                       "amount DECIMAL(12,3), status VARCHAR(12), created_at DATETIME(6), "
                       "paid TINYINT(1), note TEXT)"))  # fmt: skip
    engine.dispose()
    src = create_engine(old)
    with src.connect() as c:
        query = (
            "SELECT id, customer_id, amount, rtrim(status), "
            "created_at AT TIME ZONE 'UTC', paid, note FROM orders"
        )
        rows = c.execute(text(query)).all()
    src.dispose()
    engine = create_engine(mysql_url)
    with engine.begin() as c:
        c.execute(text("INSERT INTO orders VALUES (:a, :b, :c, :d, :e, :f, :g)"),
                  [dict(zip("abcdefg", r, strict=True)) for r in rows])  # fmt: skip
        c.execute(text("UPDATE orders SET status = 'returned' WHERE id = 77"))
    engine.dispose()
    db = mysql_url.rsplit("/", 1)[1]
    adapters: dict[str, Callable[[], Any]] = {"old": lambda: PostgresAdapter(old, ScanSettings()),
                "new": lambda: SqlAdapter(mysql_url, ScanSettings()),
                "kind": lambda: SourceKind.MYSQL, "schema_map": lambda: {"public": db}}  # fmt: skip
    _, result = _check(store, adapters, MigrationSettings())
    [t] = result.tables
    assert t.rows_left == t.rows_right == ROWS
    assert (t.missing, t.extra, t.sample_changed) == (0, 0, ["77"])


def test_check_as_a_job_and_through_the_api(make_database: Callable[[], str]) -> None:
    from fastapi.testclient import TestClient

    from lumida.accounts.store import create_user
    from lumida.api.app import create_app
    from lumida.graph.models import JobStatus, Role
    from lumida.onboarding.jobs import work_once

    store, old, new = make_database(), make_database(), make_database()
    upgrade_to_head(store)
    _run(old, OLD)
    _run(new, NEW_PG)
    adapters: dict[str, Callable[[], Any]] = {"old": lambda: PostgresAdapter(old, ScanSettings()),
                "new": lambda: PostgresAdapter(new, ScanSettings()),
                "kind": lambda: SourceKind.POSTGRES, "schema_map": lambda: None}  # fmt: skip
    _check(store, adapters, MigrationSettings())
    engine = create_db_engine(store)
    with Session(engine) as session:
        tenant = session.scalars(select(DataSource.tenant_id)).first()
        assert tenant is not None
        create_user(session, tenant_id=tenant, email="rita@shop.example", name="Rita",
                    role=Role.REVIEWER, password="a long test password", by="test")  # fmt: skip
        session.commit()
    with TestClient(create_app(engine)) as client:
        login = {"email": "rita@shop.example", "password": "a long test password"}
        reply = client.post("/api/v1/auth/login", json=login)
        client.headers.update({"Authorization": f"Bearer {reply.json()['token']}"})
        [pair] = client.get("/api/v1/pairs").json()
        assert pair["last_check"]["safe"] is False
        assert pair["last_check"]["tables"][0]["missing"] == 3
        job = client.post("/api/v1/pairs/cutover/migration-checks",
                          json={"ignore_columns": ["note"]})  # fmt: skip
        assert job.status_code == 202, job.text

        def factory(s: DataSource) -> Any:
            return adapters[s.name]()

        assert work_once(engine, adapter_factory=factory) is not None
        done = client.get(f"/api/v1/jobs/{job.json()['id']}").json()
        assert done["status"] == JobStatus.SUCCEEDED.value, done
        checks = client.get("/api/v1/pairs/cutover/migration-checks").json()
        assert len(checks) == 2
        assert checks[0]["tables"][0]["changed"] == 2  # the note change is ignored now
        page = client.get(f"/api/v1/migration-checks/{checks[0]['id']}/report")
        assert page.status_code == 200
        assert "1999" in page.text
        assert "n20" not in page.text  # keys only, never other values
    engine.dispose()

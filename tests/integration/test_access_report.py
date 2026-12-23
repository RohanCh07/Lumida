"""0.6 against real Postgres: who can read personal data, from the database's own roles and
grants: a PUBLIC grant, a reporting role with many members on card numbers, a column grant,
and a login that gains access between two runs."""

import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from lumida.alerting.notifier import AlertMessage
from lumida.audit.access_render import access_to_html, access_to_markdown
from lumida.db import create_db_engine
from lumida.graph.models import (
    ACTIVE_FINDING_STATUSES,
    DataSource,
    Finding,
    SourceKind,
    utcnow,
)
from lumida.ingestion.postgres import PostgresAdapter
from lumida.ingestion.settings import ScanSettings
from lumida.ingestion.sources import add_source
from lumida.pipeline import run_pipeline
from lumida.semantic.access import PII_PUBLIC_ACCESS, PII_WIDE_ACCESS, access_report
from lumida.service.migrate import upgrade_to_head


class Inbox:
    def send(self, message: AlertMessage) -> None:
        pass


def _app_db(url: str, tag: str) -> None:
    engine = create_engine(url, isolation_level="AUTOCOMMIT")
    with engine.connect() as c:
        c.execute(text("CREATE TABLE customers (id int PRIMARY KEY, email text, city text)"))
        c.execute(text("INSERT INTO customers SELECT i, 'user' || i || '@example.com', 'Pune' "
                       "FROM generate_series(1, 60) i"))  # fmt: skip
        c.execute(text("CREATE TABLE payments (id int PRIMARY KEY, card_number text)"))
        c.execute(text("INSERT INTO payments SELECT i, '4111 1111 1111 ' || (1000 + i) "
                       "FROM generate_series(1, 60) i"))  # fmt: skip
        c.execute(text(f"CREATE ROLE reporting_{tag} NOLOGIN"))
        for i in range(7):
            c.execute(text(f"CREATE ROLE analyst{i}_{tag} LOGIN IN ROLE reporting_{tag}"))
        c.execute(text(f"CREATE ROLE app_{tag} LOGIN"))
        c.execute(text(f"CREATE ROLE support_{tag} LOGIN"))
        c.execute(text("GRANT SELECT ON customers TO PUBLIC"))
        c.execute(text(f"GRANT SELECT ON payments TO reporting_{tag}"))
        c.execute(text(f"GRANT SELECT (id, card_number) ON payments TO app_{tag}"))
    engine.dispose()


def test_who_can_read_personal_data(make_database: Callable[[], str]) -> None:
    tag = uuid.uuid4().hex[:6]
    store_url, app_url = make_database(), make_database()
    upgrade_to_head(store_url)
    _app_db(app_url, tag)
    engine = create_db_engine(store_url)
    with Session(engine) as session:
        source = add_source(session, name="app", kind=SourceKind.POSTGRES,
                            connection_ref="APP_DB_URL")  # fmt: skip
        session.commit()

        def factory(_s: DataSource) -> Any:
            return PostgresAdapter(app_url, ScanSettings())

        first = utcnow() - timedelta(days=1)
        result = run_pipeline(session, source, observed_at=first, notifier=Inbox(),
                              adapter_factory=factory)  # fmt: skip
        assert result.ok, result.summary()

        r = access_report(session, source)
        assert r.skipped is None
        columns = {f"{c.table}.{c.column}": c for c in r.columns}
        assert set(columns) == {"public.customers.email", "public.payments.card_number"}
        email = columns["public.customers.email"]
        assert email.everyone
        assert {x.name for x in email.ordinary_readers} >= {f"app_{tag}", f"support_{tag}"}
        card = columns["public.payments.card_number"]
        assert card.sensitive
        assert not card.everyone
        how = {x.name: x.via for x in card.readers}
        assert how[f"analyst0_{tag}"] == f"through role reporting_{tag}"
        assert how[f"app_{tag}"] == "granted on this column"
        assert f"support_{tag}" not in how
        assert any(x.superuser for x in card.readers)  # the container's own superuser

        checks = {f.check_name for f in session.scalars(select(Finding).where(
            Finding.status.in_(ACTIVE_FINDING_STATUSES)))}  # fmt: skip
        assert {PII_PUBLIC_ACCESS, PII_WIDE_ACCESS} <= checks

        # support gains access; the PUBLIC grant is revoked.
        admin = create_engine(app_url, isolation_level="AUTOCOMMIT")
        with admin.connect() as c:
            c.execute(text(f"GRANT reporting_{tag} TO support_{tag}"))
            c.execute(text("REVOKE SELECT ON customers FROM PUBLIC"))
        admin.dispose()
        result = run_pipeline(session, source, observed_at=utcnow(), notifier=Inbox(),
                              adapter_factory=factory)  # fmt: skip
        assert result.ok, result.summary()
        r = access_report(session, source)
        assert ("public.payments.card_number", f"support_{tag}") in r.gained
        assert ("public.customers.email", f"support_{tag}") in r.lost
        public = session.scalars(select(Finding).where(Finding.check_name == PII_PUBLIC_ACCESS))
        assert all(f.status.value == "resolved" for f in public)

        page = access_to_html(r)
        assert f"support_{tag}" in page
        assert "4111" not in page  # names only, never values
        assert "| `public.payments.card_number`" in access_to_markdown(r)
    engine.dispose()

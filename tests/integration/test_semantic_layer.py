"""The semantic layer against the test lab: drafted from a real scan and discovery,
drafted again without duplicates or overwriting a person's decisions, approved and
exported from the command line as dbt files."""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from lumida.cli import main
from lumida.config import get_settings
from lumida.db import create_db_engine
from lumida.discovery.catalog import load_catalog
from lumida.discovery.discover import discover
from lumida.graph.models import (
    ColumnProfile,
    DataSource,
    Origin,
    Relationship,
    RelationshipStatus,
    RuleStatus,
    SemanticElement,
    SourceKind,
    utcnow,
)
from lumida.ingestion.postgres import PostgresAdapter
from lumida.ingestion.scan import scan_source
from lumida.ingestion.settings import ScanSettings
from lumida.ingestion.sources import add_source, get_source, remove_source
from lumida.lab.runner import build_lab
from lumida.semantic_layer.export_dbt import SEMANTIC_FILE
from lumida.semantic_layer.store import (
    draft_and_save,
    elements_of,
    pii_columns,
    rename_element,
    review_element,
)
from lumida.service.migrate import upgrade_to_head

LAB_REF = "SEMANTIC_LAYER_LAB_URL"


@pytest.fixture(scope="module")
def lab(make_database: Callable[[], str]) -> Iterator[tuple[Engine, str, str]]:
    """A store with the lab scanned and discovered as ``shop`` (relationships unreviewed)."""
    store_url, lab_url = make_database(), make_database()
    upgrade_to_head(store_url)
    engine = create_db_engine(lab_url)
    build_lab(engine, seed=23, size="tiny")
    engine.dispose()
    store = create_db_engine(store_url)
    with Session(store) as session:
        source = add_source(
            session,
            name="shop",
            kind=SourceKind.POSTGRES,
            connection_ref=LAB_REF,
            settings={"exclude_schemas": ["aide_lab"]},
        )

        def factory(_s: DataSource) -> Any:
            return PostgresAdapter(lab_url, ScanSettings(exclude_schemas=("aide_lab",)))

        scan_source(session, source, adapter_factory=factory)
        discover(session, source, adapter_factory=factory)
        session.commit()
    yield store, store_url, lab_url
    store.dispose()


def _elements(session: Session, source: DataSource) -> dict[tuple[str, str], SemanticElement]:
    catalog = load_catalog(session, source)
    tables = {t.asset_key: t for t in catalog.tables.values()}
    out = {}
    for e in elements_of(session, source):
        out[(tables[e.asset_key].ref, e.name)] = e
    return out


def test_draft_from_the_lab_then_again_after_review(lab: tuple[Engine, str, str]) -> None:
    store, _, _ = lab
    with Session(store) as session:
        source = get_source(session, "shop")
        first = draft_and_save(session, source, load_catalog(session, source), now=utcnow())
        assert first.created
        assert first.joins_awaiting_review > 0
        found = _elements(session, source)
        # Declared keys and foreign keys, the main time, categories, row counts, amounts.
        assert found[("shop.orders", "order")].definition["type"] == "primary"
        assert found[("shop.orders", "order_date")].definition["default_time"] is True
        assert found[("shop.orders", "status")].definition["type"] == "categorical"
        assert found[("shop.orders", "order_count")].definition["agg"] == "count"
        assert found[("shop.orders", "total_amount")].definition["agg"] == "sum"
        assert found[("shop.addresses", "customer")].definition["type"] == "foreign"
        # Personal data is left out; nothing is approved yet.
        assert ("shop.customers", "email") not in found
        assert {e.status for e in found.values()} == {RuleStatus.PROPOSED}
        assert {e.origin for e in found.values()} == {Origin.SYSTEM}

        # A person rejects one, renames another, approves a third.
        reject, rename, approve = (
            found[("shop.orders", n)] for n in ("channel", "total_amount", "order_count")
        )
        review_element(session, reject, RuleStatus.REJECTED, actor="maria", now=utcnow())
        rename_element(session, rename, "Revenue", actor="maria", now=utcnow())
        review_element(session, approve, RuleStatus.ACTIVE, actor="maria", now=utcnow())

        # Confirming discovered relationships brings their joins into the next draft.
        for rel in session.scalars(select(Relationship).where(Relationship.valid_to.is_(None))):
            rel.status = RelationshipStatus.CONFIRMED
        again = draft_and_save(session, source, load_catalog(session, source), now=utcnow())
        assert again.joins_awaiting_review == 0
        assert {e.name for e in again.created} >= {"product"}  # order_items -> products
        after = _elements(session, source)
        assert after[("shop.orders", "channel")].status is RuleStatus.REJECTED  # not re-proposed
        assert ("shop.orders", "revenue") in after  # the person's name is kept
        assert after[("shop.orders", "order_count")].status is RuleStatus.ACTIVE
        assert len(elements_of(session, source)) == len(after)  # no duplicates
        session.rollback()


def test_pii_map_is_read_from_the_latest_profile(lab: tuple[Engine, str, str]) -> None:
    store, _, _ = lab
    with Session(store) as session:
        source = get_source(session, "shop")
        catalog = load_catalog(session, source)
        country = catalog.tables["shop.addresses"].columns["country"]
        profile = session.scalars(
            select(ColumnProfile).where(ColumnProfile.column_key == country.column_key)
        ).first()
        assert profile is not None
        profile.extra = {**profile.extra, "pii": {"email": 0.9}}
        session.flush()
        assert ("shop.addresses", "country") in pii_columns(session, catalog)
        result = draft_and_save(session, source, catalog, now=utcnow())
        assert not [e for e in result.draft.of("shop.addresses") if e.column == "country"]
        session.rollback()


def test_command_line_draft_approve_export(
    lab: tuple[Engine, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, store_url, lab_url = lab
    monkeypatch.setenv("LUMIDA_DATABASE_URL", store_url)
    monkeypatch.setenv(LAB_REF, lab_url)
    get_settings.cache_clear()
    try:
        assert main(["semantic", "draft", "shop"]) == 0
        assert main(["semantic", "list", "shop", "--table", "shop.orders"]) == 0
        assert main(["semantic", "export", "shop", "--out", str(tmp_path / "empty")]) == 0
        assert not (tmp_path / "empty" / SEMANTIC_FILE).exists()  # nothing approved yet
        assert main(["semantic", "approve", "shop"]) == 1  # no ids, no --all-proposed
        assert main(["semantic", "approve", "shop", "--all-proposed", "--by", "maria"]) == 0
        out = tmp_path / "dbt"
        assert main(["semantic", "export", "shop", "--out", str(out)]) == 0
        first = {p: p.read_text() for p in out.rglob("*") if p.is_file()}
        assert main(["semantic", "export", "shop", "--out", str(out)]) == 0
        assert {p: p.read_text() for p in out.rglob("*") if p.is_file()} == first  # stable
    finally:
        get_settings.cache_clear()

    assert (out / "dbt_project.yml").exists()
    models = {m["name"]: m for m in yaml.safe_load((out / SEMANTIC_FILE).read_text())["models"]}
    orders = models["stg_shop_orders"]
    assert orders["agg_time_dimension"] == "order_date"
    assert {"order_count", "total_amount"} <= {m["name"] for m in orders["metrics"]}
    legacy = (out / "models/lumida/stg_legacy_inv_hdr.sql").read_text()
    assert '{{ adapter.quote("INV_NO") }} as inv_no' in legacy

    with Session(store) as session:
        source = get_source(session, "shop")
        assert remove_source(session, source)["semantic_element"] > 0
        session.rollback()

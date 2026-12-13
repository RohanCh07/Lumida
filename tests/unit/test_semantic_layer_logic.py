"""Drafting a semantic layer and writing it as dbt YAML: everything that needs no
database (names, which column becomes what, the export's shape and stability)."""

import uuid

import yaml

from lumida.discovery.catalog import Catalog, ColumnInfo, TableInfo
from lumida.graph.models import (
    DataSource,
    Origin,
    RuleStatus,
    SemanticElement,
    SemanticKind,
    SourceKind,
    TypeFamily,
)
from lumida.semantic_layer.draft import (
    DraftElement,
    draft_semantic_layer,
    entity_names,
    singular,
    snake,
)
from lumida.semantic_layer.export_dbt import (
    SEMANTIC_FILE,
    SOURCES_FILE,
    Descriptions,
    render_dbt,
)
from lumida.semantic_layer.settings import SemanticLayerSettings

ROWS = 1000


def col(
    name: str,
    family: TypeFamily,
    distinct: int | None = ROWS,
    nulls: int = 0,
    avg_length: float | None = None,
    nullable: bool = True,
) -> ColumnInfo:
    return ColumnInfo(
        column_key=uuid.uuid4(),
        name=name,
        family=family,
        native_type=family.value,
        row_count=ROWS,
        null_count=nulls,
        distinct_count=distinct,
        avg_length=avg_length,
        is_nullable=nullable,
    )


def table(schema: str, name: str, columns: list[ColumnInfo], pk: tuple[str, ...] = ()) -> TableInfo:
    return TableInfo(
        asset_key=uuid.uuid4(),
        schema_name=schema,
        name=name,
        columns={c.name: c for c in columns},
        primary_key=pk,
        unique_keys=(),
        historical_keys=(),
        foreign_keys=(),
        estimated_rows=ROWS,
    )


def shop() -> Catalog:
    catalog = Catalog(source=DataSource(name="shop", kind=SourceKind.POSTGRES))
    customers = table(
        "shop",
        "customers",
        [
            col("id", TypeFamily.INTEGER, nullable=False),
            col("email", TypeFamily.STRING, distinct=990, avg_length=20),
            col("country", TypeFamily.STRING, distinct=4, avg_length=2),
            col("created_at", TypeFamily.TIMESTAMP, distinct=1000),
            col("updated_at", TypeFamily.TIMESTAMP, distinct=1000),
        ],
        pk=("id",),
    )
    orders = table(
        "shop",
        "orders",
        [
            col("order_id", TypeFamily.INTEGER, nullable=False),
            col("customer_id", TypeFamily.INTEGER, distinct=700),
            col("billing_customer_id", TypeFamily.INTEGER, distinct=650),
            col("status", TypeFamily.STRING, distinct=4, avg_length=7),
            col("notes", TypeFamily.STRING, distinct=40, avg_length=180),
            col("priority", TypeFamily.INTEGER, distinct=3),
            col("total_amount", TypeFamily.DECIMAL, distinct=950),
            col("discount_pct", TypeFamily.DECIMAL, distinct=12),
            col("zip_code", TypeFamily.INTEGER, distinct=300),
            col("OrderDate", TypeFamily.DATE, distinct=365),
            col("is_gift", TypeFamily.BOOLEAN, distinct=2),
        ],
        pk=("order_id",),
    )
    lines = table(
        "shop",
        "order_lines",
        [
            col("order_id", TypeFamily.INTEGER, distinct=900),
            col("line_no", TypeFamily.INTEGER, distinct=5),
            col("sku", TypeFamily.STRING, distinct=80, avg_length=8),
            col("qty", TypeFamily.INTEGER, distinct=10),
        ],
        pk=("order_id", "line_no"),
    )
    for t in (customers, orders, lines):
        catalog.tables[t.ref] = t
    return catalog


LINKS = [
    ("shop.orders", ("customer_id",), "shop.customers", ("id",)),
    ("shop.orders", ("billing_customer_id",), "shop.customers", ("id",)),
    ("shop.order_lines", ("order_id",), "shop.orders", ("order_id",)),
]


def by(elements: list[DraftElement], table: str) -> dict[tuple[str, str | None], DraftElement]:
    return {(e.role, e.column): e for e in elements if e.table == table}


def test_names_are_snake_case_and_singular() -> None:
    assert snake("OrderDate") == "order_date"
    assert snake("INV_LINE") == "inv_line"
    assert snake("order-date ") == "order_date"
    assert snake("2fa") == "x_2fa"
    assert singular("customers") == "customer"
    assert singular("categories") == "category"
    assert singular("addresses") == "address"
    assert singular("order_status") == "order_status"
    assert singular("daily_sales") == "daily_sale"


def test_entity_names_add_the_schema_only_on_a_clash() -> None:
    a = table("shop", "orders", [col("id", TypeFamily.INTEGER)])
    b = table("legacy", "orders", [col("id", TypeFamily.INTEGER)])
    c = table("shop", "customers", [col("id", TypeFamily.INTEGER)])
    assert entity_names([a, b, c]) == {
        "shop.orders": "shop_order",
        "legacy.orders": "legacy_order",
        "shop.customers": "customer",
    }


def test_keys_and_links_become_entities() -> None:
    draft = draft_semantic_layer(shop(), LINKS)
    orders = by(draft.elements, "shop.orders")
    assert orders[("primary", "order_id")].name == "order"
    assert orders[("foreign", "customer_id")].name == "customer"
    assert orders[("foreign", "billing_customer_id")].name == "billing_customer"
    lines = by(draft.elements, "shop.order_lines")
    assert ("primary", "order_id") not in lines  # composite key: no single-column entity
    assert lines[("foreign", "order_id")].name == "order"


def test_dimensions_skip_keys_free_text_codes_and_personal_data() -> None:
    draft = draft_semantic_layer(shop(), LINKS)
    orders = by(draft.elements, "shop.orders")
    categorical = {c for (role, c) in orders if role == "categorical"}
    assert categorical == {"status", "priority", "is_gift"}  # not notes (long), not zip_code
    time = orders[("time", "OrderDate")]
    assert time.name == "order_date"
    assert time.definition["default_time"] is True
    customers = by(draft.elements, "shop.customers")
    assert ("categorical", "email") not in customers  # its name announces personal data
    assert customers[("time", "created_at")].definition.get("default_time") is True
    assert "default_time" not in customers[("time", "updated_at")].definition


def test_pii_from_the_map_is_left_out_unless_included() -> None:
    pii = frozenset({("shop.customers", "country")})
    left_out = by(draft_semantic_layer(shop(), LINKS, pii=pii).elements, "shop.customers")
    assert ("categorical", "country") not in left_out
    included = draft_semantic_layer(
        shop(), LINKS, pii=pii, settings=SemanticLayerSettings(include_pii=True)
    )
    assert ("categorical", "country") in by(included.elements, "shop.customers")


def test_columns_of_unconfirmed_links_are_keys_not_dimensions() -> None:
    catalog = shop()
    plain = by(draft_semantic_layer(catalog, []).elements, "shop.order_lines")
    assert ("categorical", "sku") in plain
    waiting = frozenset({("shop.order_lines", "sku")})
    held = by(
        draft_semantic_layer(catalog, [], candidate_keys=waiting).elements, "shop.order_lines"
    )
    assert ("categorical", "sku") not in held


def test_metrics_count_sum_and_average_only_with_a_time() -> None:
    draft = draft_semantic_layer(shop(), LINKS)
    orders = by(draft.elements, "shop.orders")
    assert orders[("count", None)].name == "order_count"
    assert orders[("sum", "total_amount")].name == "total_amount"  # not total_total_amount
    assert orders[("average", "discount_pct")].name == "average_discount_pct"
    assert ("sum", "zip_code") not in orders
    assert ("sum", "priority") not in orders
    # order_lines has no date or timestamp: dbt can't aggregate it, so no metrics.
    assert not [e for e in draft.of("shop.order_lines") if e.kind is SemanticKind.METRIC]


def test_metric_names_are_unique_across_tables() -> None:
    catalog = Catalog(source=DataSource(name="s", kind=SourceKind.POSTGRES))
    for name in ("invoices", "payments"):
        t = table(
            "s",
            name,
            [
                col("id", TypeFamily.INTEGER),
                col("amount", TypeFamily.DECIMAL),
                col("paid_at", TypeFamily.TIMESTAMP),
            ],
            pk=("id",),
        )
        catalog.tables[t.ref] = t
    names = [
        e.name for e in draft_semantic_layer(catalog, []).elements if e.kind is SemanticKind.METRIC
    ]
    assert sorted(names) == [
        "invoice_count",
        "payment_count",
        "payment_total_amount",
        "total_amount",
    ]


def test_views_are_skipped_with_a_reason() -> None:
    catalog = shop()
    view = TableInfo(
        asset_key=uuid.uuid4(),
        schema_name="shop",
        name="v_orders",
        columns={"id": col("id", TypeFamily.INTEGER)},
        primary_key=(),
        unique_keys=(),
        historical_keys=(),
        foreign_keys=(),
        kind="view",
    )
    catalog.tables[view.ref] = view
    assert draft_semantic_layer(catalog, LINKS).skipped == {"shop.v_orders": "a view: not profiled"}


# --- export ------------------------------------------------------------------------------


def elements_for(catalog: Catalog) -> list[SemanticElement]:
    """The whole draft, approved, as stored rows (not saved anywhere)."""
    out = []
    for item in draft_semantic_layer(catalog, LINKS).elements:
        t = catalog.tables[item.table]
        out.append(
            SemanticElement(
                kind=item.kind,
                asset_key=t.asset_key,
                column_key=t.columns[item.column].column_key if item.column else None,
                name=item.name,
                definition={"role": item.role, **item.definition},
                origin=Origin.SYSTEM,
                status=RuleStatus.ACTIVE,
                evidence={},
            )
        )
    return out


def test_export_writes_the_latest_dbt_spec() -> None:
    catalog = shop()
    orders = catalog.tables["shop.orders"]
    notes: Descriptions = {
        (orders.asset_key, None): "One row per order.",
        (orders.asset_key, orders.columns["status"].column_key): "Where the order is.",
    }
    out = render_dbt("shop", catalog, elements_for(catalog), notes, new_project=True)
    assert out.warnings == []
    assert {
        "dbt_project.yml",
        SOURCES_FILE,
        SEMANTIC_FILE,
        "models/lumida/stg_shop_orders.sql",
        "models/lumida/metricflow_time_spine.sql",
    } <= set(out.files)

    models = {m["name"]: m for m in yaml.safe_load(out.files[SEMANTIC_FILE])["models"]}
    m = models["stg_shop_orders"]
    assert m["description"] == "One row per order."
    assert m["semantic_model"] == {"enabled": True}
    assert m["agg_time_dimension"] == "order_date"
    columns = {c["name"]: c for c in m["columns"]}
    assert m["columns"][0]["entity"] == {"type": "primary", "name": "order"}
    assert columns["customer_id"]["entity"] == {"type": "foreign", "name": "customer"}
    assert columns["order_date"] == {
        "name": "order_date",
        "granularity": "day",
        "dimension": {"type": "time"},
    }
    assert columns["status"]["description"] == "Where the order is."
    assert "notes" not in columns
    assert "email" not in columns
    metrics = {x["name"]: x for x in m["metrics"]}
    assert metrics["order_count"] == {
        "name": "order_count",
        "description": "Number of rows in shop.orders",
        "type": "simple",
        "agg": "count",
        "expr": 1,
    }
    assert metrics["total_amount"]["expr"] == "total_amount"
    # A table with dimensions but no single-column key names its primary entity.
    assert models["stg_shop_order_lines"]["primary_entity"] == "order_lines"
    assert models["metricflow_time_spine"]["time_spine"] == {
        "standard_granularity_column": "date_day"
    }

    sql = out.files["models/lumida/stg_shop_orders.sql"]
    assert '{{ adapter.quote("OrderDate") }} as order_date' in sql
    assert "notes" not in sql  # only the columns the semantic layer uses
    assert "from {{ source('shop', 'orders') }}" in sql
    sources = yaml.safe_load(out.files[SOURCES_FILE])["sources"]
    assert sources[0]["name"] == "shop"
    assert sources[0]["quoting"]["identifier"] is True


def test_export_is_stable_and_never_contains_double_underscores() -> None:
    catalog = shop()
    elements = elements_for(catalog)
    first = render_dbt("shop", catalog, elements, {})
    again = render_dbt("shop", catalog, list(reversed(elements)), {})
    assert first.files == again.files
    names = [m["name"] for m in yaml.safe_load(first.files[SEMANTIC_FILE])["models"]]
    assert all("__" not in n for n in names)  # MetricFlow rejects dunders


def test_export_warns_about_what_it_cannot_write() -> None:
    catalog = shop()
    elements = elements_for(catalog)
    # The default time was not approved and there's no other time on orders.
    orders = catalog.tables["shop.orders"]
    date_key = orders.columns["OrderDate"].column_key
    kept = [e for e in elements if e.column_key != date_key]
    gone = SemanticElement(
        kind=SemanticKind.DIMENSION,
        asset_key=orders.asset_key,
        column_key=uuid.uuid4(),
        name="dropped",
        definition={"type": "categorical"},
        origin=Origin.SYSTEM,
        status=RuleStatus.ACTIVE,
        evidence={},
    )
    out = render_dbt("shop", catalog, [*kept, gone], {})
    assert any("metrics left out" in w and "shop.orders" in w for w in out.warnings)
    assert any("dropped: its column is gone" in w for w in out.warnings)
    m = {x["name"]: x for x in yaml.safe_load(out.files[SEMANTIC_FILE])["models"]}
    assert "metrics" not in m["stg_shop_orders"]

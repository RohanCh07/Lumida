"""Drafting a semantic layer from what Lumida knows (pure, no database).

From the catalog (tables, columns, latest measurements), the relationships people can
trust (declared or confirmed) and the PII map, propose for each table:

- **entities**: the table's own key (*primary*: "an order") and the keys it links to
  (*foreign*: "the order's customer"). Two tables join where one's foreign entity has the
  other's primary entity's name, so names come from the referenced table.
- **dimensions**: date/timestamp columns (*time*) and short, repetitive text, true/false
  and small code columns (*categorical*). One time column per table becomes its default
  time (dbt's ``agg_time_dimension``): metrics are counted along it.
- **metrics**: how many rows (``count``), and the sum (amounts, quantities) or average
  (prices, rates) of number columns that aren't keys or codes. Only on tables with a
  default time: dbt needs one to aggregate.

Plain rules on names, types and counts; the AI is not involved. Every element carries
the reason it was drafted (``evidence["why"]``).
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from lumida.discovery.catalog import Catalog, ColumnInfo, TableInfo
from lumida.graph.models import SemanticKind, TypeFamily
from lumida.semantic_layer.settings import (
    DEFAULT_SEMANTIC_LAYER_SETTINGS,
    SemanticLayerSettings,
)

# A trusted relationship: (child table, child columns, parent table, parent columns).
Link = tuple[str, tuple[str, ...], str, tuple[str, ...]]

TIME_FAMILIES = (TypeFamily.DATE, TypeFamily.TIMESTAMP)
NUMBER_FAMILIES = (TypeFamily.INTEGER, TypeFamily.DECIMAL, TypeFamily.FLOAT)
# Tables that hold data (views aren't profiled, so there's too little to go on).
DRAFTED_TABLE_KINDS = ("table", "materialized_view", "foreign_table")

# Names (snake_case, matched as whole words at the end) of columns that identify or
# encode something rather than measure it.
_ID_LIKE = re.compile(
    r"(^|_)(id|uuid|guid|no|nr|num|number|code|key|ref|seq|sequence|version|rank|position"
    r"|sort|year|month|week|day|hour|zip|postal|postcode|phone|fax|lat|latitude|lon|lng"
    r"|longitude)$"
)
# Numbers to average rather than add up.
_AVERAGE_LIKE = re.compile(
    r"(^|_)(rate|ratio|pct|percent|percentage|score|rating|price|unit_price|age|margin)$"
)
# Whole numbers that are amounts (else whole-number columns are treated as codes/ids).
_AMOUNT_LIKE = re.compile(
    r"(^|_)(qty|quantity|amount|amt|units|count|cnt|total|cost|value|points|minutes"
    r"|seconds|hours|duration|weight|grams|kg|lbs|ml|liters|cm|mm|km|bytes|cents|balance|sold"
    r"|stock|items|visits|clicks|views)$"
)
# Column names that announce personal data (the PII map from `lumida pii` catches the
# rest by value): left out of the draft unless the settings include PII.
_PERSONAL = re.compile(
    r"(^|_)(e_?mail|phone|mobile|tel|telephone|fax|ssn|first_name|last_name|middle_name"
    r"|full_name|surname|given_name|birth_?date|dob|street|address|line_?[12]|ip_address"
    r"|passport|iban|card_number|password|pwd)($|_)"
)
# Unique text columns that still make good dimensions: labels of a lookup table.
_LABEL = re.compile(r"(^|_)(name|title|label)$")
# Default-time preferences: when a row happened, not when it was last touched.
_EVENT_TIME = re.compile(
    r"(created|ordered|order_date|placed|booked|inserted|occurred|happened|signed_up|joined"
    r"|registered|paid|invoiced|shipped|sold|date)"
)
_NOT_EVENT_TIME = re.compile(
    r"(updated|modified|changed|deleted|removed|expire|expiry|valid_to|end|birth|dob"
    r"|last_|next_|due|loaded|refreshed|synced|ingested|etl)"
)


@dataclass(frozen=True)
class DraftElement:
    kind: SemanticKind
    table: str  # "schema.table"
    column: str | None  # None for elements of the whole table (row count)
    role: str  # primary | foreign | time | categorical | count | sum | average
    name: str
    definition: dict[str, Any]
    why: str


@dataclass
class Draft:
    elements: list[DraftElement] = field(default_factory=list)
    # Tables left out, with the reason ("no data", "a view").
    skipped: dict[str, str] = field(default_factory=dict)

    def of(self, table: str) -> list[DraftElement]:
        return [e for e in self.elements if e.table == table]


def snake(name: str) -> str:
    """``OrderDate`` / ``INV_LINE`` / ``order-date`` -> ``order_date`` / ``inv_line``."""
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name.strip())
    text = re.sub(r"[^0-9a-zA-Z]+", "_", text).strip("_").lower()
    text = re.sub(r"_+", "_", text)
    if not text:
        return "x"
    return text if text[0].isalpha() else f"x_{text}"


def singular(name: str) -> str:
    """Rough English singular of the last word: ``customers`` -> ``customer``."""
    head, _, last = name.rpartition("_")
    if last.endswith("ies") and len(last) > 4:
        last = last[:-3] + "y"
    elif last.endswith(("sses", "xes", "ches", "shes")):
        last = last[:-2]
    elif last.endswith("s") and not last.endswith(("ss", "us", "is")) and len(last) > 3:
        last = last[:-1]
    return f"{head}_{last}" if head else last


def entity_names(tables: Iterable[TableInfo]) -> dict[str, str]:
    """A unique entity name per table: the singular of its name, with the schema in
    front where two tables would get the same one."""
    wanted = {t.ref: singular(snake(t.name)) for t in tables}
    counts: dict[str, int] = {}
    for name in wanted.values():
        counts[name] = counts.get(name, 0) + 1
    by_ref: dict[str, str] = {}
    for ref, name in wanted.items():
        schema = ref.rsplit(".", 1)[0]
        by_ref[ref] = name if counts[name] == 1 else f"{snake(schema)}_{name}"
    return by_ref


def draft_semantic_layer(
    catalog: Catalog,
    links: Iterable[Link],
    *,
    pii: frozenset[tuple[str, str]] = frozenset(),
    candidate_keys: frozenset[tuple[str, str]] = frozenset(),
    settings: SemanticLayerSettings = DEFAULT_SEMANTIC_LAYER_SETTINGS,
) -> Draft:
    """The draft for a whole source. ``links`` should be the relationships a person can
    trust (declared or confirmed); ``pii`` holds (table, column) pairs with personal data;
    ``candidate_keys`` the columns of relationships still waiting for review, which are
    keys, not things to slice by or add up (they become joins once confirmed)."""
    draft = Draft()
    tables = []
    for ref in sorted(catalog.tables):
        table = catalog.tables[ref]
        if table.kind not in DRAFTED_TABLE_KINDS:
            draft.skipped[ref] = f"a {table.kind.replace('_', ' ')}: not profiled"
        elif not table.columns:
            draft.skipped[ref] = "no columns"
        else:
            tables.append(table)
    names = entity_names(tables)
    primary = {t.ref: _primary_key(t) for t in tables}
    links_by_child: dict[str, list[Link]] = {}
    for link in links:
        links_by_child.setdefault(link[0], []).append(link)

    metric_names: set[str] = set()
    for table in tables:
        other_keys = {c for t, c in candidate_keys if t == table.ref}
        draft.elements += _draft_table(
            table,
            names,
            primary,
            links_by_child.get(table.ref, []),
            pii,
            settings,
            metric_names,
            other_keys,
        )
    return draft


def _draft_table(
    table: TableInfo,
    names: dict[str, str],
    primary: dict[str, str | None],
    links: list[Link],
    pii: frozenset[tuple[str, str]],
    settings: SemanticLayerSettings,
    metric_names: set[str],
    other_keys: set[str],
) -> list[DraftElement]:
    out: list[DraftElement] = []
    used: set[str] = set()  # element names within this table (dbt wants them unique)
    entity = names[table.ref]
    key = primary[table.ref]
    keys: set[str] = set(table.primary_key) | {c for k in table.declared_keys() for c in k}
    keys |= other_keys

    if key is not None:
        why = (
            "the table's primary key"
            if table.primary_key == (key,)
            else "unique and always filled, so it identifies a row"
        )
        out.append(
            _element(SemanticKind.ENTITY, table, key, "primary", entity, {"type": "primary"}, why)
        )
        used.add(entity)

    # Foreign entities: single-column links to another table's primary key.
    # The column named after the table it links to (customer_id) gets the plain entity
    # name; others to the same table (billing_customer_id) are named after themselves.
    ordered = sorted(links, key=lambda x: (_link_stem(x[1][0]) != names.get(x[2]), x[1]))
    for _child, child_cols, parent, parent_cols in ordered:
        keys.update(child_cols)
        if len(child_cols) != 1 or parent not in primary or primary[parent] != parent_cols[0]:
            continue
        child_column = child_cols[0]
        if child_column == key:
            continue  # one-to-one extension table: its own key already joins
        name = names[parent]
        if name in used:  # a second link to the same table, e.g. billing and shipping
            name = _unique(_link_stem(child_column) or name, used)
        used.add(name)
        out.append(
            _element(
                SemanticKind.ENTITY,
                table,
                child_column,
                "foreign",
                name,
                {"type": "foreign", "references": parent},
                f"links to {parent}.{parent_cols[0]}",
            )
        )
    for fk in table.foreign_keys:
        keys.update(fk.get("columns", []))

    def usable(column: ColumnInfo) -> bool:
        if column.name in keys:
            return False
        if settings.include_pii:
            return True
        return (table.ref, column.name) not in pii and not _PERSONAL.search(snake(column.name))

    columns = [table.columns[n] for n in sorted(table.columns) if usable(table.columns[n])]

    # Dimensions need a primary entity (dbt); without a single-column key, add
    # `primary_entity` on export (see export_dbt) so they can still be used.
    time_columns = [c for c in columns if c.family in TIME_FAMILIES]
    default_time = _default_time(time_columns)
    for column in time_columns:
        name = _unique(snake(column.name), used)
        definition: dict[str, Any] = {"type": "time", "granularity": settings.time_granularity}
        why = f"{_a(column.family.value)} column"
        if column is default_time:
            definition["default_time"] = True
            why += "; the table's main time (when a row happened), so metrics count along it"
        out.append(
            _element(SemanticKind.DIMENSION, table, column.name, "time", name, definition, why)
        )

    categorical = [c for c in columns if _categorical(c, settings)]
    for column in categorical:
        name = _unique(snake(column.name), used)
        out.append(
            _element(
                SemanticKind.DIMENSION,
                table,
                column.name,
                "categorical",
                name,
                {"type": "categorical"},
                _categorical_why(column),
            )
        )

    if default_time is None:
        return out  # dbt aggregates metrics along a time; nothing to count along here
    count_name = _metric_name(f"{entity}_count", entity, metric_names)
    out.append(
        _element(
            SemanticKind.METRIC,
            table,
            None,
            "count",
            count_name,
            {"agg": "count", "description": f"Number of rows in {table.ref}"},
            "every table with a time can be counted",
        )
    )
    chosen = {c.name for c in categorical}
    for column in columns:
        agg = _aggregation(column, chosen)
        if agg is None:
            continue
        stem = snake(column.name)
        prefix = "total" if agg == "sum" else "average"
        wanted = stem if stem.startswith(f"{prefix}_") else f"{prefix}_{stem}"
        name = _metric_name(wanted, entity, metric_names)
        verb = "Sum" if agg == "sum" else "Average"
        out.append(
            _element(
                SemanticKind.METRIC,
                table,
                column.name,
                agg,
                name,
                {"agg": agg, "description": f"{verb} of {table.ref}.{column.name}"},
                f"{_a(column.family.value)} column that "
                + ("adds up (amount, quantity)" if agg == "sum" else "is averaged (price, rate)"),
            )
        )
    return out


def _element(
    kind: SemanticKind,
    table: TableInfo,
    column: str | None,
    role: str,
    name: str,
    definition: dict[str, Any],
    why: str,
) -> DraftElement:
    return DraftElement(kind, table.ref, column, role, name, definition, why)


def _primary_key(table: TableInfo) -> str | None:
    """The single column that identifies a row: the declared primary key, a declared
    unique key, or an id-like column that is unique and never empty."""
    if len(table.primary_key) == 1:
        return table.primary_key[0]
    if table.primary_key:
        return None  # composite: rows are identified by several columns together
    for key in table.unique_keys:
        if len(key) == 1 and not table.columns[key[0]].is_nullable:
            return key[0]
    for name in sorted(table.columns, key=lambda n: (snake(n) != "id", n)):
        column = table.columns[name]
        if (
            _ID_LIKE.search(snake(name))
            and column.effectively_unique
            and (column.null_count == 0 or not column.is_nullable)
        ):
            return name
    return None


def _default_time(columns: list[ColumnInfo]) -> ColumnInfo | None:
    def rank(c: ColumnInfo) -> tuple[int, int, int, float, str]:
        name = snake(c.name)
        null_rate = (c.null_count or 0) / c.row_count if c.row_count else 1.0
        return (
            0 if _NOT_EVENT_TIME.search(name) else 1,
            1 if _EVENT_TIME.search(name) else 0,
            1 if re.search(r"(_at|_on|_ts|time)$", name) else 0,
            -null_rate,
            name,
        )

    usable = [c for c in columns if c.row_count is None or c.non_null != 0]
    return max(usable, key=rank) if usable else None


def _categorical(column: ColumnInfo, settings: SemanticLayerSettings) -> bool:
    if column.family is TypeFamily.BOOLEAN:
        return True
    distinct = column.distinct_count
    if distinct is None or distinct == 0:
        return False
    name = snake(column.name)
    if column.family is TypeFamily.STRING:
        if (column.avg_length or 0) > settings.max_categorical_avg_length:
            return False  # notes and descriptions, not categories
        if distinct > settings.max_categorical_values or distinct == 1:
            return False
        return _LABEL.search(name) is not None or _repeats(column, settings)
    if column.family is TypeFamily.INTEGER:
        return (
            1 < distinct <= settings.max_integer_codes
            and _repeats(column, settings)
            and not _amount_like(name)
            and not _ID_LIKE.search(name)
        )
    return False


def _repeats(column: ColumnInfo, settings: SemanticLayerSettings) -> bool:
    """Values repeat across rows (a category), rather than being nearly all different
    (an identifier or free text)."""
    if column.distinct_count is None or not column.non_null:
        return False
    return column.distinct_count / column.non_null <= settings.max_categorical_share


def _amount_like(name: str) -> bool:
    """Whole numbers that count or measure something: by name (``qty``, ``total``) or a
    plural last word (``lifetime_orders``, ``visits``)."""
    last = name.rsplit("_", 1)[-1]
    plural = last.endswith("s") and not last.endswith(("ss", "us", "is")) and len(last) > 3
    return _AMOUNT_LIKE.search(name) is not None or plural


def _categorical_why(column: ColumnInfo) -> str:
    if column.family is TypeFamily.BOOLEAN:
        return "a true/false column"
    return f"{column.distinct_count} different values, so it groups rows"


def _aggregation(column: ColumnInfo, categorical: set[str]) -> str | None:
    if column.family not in NUMBER_FAMILIES or column.name in categorical:
        return None
    name = snake(column.name)
    if _ID_LIKE.search(name):
        return None
    if _AVERAGE_LIKE.search(name):
        return "average"
    if column.family is TypeFamily.INTEGER and not _amount_like(name):
        return None  # most whole-number columns that aren't amounts are codes or ids
    return "sum"


def _link_stem(column: str) -> str:
    """``billing_customer_id`` -> ``billing_customer``."""
    return snake(re.sub(r"(?i)_?(id|no|key)$", "", column))


def _a(word: str) -> str:
    return f"an {word}" if word[:1] in "aeiou" else f"a {word}"


def _unique(name: str, used: set[str]) -> str:
    candidate, n = name, 2
    while candidate in used:
        candidate, n = f"{name}_{n}", n + 1
    used.add(candidate)
    return candidate


def _metric_name(wanted: str, entity: str, taken: set[str]) -> str:
    """Metric names are global in dbt: put the entity in front on a clash."""
    if wanted in taken and not wanted.startswith(f"{entity}_"):
        wanted = f"{entity}_{wanted}"
    return _unique(wanted, taken)

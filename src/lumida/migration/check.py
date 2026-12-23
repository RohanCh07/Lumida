"""The migration check (0.6): did every row of the old database arrive, unchanged, in the
new one? For each table of a reconciliation pair, both databases hash their rows in place
and only bucket hashes travel; buckets that differ are split until they're small, and only
then are the keys of the differing rows read (see ``ingestion/sql/hashing.py``).

A row is *missing* (in the old database, not the new), *extra* (only in the new), or
*changed* (same key, different values). Two rows whose differences cancel out in a sum
are still caught: it's the rows that are compared, not totals.
"""

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from lumida.discovery.catalog import Catalog, TableInfo, load_catalog
from lumida.graph.models import DataSource, MigrationCheck, ReconciliationPair, utcnow
from lumida.ingestion.scan import AdapterFactory, open_adapter
from lumida.ingestion.sql.hashing import HashColumn, HashTable
from lumida.reconcile.run import ReconcileResult, table_pairs
from lumida.reconcile.settings import ReconcileSettings

HEX_DIGITS = 32  # an md5 in hex
CHUNK = 1000  # bucket prefixes per query (bind-parameter limits)


def _chunks(items: list[str]) -> list[list[str]]:
    return [items[i : i + CHUNK] for i in range(0, len(items), CHUNK)] or [[""]]


def _buckets(
    h: "Hasher", t: HashTable, prefixes: list[str], width: int
) -> dict[str, tuple[int, str]]:
    out: dict[str, tuple[int, str]] = {}
    for chunk in _chunks(prefixes):
        out.update(h.bucket_hashes(t, chunk, width))
    return out


def _rows(h: "Hasher", t: HashTable, prefixes: list[str], limit: int) -> dict[str, str]:
    out: dict[str, str] = {}
    for chunk in _chunks(prefixes):
        if len(out) >= limit:
            break
        out.update(h.row_hashes(t, chunk, limit - len(out)))
    return out


class MigrationSettings(BaseModel):
    first_width: int = Field(2, ge=1, le=4)  # hex characters: 2 = 256 buckets to start
    step: int = Field(2, ge=1, le=4)  # characters added per split
    split_until_rows: int = Field(500, ge=1)  # a bucket this small is compared row by row
    max_rows_read: int = Field(200_000, ge=1)  # keys read out per table, at most
    max_keys_reported: int = Field(100, ge=0)  # per kind (missing, extra, changed)
    trim_strings: bool = True
    ignore_columns: list[str] = Field(default_factory=list)  # e.g. updated_at, etl_loaded_at


class Hasher(Protocol):
    def bucket_hashes(
        self, table: HashTable, prefixes: list[str], width: int
    ) -> dict[str, tuple[int, str]]: ...

    def row_hashes(self, table: HashTable, prefixes: list[str], limit: int) -> dict[str, str]: ...


@dataclass
class TableCheck:
    left: str
    right: str
    key: list[str] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    rows_left: int = 0
    rows_right: int = 0
    matched: int = 0
    missing: int = 0
    extra: int = 0
    changed: int = 0
    sample_missing: list[str] = field(default_factory=list)
    sample_extra: list[str] = field(default_factory=list)
    sample_changed: list[str] = field(default_factory=list)
    note: str | None = None  # why it wasn't (fully) checked
    complete: bool = True  # False = too many differences to list them all

    @property
    def identical(self) -> bool:
        return self.note is None and self.complete and not (self.missing or self.extra
                                                            or self.changed)  # fmt: skip


def _side(table: TableInfo, key: list[str], columns: list[str], trim: bool) -> HashTable:
    by_lower = {c.lower(): table.columns[c] for c in table.columns}

    def col(name: str) -> HashColumn:
        c = by_lower[name.lower()]
        return HashColumn(c.name, c.family, c.native_type)

    return HashTable(table.schema_name, table.name, tuple(col(k) for k in key),
                     tuple(col(c) for c in columns), trim)  # fmt: skip


def plan_table(
    left: TableInfo, right: TableInfo, settings: MigrationSettings
) -> tuple[TableCheck, HashTable | None, HashTable | None]:
    """Which key and columns to compare: the left table's primary key (or its first unique
    key), present on both sides, and every other column both have (minus ignored ones)."""
    check = TableCheck(left=left.ref, right=right.ref)
    right_names = {c.lower() for c in right.columns}
    keys = [list(left.primary_key), *[list(u) for u in left.unique_keys]]
    key = next((k for k in keys if k and all(c.lower() in right_names for c in k)), None)
    if key is None:
        check.note = "no primary or unique key on both sides; compare it by hand"
        return check, None, None
    ignored = {c.lower() for c in settings.ignore_columns} | {c.lower() for c in key}
    columns = [c for c in left.columns if c.lower() in right_names and c.lower() not in ignored]
    check.key, check.columns = key, columns
    return (check, _side(left, key, columns, settings.trim_strings),
            _side(right, key, columns, settings.trim_strings))  # fmt: skip


def compare_table(
    check: TableCheck,
    left: Hasher,
    lt: HashTable,
    right: Hasher,
    rt: HashTable,
    settings: MigrationSettings,
) -> TableCheck:
    prefixes, width = [""], settings.first_width
    to_rows: list[str] = []
    first = True
    while prefixes:
        lb = _buckets(left, lt, prefixes, width)
        rb = _buckets(right, rt, prefixes, width)
        if first:
            check.rows_left = sum(n for n, _ in lb.values())
            check.rows_right = sum(n for n, _ in rb.values())
            first = False
        deeper = []
        for b in sorted(set(lb) | set(rb)):
            if lb.get(b) == rb.get(b):
                check.matched += lb[b][0]
                continue
            biggest = max(lb.get(b, (0, ""))[0], rb.get(b, (0, ""))[0])
            if biggest <= settings.split_until_rows or width >= HEX_DIGITS:
                to_rows.append(b)
            else:
                deeper.append(b)
        prefixes, width = deeper, min(HEX_DIGITS, width + settings.step)
    _compare_rows(check, left, lt, right, rt, to_rows, settings)
    return check


def _compare_rows(
    check: TableCheck,
    left: Hasher,
    lt: HashTable,
    right: Hasher,
    rt: HashTable,
    buckets: list[str],
    settings: MigrationSettings,
) -> None:
    budget = settings.max_rows_read
    # Buckets of different widths are read in groups of the same width.
    by_width: dict[int, list[str]] = {}
    for b in buckets:
        by_width.setdefault(len(b), []).append(b)
    for group in by_width.values():
        if budget <= 0:
            check.complete = False
            break
        lrows = _rows(left, lt, group, budget)
        rrows = _rows(right, rt, group, budget)
        if len(lrows) >= budget or len(rrows) >= budget:
            check.complete = False
        budget -= max(len(lrows), len(rrows))
        cap = settings.max_keys_reported
        for k in sorted(set(lrows) | set(rrows)):
            if k not in rrows:
                check.missing += 1
                if len(check.sample_missing) < cap:
                    check.sample_missing.append(k)
            elif k not in lrows:
                check.extra += 1
                if len(check.sample_extra) < cap:
                    check.sample_extra.append(k)
            elif lrows[k] != rrows[k]:
                check.changed += 1
                if len(check.sample_changed) < cap:
                    check.sample_changed.append(k)
            else:
                check.matched += 1


@dataclass
class MigrationResult:
    pair: str
    tables: list[TableCheck]
    unmatched: list[str]

    @property
    def safe(self) -> bool:
        return not self.unmatched and all(t.identical for t in self.tables)

    def summary(self) -> str:
        rows = sum(t.rows_left for t in self.tables)
        bad = [t for t in self.tables if not t.identical]
        text = (f"{self.pair}: {len(self.tables)} tables, {rows:,} rows checked; "
                f"{sum(t.missing for t in self.tables):,} missing, "
                f"{sum(t.extra for t in self.tables):,} extra, "
                f"{sum(t.changed for t in self.tables):,} changed")  # fmt: skip
        if self.unmatched:
            n = len(self.unmatched)
            text += f"; {n} table{' has' if n == 1 else 's have'} no copy"
        if self.safe:
            return text + "; safe to cut over"
        return text + f"; {len(bad)} table{' differs' if len(bad) == 1 else 's differ'}"


def run_migration_check(
    session: Session,
    pair: ReconciliationPair,
    *,
    by: str,
    settings: MigrationSettings | None = None,
    adapter_factory: AdapterFactory = open_adapter,
    progress: Callable[[str], None] | None = None,
) -> tuple[MigrationCheck, MigrationResult]:
    """Check every table of the pair (from the latest scans' structure) and store the result."""
    settings = settings or MigrationSettings()
    left_source = session.get_one(DataSource, pair.left_source_id)
    right_source = session.get_one(DataSource, pair.right_source_id)
    left, right = load_catalog(session, left_source), load_catalog(session, right_source)
    record = MigrationCheck(tenant_id=pair.tenant_id, pair_id=pair.id, requested_by=by,
                            settings=settings.model_dump(mode="json"))  # fmt: skip
    session.add(record)
    session.flush()
    result = MigrationResult(pair.name, [], [])
    try:
        with adapter_factory(left_source) as la, adapter_factory(right_source) as ra:
            for lref, rref in _pairs(pair, left, right, result):
                check, lt, rt = plan_table(left.tables[lref], right.tables[rref], settings)
                if lt is not None and rt is not None:
                    compare_table(check, la, lt, ra, rt, settings)  # type: ignore[arg-type]
                result.tables.append(check)
                if progress:
                    progress(f"{lref}: {'same' if check.identical else 'differs'}")
    except Exception as exc:
        record.status, record.error = "failed", f"{type(exc).__name__}: {exc}"[:500]
        record.finished_at = utcnow()
        record.tables = [asdict(t) for t in result.tables]
        session.flush()
        raise
    record.status, record.finished_at = "done", utcnow()
    record.tables = [asdict(t) for t in result.tables] + [
        asdict(TableCheck(left=u, right="", note="no copy in the new database"))
        for u in result.unmatched
    ]
    session.flush()
    return record, result


def _pairs(
    pair: ReconciliationPair, left: Catalog, right: Catalog, result: MigrationResult
) -> list[tuple[str, str]]:
    found = ReconcileResult(pair.name)
    pairs = table_pairs(left, right, ReconcileSettings.model_validate(pair.settings), found)
    result.unmatched = list(found.unmatched)
    return pairs


def check_tables(record: MigrationCheck) -> list[TableCheck]:
    return [TableCheck(**{k: v for k, v in t.items() if k in TableCheck.__dataclass_fields__})
            for t in record.tables]  # fmt: skip


def as_json(t: TableCheck) -> dict[str, Any]:
    return {**asdict(t), "identical": t.identical}


def is_safe(record: MigrationCheck) -> bool:
    return record.status == "done" and all(t.identical for t in check_tables(record))


def latest_checks(
    session: Session, pair: ReconciliationPair, limit: int = 20
) -> list[MigrationCheck]:
    query = (
        select(MigrationCheck)
        .where(MigrationCheck.pair_id == pair.id)
        .order_by(MigrationCheck.started_at.desc())
        .limit(limit)
    )
    return list(session.scalars(query))

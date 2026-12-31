"""Columns stored as the wrong type: dates kept as text or as a number like 20240131,
numbers and yes/no kept as text, money kept as a rounded (floating-point) number.

Works from the first scan, because it asks what the values *look like*, not what changed.
Two sources of evidence:

- **the values**, for text and number columns: how many match each way of writing a date, a
  number and so on. Counted inside the database on a bounded sample; no value leaves it.
- **the name and the measurements we already have**: a column called ``is_active`` that only
  holds 0 and 1, or a price in a floating-point column.

Being wrong here costs trust, so digits alone are not enough: phone numbers, postal codes,
article numbers, keys, and anything with leading zeros are text on purpose and left alone.

Severity: low when every value can be read as the better type (untidy, not broken); medium
when some can't, when dates are written in several ways, or for money in floating point.
A condition: resolved when the column's type is changed.
"""

from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from lumida.detection.recording import latest_run_id, record_finding, resolve_finding
from lumida.detection.settings import DEFAULT_DETECTION_SETTINGS, DetectionSettings
from lumida.discovery.catalog import ColumnInfo, TableInfo, load_catalog
from lumida.discovery.naming import KEY_WORDS, tokens
from lumida.graph.models import (
    ACTIVE_FINDING_STATUSES,
    DataSource,
    Finding,
    FindingCategory,
    IngestionRun,
    SourceKind,
    TypeFamily,
    finding_fingerprint,
    utcnow,
)
from lumida.ingestion.base import KeyRef, PiiCounts
from lumida.ingestion.scan import AdapterFactory, open_adapter
from lumida.ingestion.sql.pii import RegexNotSupportedError
from lumida.rules.store import known_links

WRONG_TYPE = "wrong_type"

# --- ways of writing a value -----------------------------------------------------------------
# The same regular-expression subset as the personal-data patterns (Postgres, MySQL 8,
# Oracle, Snowflake and Python read it alike). Each matches the whole value; spaces around
# it are allowed because CHAR columns pad with them.


def _date(sep: str) -> str:
    """Year-month-day with a real month and a day that month can have."""
    return (
        f"(19|20)[0-9][0-9]{sep}"
        f"((0[13578]|1[02]){sep}(0[1-9]|[12][0-9]|3[01])"
        f"|(0[469]|11){sep}(0[1-9]|[12][0-9]|30)"
        f"|02{sep}(0[1-9]|[12][0-9]))"
    )


_CLOCK = "([01][0-9]|2[0-3]):[0-5][0-9](:[0-5][0-9]([.,][0-9]+)?)?"
_ZONE = " ?(Z|UTC|[+-][0-9]{2}(:?[0-9]{2})?)?"
_SEP = "[/.-]"
_YEAR = "((19|20)[0-9]{2}|[0-9]{2})"
_LOW = "(0?[1-9]|1[0-2])"  # could be a day or a month
_HIGH = "(1[3-9]|2[0-9]|3[01])"  # can only be a day
_MONTH = "([Jj][Aa][Nn]|[Ff][Ee][Bb]|[Mm][Aa][Rr]|[Aa][Pp][Rr]|[Mm][Aa][Yy]|[Jj][Uu][Nn]|"
_MONTH += "[Jj][Uu][Ll]|[Aa][Uu][Gg]|[Ss][Ee][Pp]|[Oo][Cc][Tt]|[Nn][Oo][Vv]|[Dd][Ee][Cc])"
_JSON_GAP = "[ \t\r\n]*"


def _whole(pattern: str) -> str:
    return f"^ *({pattern}) *$"


DATE, MOMENT, TIME = TypeFamily.DATE, TypeFamily.TIMESTAMP, TypeFamily.TIME
INTEGER, DECIMAL, BOOLEAN = TypeFamily.INTEGER, TypeFamily.DECIMAL, TypeFamily.BOOLEAN
UUID, JSON = TypeFamily.UUID, TypeFamily.JSON
FAMILIES_OF_TEXT = (TypeFamily.STRING,)

BLANK, LEADING_ZERO = "blank", "leading_zero"
DAY_FIRST, MONTH_FIRST, EITHER_ORDER = "day_first", "month_first", "day_or_month_first"
YES_NO_PAIRS = ("true_false", "yes_no", "y_n", "t_f", "one_zero")


@dataclass(frozen=True)
class Format:
    name: str
    family: TypeFamily  # what the value really is
    shown_as: str  # for people: "2024-01-31"
    pattern: str


DATE_FORMATS: tuple[Format, ...] = (
    Format("year_first", DATE, "2024-01-31", _whole(f"{_date('-')}|{_date('/')}|{_date('[.]')}")),
    Format("compact", DATE, "20240131", _whole(_date(""))),
    # 13/01/2024 can only be day first, 01/13/2024 only month first, 05/06/2024 either.
    Format(DAY_FIRST, DATE, "31/01/2024", _whole(f"{_HIGH}{_SEP}{_LOW}{_SEP}{_YEAR}")),
    Format(MONTH_FIRST, DATE, "01/31/2024", _whole(f"{_LOW}{_SEP}{_HIGH}{_SEP}{_YEAR}")),
    Format(EITHER_ORDER, DATE, "05/06/2024", _whole(f"{_LOW}{_SEP}{_LOW}{_SEP}{_YEAR}")),
    Format("month_name", DATE, "31-Jan-2024",
           _whole(f"[0-3]?[0-9][ -]{_MONTH}[A-Za-z]*[ -]{_YEAR}")),
    Format("date_and_time", MOMENT, "2024-01-31 14:05:00",
           _whole(f"({_date('-')}|{_date('/')})[ T]{_CLOCK}{_ZONE}")),
)  # fmt: skip
TIME_FORMATS = (Format("time", TIME, "14:05", _whole(_CLOCK)),)
NUMBER_FORMATS: tuple[Format, ...] = (
    Format("whole_number", INTEGER, "1250", _whole("[+-]?[0-9]{1,18}")),
    Format("decimal_point", DECIMAL, "12.50", _whole("[+-]?[0-9]{1,15}[.][0-9]+")),
    Format("decimal_comma", DECIMAL, "12,50", _whole("[+-]?[0-9]{1,15},[0-9]{1,2}")),
    Format("thousands", DECIMAL, "1,250.00", _whole("[+-]?[0-9]{1,3}(,[0-9]{3})+([.][0-9]+)?")),
    Format("with_currency", DECIMAL, "$12.50", _whole("[+-]?[$€£₹] ?[0-9][0-9.,]*")),
)
OTHER_FORMATS = (
    Format("uuid", UUID, "a UUID",
           _whole("[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")),
    # {"..., {}, [{, ["... or []: how JSON starts, and hardly anything else does.
    Format("json", JSON, "JSON",
           f'^{_JSON_GAP}([{{]{_JSON_GAP}["}}]|\\[{_JSON_GAP}([{{"]|\\[|\\]))'),
)  # fmt: skip
YES_NO_FORMATS = (
    Format("true_false", BOOLEAN, "true / false", _whole("[Tt][Rr][Uu][Ee]|[Ff][Aa][Ll][Ss][Ee]")),
    Format("yes_no", BOOLEAN, "yes / no", _whole("[Yy][Ee][Ss]|[Nn][Oo]")),
    Format("y_n", BOOLEAN, "Y / N", _whole("[YyNn]")),
    Format("t_f", BOOLEAN, "T / F", _whole("[TtFf]")),
    Format("one_zero", BOOLEAN, "1 / 0", _whole("[01]")),
)
TEXT_FORMATS = (
    *DATE_FORMATS, *TIME_FORMATS, *NUMBER_FORMATS, *OTHER_FORMATS, *YES_NO_FORMATS,
)  # fmt: skip
TEXT_PATTERNS = {f.name: f.pattern for f in TEXT_FORMATS} | {
    BLANK: "^ *$",
    LEADING_ZERO: "^ *0[0-9]+ *$",
}
# Number columns, read as text. 20240131.0 is how some drivers print a whole decimal.
UNIX_SECONDS, UNIX_MILLIS = "unix_seconds", "unix_milliseconds"
NUMBER_COLUMN_FORMATS = (
    Format("compact", DATE, "20240131", f"^{_date('')}([.]0+)?$"),
    Format(UNIX_SECONDS, MOMENT, "1706709900 (seconds since 1970)",
           "^(9[0-9]{8}|[1-3][0-9]{9})([.]0+)?$"),
    Format(UNIX_MILLIS, MOMENT, "1706709900000 (milliseconds since 1970)",
           "^(9[0-9]{11}|[1-3][0-9]{12})([.]0+)?$"),
)  # fmt: skip
NUMBER_PATTERNS = {f.name: f.pattern for f in NUMBER_COLUMN_FORMATS}
_SHOWN = {f.name: f.shown_as for f in (*TEXT_FORMATS, *NUMBER_COLUMN_FORMATS)}

# --- names -----------------------------------------------------------------------------------

# Digits under these names are labels, not amounts: nobody adds up phone numbers.
_LABEL_WORDS = KEY_WORDS | {
    "sku", "zip", "postal", "postcode", "pin", "phone", "mobile", "tel", "telephone", "fax",
    "cell", "version", "barcode", "ean", "upc", "gtin", "isbn", "account", "iban", "card", "ssn",
    "vat", "gst", "license", "licence", "serial", "tracking", "token", "hash", "uid", "guid",
    "passport", "room", "house", "flight", "extension", "external",
}  # fmt: skip
_TIME_WORDS = frozenset(
    {"date", "time", "timestamp", "at", "on", "created", "updated", "modified", "epoch", "ts",
     "expires", "expiry", "expire", "seen", "login"}
)  # fmt: skip
_MONEY_WORDS = frozenset(
    {"amount", "price", "cost", "revenue", "salary", "wage", "fee", "tax", "balance", "discount",
     "refund", "payment", "subtotal", "charge", "budget", "money", "premium", "invoice"}
)  # fmt: skip
_NOT_MONEY = frozenset(
    {"rate", "ratio", "pct", "percent", "percentage", "score", "count", "quantity", "avg",
     "average", "probability", "weight", "factor"}
)  # fmt: skip
_FLAG_STARTS = frozenset({"is", "has", "can", "should", "allow", "allows"})
_FLAG_WORDS = frozenset(
    {"flag", "active", "enabled", "disabled", "deleted", "archived", "verified", "locked",
     "visible", "hidden", "approved", "subscribed"}
)  # fmt: skip
# Databases with their own yes/no type (MySQL's BOOLEAN is a number; Oracle's is too new).
_HAS_BOOLEAN = frozenset({SourceKind.POSTGRES, SourceKind.SNOWFLAKE, SourceKind.SQLSERVER})

_WHAT = {
    DATE: "dates", MOMENT: "dates with a time", TIME: "times of day", INTEGER: "whole numbers",
    DECIMAL: "numbers", BOOLEAN: "yes/no values", UUID: "UUIDs", JSON: "JSON",
}  # fmt: skip
_WHY = {
    DATE: "Stored like this they sort and compare wrongly, date functions don't work, and "
    "nothing stops an impossible date.",
    TIME: "Stored as text they can't be compared or added up reliably.",
    INTEGER: "Stored as text, 10 sorts before 9, totals need a conversion that can fail, and "
    "nothing stops a value that isn't a number.",
    BOOLEAN: "A yes/no type can't hold a third spelling.",
    UUID: "Stored as text they take more than twice the space and compare more slowly.",
    JSON: "Stored as text, nothing checks that it can be read, and it can't be searched.",
}
_WHY[MOMENT], _WHY[DECIMAL] = _WHY[DATE], _WHY[INTEGER]
_TYPE_NAMES: dict[TypeFamily, dict[SourceKind, str]] = {
    DATE: {},
    MOMENT: {
        SourceKind.POSTGRES: "timestamptz", SourceKind.MYSQL: "datetime",
        SourceKind.SQLSERVER: "datetime2", SourceKind.SNOWFLAKE: "timestamp_tz",
    },
    TIME: {SourceKind.ORACLE: "interval day to second"},
    INTEGER: {SourceKind.ORACLE: "number(18)", SourceKind.SNOWFLAKE: "number(18, 0)"},
    DECIMAL: {
        SourceKind.POSTGRES: "numeric", SourceKind.ORACLE: "number",
        SourceKind.SNOWFLAKE: "number(18, 2)",
    },
    BOOLEAN: {SourceKind.SQLSERVER: "bit"},
    UUID: {
        SourceKind.SQLSERVER: "uniqueidentifier", SourceKind.MYSQL: "binary(16)",
        SourceKind.ORACLE: "raw(16)",
    },
    JSON: {
        SourceKind.POSTGRES: "jsonb", SourceKind.SNOWFLAKE: "variant",
        SourceKind.SQLSERVER: "nvarchar(max) with an ISJSON check",
    },
}  # fmt: skip
_PLAIN_TYPE = {
    DATE: "date", MOMENT: "timestamp", TIME: "time", INTEGER: "bigint", DECIMAL: "decimal",
    BOOLEAN: "boolean", UUID: "uuid", JSON: "json",
}  # fmt: skip
# Rewriting a UUID column is only worth suggesting where the database has the type.
_HAS_UUID = frozenset({SourceKind.POSTGRES, SourceKind.SQLSERVER})


def type_name(family: TypeFamily, kind: SourceKind) -> str:
    return _TYPE_NAMES[family].get(kind, _PLAIN_TYPE[family])


# --- judging (pure) --------------------------------------------------------------------------


@dataclass(frozen=True)
class Verdict:
    family: TypeFamily  # the type the values really are
    filled: int = 0  # values checked, blank ones aside (0 = judged without reading values)
    readable: int = 0
    formats: dict[str, int] = field(default_factory=dict)  # way of writing -> values
    blank: int = 0
    mixed: bool = False  # written in several ways, or day/month order contradicts itself
    money: bool = False

    @property
    def unreadable(self) -> int:
        return self.filled - self.readable

    @property
    def broken(self) -> bool:
        return self.unreadable > 0 or self.mixed or self.money


def judge_text(
    column: ColumnInfo,
    non_null: int,
    hits: dict[str, int],
    s: DetectionSettings,
    *,
    is_key: bool = False,
    kind: SourceKind = SourceKind.POSTGRES,
) -> Verdict | None:
    """What a text column really holds, if nearly all of its values agree. None = text."""
    blank = hits.get(BLANK, 0)
    filled = non_null - blank
    distinct = column.distinct_count
    if filled < s.wrong_type_min_values or (distinct is not None and distinct < 2):
        return None

    def of(formats: tuple[Format, ...]) -> dict[str, int]:
        return {f.name: hits[f.name] for f in formats if hits.get(f.name)}

    def verdict(family: TypeFamily, found: dict[str, int], *, mixed: bool = False) -> Verdict:
        return Verdict(family, filled, sum(found.values()), found, blank, mixed)

    def nearly_all(found: dict[str, int]) -> bool:
        return sum(found.values()) >= s.wrong_type_min_share * filled

    words = set(tokens(column.name))
    dates = of(DATE_FORMATS) if "version" not in words else {}  # 4.10.21 is a release
    if nearly_all(dates) and (distinct is None or distinct > 2):
        moment = dates.get("date_and_time", 0) > 0.5 * filled
        return verdict(MOMENT if moment else DATE, dates, mixed=_mixed_dates(dates, filled, s))
    times = of(TIME_FORMATS)
    if nearly_all(times) and (distinct is None or distinct > 2):
        return verdict(TIME, times)
    for f in OTHER_FORMATS:
        found = of((f,))
        if nearly_all(found) and (f.family is not UUID or kind in _HAS_UUID):
            return verdict(f.family, found)
    if kind in _HAS_BOOLEAN and distinct is not None and distinct <= 4:
        for f in YES_NO_FORMATS:  # one spelling must cover every value: "no" is also Norway
            if hits.get(f.name) == filled:
                return verdict(BOOLEAN, of((f,)))
    if is_key or words & _LABEL_WORDS or hits.get(LEADING_ZERO):
        return None  # digits, but a label: phone numbers, postal codes, article numbers
    numbers = of(NUMBER_FORMATS)
    enough_different = distinct is None or distinct >= s.wrong_type_min_numbers
    if nearly_all(numbers) and enough_different:
        whole = set(numbers) == {"whole_number"}
        comma_and_point = "decimal_comma" in numbers and bool(
            {"decimal_point", "thousands"} & set(numbers)
        )
        return verdict(INTEGER if whole else DECIMAL, numbers, mixed=comma_and_point)
    return None


def _mixed_dates(found: dict[str, int], filled: int, s: DetectionSettings) -> bool:
    if found.get(DAY_FIRST) and found.get(MONTH_FIRST):
        return True  # 13/01 and 01/13 in one column: nobody can tell what 05/06 means
    numeric = (DAY_FIRST, MONTH_FIRST, EITHER_ORDER)  # one way of writing
    ways = {"numeric" if name in numeric else name: 0 for name in found}
    for name, n in found.items():
        ways["numeric" if name in numeric else name] += n
    return sum(1 for n in ways.values() if n >= s.wrong_type_mixed_share * filled) > 1


def worth_reading(column: ColumnInfo) -> bool:
    """Could this number column hold dates? By its largest value, which is already known."""
    if column.family not in (TypeFamily.INTEGER, TypeFamily.DECIMAL, TypeFamily.FLOAT):
        return False
    try:
        largest = float(column.max_repr or "")
    except ValueError:
        return False
    return 19_000_101 <= largest <= 20_991_231 or 9e8 <= largest < 4e9 or 9e11 <= largest < 4e12


def judge_number(
    column: ColumnInfo, non_null: int, hits: dict[str, int], s: DetectionSettings
) -> Verdict | None:
    """Dates kept in a number column: 20240131, or seconds since 1970 (only when the name
    speaks of a time: ten digits are also a phone number)."""
    distinct = column.distinct_count
    if non_null < s.wrong_type_min_values or (distinct is not None and distinct <= 2):
        return None
    words = set(tokens(column.name))
    for f in NUMBER_COLUMN_FORMATS:
        n = hits.get(f.name, 0)
        if n < s.wrong_type_min_share * non_null:
            continue
        if f.family is MOMENT and not words & _TIME_WORDS:
            continue
        return Verdict(f.family, non_null, n, {f.name: n})
    return None


def judge_by_name(column: ColumnInfo, kind: SourceKind, s: DetectionSettings) -> Verdict | None:
    """What the name and the stored measurements already tell, without reading values."""
    words = tokens(column.name)
    if (column.non_null or 0) < s.wrong_type_min_values:
        return None
    if column.family is TypeFamily.FLOAT:
        money = bool(set(words) & _MONEY_WORDS) or words == ["total"]
        if money and not set(words) & _NOT_MONEY:
            return Verdict(DECIMAL, money=True)
    if column.family is TypeFamily.INTEGER and kind in _HAS_BOOLEAN:
        flag = bool(words) and (words[0] in _FLAG_STARTS or bool(set(words) & _FLAG_WORDS))
        if flag and (column.min_repr, column.max_repr) == ("0", "1"):
            return Verdict(BOOLEAN)
    return None


# --- running ---------------------------------------------------------------------------------


@dataclass
class ColumnTypeResult:
    tables: int = 0
    columns: int = 0
    opened: int = 0
    refreshed: int = 0
    resolved: int = 0
    skipped: str | None = None  # why values couldn't be read on this database
    errors: dict[str, str] = field(default_factory=dict)

    def summary(self) -> str:
        text = (
            f"{self.columns} columns in {self.tables} tables: +{self.opened} stored as the "
            f"wrong type, {self.refreshed} still are, -{self.resolved} resolved"
        )
        if self.skipped:
            text += f"; by name only ({self.skipped})"
        return text + (f"; {len(self.errors)} tables could not be read" if self.errors else "")


def check_column_types(
    session: Session,
    source: DataSource,
    *,
    adapter_factory: AdapterFactory = open_adapter,
    now: datetime | None = None,
    settings: DetectionSettings = DEFAULT_DETECTION_SETTINGS,
) -> ColumnTypeResult:
    """``lumida run``'s ``types`` step. Stamped with the latest scan's time."""
    now = (
        now
        or session.scalar(
            select(IngestionRun.started_at)
            .where(IngestionRun.data_source_id == source.id)
            .order_by(IngestionRun.started_at.desc())
            .limit(1)
        )
        or utcnow()
    )
    catalog = load_catalog(session, source)
    keys: dict[str, set[str]] = {}
    for child, child_cols, parent, parent_cols in known_links(session, catalog):
        keys.setdefault(child, set()).update(child_cols)
        keys.setdefault(parent, set()).update(parent_cols)
    active = set(
        session.scalars(
            select(Finding.fingerprint).where(
                Finding.data_source_id == source.id,
                Finding.check_name == WRONG_TYPE,
                Finding.status.in_(ACTIVE_FINDING_STATUSES),
            )
        )
    )
    result = ColumnTypeResult()
    run_id = latest_run_id(session, source)
    tables = [t for t in catalog.tables.values() if t.kind == "table" and t.estimated_rows]
    if not tables:
        return result
    with adapter_factory(source) as adapter:
        for table in sorted(tables, key=lambda t: t.ref):
            declared = {c for key in table.declared_keys() for c in key}
            in_keys = declared | keys.get(table.ref, set())
            text = [c for c in table.columns.values() if c.family in FAMILIES_OF_TEXT]
            numbers = [
                c for c in table.columns.values() if c.name not in in_keys and worth_reading(c)
            ]
            verdicts: dict[str, Verdict | None] = {
                c.name: judge_by_name(c, source.kind, settings) for c in table.columns.values()
            }
            unread: set[str] = set()  # not re-checked, so their findings stay as they are
            for columns, patterns in ((text, TEXT_PATTERNS), (numbers, NUMBER_PATTERNS)):
                if not columns:
                    continue
                names = tuple(c.name for c in columns)
                key = KeyRef(table.schema_name, table.name, names, table.estimated_rows)
                counts: PiiCounts | None = None
                if result.skipped is None:
                    try:
                        counts = adapter.scan_formats(
                            key, patterns, settings.wrong_type_sample_rows
                        )
                    except RegexNotSupportedError as exc:
                        result.skipped = str(exc)
                    except DBAPIError as exc:
                        result.errors[table.ref] = str(exc.orig or exc).splitlines()[0][:300]
                if counts is None:
                    unread.update(names)
                    continue
                for c in columns:
                    non_null, hits = counts.non_null[c.name], counts.matches[c.name]
                    if patterns is TEXT_PATTERNS:
                        found = judge_text(
                            c, non_null, hits, settings,
                            is_key=c.name in in_keys, kind=source.kind,
                        )  # fmt: skip
                    else:
                        found = judge_number(c, non_null, hits, settings)
                    verdicts[c.name] = found or verdicts[c.name]
            result.tables += 1
            result.columns += len(table.columns)
            for name, verdict in verdicts.items():
                column = table.columns[name]
                fp = finding_fingerprint(WRONG_TYPE, column.column_key)
                if verdict is not None:
                    created = _record(
                        session, source, table, column, verdict, settings, now, run_id, fp
                    )
                    result.opened += created
                    result.refreshed += not created
                elif fp in active and name not in unread:
                    result.resolved += (
                        resolve_finding(session, source.tenant_id, fp, now) is not None
                    )
    return result


def _record(
    session: Session, source: DataSource, table: TableInfo, column: ColumnInfo, v: Verdict,
    s: DetectionSettings, now: datetime, run_id: object, fingerprint: str,
) -> bool:  # fmt: skip
    title, description = describe(table.ref, column, v, source.kind)
    _, created = record_finding(
        session,
        source=source,
        fingerprint=fingerprint,
        category=FindingCategory.STRUCTURAL,
        check_name=WRONG_TYPE,
        severity=s.severity_wrong_type_broken if v.broken else s.severity_wrong_type,
        title=title,
        description=description,
        evidence={
            "stored_as": column.native_type,
            "suggested_type": type_name(v.family, source.kind),
            "values_are": _WHAT[v.family],
            **(
                {
                    "checked_values": v.filled,
                    "readable_values": v.readable,
                    "unreadable_values": v.unreadable,
                    "blank_values": v.blank,
                    "written_as": {_SHOWN[name]: n for name, n in v.formats.items()},
                    "threshold_share": s.wrong_type_min_share,
                    "sample_rows_limit": s.wrong_type_sample_rows,
                }
                if v.filled
                else {"judged_by": "the column's name, type and measurements"}
            ),
        },
        now=now,
        run_id=run_id,  # type: ignore[arg-type]
        asset_key=table.asset_key,
        column_key=column.column_key,
    )
    return created


def describe(ref: str, column: ColumnInfo, v: Verdict, kind: SourceKind) -> tuple[str, str]:
    where, better = f"{ref}.{column.name}", type_name(v.family, kind)
    if v.money:
        return (
            f"Money in {where} is stored as a rounded number ({column.native_type})",
            f"{where} looks like an amount of money, but {column.native_type} can't hold most "
            "cents exactly: 0.10 + 0.20 becomes 0.30000000000000004. Totals drift and don't "
            f"match other systems. Suggested type: {better}, with a fixed number of decimals.",
        )
    if not v.filled:
        return (
            f"Yes/no values in {where} are stored as a number ({column.native_type})",
            f"{where} only holds 0 and 1. {_WHY[v.family]} Suggested type: {better}.",
        )
    stored = "text" if column.family in FAMILIES_OF_TEXT else "a number"
    title = f"{_WHAT[v.family][0].upper()}{_WHAT[v.family][1:]} in {where} are stored as {stored}"
    if v.unreadable:
        title += f", and {v.unreadable:,} of {v.filled:,} can't be read"
    elif v.mixed:
        title += ", written in several ways"
    ways = ", ".join(
        f"{_SHOWN[n]} ({c:,})" for n, c in sorted(v.formats.items(), key=lambda i: -i[1])
    )
    description = (
        f"{v.readable:,} of {v.filled:,} filled values checked in {where} are "
        f"{_WHAT[v.family]}, but the column's type is {column.native_type}. "
        f"Written like: {ways}. {_WHY[v.family]}"
    )
    if v.formats.get(DAY_FIRST) and v.formats.get(MONTH_FIRST):
        description += (
            " Some values can only be day first and others only month first, so a value like "
            "05/06/2024 could mean two different days."
        )
    if v.unreadable:
        description += (
            f" {v.unreadable:,} values don't fit and need fixing before the type can be changed."
        )
    description += f" Suggested type: {better}. Counted inside the database; no value was read out."
    return title, description

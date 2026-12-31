"""Rows per day, by a date or time column, counted inside the database.

One query per table: how many rows each day has, and how many of them leave each of the
given columns empty. Counts and days only. Used by both adapters, so a table's recent past
can be read from its own dates before Lumida has watched it for a week.
"""

from datetime import date, datetime
from typing import Any

from sqlalchemy import Connection, Date, bindparam, cast, func, select

from lumida.ingestion.base import DayCounts, KeyRef
from lumida.ingestion.sql.queries import sql_table


def rows_per_day_query(
    table: KeyRef, clock: str, since: date, timezone: str | None, dialect: str
) -> Any:
    """``timezone``: turn moments into days in this zone (Postgres ``timestamptz`` columns;
    None = use the column's own date)."""
    t = sql_table(table.schema, table.table, (clock, *table.columns))
    moment = t.c[clock]
    local = func.timezone(timezone, moment) if timezone and dialect == "postgresql" else moment
    # Oracle's DATE keeps the time of day, so it has to be cut off explicitly.
    day = func.trunc(local) if dialect == "oracle" else cast(local, Date)
    # The day is worked out in a subquery, so GROUP BY repeats no bind parameters.
    rows = (
        select(day.label("day_"), *[t.c[c].label(f"c{i}") for i, c in enumerate(table.columns)])
        .where(moment >= bindparam("since", since, type_=Date))
        .subquery("s")
    )
    counts = [func.count(rows.c[f"c{i}"]).label(f"n{i}") for i in range(len(table.columns))]
    return select(rows.c.day_, func.count().label("rows_"), *counts).group_by(rows.c.day_)


def rows_per_day(
    conn: Connection, table: KeyRef, clock: str, since: date, timezone: str | None, dialect: str
) -> list[DayCounts]:
    out = []
    for row in conn.execute(rows_per_day_query(table, clock, since, timezone, dialect)).mappings():
        day, total = row["day_"], int(row["rows_"])
        if day is None:
            continue
        empty = {c: total - int(row[f"n{i}"]) for i, c in enumerate(table.columns)}
        out.append(DayCounts(day.date() if isinstance(day, datetime) else day, total, empty))
    return sorted(out, key=lambda d: d.day)

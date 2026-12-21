"""Row hashes for the migration check (0.6), computed inside each database.

Every row becomes two hashes: one of its key (which *bucket* it falls in: the first hex
characters of ``md5(key)``) and one of the key plus the compared columns. Only bucket
counts and combined hashes come back, and, for the few small buckets that differ, the key
text and row hash of each row in them. Never a column value other than the key.

Values are normalised to the same text on every engine before hashing: NULL as ``\\N``,
numbers without trailing zeros, timestamps as UTC ``YYYY-MM-DD HH:MM:SS.ffffff``, booleans
as ``1``/``0``, strings right-trimmed (setting). Postgres and MySQL are supported; other
databases raise ``HashingNotSupportedError`` until they have been checked on real data.
"""

from dataclasses import dataclass

from sqlalchemy import Connection, text

from lumida.graph.models import TypeFamily

NULL_MARK = "\\N"
DIALECTS = frozenset({"postgresql", "mysql"})


class HashingNotSupportedError(NotImplementedError):
    pass


@dataclass(frozen=True)
class HashColumn:
    name: str
    family: TypeFamily
    native_type: str = ""


@dataclass(frozen=True)
class HashTable:
    schema: str
    table: str
    key: tuple[HashColumn, ...]
    columns: tuple[HashColumn, ...]  # compared columns (not the key)
    trim_strings: bool = True


def _norm(q: str, c: HashColumn, dialect: str, trim: bool) -> str:
    f = c.family
    if dialect == "postgresql":
        if f in (TypeFamily.INTEGER, TypeFamily.DECIMAL, TypeFamily.FLOAT):
            expr = f"trim_scale({q}::numeric)::text"
        elif f is TypeFamily.TIMESTAMP:
            zoned = "with time zone" in c.native_type or c.native_type.endswith("tz")
            src = f"({q} AT TIME ZONE 'UTC')" if zoned else q
            expr = f"to_char({src}, 'YYYY-MM-DD HH24:MI:SS.US')"
        elif f is TypeFamily.DATE:
            expr = f"to_char({q}, 'YYYY-MM-DD')"
        elif f is TypeFamily.BOOLEAN:
            expr = f"CASE WHEN {q} THEN '1' ELSE '0' END"
        elif f is TypeFamily.STRING and trim:
            expr = f"rtrim({q}::text)"
        else:
            expr = f"{q}::text"
    else:  # mysql
        if f in (TypeFamily.DECIMAL, TypeFamily.FLOAT):
            raw = f"CAST({q} AS CHAR)"
            expr = (f"CASE WHEN LOCATE('.', {raw}) > 0 THEN TRIM(TRAILING '.' FROM "
                    f"TRIM(TRAILING '0' FROM {raw})) ELSE {raw} END")  # fmt: skip
        elif f is TypeFamily.TIMESTAMP:
            expr = f"DATE_FORMAT({q}, '%Y-%m-%d %H:%i:%s.%f')"
        elif f is TypeFamily.DATE:
            expr = f"DATE_FORMAT({q}, '%Y-%m-%d')"
        elif f is TypeFamily.BOOLEAN:
            expr = f"CASE WHEN {q} THEN '1' ELSE '0' END"
        elif f is TypeFamily.STRING and trim:
            expr = f"TRIM(TRAILING ' ' FROM {q})"
        else:
            expr = f"CAST({q} AS CHAR)"
    # MySQL reads a backslash in a string literal as an escape; Postgres doesn't.
    mark = NULL_MARK.replace("\\", "\\\\") if dialect == "mysql" else NULL_MARK
    return f"COALESCE({expr}, '{mark}')"


def _parts(conn: Connection, t: HashTable) -> tuple[str, str, str]:
    """Table, key and row expressions. Names are quoted by the database's own identifier
    rules and every value is a bind parameter, so no text from the data enters the SQL."""
    dialect = conn.dialect.name
    if dialect not in DIALECTS:
        raise HashingNotSupportedError(f"the migration check doesn't support {dialect} yet")
    quote = conn.dialect.identifier_preparer.quote
    table = f"{quote(t.schema)}.{quote(t.table)}" if t.schema else quote(t.table)
    norm = [_norm(quote(c.name), c, dialect, t.trim_strings) for c in t.key]
    rest = [_norm(quote(c.name), c, dialect, t.trim_strings) for c in t.columns]
    sep = "'|'"
    key = f"CONCAT_WS({sep}, {', '.join(norm)})" if len(norm) > 1 else norm[0]
    row = f"CONCAT_WS({sep}, {', '.join(norm + rest)})"
    return table, key, row


def _session(conn: Connection) -> None:
    if conn.dialect.name == "mysql":
        # Session settings only: long enough to combine a bucket's hashes, and UTC.
        conn.execute(text("SET SESSION group_concat_max_len = 1073741824"))
        conn.execute(text("SET SESSION time_zone = '+00:00'"))


def _bucket_filter(prefixes: list[str], width: int) -> tuple[str, dict[str, str]]:
    if not prefixes or prefixes == [""]:
        return "", {}
    names = {f"p{i}": p for i, p in enumerate(prefixes)}
    plen = len(prefixes[0])
    ins = ", ".join(f":{n}" for n in names)
    return f"WHERE SUBSTRING(kh, 1, {plen}) IN ({ins})", names


def bucket_hashes(
    conn: Connection, t: HashTable, prefixes: list[str], width: int
) -> dict[str, tuple[int, str]]:
    """``{bucket: (rows, combined hash)}`` for the buckets ``width`` hex characters long
    under ``prefixes`` (all of the same length; ``[""]`` = the whole table)."""
    _session(conn)
    table, key, row = _parts(conn, t)
    where, params = _bucket_filter(prefixes, width)
    if conn.dialect.name == "postgresql":
        combine = "md5(string_agg(rh, '' ORDER BY rh))"
    else:
        combine = "MD5(GROUP_CONCAT(rh ORDER BY rh SEPARATOR ''))"
    b = f"SUBSTRING(kh, 1, {int(width)})"
    rows = f"SELECT MD5({key}) AS kh, MD5({row}) AS rh FROM {table}"  # noqa: S608
    sql = f"SELECT {b} AS b, COUNT(*) AS n, {combine} AS d FROM ({rows}) r {where} GROUP BY {b}"  # noqa: S608
    return {b: (int(n), d) for b, n, d in conn.execute(text(sql), params)}


def row_hashes(conn: Connection, t: HashTable, prefixes: list[str], limit: int) -> dict[str, str]:
    """``{key text: row hash}`` for the rows in the buckets ``prefixes``, at most ``limit``.
    The key text is the only thing read out (the IDs of the rows that differ)."""
    _session(conn)
    table, key, row = _parts(conn, t)
    where, params = _bucket_filter(prefixes, 0)
    rows = f"SELECT {key} AS k, MD5({key}) AS kh, MD5({row}) AS rh FROM {table}"  # noqa: S608
    sql = f"SELECT k, rh FROM ({rows}) r {where} ORDER BY k LIMIT {int(limit)}"  # noqa: S608
    return {k: rh for k, rh in conn.execute(text(sql), params)}

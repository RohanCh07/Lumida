"""Who can read which tables and columns, from Postgres's own catalog: roles, role
membership, and the SELECT grants (``aclexplode`` of table and column ACLs, including the
owner's default privileges). Names only; no data is read."""

from sqlalchemy import Connection, text

from lumida.ingestion.base import GrantReading, RoleInfo, TableGrants

READ_ALL_ROLES = ("pg_read_all_data",)

ROLES_SQL = text("""
SELECT r.rolname, r.rolcanlogin, r.rolsuper,
       coalesce(array_agg(g.rolname) FILTER (WHERE g.rolname IS NOT NULL), '{}') AS member_of
FROM pg_roles r
LEFT JOIN pg_auth_members m ON m.member = r.oid
LEFT JOIN pg_roles g ON g.oid = m.roleid
WHERE r.rolname !~ '^pg_' OR r.rolname = ANY(:read_all)
GROUP BY r.rolname, r.rolcanlogin, r.rolsuper
""")

TABLES_SQL = text("""
SELECT n.nspname, c.relname, pg_get_userbyid(c.relowner) AS owner, c.relrowsecurity,
       coalesce(array_agg(DISTINCT coalesce(r.rolname, 'PUBLIC'))
                FILTER (WHERE a.privilege_type = 'SELECT'), '{}') AS readers
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
LEFT JOIN LATERAL aclexplode(coalesce(c.relacl, acldefault('r', c.relowner))) a ON true
LEFT JOIN pg_roles r ON r.oid = a.grantee
WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') AND n.nspname = ANY(:schemas)
GROUP BY n.nspname, c.relname, c.relowner, c.relrowsecurity
""")

COLUMNS_SQL = text("""
SELECT n.nspname, c.relname, att.attname,
       array_agg(DISTINCT coalesce(r.rolname, 'PUBLIC')) AS readers
FROM pg_attribute att
JOIN pg_class c ON c.oid = att.attrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
CROSS JOIN LATERAL aclexplode(att.attacl) a
LEFT JOIN pg_roles r ON r.oid = a.grantee
WHERE att.attacl IS NOT NULL AND a.privilege_type = 'SELECT' AND NOT att.attisdropped
  AND n.nspname = ANY(:schemas)
GROUP BY n.nspname, c.relname, att.attname
""")


def read_grants(conn: Connection, tables: list[str]) -> GrantReading:
    """Grants on ``tables`` ("schema.table"), plus every role and its memberships."""
    wanted = set(tables)
    schemas = sorted({t.rpartition(".")[0] for t in wanted})
    roles = [
        RoleInfo(name=name, can_login=login, superuser=sup, member_of=tuple(sorted(member_of)),
                 reads_all=bool(set(member_of) & set(READ_ALL_ROLES)))
        for name, login, sup, member_of in conn.execute(ROLES_SQL,
                                                        {"read_all": list(READ_ALL_ROLES)})
    ]  # fmt: skip
    column_readers: dict[str, dict[str, tuple[str, ...]]] = {}
    for schema, table, column, readers in conn.execute(COLUMNS_SQL, {"schemas": schemas}):
        column_readers.setdefault(f"{schema}.{table}", {})[column] = tuple(sorted(readers))
    found = []
    for schema, table, owner, rls, readers in conn.execute(TABLES_SQL, {"schemas": schemas}):
        ref = f"{schema}.{table}"
        if ref in wanted:
            found.append(TableGrants(table=ref, owner=owner, readers=tuple(sorted(readers)),
                                     column_readers=column_readers.get(ref, {}),
                                     row_security=bool(rls)))  # fmt: skip
    return GrantReading(roles=roles, tables=sorted(found, key=lambda t: t.table))

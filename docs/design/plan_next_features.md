# Plan: migration check, personal-data and access report, whole-database map

**Status:** built 2026-12-21 (on the PR branch, awaiting review), in the order 6, 5, 4,
followed by plain-English questions and single sign-on (see *What was built* at the end).
The plan below is kept as written on 2026-12-16. Each part keeps Lumida's rules:
read-only against customer databases, compute inside them, only names, numbers and IDs
come out, deterministic checks, AI only proposes. Effort assumes one developer who knows
the codebase; each part ends with "done when" and passing tests, as usual.

Order I'd build them in: **6 (map) → 5 (PII and access) → 4 (migration check)**. The map is
the smallest and makes every demo better; the PII report reuses the audit report from
0.5; the migration check is the biggest, and the one a customer pays for separately.

---

## 4. Migration check before cut-over (about 2 weeks)

**Problem.** A team moving from Oracle or SQL Server to Postgres (or to a new schema)
needs proof that every row arrived unchanged before they switch. `reconcile` today
compares *aggregates* from the nightly scans (row counts, null rates, min/max, sums), so
it can say "orders has 12 fewer rows" but not *which* 12, and two different rows with the
same totals slip through.

**Approach: key-level hashing inside each database.** For each table pair, each side
computes, in its own engine, one hash per row of its key plus the compared columns, then
groups the keys into buckets (`hash(key) mod B`) and returns one combined hash and count
per bucket. Only bucket hashes cross the wire. Buckets that match are done; a bucket that
differs is split again (`B` buckets of that bucket), down to a few hundred keys, and only
then are the **keys** (not the values) of differing rows read back. Thousands of rows
differ, a few hundred bytes move; no row values leave either database.

Values are normalized before hashing so engines agree: numbers cast to a fixed-scale
text, timestamps to UTC ISO text, strings trimmed per a setting, NULL as a marker. That
normalization is the hard part and is written per dialect.

**Code.**

| Where | What |
|---|---|
| `ingestion/base.py` | `SourceAdapter.bucket_hashes(table: KeyRef, columns: list[str], buckets: int, within: BucketPath \| None) -> list[BucketHash]` and `.keys_in_bucket(table, path, limit) -> list[tuple]` |
| `ingestion/postgres/`, `ingestion/sql/` | Per-dialect SQL: `md5(concat_ws('|', ...))` (Postgres), `HASHBYTES('MD5', CONCAT_WS(...))` (SQL Server), `STANDARD_HASH` (Oracle), `MD5` (MySQL, Snowflake). Bucket = first 8 hex chars as integer mod B. Read-only transaction and statement timeout as today. |
| `migration/normalize.py` | One expression builder per dialect and `TypeFamily` (sqlglot for quoting); the unit tests prove the same value gives the same text on every engine. |
| `migration/run.py` | `check_migration(session, pair, tables, settings) -> MigrationResult`: walk tables, bisect differing buckets, classify keys as *missing on the right*, *extra on the right*, *changed*. Resumable: progress kept per table so a 2-hour check can continue after a restart. |
| `graph/models/migration.py` + migration 0010 | `migration_check` (pair, started/finished, status, settings) and `migration_table_result` (table pair, rows each side, matched, missing, extra, changed, sample keys capped at 100 per kind). Not findings: a migration check is a one-off report, not a nightly problem. |
| `migration/cli.py` | `lumida migration check PAIR [--tables ...] [--columns-ignore ...] [--resume]`, `lumida migration report PAIR --out FILE` (HTML, the audit report's renderer and styles). |
| `api/` + web | `POST /pairs/{name}/migration-checks` (a job, like *Run now*), `GET .../migration-checks/{id}`; a *Migration* tab on the pair with a progress bar per table and the report download. |
| `onboarding/jobs.py` | New `JobKind.MIGRATION_CHECK`; progress written into `job.result` as it goes. |
| `migration/settings.py` | `buckets=256`, `split_until_keys=500`, `max_keys_reported=100`, `trim_strings=true`, `timestamp_precision="ms"`, `float_digits=12`. |

**Tests.** testcontainers Postgres on both sides (two databases), with planted
differences: deleted rows, extra rows, one changed value, a changed value whose totals
still match (the case aggregates miss), NULL vs empty string, timestamps in different time
zones. MySQL and SQL Server through the existing SQL compilation tests until real runs.

**Done when:** on the lab copied to a second database with 50 planted differences, the
check finds all 50 with their keys and no false ones, moves less than 1 MB for 1 M rows,
and the report says "safe to cut over" only when everything matched.

**Risks.** Normalization across engines (decimal scale, collations, trailing spaces,
time zones) needs real migrations to tune, so treat the first design partner's migration
as the validation. Big tables need the hash computed on a read replica.

---

## 5. Personal-data and access report (about 1 week)

**Problem.** "Where does personal data live, and who can read it?" is the first question
in a GDPR / India DPDP / SOC 2 review. Lumida already knows the first half: the PII scan
stores per-column shares in `column_profile.extra["pii"]` and raises findings for personal
data in unexpected columns. The second half (which database roles and users can `SELECT`
those columns) isn't read yet.

**Code.**

| Where | What |
|---|---|
| `ingestion/base.py` | `SourceAdapter.read_grants(tables: list[KeyRef]) -> list[Grant]` with `Grant(grantee, kind: user\|role, privilege, table, column: str \| None, via_role: str \| None, is_superuser: bool)`. |
| `ingestion/postgres/grants.py` | `information_schema.role_table_grants` + `role_column_grants`, `pg_roles` (superuser, `rolinherit`), role membership expanded with a recursive CTE on `pg_auth_members`, `PUBLIC` grants, row-level security flag from `pg_class.relrowsecurity`. |
| `ingestion/sql/grants.py` | MySQL `information_schema.TABLE_PRIVILEGES/COLUMN_PRIVILEGES/SCHEMA_PRIVILEGES`; SQL Server `sys.database_permissions` + `sys.database_role_members`; Oracle `ALL_TAB_PRIVS` + `DBA_ROLE_PRIVS` when visible; Snowflake `SHOW GRANTS ON TABLE`. Each returns "can't see grants" rather than failing when the read-only login lacks the view. |
| `semantic/access.py` | Joins PII columns with grants: for each PII column, who can read it (direct, through which role, or as a superuser). Flags: `PUBLIC` can read personal data; a login that isn't a person (app user) can read card numbers; more than N grantees on a sensitive column. These become findings in category `semantic` with checks `pii_public_access`, `pii_wide_access` (deterministic, thresholds in `semantic/settings.py`). |
| `graph/models` + migration | `access_grant` snapshot per run (grantee, table key, column key, privilege, via): kept for history so "who gained access last week" is answerable, like schema versions. |
| `audit/report.py` | A `PersonalDataAccess` section: per PII column, the kinds and share, the number of people/roles who can read it, the flags. `lumida audit --pii` writes only this part (the compliance hand-out). |
| web | *Personal data* tab on a database: columns, kinds, who can read them; filters by kind and by grantee. |
| pipeline | Read grants in the `semantic` step (cheap catalog queries). |

**Tests.** Postgres container with roles, nested role membership, column grants, `PUBLIC`
grant, RLS on one table; unit tests for the joining and the flags; SQL compilation tests
for the other dialects.

**Done when:** on the lab with planted grants (a `PUBLIC` grant on `customers`, a reporting
role with access to card numbers) the report lists every grantee correctly, raises both
findings, and the audit `--pii` page is something a DPO could sign.

**Out of scope:** application-level permissions (who can see what in the app), masking.

---

## 6. Whole-database relationship map and column history (about 1 week)

**Problem.** The web app shows one table's links at a time, and column measurements
(null rate, distinct values, min/max over time) are stored but not shown. Both are open
backlog items, and both make the product easier to understand in a first demo.

**Code.**

| Where | What |
|---|---|
| `api/routes.py` | `GET /sources/{name}/map`: nodes (table, schema, rows, health score, open problems by severity) and edges (child cols, parent cols, declared/found, status, confidence). One query each, no per-row lookups (fixes the backlog's "resolves table names row by row"). `GET /sources/{name}/tables/{schema}.{table}/columns/{column}/history?days=`: the column's profile points (null rate, distinct, min/max, mean). |
| `web/charts.js` | `graphMap(nodes, edges)`: a layered layout without a library. Tables ranked by their longest chain of parents (sources left, facts right), Barycenter ordering within a layer to reduce crossings, SVG with pan/zoom (pointer events + `viewBox`), nodes coloured by health, dashed edges for links Lumida found. Schemas as faint groups. Over ~150 tables: collapse to one node per schema with counts, click to expand. |
| `web/app.js` | *Relationships* tab gets a Map / List switch; clicking a table opens a side panel (health, problems, columns), clicking a link shows its evidence and Confirm / Reject. Table page (new, `#/s/{db}/t/{schema.table}`) with column list and per-column sparklines from the history endpoint (`sparkline` already exists). |
| `discovery/docs.py` | Reuse the same node/edge builder for the Markdown/Mermaid export, so the CLI docs and the web map never disagree. |
| tests | API shape test on the lab (edges match `current_relationships`); a unit test for the layering (cycles don't loop, every node placed once); a browser check of the map on the lab in the Playwright smoke run. |

**Done when:** the lab's 20-odd tables draw without overlapping labels, the hidden links
are visible as dashed lines, reviewing a link from the map works, and a column page shows
the planted NULL spike as a jump in its null-rate line.

**Out of scope:** editing relationships by drawing; lineage to dbt models or dashboards.

---

## What was built (2026-12-21)

- **6. Map and column history:** `discovery/map.py` (`database_map`, `column_history`,
  `to_mermaid`), `GET /sources/{name}/map`, `GET /sources/{name}/tables/{table}`,
  `.../columns/{column}/history`, `lumida map`, `lumida column`; an SVG map in
  `web/charts.js` (layered layout, pan and zoom, capped at 150 tables) and a table page.
- **5. Personal data and access:** grants read from `pg_roles`, `pg_auth_members` and
  `aclexplode` (`ingestion/postgres/grants.py`); `semantic/access.py` with the checks
  `pii_public_access` and `pii_wide_access` and a snapshot per run (`access_snapshot`,
  migration 0010); the report (`lumida audit --pii`, `GET .../personal-data[/report]`) and a
  *Personal data* tab. Postgres only; other databases say access is unknown.
- **4. Migration check:** per-dialect normalised row hashing (`ingestion/sql/hashing.py`,
  Postgres and MySQL), bucket splitting in `migration/check.py`, results in
  `migration_check` (migration 0011), `lumida migration check|report`, a job kind, `GET/POST
  /pairs/{name}/migration-checks` and a *Migrations* page. Needs Postgres 13+ (`trim_scale`).
- **7. Plain-English questions:** `reasoning/answers.py` builds a context from names and
  numbers only; the customer's LLM answers with citations, and answers with unknown numbers
  or citations are refused; without AI, a deterministic search. `POST /sources/{name}/ask`,
  `lumida question`.
- **8. Single sign-on:** `accounts/sso.py`, OpenID Connect authorization code + PKCE for
  Google (incl. personal Gmail) or any issuer; existing accounts by default, allowed domains,
  optional auto-created viewer/reviewer, SSO-only mode. The fourth file allowed to open
  outbound connections. No SAML; Google is off in offline mode.

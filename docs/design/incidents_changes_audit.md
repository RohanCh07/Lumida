# Incidents, "what changed just before", and the health audit report (0.5)

Three features that turn findings into work a team can act on and share. All three are
deterministic, read only the metadata store (never the customer's database), and hold
names and numbers only, never row values.

## 1. The Database Health Audit report

`lumida audit NAME [--format html|md] [--out FILE] [--run]`, the **Audit report** button on
a database's page, or `GET /api/v1/sources/{name}/audit?format=html|md`.

One self-contained page (inline styles, no scripts, nothing loaded from elsewhere; prints
to PDF from the browser) with:

- a header (engine, tables, views, schemas, runs, last run) and six figures: health,
  problems, tables watched, hidden links, personal-data columns, open incidents;
- **In short**: up to six sentences, most important first (health and trend, urgent
  problems, undeclared links, tables without a primary key, unexpected personal data,
  the table that needs the most care);
- health by schema and the ten worst tables;
- problems by kind, the 30 most severe in full (medium and worse), and the low ones
  counted by check ("13 unindexed foreign key");
- links Lumida found that the database doesn't declare, with confidence and review state;
  tables without a primary key;
- where personal data lives (from the PII scan's per-column shares);
- open incidents and what changed in the last 7 days;
- how it was measured, and the review track record (confirmed vs rejected).

`audit/report.py` gathers the facts into an `AuditReport` dataclass; `audit/render.py`
writes HTML or Markdown. Every name goes through `html.escape` (HTML) or a pipe/backtick
filter (Markdown). Served from the API with `Content-Disposition: attachment` and its own
strict CSP (`default-src 'none'; style-src 'unsafe-inline'`).

**Why:** the sales notes make a free *Database Health Audit* the way in with design
partners. This is that deliverable, one command away.

## 2. What changed just before a problem

`changes/timeline.py`. For a problem about a table: that table and the tables one link
away (declared, confirmed or proposed relationships; never rejected). For a problem about
the whole database: every table. Window: `lookback_days` (7) before the problem was first
seen, up to and including that moment (a column retyped in tonight's scan is the likeliest
cause of a problem found by tonight's checks).

| Kind | From | Shown as |
|---|---|---|
| schema | `asset*` / `asset_column*` version history | table appeared/disappeared; column added, removed, retyped, nullability, default; primary key, indexes, declared foreign keys changed |
| rows | `asset_profile` | row count moved by ≥ 50 % **and** ≥ 100 rows between two runs |
| scan | `ingestion_run` | a run failed or read only part of the database |
| deploy, etl, migration, config, other | `change_event` | what a team's CI or a person recorded |

Tables seen by the very first scan were not "created"; columns that came with their table
were not "added". Most recent first, at most `max_changes` (20), the rest counted. All
thresholds are named settings in `changes/settings.py`.

**Recording changes** Lumida can't see: `lumida change add NAME "deployed billing 2.3"
--kind deploy [--at ISO]`, or from CI with an API key:

```bash
curl -X POST "$LUMIDA/api/v1/sources/shop/changes" \
  -H "Authorization: Bearer $LUMIDA_API_KEY" -H "Content-Type: application/json" \
  -d '{"title": "deployed billing 2.3", "kind": "deploy", "details": {"commit": "'$GIT_SHA'"}}'
```

Shown on the problem page, the incident page, `lumida finding show`, `lumida incident
show`, `lumida changes NAME`, tickets, and the audit report. Table: `change_event`
(migration 0009).

**Not yet:** ranking changes by how likely they caused the problem, lineage beyond one
hop, deploy markers from GitHub/GitLab webhooks. These are the next steps of Stage 6.

## 3. Incidents

`incidents/grouping.py`, run as the pipeline step `incidents` (after `reconcile`, before
`health`), so `lumida run` and `lumida serve` group automatically.

1. Candidates: active findings not in an incident, at or above `min_severity` (medium, the
   same bar as alerts). Low ones stay on their own, so a legacy database's hundred
   unindexed columns don't become a hundred incidents.
2. Union-find over tables: same table, or tables linked within `linked_depth` (1). Problems
   about the whole database form one group.
3. A group joins an open incident covering one of its tables (or a linked table) **while
   that incident is still forming**: its newest problem appeared within `join_open_days`
   (1). A primary key missing for weeks doesn't pull tonight's problems into its incident.
   Otherwise a new incident, numbered per tenant (`pg_advisory_xact_lock` on the tenant
   keeps two databases from taking the same number).
4. Each incident's severity is its worst active problem. When every problem is resolved
   or rejected, it resolves itself; if one becomes active again, it reopens. A review in
   the web app or CLI updates the incident at once (`after_review`).
5. Titles: one problem, its title; several, "4 problems around shop.orders and 2 linked
   tables". Updated as problems join, unless a person renamed it.

People: assign an owner (any email; they needn't have a login), rename, resolve (resolves
its active problems too: a problem that comes back is new and opens a new incident),
reopen (reopens the problems resolved with it, not the rejected ones). Every action is in
the incident's `history` and the audit log.

**Tickets** (`incidents/tickets.py`): off unless `LUMIDA_TICKETS=github|jira`. GitHub
Issues (`LUMIDA_GITHUB_REPO`, a fine-grained token with *Issues: write*; GitHub Enterprise
via `LUMIDA_GITHUB_API_URL`) or Jira (`/rest/api/2/issue`; Cloud: email + API token; Server
/ Data Center: a personal access token). The ticket holds the incident's title, severity,
database, its problems' titles and tables, what changed just before, and a link back to
Lumida (`LUMIDA_PUBLIC_URL`). No redirects are followed, https only, nothing in offline
mode. This file is the third (and last) allowed to open outbound connections; the test
`test_only_three_files_can_reach_the_internet` keeps that list honest.

Interfaces: `lumida incidents [NAME] [--status]`, `lumida incident show|assign|rename|
resolve|reopen|ticket N`; `GET /incidents`, `GET /incidents/{n}`, `POST /incidents/{n}`
(`assign`, `unassign`, `rename`, `resolve`, `reopen`), `POST /incidents/{n}/ticket`; the
web app's **Incidents** page and incident page; problem pages link to their incident.
Table: `incident` + `finding.incident_id` (migration 0009, `ON DELETE SET NULL`).

**Not yet:** moving a problem between incidents, merging incidents, default owners per
table or schema, PagerDuty/Opsgenie, syncing a ticket's state back, alerts per incident
instead of per problem.

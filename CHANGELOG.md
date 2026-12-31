# Changelog

What changed in each version of Lumida, newest first. Upgrade notes say what to check
before you upgrade an install that's already running.

## Unreleased

- **The website has a new look:** black panels from top to bottom, two-tone titles, four connected steps you can open, a ring of glass cards for the eight kinds of problems that turns as you scroll over it, and real screens of the web app. The text is shorter. The web app hasn't changed.

## 0.6.0 (2026-12-23)

The first release since 0.4.1 on PyPI: it includes 0.4.2 below, and is the first one on Docker Hub.

Upgrade note: migration 0009 adds the `incident` and `change_event` tables and
`finding.incident_id`, migration 0010 adds `access_snapshot` and migration 0011 adds
`migration_check`; `lumida serve` applies them on start (or run `lumida migrate`). The
migration check needs Postgres 13 or newer on a Postgres side (it uses `trim_scale`). The
nightly run has a new step, `incidents`, between `reconcile` and `health`. Single sign-on
is off unless `LUMIDA_SSO_PROVIDER` is set.

### Changed

- **Easier to read, everywhere.** The website and the web app say things in everyday words, and yes/no questions have buttons. Names in the web app that changed: *Relationships* is now *Connections*, *Runs* is *History*, *Migrations* is *Moving databases*, *Run now* is *Check now*, *Audit report* is *Health report*. Addresses, commands and the API are the same.
- **One upright typeface.** The italic serif (Instrument Serif) is gone from the website and the shared design tokens, and the grey text has more contrast.
- **Problem titles** use plainer words: "empty values" instead of "NULLs", "got 15 new rows" and "got nothing new". An AI explanation written before the upgrade is marked as written for an earlier version of the problem until it's explained again.

### Added

- **Every problem explained in plain words.** A problem page now opens with *What this means*: what this kind of problem is, why it matters and what to do first, written for people who don't work with databases. It's fixed text for each check (`lumida/plain.py`), so it needs no AI and is always there. Also in the health report and in the API (`plain` on a finding).
- **What the words mean.** A new page in the web app, and a guide for everyone: [`docs/guide/in_plain_words.md`](docs/guide/in_plain_words.md).
- **Sign in with Google, or any OpenID Connect provider.** With `LUMIDA_SSO_PROVIDER=google` (a Google Cloud OAuth client: `LUMIDA_SSO_CLIENT_ID`, `LUMIDA_SSO_CLIENT_SECRET`) the login page has a *Sign in with Google* button that works for Google Workspace and personal Gmail accounts; `oidc` with `LUMIDA_SSO_ISSUER` does the same for Okta, Microsoft Entra ID, Keycloak or Auth0. The redirect URI to register is `<LUMIDA_PUBLIC_URL>/api/v1/auth/sso/callback`. Lumida uses the authorization-code flow with PKCE, a one-time state and nonce, and accepts only a verified email whose issuer, audience and expiry check out. By default SSO signs in people who already have a Lumida account with that email; `LUMIDA_SSO_ALLOWED_DOMAINS` (e.g. `acme.com,gmail.com`) limits which emails may sign in, and with `LUMIDA_SSO_NEW_USER_ROLE=viewer` or `reviewer` a first sign-in from a listed domain creates the account. `LUMIDA_SSO_ONLY=true` hides password login in the web app (API keys keep working). Every SSO sign-in is in the audit log. Google sign-in is off in offline mode; a provider you host yourself still works.
- **Ask in plain English.** A box at the top of each database's overview (and `lumida question SOURCE "…"`, and `POST /sources/{name}/ask`) answers questions like "what's wrong with orders?" or "which tables hold emails?" from what Lumida already knows: tables, health, problems, incidents, recent changes, links and where personal data lives. Nothing is queried in the database and no row value is sent anywhere. With AI on, the customer's own model answers in a few sentences and cites the problems, tables and incidents it used, each a link; an answer that quotes a number Lumida doesn't know, or cites something that doesn't exist, is refused. Without AI, or offline, it searches the same facts.
- **The migration check: did every row arrive?** Before switching to a new database, `lumida migration check PAIR` (or *Migrations* in the web app, or `POST /pairs/{name}/migration-checks`) compares every row of every table of a reconciliation pair, by key. Each database hashes its own rows (the key and every column both sides have, normalised so engines agree: numbers without trailing zeros, timestamps in UTC, booleans as 1/0, trailing spaces trimmed). Only bucket hashes are compared, buckets that differ are split until they're small, and only then are the keys of the rows that differ read. No other value leaves either database. The result lists rows *missing* in the new database, *extra* rows and *changed* rows with their keys, catches changes whose totals still match, and says "safe to cut over" only when everything matched. `--ignore COLUMN` leaves out columns like `etl_loaded_at`; `lumida migration report PAIR` writes the HTML page. Postgres and MySQL on either side (verified Postgres to Postgres and Postgres to MySQL); other databases say so instead of guessing.
- **Who can read personal data.** Each night, after finding the columns that hold personal data, Lumida reads the database's own roles, memberships and SELECT grants (catalog only, never data) and works out which logins can read each of those columns and how: a direct grant, a column grant, through a role, as the owner, as a superuser, or because it's granted to everyone. Two new checks: *everyone can read personal data* (a `PUBLIC` grant, high) and *too many logins can read sensitive data* (card numbers, national ids, IBANs; more than 5 logins, superusers aside, medium). Each run keeps a snapshot, so the report says who gained or lost access since the previous one. In the web app: a *Personal data* tab and an *Access report* download for a DPO or an auditor. CLI: `lumida audit SOURCE --pii`. API: `GET /sources/{name}/personal-data` and `.../personal-data/report`. Postgres first; on other databases the report says access is unknown rather than guessing.
- **A map of the whole database, and every column's history.** The *Relationships* tab opens on a map of all the tables: parents on the left and the tables that point at them on the right, foreign keys as solid lines and links Lumida found as dashed ones, each table's border coloured by its health with a dot for its open problems. Drag to move and scroll to zoom. Clicking a table shows its rows, health and problems; clicking a line shows how the link was found, with *Confirm* / *Reject*. Over 150 tables, the most linked ones are drawn and the List view has the rest. Each table has its own page (*Columns and history*) with the latest measurements of every column and, for the column you pick, its empty-value rate and distinct values over time, so a NULL spike shows as a jump. API: `GET /sources/{name}/map`, `GET /sources/{name}/tables/{schema.table}`, `GET .../columns/{column}/history`. CLI: `lumida map SOURCE` (a Mermaid diagram) and `lumida column SOURCE TABLE COLUMN`.
- **The Database Health Audit report.** `lumida audit SOURCE` (or *Audit report* on a database's page, or `GET /api/v1/sources/{name}/audit`) writes one self-contained page to share: health and its trend, a few plain sentences on what matters most, the worst tables, the most severe problems with their evidence, links between tables that the database doesn't declare, tables without a primary key, where personal data lives, open incidents and the last week's changes. It has no scripts and loads nothing from elsewhere, and it prints to PDF from the browser. `--format md` writes Markdown, and `--run` does a fresh run first. Like everything else in Lumida, it contains names and numbers only, never row values.
- **What changed just before a problem.** Every problem now shows the changes Lumida saw shortly before it was first found, on its own table and on the tables linked to it. These are schema changes (tables appearing or disappearing; columns added, removed, retyped or made nullable; primary keys, indexes and foreign keys), row-count jumps between runs, and scans that failed. Teams can add what Lumida can't see by itself, such as deploys, ETL changes and migrations, with `lumida change add` or `POST /api/v1/sources/{name}/changes` from CI with an API key. `lumida changes SOURCE` lists the last week.
- **Incidents.** After each run, related problems rated medium or worse are grouped into one incident: problems on the same table, or on tables linked to each other. An incident gets a number and can be given an owner, renamed, resolved (which resolves its problems too) or reopened. It resolves by itself when its last problem is resolved or rejected, and reopens if a problem comes back. In the web app there's a new *Incidents* page, and each problem links to its incident. On the command line: `lumida incidents`, `lumida incident show|assign|rename|resolve|reopen N`. In the API: `GET /incidents`, `GET /incidents/{n}`, `POST /incidents/{n}`.
- **Tickets in GitHub or Jira.** With `LUMIDA_TICKETS=github` (`LUMIDA_GITHUB_REPO`, `LUMIDA_GITHUB_TOKEN`) or `LUMIDA_TICKETS=jira` (`LUMIDA_JIRA_URL`, `LUMIDA_JIRA_PROJECT`, a token), an incident can open an issue in one click. The issue carries the problems' titles and tables and what changed just before, with a link back to Lumida. Tickets are off by default and never sent in offline mode. Design: `docs/design/incidents_changes_audit.md`.

- **Lumida drafts a semantic layer.** `lumida semantic draft SOURCE` turns what Lumida already knows into entities (keys and confirmed relationships), dimensions (the time a row happened, short repeating values) and metrics (row counts, sums of amounts, averages of prices), each with the reason it was drafted. Keys, free text and personal data are left out. A person approves, rejects or renames each piece (`lumida semantic list|show|approve|reject|rename`); drafting again never undoes a decision. `lumida semantic export SOURCE --out DIR` writes the approved part as dbt files in dbt's latest YAML spec (dbt 1.12+ / v2): sources, one small model per table with only the columns used, the semantic models and metrics, and a time spine. Design: `docs/design/semantic_layer.md`.

- **The website says plainly what Lumida is and walks through using it.** A new *What it is* section ("Your monitors watch the database. Lumida reads the data.") gives the four things that make it different (on your machines, read-only in place, no tests to write, a person has the last word) and the databases it works with. *Install* is now a six-step walkthrough of what happens after `lumida serve`: the setup code in the terminal, first-run setup in the browser, adding a database by its `.env` name, the first run, reviewing findings and AI-proposed rules, and the morning digest. It moves on by itself while on screen, until you pick a step.
- **An editorial layout for the website.** Numbered sections with the heading beside them, and product pictures that straighten as they scroll into view.
- **The rest of the website now matches the 3D hero.** In the hero, the beam falls onto the water and sweeps a bright scan line across the sea of values, which brighten, grow and rise as they're read. Before a wrong value lifts, a line of light runs to it across the water. Below the hero, the page is one night: frosted glass panels like the finding cards, each section lit from above as it scrolls in, a sweep of light across each product picture, a short line of light over each heading, and the eight checks read one row at a time. Security is no longer a white section, and the sign-up has the lantern's beam turning behind it.
- **The website's hero is now 3D.** A modelled lighthouse (banded tower, gallery and railing, Fresnel glass around a glowing lamp, a dark dome) stands on a rock in a sea of data values, drawn in WebGL with three.js, which the site serves itself. Its beam sweeps the night and lights the values it passes. When it finds a wrong one, it slows, the value burns amber and lifts out of its row into a finding card, and the cards gather into the morning report. The headline sits on the left and the scene on the right, and on phones the scene is above the copy. As you scroll, the copy blurs away. It shows one still frame under reduced motion, pauses off screen, and falls back to the flat 2D hero without WebGL2.
- The website's opening light is redrawn: a lamp under the headline sweeps a beam across a table of values, the values it passes glow and fade, and the beam slows on the one wrong email while a caption says what was found.
- The web app has a new layout. Pages sit on the night itself, with sections divided by hairlines instead of boxes. The side column is plain text with a small lit lamp on the current page, and the pages for one database are grouped under a database picker. The top bar floats.
- The overview opens with a written briefing: a greeting, one sentence on how things stand, and what changed since the last run, followed by the four figures in one strip and the problems that need you.
- **A redesigned website and web app.** The website opens on a lighthouse sweeping its
  beam over a sea of data until one cell flares (the problem it found), then shows that
  finding as the web app does, a statement that lights up as you read it, *How it works* in
  four chapters that scroll past one picture which changes with them (a schema map with the
  link nobody declared, the normal band, a question to answer, the morning digest), the
  eight kinds of checks each with an example of what it reports, a picture of where your
  data goes, and the lab results in one sentence. The web app uses the same design tokens (`tokens.css`,
  shared by both): larger titles and figures, rounder panels and buttons, severity shown as
  a point of light, sentence-case labels, an amber marker on the current page, evidence
  written for people (confidences as percentages, details as a list instead of raw JSON).
  Every page and feature works as before.
- Fonts (Geist, JetBrains Mono) are served by Lumida and the website themselves, so
  neither loads anything from Google Fonts; the website's content security policy now
  allows styles and fonts from its own address only.
- **A new logo:** a lighthouse whose beam is made of data, one cell burning white for
  the problem Lumida found. In the web app, the browser tab, the website and the README;
  the full set (one-colour, wordmark, PNGs) is in `website/assets/brand/`.
- **Alerts to Slack, Microsoft Teams, Discord, Google Chat or any webhook.** The webhook's
  address decides the message format. `LUMIDA_ALERT_WEBHOOK_URL` is the default for every
  database; pick another per database in the web app (*Settings* tab) or with
  `lumida source alerts NAME --webhook-ref NAME`, and send a test alert from either.
- API: `GET /webhooks`, `alert_webhook_ref` in `PATCH /sources/{name}`,
  `POST /sources/{name}/alerts/test`; sources say where their alerts go.
- `LUMIDA_PUBLIC_URL`, `LUMIDA_ALLOWED_HOSTS`, `LUMIDA_TRUSTED_PROXIES`,
  `LUMIDA_API_DOCS`, `LUMIDA_API_KEY_MAX_DAYS` and `LUMIDA_API_KEY_NEEDS_PASSWORD`
  settings (see *Security*). Each is optional; without them Lumida behaves as before.
- API keys can be given an end date when they're made (`days`); `GET /about` says
  whether this install asks for the password or caps the days.
- `make lock` and `make audit`; a weekly `pip-audit` run in CI; Dependabot.

### Security
- Failed logins are rate-limited per client address (10 a minute) and per email
  (20 an hour); successful ones never count. The failed-login counter can no longer be
  raced past the lockout, at most 4 password checks run at once, and a locked account
  answers in the same time as any other failure. A wrong current password, when
  changing it, counts towards the lockout.
- Optional, stricter API keys: `LUMIDA_API_KEY_MAX_DAYS` caps how long a key works and
  `LUMIDA_API_KEY_NEEDS_PASSWORD=true` asks for the password again before one is made.
  When changing your password you can also stop all your API keys.
- Optional host check: with `LUMIDA_PUBLIC_URL` or `LUMIDA_ALLOWED_HOSTS` set, Lumida
  answers only to known host names and IP addresses, so a web page can't reach it by
  pointing its own domain at the machine (DNS rebinding).
- Behind an HTTPS proxy (`LUMIDA_PUBLIC_URL=https://...`) the login cookie is always
  `Secure` and pages carry `Strict-Transport-Security`.
- `LUMIDA_API_DOCS=false` turns off `/api/docs` and `/api/openapi.json` (the docs page
  loads Swagger's script from a CDN).
- Minimum dependency versions exclude releases with known advisories (FastAPI,
  Starlette, h11, uvicorn, python-dotenv, PyMySQL, the Snowflake connector,
  cryptography). The image installs exact, audited versions from
  `deploy/requirements.lock` on digest-pinned base images.
- A new `.env` is written readable by its owner only (an existing one keeps its
  permissions), never half-written, and `lumida serve` warns when anyone on the machine
  can read it. Setup form values can't add lines to `.env`.
- AI requests don't follow redirects (which would carry the API key elsewhere), and
  Lumida warns when an AI key would be sent over plain `http://` across the internet.
- Setup scripts and guides show how to encrypt connections (Postgres `sslmode`, MySQL
  `ssl_ca` and `REQUIRE SSL`, a MySQL login tied to the Lumida host) as a stricter
  option; Oracle uses `READ ANY TABLE` (12c and later) instead of `SELECT ANY TABLE`.

### Fixed
- **Logging in to the web app no longer fails with an error 500** when Lumida's Postgres reads times back in a zone other than Python's own UTC (for example `Etc/UTC`, the default in the official Postgres image). The login cookie's expiry date is now always written in UTC.
- `LUMIDA_SLACK_WEBHOOK_URL` was documented but never read; it now works as the older
  name of `LUMIDA_ALERT_WEBHOOK_URL`.
- The example connection URLs for MySQL, SQL Server and Oracle used the old login name
  `aide`; they now match the setup scripts.

### Upgrade notes
- Nothing to change: every new setting is optional and the defaults keep existing
  installs, scripts and API keys working as before.
- Recommended once Lumida is reachable by name: set `LUMIDA_PUBLIC_URL` (and
  `LUMIDA_TRUSTED_PROXIES` behind a proxy). This turns on the host check; if a name you
  use then shows *Lumida doesn't answer to this address*, add it to
  `LUMIDA_ALLOWED_HOSTS`.
- The metadata store gains one table, `semantic_element` (migration 0008). `lumida serve`
  applies it on start; with `lumida api` alone, run `lumida migrate` first.

## 0.4.2 (2026-11-04)
- Web app redesign: an overview across all databases, a databases table, fleet-wide
  problems with bulk confirm and reject, a per-database overview with charts, and a
  problem page with evidence, a map of the table's links and a timeline.
- API: `GET /sources/{name}/history`; `GET /sources` adds counts by kind.

## 0.4.1 (2026-10-21)
- First-run setup in the browser: Lumida's memory via Docker or an existing Postgres,
  the first admin, protected by a one-time setup code.

## 0.4.0 (2026-10-19)
- Open source under Apache 2.0.
- Rules as code (`lumida rules export`) and `lumida check` for CI.
- `pip install lumida` and `lumida setup`; a compose file that pulls the published
  image; releases to GitHub Container Registry and PyPI.
- Bring your own AI (any OpenAI-compatible service, a local model or Gemini) and
  offline mode.

## Before 0.4.0 (2026-10-04 to 2026-10-18)
- Onboarding from the browser: add databases, test connections, *Run now*, AI jobs.
- The web app; personal logins, roles, API keys, an audit log and tenant isolation;
  the HTTP API; the self-hosted Docker package with a nightly scheduler, failure
  alerts and a health check.
- The engine: Postgres scanning, relationship discovery, the detection engine
  (structure, values, time series, row outliers), AI-proposed rules and explanations,
  questions to people, the generic SQL adapter (MySQL, SQL Server, Oracle, Snowflake),
  reconciliation, Postgres database health and the personal-data map.
- Renamed from *AI Data Engineer* (`aide`) to Lumida on 2026-10-14.

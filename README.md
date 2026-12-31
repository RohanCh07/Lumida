<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="website/assets/logo.svg">
    <img src="website/assets/logo-on-light.svg" alt="Lumida" width="360">
  </picture>
</p>

<p align="center">
  <a href="https://pypi.org/project/lumida/"><img alt="PyPI" src="https://img.shields.io/pypi/v/lumida"></a>
  <a href="LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/badge/license-Apache--2.0-blue"></a>
  <a href="https://lumida.rohanchauhan.in"><img alt="Website" src="https://img.shields.io/badge/website-lumida.rohanchauhan.in-black"></a>
</p>

# Lumida

**Light on your data.** Lumida is a nightly check-up for the information your business runs on. It looks through your databases, learns what's normal, and tells you every morning what looks wrong, in plain words and with the numbers to prove it.

- **It only looks.** Lumida reads your databases and never changes them.
- **It's private.** It runs on your own computers, and nothing is sent to us. There's no account to create.
- **You decide.** Lumida shows what it found, and you say what's a real problem.

New to databases? Start with [Lumida in plain words](docs/guide/in_plain_words.md). It takes five minutes and needs no technical knowledge.

Works with **PostgreSQL, MySQL / MariaDB, SQL Server, Oracle and Snowflake**. Open source under Apache 2.0.

```bash
pip install "lumida[all]" && lumida serve     # then open http://127.0.0.1:8000
```

![Lumida's overview: health score, open problems by severity, and what waits for your answer](docs/assets/overview.png)

<sub>Screenshots come from Lumida's built-in test lab (a simulated shop database with planted problems), not customer data.</sub>

## Why teams use it
- **No rules to write first.** Lumida works out how your tables connect and learns what a normal day looks like for each one. Useful findings arrive after the first night.
- **New tables and databases count too.** Lumida estimates a normal day from the dates already in your data, so it doesn't start from zero. For each new table it suggests rules and asks up to three short questions.
- **Evidence, not alarms.** Every problem says what it means and what to do first, with the numbers and the IDs of the rows involved. Confirm or dismiss it, and Lumida remembers.
- **Alerts where you already look.** Slack, Microsoft Teams, Discord, Google Chat or any webhook, one default or one per database, with a *Send a test alert* button.
- **AI that proposes, people who approve.** Bring any OpenAI-compatible service, a local model (Ollama, LM Studio, vLLM) or Gemini, with your own key. It suggests business rules and explains problems; nothing takes effect without a reviewer. Or leave AI off.
- **Incidents, not a pile of alerts.** Related problems (the same table, or tables linked to it) become one incident with an owner, and a GitHub or Jira issue in one click if you want one.
- **What changed just before.** Each problem shows the schema changes, row-count jumps, failed scans and recorded deploys that came right before it.
- **A health audit you can hand over.** `lumida audit shop` writes a one-page report (health, problems, hidden links, personal data, recent changes) to share or print to PDF.
- **Data checks in CI.** Keep approved rules in git and fail the build when data breaks them.
- **A semantic layer, drafted.** Lumida turns the keys, joins and column profiles it found into entities, dimensions and metrics. You approve each one, and it writes them as dbt files.

## Every problem is explained
![A problem page: what it means, what to do first, and buttons to say whether it's a real problem](docs/assets/problem.png)

## What it finds
| Kind | Examples |
|---|---|
| **Database changes** | missing keys, dropped columns, changed types, unindexed links |
| **Broken links** | orders whose customer doesn't exist, duplicates, links nobody wrote down |
| **Strange values** | sudden blanks, out-of-range numbers, "USA" next to "US", near-duplicate emails |
| **Business rules** | "shipped after ordered", "total = sum of lines" |
| **Missing updates** | far fewer new rows than usual, tables that stopped updating, missed deadlines (it knows weekdays and closed days) |
| **Wrong kind of column** | dates, numbers or yes/no kept as text, dates kept as whole numbers, money in rounded numbers, with the type to use instead |
| **More** | unusual rows, copies that disagree (app database vs warehouse), personal data in unexpected places |

## Get started
**With Docker** (Lumida plus its own Postgres; no source code needed). The image is [`rohanch07/lumida`](https://hub.docker.com/r/rohanch07/lumida) on Docker Hub, for Intel/AMD and ARM:
```bash
curl -fsSLO https://raw.githubusercontent.com/RohanCh07/Lumida/main/deploy/docker-compose.yml
curl -fsSL https://raw.githubusercontent.com/RohanCh07/Lumida/main/deploy/.env.example -o .env
# set POSTGRES_PASSWORD and one URL per database to watch in .env
docker compose up -d
```
**With pip:**
```bash
pip install "lumida[all]"   # Postgres built in; [all] adds MySQL, Oracle and Snowflake
lumida serve
```
Open **http://127.0.0.1:8000**. The first time, the browser walks you through setup with the one-time code printed in the terminal: where Lumida keeps what it learns, your admin account, then *Databases → Add a database* (a script for the read-only login, a connection test, *Check now*).

- Full install guide, upgrades and reverse proxies: [`docs/setup/install.md`](docs/setup/install.md)
- Read-only logins for each database: [`docs/setup/databases.md`](docs/setup/databases.md)
- For everyone, no technical knowledge needed: [`docs/guide/in_plain_words.md`](docs/guide/in_plain_words.md)
- How the engine works, step by step: [`docs/guide/how_it_works.md`](docs/guide/how_it_works.md)

## Audit, incidents and changes
```bash
lumida audit shop                          # lumida-audit-shop-DATE.html: open it, or print to PDF
lumida incidents shop                      # related problems, grouped after each run
lumida incident assign 3 dana@example.com  # or in the web app: Incidents, then the incident
lumida incident ticket 3                   # a GitHub or Jira issue (LUMIDA_TICKETS)
lumida change add shop "deployed billing 2.3" --kind deploy   # or POST it from CI
```
Design: [`docs/design/incidents_changes_audit.md`](docs/design/incidents_changes_audit.md).

## Map and column history
```bash
lumida map shop --out shop-map.mmd           # every table and link, as a Mermaid diagram
lumida column shop shop.addresses postal_code   # empty rate, distinct values, mean per run
```
In the web app: *Connections* → *Map*, then a table → *Fields and history*.

## Personal data and who can read it
```bash
lumida audit shop --pii        # where personal data lives, which logins can read it and how
```
In the web app: *Personal data*, then *Access report*. Postgres first.

## Asking in plain English
```bash
lumida question shop "what's wrong with orders?"   # from what Lumida knows; never reads data
```
With AI on it answers in sentences and cites its sources; without AI it searches.

## Checking a migration before cut-over
```bash
lumida reconcile add cutover --left old-db --right new-db
lumida migration check cutover --ignore etl_loaded_at   # every row, by key; exit 1 if any differ
lumida migration report cutover                          # an HTML page for the cut-over decision
```

## Signing in with Google or your company's SSO
```bash
# .env: a Google Cloud OAuth client (web application), redirect URI
#   <LUMIDA_PUBLIC_URL>/api/v1/auth/sso/callback
LUMIDA_SSO_PROVIDER=google            # or oidc + LUMIDA_SSO_ISSUER (Okta, Entra ID, Keycloak)
LUMIDA_SSO_CLIENT_ID=...
LUMIDA_SSO_CLIENT_SECRET=...
LUMIDA_SSO_ALLOWED_DOMAINS=acme.com   # add gmail.com for personal Gmail accounts
LUMIDA_SSO_NEW_USER_ROLE=viewer       # optional: first sign-in creates the account
```
Without `LUMIDA_SSO_NEW_USER_ROLE`, only people who already have a Lumida account can sign in this way.

## In CI
```bash
lumida rules export shop -o lumida-rules.yaml
lumida check --rules lumida-rules.yaml --connection-ref STAGING_DB_URL
```

## Semantic layer
```bash
lumida semantic draft shop                     # entities, dimensions, metrics, each with its reason
lumida semantic list shop --status proposed    # review, then approve / reject / rename
lumida semantic export shop --out ../analytics # dbt files (latest spec): dbt parse, mf validate-configs
```
Design: [`docs/design/semantic_layer.md`](docs/design/semantic_layer.md).

## Security
- **Read-only by design:** a read-only login, read-only transactions, statement and lock timeouts on every query. The counting happens inside your database; only counts, statistics and row IDs come back.
- **Connection URLs stay in your `.env`**, written readable by its owner only. Lumida stores only the setting's name.
- **Logins:** scrypt-hashed passwords, lockout and rate limits, an HttpOnly SameSite=Strict session cookie with a CSRF header, API keys that expire, roles (viewer, reviewer, admin), an audit log, and optional sign-in with Google or any OpenID Connect provider (PKCE, verified email only).
- **Web app:** strict Content Security Policy; behind your HTTPS proxy (`LUMIDA_PUBLIC_URL`), a Secure cookie, HSTS and answers only to known host names.
- **Supply chain:** the image installs pinned, audited dependencies on a digest-pinned base image; CI runs `pip-audit` every week.
- **Offline mode:** `LUMIDA_OFFLINE=true` blocks every outside connection.

To report a vulnerability, see [`SECURITY.md`](SECURITY.md).

## Learn more
- Roadmap and positioning: [`docs/product/vision_and_roadmap.md`](docs/product/vision_and_roadmap.md)
- Architecture: [`docs/architecture.md`](docs/architecture.md); design notes in [`docs/design/`](docs/design/); decisions in [`docs/decisions/`](docs/decisions/)
- What changed in each version: [`CHANGELOG.md`](CHANGELOG.md)

## Contributing
Setup, checks and conventions are in [`CONTRIBUTING.md`](CONTRIBUTING.md). In short:
```bash
python -m pip install -e ".[dev]"
make check        # ruff, mypy (strict), unit and integration tests (needs Docker)
```
Layout: `src/lumida/` (one subpackage per layer), `tests/unit/` (no Docker), `tests/integration/` (testcontainers), `validation/` (the messy test lab and benchmark), `deploy/` (compose files, pinned image dependencies), `website/`.

The project was called *AI Data Engineer* (`aide`) until 2026-10-14; old `AIDE_*` settings are still read.

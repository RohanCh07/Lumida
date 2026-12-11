# Changelog

What changed in each version of Lumida, newest first. Upgrade notes say what to check
before you upgrade an install that's already running.

## Unreleased

### Added
- **A new logo:** a lighthouse whose beam is made of data, one cell burning white for
  the problem Lumida found. In the web app, the browser tab, the website and the README;
  the full set (one-colour, wordmark, PNGs) is in `website/assets/brand/`.
- **Alerts to Slack, Microsoft Teams, Discord, Google Chat or any webhook.** The webhook's
  address decides the message format. `LUMIDA_ALERT_WEBHOOK_URL` is the default for every
  database; pick another per database in the web app (*Settings* tab) or with
  `lumida source alerts NAME --webhook-ref NAME`, and send a test alert from either.
- API: `GET /webhooks`, `alert_webhook_ref` in `PATCH /sources/{name}`,
  `POST /sources/{name}/alerts/test`; sources say where their alerts go.
- `LUMIDA_PUBLIC_URL`, `LUMIDA_ALLOWED_HOSTS`, `LUMIDA_TRUSTED_PROXIES` and
  `LUMIDA_API_DOCS` settings (see *Security*).
- `make lock` and `make audit`; a weekly `pip-audit` run in CI; Dependabot.

### Security
- Login attempts are rate-limited per client address (10 a minute) and per email
  (20 an hour), the failed-login counter can no longer be raced past the lockout, at
  most 4 password checks run at once, and a locked account answers in the same time
  as any other failure.
- API keys expire (90 days by default, a year at most) and need your password to
  create. Changing your own password revokes your API keys unless you choose to keep
  them, and wrong current passwords count towards the lockout.
- Lumida answers only to known host names, so a web page can't reach a local install
  by pointing its own domain at 127.0.0.1 (DNS rebinding).
- Behind an HTTPS proxy (`LUMIDA_PUBLIC_URL=https://...`) the login cookie is always
  `Secure` and pages carry `Strict-Transport-Security`.
- `/api/docs` and `/api/openapi.json` are off by default: the docs page loads Swagger's
  script from a CDN on Lumida's own address.
- Minimum dependency versions exclude releases with known advisories (FastAPI,
  Starlette, h11, uvicorn, python-dotenv, PyMySQL, the Snowflake connector,
  cryptography). The image installs exact, audited versions from
  `deploy/requirements.lock` on digest-pinned base images.
- `.env` is written readable by its owner only, and `lumida serve` warns when others
  can read it. Setup form values can't add lines to `.env`.
- AI requests don't follow redirects (which would carry the API key elsewhere), and an
  unencrypted `http://` AI address on the public internet is refused when a key is set.
- Setup scripts: encrypted connections with certificate checks (Postgres
  `sslmode=verify-full`, MySQL `REQUIRE SSL` with `ssl_ca`), MySQL logins tied to the
  Lumida host, Oracle `READ ANY TABLE` instead of `SELECT ANY TABLE`.

### Fixed
- `LUMIDA_SLACK_WEBHOOK_URL` was documented but never read; it now works as the older
  name of `LUMIDA_ALERT_WEBHOOK_URL`.
- The example connection URLs for MySQL, SQL Server and Oracle used the old login name
  `aide`; they now match the setup scripts.

### Upgrade notes
- **Behind a reverse proxy?** Set `LUMIDA_PUBLIC_URL` to the address people open (and
  `LUMIDA_TRUSTED_PROXIES` to the proxy's address). Otherwise Lumida refuses requests
  for that host name with *Lumida doesn't answer to this address*. Reaching it by
  another name or IP address works once that name is in `LUMIDA_ALLOWED_HOSTS`.
- Scripts that read `/api/openapi.json`, or people who use `/api/docs`, need
  `LUMIDA_API_DOCS=true`.
- `POST /auth/keys` now needs `password`. Keys made before this version keep working
  without an expiry date; replace them when convenient.
- Changing your own password now revokes your API keys unless you tick *Keep my API
  keys working* (or send `keep_api_keys: true`).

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

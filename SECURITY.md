# Security policy

## Reporting a vulnerability
Please report security problems privately, not in a public issue: open the repository's
**Security** tab and choose **Report a vulnerability**. Include what you found, how to
reproduce it and which version you used.

You'll get an answer within 5 working days. Once a fix is released, the advisory is
published with credit to you, unless you'd rather stay anonymous.

## Supported versions
| Version | Security fixes |
|---|---|
| The latest release | yes |
| Older releases | no: upgrade to the latest (migrations run by themselves) |

## How Lumida protects your data
- **Read-only access.** Lumida connects with a read-only login, opens read-only
  transactions and sets statement and lock timeouts on every query. The counting happens
  inside your database; only counts, statistics and row IDs come back.
- **Your secrets stay with you.** Connection URLs and webhook addresses live in your own
  `.env` (written readable by its owner only); Lumida stores only the setting's name.
- **Nothing leaves your network unless you say so.** No telemetry. AI features are off
  until you configure your own provider, and they send structure and statistics, never
  row values. `LUMIDA_OFFLINE=true` blocks every outside connection, including alerts.
- **Logins.** Passwords are hashed with scrypt; login tokens and API keys are stored only
  as hashes; failed logins lock the account and are rate-limited; API keys expire; every
  change is in the audit log; roles limit who can review and who can administer.
- **The web app.** An HttpOnly, SameSite=Strict session cookie plus a CSRF header; a
  strict Content Security Policy; no cross-origin access; Lumida answers only to known
  host names; Secure cookies and HSTS behind your HTTPS proxy.
- **The image.** It runs as a non-root user, installs pinned dependencies that CI audits
  every week, and publishes the web app on 127.0.0.1 only.

## Running it safely
- Put Lumida behind your own reverse proxy with TLS to reach it from other machines, and
  set `LUMIDA_PUBLIC_URL` and `LUMIDA_TRUSTED_PROXIES` (see `docs/setup/install.md`).
- Use the read-only logins from `docs/setup/databases.md`, with encrypted connections
  (`sslmode=verify-full` for Postgres, `ssl_ca` for MySQL).
- Keep `.env` out of version control, and upgrade when a release lists security fixes in
  `CHANGELOG.md`.

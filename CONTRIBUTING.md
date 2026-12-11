# Contributing to Lumida

Thanks for helping. Bug reports, ideas and pull requests are all welcome.

## Set up
You need Python 3.12, Docker (for the integration tests and the local Postgres) and git.
```bash
python -m pip install -e ".[dev]"
pre-commit install
cp .env.example .env          # Windows: copy .env.example .env
make db-up                    # a local Postgres for Lumida's memory, plus the test lab
make migrate
```
Windows notes and the test lab are in [`docs/setup/local_dev.md`](docs/setup/local_dev.md).

## Before you open a pull request
```bash
make check        # ruff check + ruff format --check, mypy (strict), all tests
make audit        # known vulnerabilities in the image's pinned dependencies
```
When Docker isn't running, integration tests are skipped locally; in CI they fail instead.

## Conventions
- **Small, focused changes**, each with tests. Unit tests (`tests/unit/`, no Docker) are
  named `test_*_logic.py`; integration tests (`tests/integration/`) use testcontainers.
  Test file names must be unique across both folders.
- **Type everything**: mypy runs in strict mode over `src` and `tests`.
- **Read-only, always.** Code that touches a customer database must stay read-only, with
  timeouts, and send back counts, statistics and row IDs, never row values.
- **No new outside connections.** Only `alerting/notifier.py` and `reasoning/llm.py` may
  reach the internet (a test enforces it), and both respect `LUMIDA_OFFLINE`.
- **Secrets stay in `.env`.** Store the name of a setting, never a URL or password.
- **Schema changes** need an Alembic migration: `make migration m="what changed"`.
- **Dependencies**: after changing `pyproject.toml`, run `make lock` and commit
  `deploy/requirements.lock`.
- **Docs and changelog**: user-visible changes get a line under *Unreleased* in
  [`CHANGELOG.md`](CHANGELOG.md), and an upgrade note when an existing install needs to
  do something.
- **Plain language** in messages people read (errors, the web app, alerts, docs).

## Security problems
Please don't open a public issue; see [`SECURITY.md`](SECURITY.md).

"""Stage 4.5 without a database: which settings are offered as connections (names only,
never Lumida's own store), connection URLs never reach a job's error, setup scripts."""

import os
import stat
from pathlib import Path

import pytest

from lumida.ingestion.connections import available_connections, kind_of_url
from lumida.onboarding.jobs import scrub
from lumida.onboarding.setup_scripts import SETUP_SCRIPTS


def test_the_kind_of_database_from_its_url() -> None:
    assert kind_of_url("postgresql+psycopg://u:p@h/db") == "postgres"
    assert kind_of_url("mysql+pymysql://u:p@h/db") == "mysql"
    assert kind_of_url("mssql+pyodbc://u:p@h/db?driver=x") == "sqlserver"
    assert kind_of_url("oracle+oracledb://u:p@h:1521/?service_name=x") == "oracle"
    assert kind_of_url("snowflake://u@acct/db") == "snowflake"
    assert kind_of_url("https://hooks.slack.com/services/x") is None
    assert kind_of_url("not a url") is None


def test_connections_offered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = tmp_path / ".env"
    env.write_text(
        "SHOP_DB_URL=postgresql+psycopg://lumida:secret@db/shop\n"
        "LUMIDA_DATABASE_URL=postgresql+psycopg://lumida:secret@metadata/lumida\n"
        "SLACK_ALERTS=https://hooks.slack.com/services/x\n"
        "LUMIDA_LOG_LEVEL=INFO\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("BILLING_URL", "mysql+pymysql://lumida:secret@billing/db")
    found = available_connections(env_file=env)
    assert found["SHOP_DB_URL"] == "postgres"
    assert found["BILLING_URL"] == "mysql"
    assert "LUMIDA_DATABASE_URL" not in found  # Lumida's own store is never offered
    assert "SLACK_ALERTS" not in found
    assert "secret" not in repr(found)  # names and kinds only


def test_errors_never_carry_a_connection_url() -> None:
    message = (
        "OperationalError: could not connect to "
        "postgresql+psycopg://lumida:hunter2@db.internal:5432/shop: timeout"
    )
    cleaned = scrub(message)
    assert "hunter2" not in cleaned
    assert "<connection URL hidden>" in cleaned
    assert cleaned.startswith("OperationalError: could not connect to")
    assert len(scrub("x" * 2000)) == 500


def test_setup_scripts() -> None:
    assert set(SETUP_SCRIPTS) == {"postgres", "mysql", "sqlserver", "oracle", "snowflake"}
    for kind, script in SETUP_SCRIPTS.items():
        assert "lumida" in script.lower(), kind
        assert "<strong password>" in script or kind == "snowflake", kind
        for forbidden in ("GRANT ALL", "INSERT", "UPDATE", "DELETE", "DROP"):
            assert forbidden not in script.upper(), (kind, forbidden)


def test_setup_writes_env_keeping_other_lines(tmp_path: Path) -> None:
    from lumida.service.setup import write_env

    env = tmp_path / ".env"
    env.write_text(
        "# my notes\nSHOP_DB_URL=postgresql://x\nLUMIDA_DATABASE_URL=old\n", encoding="utf-8"
    )
    write_env(env, {"LUMIDA_DATABASE_URL": "new", "LUMIDA_OFFLINE": "true"})
    assert env.read_text(encoding="utf-8").splitlines() == [
        "# my notes",
        "SHOP_DB_URL=postgresql://x",
        "LUMIDA_DATABASE_URL=new",
        "LUMIDA_OFFLINE=true",
    ]
    fresh = tmp_path / "new.env"
    write_env(fresh, {"LUMIDA_DATABASE_URL": "x"})
    assert fresh.read_text(encoding="utf-8") == "LUMIDA_DATABASE_URL=x\n"


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX")
def test_env_files_keep_their_setup_and_take_no_line_breaks(tmp_path: Path) -> None:
    from lumida.service.setup import readable_by_others, write_env

    fresh = tmp_path / "fresh.env"
    write_env(fresh, {"LUMIDA_DATABASE_URL": "postgresql://lumida:secret@db/lumida"})
    assert stat.S_IMODE(fresh.stat().st_mode) == 0o600  # a new file: owner only

    env = tmp_path / ".env"
    env.write_text("SHOP_DB_URL=postgresql://x\n", encoding="utf-8")
    env.chmod(0o640)  # shared with a service group on purpose
    write_env(env, {"LUMIDA_OFFLINE": "true"})
    assert stat.S_IMODE(env.stat().st_mode) == 0o640  # an existing file keeps its mode
    assert not readable_by_others(env)
    env.chmod(0o644)
    assert readable_by_others(env)  # serve warns about this one

    link = tmp_path / "link.env"
    link.symlink_to(env)
    write_env(link, {"LUMIDA_API_DOCS": "true"})
    assert link.is_symlink()  # still a link; the file it points to changed
    assert "LUMIDA_API_DOCS=true" in env.read_text(encoding="utf-8")

    with pytest.raises(ValueError, match="line break"):
        write_env(env, {"LUMIDA_DATABASE_URL": "x\nLUMIDA_OFFLINE=false"})
    assert "LUMIDA_DATABASE_URL" not in env.read_text(encoding="utf-8")
    assert sorted(p.name for p in tmp_path.iterdir()) == [".env", "fresh.env", "link.env"]


def test_a_bind_mounted_env_is_rewritten_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In a container a single bind-mounted file can't be replaced (EBUSY)."""
    from lumida.service import setup

    env = tmp_path / ".env"
    env.write_text("SHOP_DB_URL=postgresql://x\n", encoding="utf-8")

    def busy(*_args: object) -> None:
        raise OSError(16, "Device or resource busy")

    monkeypatch.setattr(os, "replace", busy)
    setup.write_env(env, {"LUMIDA_OFFLINE": "true"})
    assert env.read_text(encoding="utf-8") == "SHOP_DB_URL=postgresql://x\nLUMIDA_OFFLINE=true\n"
    assert [p.name for p in tmp_path.iterdir()] == [".env"]  # no temporary file left behind


def test_the_setup_form_takes_no_line_breaks() -> None:
    from pydantic import ValidationError

    from lumida.api.setup_routes import ExistingPostgres

    ExistingPostgres(host="db.internal", user="lumida@server", database="lumida")
    ExistingPostgres(host="[::1]")
    ExistingPostgres(host="lumida_db", user="Data Team", database="Lumida-Memory")  # Docker names
    bad_ones = (
        {"host": "db\nLUMIDA_OFFLINE=false"},
        {"host": "db/x"},
        {"user": "a\nb"},
        {"database": "x\ry"},
    )
    for bad in bad_ones:
        with pytest.raises(ValidationError):
            ExistingPostgres(**bad)


def test_the_docker_check_is_reused_for_a_while(monkeypatch: pytest.MonkeyPatch) -> None:
    """The setup page asks on every refresh, before anyone logs in: one `docker info` per
    30 seconds, not one per request."""
    from lumida.service import first_run

    calls: list[int] = []

    def docker_info() -> bool:
        calls.append(1)
        return True

    monkeypatch.setattr(first_run, "_docker_info", docker_info)
    monkeypatch.setattr(first_run, "_DOCKER_SEEN", [])
    assert all(first_run.docker_available() for _ in range(5))
    assert len(calls) == 1
    assert first_run.docker_available(fresh=True)  # before actually starting a container
    assert len(calls) == 2

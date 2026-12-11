"""``lumida serve``: the long-running service in the self-hosted container.

On start: bring the metadata store up to date (migrations), start the health endpoint
and the API (unless ``LUMIDA_API_ENABLED=false``), then tick every
``LUMIDA_SCHEDULER_TICK_SECONDS`` and run whatever is due. Stops cleanly
on Ctrl+C / ``docker stop`` (SIGTERM): the run in progress finishes its current source
first, so give the container a generous stop timeout.
"""

import json
import logging
import signal
import sys
import threading
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import Engine

from lumida.config import Settings
from lumida.db import create_db_engine
from lumida.graph.models import utcnow
from lumida.service.health import start_health_server
from lumida.service.migrate import upgrade_to_head
from lumida.service.runner import ServiceState, run_due

if TYPE_CHECKING:
    import uvicorn

    from lumida.accounts.store import AuthPolicy
    from lumida.api.web_security import WebSecurity
    from lumida.onboarding.jobs import LLMFactory

log = logging.getLogger("lumida.service")


class JsonFormatter(logging.Formatter):
    """One JSON object per line, for log collectors. Messages never contain row values."""

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created).astimezone().isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            entry["error"] = self.formatException(record.exc_info)
        return json.dumps(entry)


def configure_logging(settings: Settings) -> None:
    handler = logging.StreamHandler(sys.stdout)
    if settings.log_format == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(settings.log_level)
    logging.getLogger("alembic").setLevel(logging.WARNING)


def serve(
    settings: Settings,
    *,
    once: bool = False,
    migrate: bool = True,
    stop: threading.Event | None = None,
) -> ServiceState:
    stop = stop or threading.Event()
    url = settings.database_url.get_secret_value()
    if migrate:
        revision = upgrade_to_head(url)
        log.info("metadata store at migration %s", revision)
    from lumida.service.setup import ENV_FILE, readable_by_others

    if readable_by_others(ENV_FILE):
        log.warning("%s holds passwords but other users can read it: chmod 600 %s",
                    ENV_FILE, ENV_FILE)  # fmt: skip
    state = ServiceState(started_at=utcnow())
    tick = settings.scheduler_tick_seconds
    server = None
    if settings.health_port and not once:
        hosts = web_settings(settings, bind_host=settings.health_host).allowed_hosts
        server = start_health_server(
            state, settings.health_host, settings.health_port, tick, allowed_hosts=hosts
        )
        log.info(
            "health endpoint on http://%s:%s/healthz", settings.health_host, settings.health_port
        )
    engine = create_db_engine(url)
    from lumida.onboarding.jobs import recover_interrupted

    if recover_interrupted(engine):
        log.info("marked jobs interrupted by the last stop as failed")
    api = _start_api(settings, engine) if not once else None
    llm = llm_factory(settings)
    log.info(
        "scheduler started (checks every %gs, jobs every %gs)", tick, settings.job_poll_seconds
    )
    next_schedule = 0.0
    try:
        while not stop.is_set():
            if time.monotonic() >= next_schedule:
                next_schedule = time.monotonic() + tick
                try:
                    for report in run_due(engine, state):
                        if report.skipped:
                            continue
                        log.info("%s", report.summary.replace("\n", " | "))
                except Exception:  # e.g. the metadata store is briefly unreachable: try again
                    log.exception("scheduler tick failed; retrying next tick")
            _work_jobs(engine, llm, stop)
            if once:
                break
            stop.wait(max(0.0, min(settings.job_poll_seconds, next_schedule - time.monotonic())))
    finally:
        if api is not None:
            api.should_exit = True
        engine.dispose()
        if server is not None:
            server.shutdown()
        log.info("scheduler stopped")
    return state


def _work_jobs(engine: Engine, llm: "LLMFactory | None", stop: threading.Event) -> None:
    """Every job waiting now ("run now", connection tests, AI work), oldest first."""
    from lumida.onboarding.jobs import work_once

    try:
        while not stop.is_set() and work_once(engine, llm_factory=llm) is not None:
            pass
    except Exception:  # e.g. the metadata store is briefly unreachable: try again
        log.exception("job queue check failed; retrying shortly")


def start_job_worker(engine: Engine, settings: Settings, stop: threading.Event) -> threading.Thread:
    """Work through queued jobs every ``job_poll_seconds`` on a background thread: for
    ``lumida api`` on its own (``lumida serve`` does it in its main loop)."""
    llm = llm_factory(settings)

    def loop() -> None:
        while not stop.is_set():
            _work_jobs(engine, llm, stop)
            stop.wait(settings.job_poll_seconds)

    thread = threading.Thread(target=loop, name="lumida-jobs", daemon=True)
    thread.start()
    return thread


def llm_factory(settings: Settings) -> "LLMFactory | None":
    """How jobs get an AI client; None when AI features are off."""
    if not settings.ai_enabled:
        return None
    from lumida.reasoning.llm import llm_from_settings

    return lambda: llm_from_settings(settings)


def _start_api(settings: Settings, engine: Engine) -> "uvicorn.Server | None":
    if not settings.api_enabled:
        log.info("API off (LUMIDA_API_ENABLED=false)")
        return None
    from lumida.api.app import api_server, create_app, start_api_thread
    from lumida.service.first_run import SetupState, admin_exists, new_setup_code

    setup = SetupState(code=None, engine=engine)
    if not admin_exists(engine):  # nobody can log in yet: the browser creates the first admin
        setup.code = new_setup_code()
        log.warning("no admin yet: open the web app to create one. Setup code: %s", setup.code)
    web = web_settings(settings)
    app = create_app(
        engine, auth_policy(settings), ai_enabled=settings.ai_enabled, setup=setup, web=web
    )
    server = api_server(
        app, settings.api_host, settings.api_port, trusted_proxies=settings.trusted_proxies
    )
    start_api_thread(server)
    shown = "127.0.0.1" if settings.api_host == "0.0.0.0" else settings.api_host  # noqa: S104
    log.info(
        "web app on %s%s",
        settings.public_url or f"http://{shown}:{settings.api_port}",
        " (API docs at /api/docs)" if web.api_docs else "",
    )
    return server


def web_settings(settings: Settings, bind_host: str | None = None) -> "WebSecurity":
    """Host names to answer to, HTTPS and API docs, from LUMIDA_PUBLIC_URL and friends."""
    from lumida.api.web_security import web_security

    return web_security(
        public_url=settings.public_url,
        allowed_hosts=settings.allowed_hosts,
        bind_host=bind_host or settings.api_host,
        api_docs=settings.api_docs,
    )


def auth_policy(settings: Settings) -> "AuthPolicy":
    from lumida.accounts.store import AuthPolicy

    return AuthPolicy(
        session_hours=settings.session_hours,
        max_failures=settings.login_max_failures,
        lockout_minutes=settings.login_lockout_minutes,
        attempts_per_minute=settings.login_attempts_per_minute,
        attempts_per_hour=settings.login_attempts_per_hour,
        key_needs_password=settings.api_key_needs_password,
        key_max_days=settings.api_key_max_days,
    )


def install_signal_handlers(stop: threading.Event) -> None:
    def handle(signum: int, _frame: object) -> None:
        log.info("stopping (signal %s); finishing the current run first", signum)
        stop.set()

    for name in ("SIGTERM", "SIGINT"):
        sig = getattr(signal, name, None)
        if sig is not None:
            signal.signal(sig, handle)

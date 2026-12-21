"""The Lumida API: what the web app (4.4) and a customer's own scripts use.

- **Personal logins** (Stage 4.3): ``POST /api/v1/auth/login`` with email + password
  returns a token; every other request sends it as ``Authorization: Bearer <token>``.
  Scripts use personal API keys (``/api/v1/auth/keys``). Roles: viewer, reviewer, admin.
- The web app (Stage 4.4) is served from the same address: ``/`` (files in ``lumida/web``).
- Runs inside ``lumida serve`` (one container), or alone with ``lumida api``.
- Interactive docs at ``/api/docs``, the machine-readable description at ``/api/openapi.json``
  (``LUMIDA_API_DOCS=false`` turns both off).
- With ``LUMIDA_PUBLIC_URL`` or ``LUMIDA_ALLOWED_HOSTS`` set, answers only to known host
  names, see ``web_security.py``.
"""

import logging
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from sqlalchemy import Engine

from lumida import __version__
from lumida.accounts.passwords import PasswordCheckBusyError, WeakPasswordError
from lumida.accounts.store import AccountError, AccountNotFoundError, AuthPolicy
from lumida.api import (
    account_routes,
    incident_routes,
    map_routes,
    migration_routes,
    onboarding_routes,
    routes,
    setup_routes,
)
from lumida.api.limits import LoginLimits
from lumida.api.views import NotFoundError
from lumida.api.web_security import BAD_HOST_MESSAGE, HSTS, LOCAL_ONLY, WebSecurity
from lumida.changes.store import ChangeError
from lumida.context.questions import AnswerError
from lumida.context.store import ContextError
from lumida.detection.recording import InvalidTransitionError
from lumida.discovery.map import TableNotFoundError
from lumida.incidents.store import IncidentError, IncidentNotFoundError
from lumida.incidents.tickets import TicketError
from lumida.ingestion.sources import SourceExistsError, SourceNotFoundError
from lumida.reasoning.answers import QuestionError
from lumida.rules.store import InvalidRuleError
from lumida.service.first_run import SetupState

log = logging.getLogger("lumida.api")

# A request that can't be done as asked (the CLI prints these as one line): the API returns
# {"detail": "..."} with 404, 409 or 422. Anything else is a bug and stays a 500.
NOT_FOUND = (
    SourceNotFoundError,
    NotFoundError,
    AccountNotFoundError,
    IncidentNotFoundError,
    TableNotFoundError,
)
CONFLICT = (
    InvalidTransitionError,
    InvalidRuleError,
    AnswerError,
    ContextError,
    AccountError,
    SourceExistsError,
    IncidentError,
    ChangeError,
)
INVALID = (WeakPasswordError, QuestionError)
# The team's tracker (GitHub, Jira) refused or couldn't be reached: not our bug, not theirs.
BAD_GATEWAY = (TicketError,)

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
WEB_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'"
)


def create_app(
    engine: Engine,
    policy: AuthPolicy | None = None,
    *,
    ai_enabled: bool = False,
    setup: SetupState | None = None,
    web: WebSecurity | None = None,
) -> FastAPI:
    web = web or WebSecurity()
    app = FastAPI(
        title="Lumida API",
        version=__version__,
        docs_url="/api/docs" if web.api_docs else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if web.api_docs else None,
    )
    app.state.web = web
    app.state.engine = engine
    app.state.policy = policy or AuthPolicy()
    app.state.login_limits = LoginLimits(
        app.state.policy.attempts_per_minute, app.state.policy.attempts_per_hour
    )
    app.state.ai_enabled = ai_enabled  # whether to offer "propose rules" / "explain"
    # First admin from the browser, while nobody can log in yet (0.4.1).
    app.state.setup = setup or SetupState(code=None, engine=engine)
    app.include_router(setup_routes.router)
    app.include_router(account_routes.router)
    app.include_router(routes.router)
    app.include_router(onboarding_routes.router)
    app.include_router(incident_routes.router)
    app.include_router(map_routes.router)
    app.include_router(migration_routes.router)
    app.middleware("http")(_security_headers)
    app.middleware("http")(_known_hosts_only)  # added last, so it runs first
    # Last: everything that isn't the API is the web app's own files.
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")

    for errors, code in ((NOT_FOUND, 404), (CONFLICT, 409), (INVALID, 422), (BAD_GATEWAY, 502)):
        for error in errors:
            app.add_exception_handler(error, _reply(code))

    @app.exception_handler(PasswordCheckBusyError)
    def busy(_request: Request, exc: PasswordCheckBusyError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=429, headers={"Retry-After": "5"})

    @app.exception_handler(ValidationError)
    def invalid(_request: Request, exc: ValidationError) -> JSONResponse:
        return JSONResponse({"detail": _validation(exc)}, status_code=422)  # e.g. a rule spec

    return app


async def _security_headers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if _web(request).https:
        response.headers.setdefault("Strict-Transport-Security", HSTS)
    if not request.url.path.startswith("/api/"):
        # The web app runs only its own files: no inline scripts, nothing from elsewhere,
        # never inside another site's frame.
        response.headers.setdefault("Content-Security-Policy", WEB_CSP)
        response.headers.setdefault("X-Frame-Options", "DENY")
        # Ask the browser to check for a newer file each time (cheap: an unchanged file
        # answers 304), so after an upgrade it never mixes a new page with an old script.
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


async def _known_hosts_only(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    host = request.headers.get("host")
    if _web(request).allows(host):
        return await call_next(request)
    log.warning("refused a request for host %r; see LUMIDA_ALLOWED_HOSTS", (host or "")[:100])
    return PlainTextResponse(BAD_HOST_MESSAGE, status_code=400,
                             headers={"X-Content-Type-Options": "nosniff"})  # fmt: skip


def _web(request: Request) -> WebSecurity:
    web = getattr(request.app.state, "web", None)
    return web if isinstance(web, WebSecurity) else WebSecurity()


def _reply(code: int) -> Callable[[Request, Exception], JSONResponse]:
    def handle(_request: Request, exc: Exception) -> JSONResponse:
        detail = str(exc.args[0]) if exc.args else type(exc).__name__
        return JSONResponse({"detail": detail}, status_code=code)

    return handle


def _validation(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" if e["loc"] else e["msg"]
        for e in exc.errors(include_url=False, include_input=False)
    )


def create_setup_app(state: SetupState) -> FastAPI:
    """Setup mode: ``lumida serve`` before Lumida's memory exists. Only the setup steps and
    the web app's files; it's replaced by the normal app once setup is done."""
    app = FastAPI(title="Lumida setup", version=__version__, docs_url=None, redoc_url=None,
                  openapi_url=None)  # fmt: skip
    app.state.setup = state
    app.state.setup_mode = True
    app.state.web = LOCAL_ONLY  # setup is only ever reachable from this machine
    app.include_router(setup_routes.router)
    app.middleware("http")(_security_headers)
    app.middleware("http")(_known_hosts_only)
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    return app


def api_server(
    app: FastAPI, host: str, port: int, *, trusted_proxies: str | None = None
) -> uvicorn.Server:
    """A uvicorn server that logs through our own logging setup (JSON in the image).

    ``trusted_proxies`` (``LUMIDA_TRUSTED_PROXIES``): addresses of the reverse proxy whose
    X-Forwarded-For/-Proto to believe, so logs and login limits see the real client and
    HTTPS is recognised. Uvicorn's own default believes only 127.0.0.1."""
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_config=None,
        access_log=True,
        proxy_headers=True,
        forwarded_allow_ips=trusted_proxies or None,  # None: uvicorn's default, 127.0.0.1
    )
    return uvicorn.Server(config)


def start_api_thread(server: uvicorn.Server) -> threading.Thread:
    """Run the API next to the scheduler. Uvicorn leaves signal handling to the main
    thread when it isn't in it, so ``docker stop`` still reaches the scheduler."""
    thread = threading.Thread(target=server.run, name="lumida-api", daemon=True)
    thread.start()
    return thread

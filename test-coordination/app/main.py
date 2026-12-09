"""ResilienceAI — Test Programme & Coordination Centre API."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError, ProgrammingError

from .api.routes import router
from .config import check_production
from .errors import DomainError

log = logging.getLogger("resilienceai")

_unsafe = check_production()
if _unsafe:
    raise RuntimeError("Refusing to start in production: " + "; ".join(_unsafe))

@asynccontextmanager
async def _lifespan(_app):
    waiting = _pending_migrations()
    if waiting:
        log.warning("DATABASE NOT UP TO DATE: %d migration(s) waiting (%s). Run: python -m scripts.migrate, "
                    "then restart the API", len(waiting), ", ".join(waiting))
    yield


app = FastAPI(
    lifespan=_lifespan,
    title="ResilienceAI — Test Coordination API",
    version="0.1.0",
    description=("Coordination-first MVP. Records and governs resilience tests; it never executes "
                 "failover or infrastructure commands."),
)
app.include_router(router, prefix="/api/v1")


@app.middleware("http")
async def log_agent_calls(request: Request, call_next):
    """Every call an agent makes, allowed or refused, goes into the agent action log."""
    from . import site
    if (site.read_only() and request.method in site.WRITE_METHODS and request.url.path.startswith("/api/")
            and request.url.path not in site.READ_ONLY_SAFE):
        return JSONResponse(status_code=503, headers={"Retry-After": "300"},
                            content={"error": site.message(), "details": ["read_only_site"]})
    response = await call_next(request)
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer ag.") and not site.read_only():
        from starlette.concurrency import run_in_threadpool

        from .services import agents
        try:
            await run_in_threadpool(agents.record_call, auth[7:].strip(), request.method, request.url.path, response.status_code)
        except Exception as e:  # noqa: BLE001 - logging must not break the response
            log.warning("couldn't record agent call: %s", e)
    return response


@app.exception_handler(DomainError)
async def domain_error(_: Request, exc: DomainError):
    return JSONResponse(status_code=exc.status_code, content={"error": exc.message, "details": exc.details})


MIGRATE_HINT = "The database is behind this version of ResilienceAI. Run: python -m scripts.migrate, then restart the API"


def _pending_migrations() -> list[str]:
    try:
        import sys
        from pathlib import Path
        root = str(Path(__file__).resolve().parents[1])
        if root not in sys.path:
            sys.path.insert(0, root)
        from scripts.migrate import pending

        from .db import worker_engine
        with worker_engine().connect() as c:
            return pending(c)
    except Exception as e:  # noqa: BLE001 - a check must never stop the API
        log.debug("migration check skipped: %s", e)
        return []


@app.exception_handler(ProgrammingError)
async def programming_error(_: Request, exc: ProgrammingError):
    """A missing table or column almost always means migrations weren't run after an update: say so plainly."""
    code = getattr(exc.orig, "sqlstate", None) or getattr(getattr(exc.orig, "diag", None), "sqlstate", None)
    if code in ("42703", "42P01"):          # undefined column / undefined table
        log.error("%s. %s", MIGRATE_HINT, str(exc.orig).splitlines()[0])
        return JSONResponse(status_code=503, content={"error": MIGRATE_HINT, "details": _pending_migrations()})
    log.exception("database error")
    return JSONResponse(status_code=500, content={"error": "The server hit a database error. Check the API log.", "details": []})


@app.exception_handler(Exception)
async def unexpected_error(_: Request, exc: Exception):
    """Anything unhandled: a JSON reply the web app can show. Columns read from an un-migrated database surface as
    AttributeError, so when migrations are waiting, say that instead."""
    waiting = _pending_migrations()
    if waiting:
        log.error("%s. Waiting: %s. (%s: %s)", MIGRATE_HINT, ", ".join(waiting), type(exc).__name__, exc)
        return JSONResponse(status_code=503, content={"error": MIGRATE_HINT, "details": waiting})
    log.exception("unexpected error")
    return JSONResponse(status_code=500, content={"error": "The server hit an unexpected error. Check the API log.",
                                                  "details": []})


@app.exception_handler(IntegrityError)
async def integrity_error(_: Request, exc: IntegrityError):
    log.warning("integrity error: %s", exc.orig)
    return JSONResponse(status_code=409, content={"error": "Request conflicts with existing data or a data rule",
                                                  "details": [str(exc.orig).splitlines()[0]]})


# ---- Demo super-user sign-in (AUTH_MODE=dev with DEMO_USERNAME and DEMO_PASSWORD set) ----
# A gate in front of "Choose who to act as" for customer demos. It is not a security boundary: AUTH_MODE=dev still
# trusts the tenant and subject headers. Real deployments use each organisation's single sign-on (AUTH_MODE=oidc).
class _DemoSignIn(BaseModel):
    username: str = Field(max_length=200)
    password: str = Field(max_length=500)


_demo_failures: dict[str, list[float]] = {}
DEMO_MAX_FAILURES, DEMO_WINDOW_SECONDS = 5, 300


def _demo_token() -> str:
    import hashlib
    import hmac

    from . import config
    s = config.settings
    return hmac.new(s.demo_password.encode(), f"demo-signin:{s.demo_username}".encode(), hashlib.sha256).hexdigest()


def _demo_token_ok(request: Request) -> bool:
    import hmac
    return hmac.compare_digest(request.headers.get("x-demo-token", ""), _demo_token())


@app.post("/api/v1/dev/demo-sign-in", tags=["dev"], summary="Demo only: super-user sign-in before choosing who to act as")
def demo_sign_in(body: _DemoSignIn, request: Request):
    import hmac
    import time

    from . import config
    s = config.settings
    if not s.demo_signin_on:
        return JSONResponse(status_code=404, content={"error": "Not found", "details": []})
    who, now_ = _client(request) or "?", time.monotonic()
    recent = [t for t in _demo_failures.get(who, []) if now_ - t < DEMO_WINDOW_SECONDS]
    if len(recent) >= DEMO_MAX_FAILURES:
        _demo_failures[who] = recent
        return JSONResponse(status_code=429, content={"error": "Too many attempts. Try again in a few minutes.",
                                                      "details": []})
    ok_user = hmac.compare_digest(body.username.strip().lower().encode(), s.demo_username.strip().lower().encode())
    ok_pass = hmac.compare_digest(body.password.encode(), s.demo_password.encode())
    if not (ok_user and ok_pass):
        _demo_failures[who] = recent + [now_]
        return JSONResponse(status_code=401, content={"error": "The user name or password is wrong.", "details": []})
    _demo_failures.pop(who, None)
    return {"token": _demo_token(), "display_name": "Super user"}


@app.get("/api/v1/dev/directory", tags=["dev"], summary="Dev only: tenants and users for the sign-in switcher")
def dev_directory(request: Request):
    """Exists only with AUTH_MODE=dev. Lets the web app offer 'act as' without an IdP."""
    from sqlalchemy import text

    from . import config
    from .db import worker_engine
    if config.settings.auth_mode != "dev":
        return JSONResponse(status_code=404, content={"error": "Not found", "details": []})
    if config.settings.demo_signin_on and not _demo_token_ok(request):
        return JSONResponse(status_code=401, content={"error": "Sign in as the demo super user first", "details": ["demo_signin"]})
    with worker_engine().connect() as c:
        tenants = [dict(r) for r in c.execute(text("SELECT id, code, name FROM tenants ORDER BY code")).mappings()]
        users = [dict(r) for r in c.execute(text(
            "SELECT tenant_id, idp_subject, display_name, roles, department FROM users WHERE is_active ORDER BY display_name")).mappings()]
    return {"tenants": tenants, "users": users}


@app.get("/api/v1/auth/config", tags=["auth"], summary="How the web app should sign people in (public)")
def auth_config():
    from . import config
    s = config.settings
    from . import site
    where = site.info(with_database=False)
    if s.auth_mode != "oidc":
        out = {"mode": "dev", "break_glass": s.break_glass_on and not where["read_only"], "site": where}
        if s.demo_signin_on:
            out["demo_signin"] = True
        return out
    return {"mode": "oidc", "provider": "entra", "client_id": s.entra_client_id,
            "authority": f"{s.entra_authority_host.rstrip('/')}/{s.entra_tenant_id or 'organizations'}",
            "scopes": [s.entra_api_scope], "break_glass": s.break_glass_on and not where["read_only"], "site": where}


# ---- Break-glass access (no sign-in: these are how a holder gets in when Entra is down) ----
class _BgRequest(BaseModel):
    org: str = Field(max_length=60)
    email: str = Field(max_length=320)
    passphrase: str = Field(max_length=500)
    code: str = Field(max_length=10)
    reason: str = Field(max_length=2000)


class _BgApprove(BaseModel):
    org: str = Field(max_length=60)
    email: str = Field(max_length=320)
    passphrase: str = Field(max_length=500)
    code: str = Field(max_length=10)
    request_code: str = Field(max_length=12)


def _client(request: Request) -> str | None:
    return request.client.host if request.client else None


def _bg_token(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    return auth[7:].strip() if auth.lower().startswith("bearer ") else ""


@app.post("/api/v1/break-glass/request", tags=["auth"], summary="Break-glass: ask for a session (step 1)")
def break_glass_request(data: _BgRequest, request: Request):
    from .services import breakglass
    return breakglass.request(data.org, data.email, data.passphrase, data.code, data.reason, _client(request))


@app.post("/api/v1/break-glass/approve", tags=["auth"], summary="Break-glass: a second holder approves (step 2)")
def break_glass_approve(data: _BgApprove, request: Request):
    from .services import breakglass
    return breakglass.approve(data.org, data.email, data.passphrase, data.code, data.request_code, _client(request))


@app.get("/api/v1/break-glass/session", tags=["auth"], summary="Break-glass: the state of my session")
def break_glass_status(request: Request):
    from .services import breakglass
    return breakglass.status(_bg_token(request))


@app.post("/api/v1/break-glass/end", tags=["auth"], summary="Break-glass: end my session now")
def break_glass_end(request: Request):
    from .services import breakglass
    return breakglass.end(_bg_token(request))


@app.post("/api/v1/integrations/{integration_id}/aap-events", tags=["automation"],
          summary="AAP job notification (webhook); authenticated by the integration's secret")
async def aap_event(integration_id: str, request: Request):
    from uuid import UUID as _U

    from .services import automation
    try:
        iid = _U(integration_id)
    except ValueError:
        return JSONResponse(status_code=404, content={"error": "Unknown integration"})
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else request.headers.get("x-resilienceai-token", "")
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    return automation.webhook(iid, token, body if isinstance(body, dict) else {})


@app.get("/health/deep", tags=["ops"], summary="Monitoring: worker, delivery, scanning, audit verification (token)")
def health_deep(request: Request):
    import hmac

    from . import config
    from .services import ops
    token = config.settings.monitoring_token
    given = request.headers.get("x-monitoring-token", "")
    if not token:
        return JSONResponse(status_code=404, content={"error": "Set MONITORING_TOKEN to turn on deep health checks"})
    if not hmac.compare_digest(given.encode(), token.encode()):
        return JSONResponse(status_code=401, content={"error": "Monitoring token required"})
    report = ops.deep_status()
    from fastapi.encoders import jsonable_encoder
    return JSONResponse(status_code=503 if report["status"] == "fail" else 200, content=jsonable_encoder(report))


@app.get("/health", tags=["ops"], summary="Liveness: the process is up")
def health():
    return {"status": "ok"}


@app.get("/ready", tags=["ops"], summary="Readiness: the database is migrated and the evidence store is set up")
def ready():
    from sqlalchemy import text

    from .db import engine
    try:
        with engine().connect() as c:
            c.execute(text("SELECT 1 FROM test_events LIMIT 1"))
    except Exception as e:  # noqa: BLE001 - report, don't crash the probe
        log.warning("not ready: %s", e)
        return JSONResponse(status_code=503, content={"status": "not ready", "reason": type(e).__name__})
    waiting = _pending_migrations()
    if waiting:
        return JSONResponse(status_code=503, content={"status": "not ready", "reason": MIGRATE_HINT, "pending": waiting})
    from .services import storage
    try:
        st = storage.store()
        problems = st.check() if hasattr(st, "check") else []
    except Exception as e:  # noqa: BLE001
        problems = [f"Evidence store: {type(e).__name__}"]
    if problems:
        log.warning("not ready: %s", problems)
        return JSONResponse(status_code=503, content={"status": "not ready", "reason": "; ".join(problems)})
    return {"status": "ready"}

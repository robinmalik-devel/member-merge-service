"""HTTP entry point."""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app import config, db, logs
from app.routes import public, router


@asynccontextmanager
async def lifespan(app: FastAPI):
    logs.configure()
    app.state.api_keys = config.api_keys()
    app.state.as_of = config.as_of()
    app.state.status_tenant = config.status_tenant()
    app.state.spanish_speakers = config.spanish_speakers()
    app.state.pool = db.open_pool(config.database_url())
    db.migrate(app.state.pool, {key.tenant_id for key in app.state.api_keys})
    yield
    app.state.pool.close()


app = FastAPI(title="Member ingest-and-merge service", lifespan=lifespan)
logs.install(app)
app.include_router(public)
app.include_router(router)


@app.exception_handler(RequestValidationError)
def invalid_request(request: Request, error: RequestValidationError):
    """FastAPI's default reply quotes the rejected input, which may be member data."""
    return JSONResponse(
        {"detail": [{"where": list(e["loc"]), "problem": e["msg"]} for e in error.errors()]}, 422
    )


@app.get("/health", tags=["operations"])
def health():
    """Liveness: the process is up. Does not touch the database."""
    return {"status": "ok"}


@app.get("/ready", tags=["operations"])
def ready(request: Request):
    """Readiness: the database answers, so this instance can take traffic."""
    try:
        with request.app.state.pool.connection() as conn:
            conn.execute("SELECT 1 FROM tenants LIMIT 1")
    except Exception:  # noqa: BLE001 - any failure means not ready
        return JSONResponse({"status": "unavailable"}, 503)
    return {"status": "ready"}

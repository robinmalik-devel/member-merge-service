"""HTTP entry point."""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app import config, db, logs


@asynccontextmanager
async def lifespan(app: FastAPI):
    logs.configure()
    app.state.api_keys = config.api_keys()
    app.state.pool = db.open_pool(config.database_url())
    db.migrate(app.state.pool, {key.tenant_id for key in app.state.api_keys})
    yield
    app.state.pool.close()


app = FastAPI(title="Member ingest-and-merge service", lifespan=lifespan)
logs.install(app)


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

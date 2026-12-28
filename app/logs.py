"""Structured JSON logs that cannot contain member data.

Only the fields named in ALLOWED are ever written. Request logs use the route template,
not the real URL, and errors log the exception type only: database error text can quote
the values of the row that failed.
"""
import json
import logging
import sys
import time
import uuid
from datetime import datetime, timezone

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

ALLOWED = (
    "request_id", "tenant_id", "method", "route", "status", "duration_ms", "error_type",
    "run_id", "kind", "received", "new_versions", "replayed", "dead_lettered",
    "golden_members", "merged_records",
)
log = logging.getLogger("app")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "event": record.getMessage(),
        }
        entry.update({k: getattr(record, k) for k in ALLOWED if getattr(record, k, None) is not None})
        return json.dumps(entry)


def configure() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    log.handlers = [handler]
    log.setLevel(logging.INFO)
    log.propagate = False


def install(app: FastAPI) -> None:
    @app.middleware("http")
    async def log_request(request: Request, call_next):
        started = time.perf_counter()
        request_id = uuid.uuid4().hex
        error_type = None
        try:
            response = await call_next(request)
        except Exception as error:  # noqa: BLE001 - last line of defence
            error_type = type(error).__name__
            response = JSONResponse({"detail": "Internal error.", "request_id": request_id}, 500)
        response.headers["X-Request-ID"] = request_id
        route = request.scope.get("route")
        log.log(
            logging.ERROR if response.status_code >= 500 else logging.INFO,
            "request",
            extra={
                "request_id": request_id,
                "tenant_id": getattr(request.state, "tenant_id", None),
                "method": request.method,
                "route": getattr(route, "path", "unmatched"),
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                "error_type": error_type,
            },
        )
        return response

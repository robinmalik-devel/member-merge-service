"""The API key decides the tenant. Callers can never name a tenant themselves."""
import hmac

from fastapi import Header, HTTPException, Request

from app.config import ApiKey


def _find_key(request: Request, authorization: str | None) -> ApiKey:
    scheme, _, secret = (authorization or "").partition(" ")
    match = None
    if scheme.lower() == "bearer" and secret:
        for key in request.app.state.api_keys:
            # Constant-time comparison, so response time does not leak the key.
            if hmac.compare_digest(key.secret.encode(), secret.encode()):
                match = key
    if match is None:
        raise HTTPException(401, "Missing or unknown API key.", {"WWW-Authenticate": "Bearer"})
    request.state.tenant_id = match.tenant_id  # for the request log
    return match


def reader(request: Request, authorization: str | None = Header(None)) -> str:
    return _find_key(request, authorization).tenant_id


def writer(request: Request, authorization: str | None = Header(None)) -> str:
    key = _find_key(request, authorization)
    if key.role != "write":
        raise HTTPException(403, "This key is read-only.")
    return key.tenant_id

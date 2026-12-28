"""Settings, all read from environment variables."""
import os
from dataclasses import dataclass, field
from datetime import date


@dataclass(frozen=True)
class ApiKey:
    tenant_id: str
    role: str  # "read" or "write"; write can also read
    secret: str = field(repr=False)


def database_url() -> str:
    return os.environ["DATABASE_URL"]


def as_of() -> date:
    """The business date. A contact logged after it cannot be real, so it never wins a merge."""
    return date.fromisoformat(os.environ.get("AS_OF_DATE", "2026-12-17"))


def status_tenant() -> str:
    """The one tenant whose counts appear on the public status page."""
    return os.environ.get("STATUS_TENANT", "pinecrest")


def api_keys() -> list[ApiKey]:
    """API_KEYS looks like: pinecrest:write:<secret>,pinecrest:read:<secret>"""
    keys = []
    for entry in filter(None, os.environ.get("API_KEYS", "").split(",")):
        parts = entry.strip().split(":", 2)
        if len(parts) != 3 or parts[1] not in ("read", "write") or not all(parts):
            # Never echo the entry: it contains a secret.
            raise ValueError("API_KEYS entries must look like tenant:read|write:secret")
        keys.append(ApiKey(*parts))
    return keys

"""The /v1 API. Every route gets its tenant from the API key."""
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app import ingest
from app.auth import writer

router = APIRouter(prefix="/v1")
MAX_RECORDS = 5000  # per file; larger exports should be sent page by page


def connection(request: Request):
    with request.app.state.pool.connection() as conn:
        yield conn


class MemberPage(BaseModel):
    """One page of GET /v1/members, exactly as exported. Records are checked one by one."""

    snapshot_date: date
    page: int | None = Field(None, ge=1)
    total_pages: int | None = Field(None, ge=1)
    data: list[Any] = Field(max_length=MAX_RECORDS)


class ClaimsFeed(BaseModel):
    """GET /v1/claims/recent, exactly as exported."""

    data: list[Any] = Field(max_length=MAX_RECORDS)


@router.post("/ingest/members", tags=["ingest"])
def ingest_members(page: MemberPage, request: Request, tenant_id: str = Depends(writer), conn=Depends(connection)):
    return ingest.members(conn, tenant_id, page.model_dump(mode="json"), as_of=request.app.state.as_of)


@router.post("/ingest/claims", tags=["ingest"])
def ingest_claims(feed: ClaimsFeed, tenant_id: str = Depends(writer), conn=Depends(connection)):
    return ingest.claims(conn, tenant_id, feed.model_dump(mode="json"))

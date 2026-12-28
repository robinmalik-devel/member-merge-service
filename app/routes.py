"""The /v1 API. Every route gets its tenant from the API key."""
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field

from app import ingest, normalize, outreach, people, status
from app.auth import reader, writer



public = APIRouter()


def no_store(response: Response):
    """Member data must not be kept by browsers or proxies."""
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/v1", dependencies=[Depends(no_store)])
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


# ---------- reading ----------

def view(person: dict, as_of: date, *, full: bool = False) -> dict:
    """What a caller sees. The phone number is withheld from anyone who must not be called."""
    blocked = outreach.blocked_by(person)
    shown = {
        "golden_id": person["golden_id"],
        "member_ids": person["member_ids"],
        "first_name": person["first_name"],
        "last_name": person["last_name"],
        "care_manager": person["care_manager"],
        "preferred_language": person["preferred_language"],
        "phone": None if blocked else person["phone"],
        "contactable": not blocked,
        "blocked_by": blocked,
        "open_gaps": person["open_gaps"],
        "gaps_to_verify": outreach.gaps_to_verify(person, person["recent_claims"], as_of),
        "risk_score": person["risk_score"],
        "last_contact_at": person["last_contact_at"],
        "last_contact_outcome": person["last_contact_outcome"],
        "enrollment_status": person["enrollment_status"],
        "flags": person["flags"],
    }
    if full:
        shown |= {k: person[k] for k in ("birth_year", "sex", "possible_duplicates", "recent_claims", "sources")}
    return shown


def people_of(conn, tenant_id: str, care_manager: str) -> list[dict]:
    name = normalize.text(care_manager) or ""
    found = people.by_care_manager(conn, tenant_id, name)
    if not found:
        # An empty list would look like "nobody to call", so a misspelt name is an error.
        raise HTTPException(404, {"problem": "No members for that care manager.",
                                  "care_managers": people.care_managers(conn, tenant_id)})
    return found


class Lookup(BaseModel):
    member_id: str = Field(min_length=1, max_length=100)


@router.post("/members/lookup", tags=["members"])
def lookup(body: Lookup, request: Request, tenant_id: str = Depends(reader), conn=Depends(connection)):
    """One person, by the ID of any of their source records.

    This is a POST so that the member ID stays out of URLs, and so out of proxy logs.
    """
    person = people.by_member_id(conn, tenant_id, body.member_id.strip())
    if person is None:
        raise HTTPException(404, "No member with that ID.")
    return view(person, request.app.state.as_of, full=True)


Blocked = Literal["opted_out", "not_active", "no_usable_phone", "wrong_number", "no_open_gaps"]


@router.get("/members", tags=["members"])
def search(
    request: Request,
    care_manager: str = Query(max_length=100),
    contactable: bool | None = Query(None, description="Only people who may, or may not, be called"),
    blocked_by: Blocked | None = Query(None, description="Only people left out for this reason"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    tenant_id: str = Depends(reader),
    conn=Depends(connection),
):
    """Everyone assigned to a care manager, by name. Includes people who must not be called."""
    found = [view(p, request.app.state.as_of) for p in people_of(conn, tenant_id, care_manager)]
    if contactable is not None:
        found = [p for p in found if p["contactable"] is contactable]
    if blocked_by is not None:
        found = [p for p in found if blocked_by in p["blocked_by"]]
    return {"total": len(found), "limit": limit, "offset": offset, "members": found[offset:offset + limit]}


@router.get("/worklist", tags=["members"])
def worklist(
    request: Request,
    care_manager: str = Query(max_length=100),
    limit: int = Query(50, ge=1, le=200),
    tenant_id: str = Depends(reader),
    conn=Depends(connection),
):
    """Who to call, most urgent first. Only people who may be called are listed."""
    as_of = request.app.state.as_of
    ordered, left_out = outreach.worklist(people_of(conn, tenant_id, care_manager))
    return {
        "care_manager": care_manager,
        "as_of": as_of,
        "callable": len(ordered),
        "left_out": left_out,
        "worklist": [
            {"rank": rank, "why": outreach.explain(p, as_of), **view(p, as_of)}
            for rank, p in enumerate(ordered[:limit], start=1)
        ],
    }


@router.get("/today-20", tags=["members"])
def today_20(
    request: Request,
    care_manager: str | None = Query(None, max_length=100, description="Leave out to get every care manager's list"),
    as_of: date | None = Query(None, description="Rank as if it were this date. Uses today's records, not past ones."),
    tenant_id: str = Depends(reader),
    conn=Depends(connection),
):
    """The 20 people each care manager should call today, ranked, with the measure-year deadline boost.

    The boost is the same for everyone, so it raises scores but does not change the order.
    """
    day = as_of or request.app.state.as_of
    speakers = request.app.state.spanish_speakers.get(tenant_id, set())
    # Everyone is needed even for one list, because Spanish speakers can move between lists.
    lists = outreach.today(people.everyone(conn, tenant_id), day, speakers)
    if care_manager is not None:
        name = normalize.text(care_manager)
        if name not in lists:
            people_of(conn, tenant_id, care_manager)  # raises the usual "no such care manager" error
        lists = {name: lists[name]}
    return {
        "as_of": day,
        "days_left_in_measure_year": outreach.days_left(day),
        "deadline_boost": outreach.boost(day),
        "rule": outreach.PRIORITY_RULE,
        "spanish_routing": bool(speakers),
        "lists": [
            {"care_manager": name, "members": [
                {"rank": rank, "why": outreach.explain(p, day), "base_score": round(p["base_score"], 2),
                 "score": round(p["score"], 2), "needs_spanish_caller": p["needs_spanish_caller"], **view(p, day)}
                for rank, p in enumerate(found, start=1)
            ]}
            for name, found in sorted(lists.items(), key=lambda item: (item[0] is None, item[0] or ""))
        ],
    }


# ---------- operations ----------

@router.get("/status", tags=["operations"])
def tenant_status(tenant_id: str = Depends(reader), conn=Depends(connection)):
    """Ingest counts, data flags and recent runs for the caller's tenant."""
    return status.summary(conn, tenant_id)


@router.get("/metrics", tags=["operations"], response_class=PlainTextResponse)
def metrics(tenant_id: str = Depends(reader), conn=Depends(connection)):
    """The same counts for Prometheus."""
    return status.metrics(conn, tenant_id)


@router.get("/audit/merges", tags=["operations"])
def merge_audit(limit: int = Query(50, ge=1, le=200), tenant_id: str = Depends(reader), conn=Depends(connection)):
    """When source records were joined into one person or separated again, newest first."""
    return status.merges(conn, tenant_id, limit)


@router.get("/dead-letters", tags=["operations"])
def dead_letters(limit: int = Query(50, ge=1, le=200), tenant_id: str = Depends(writer), conn=Depends(connection)):
    """Rejected records with the reason. Needs a write key, because it shows the raw records."""
    return status.dead_letters(conn, tenant_id, limit)


@public.get("/", include_in_schema=False, response_class=HTMLResponse)
def status_page(request: Request, conn=Depends(connection)):
    """Public page for one configured tenant. Counts only."""
    tenant_id = request.app.state.status_tenant
    return status.page(tenant_id, status.summary(conn, tenant_id))

"""Ingest status: counts and dates only, never member data."""
from html import escape

from psycopg import Connection

NOTES = {
    "contact_time_after_export": "Contact dated after its own export",
    "contact_time_in_future": "Contact dated in the future (never wins a merge)",
    "contact_time_unusable": "Contact time missing its offset or unreadable",
    "enrollment_unrecognised": "Unknown enrollment status (not called)",
    "open_gaps_unusable": "Unreadable list of gaps",
    "opt_out_blank": "Blank opt-out (treated as contactable)",
    "opt_out_conflict": "Source records disagree on opt-out (treated as opted out)",
    "opt_out_unrecognised": "Unknown opt-out wording (treated as opted out)",
    "phone_unusable": "Missing or unusable phone",
    "possible_duplicate": "Possible duplicate, left separate",
    "risk_score_unusable": "Missing or unusable risk score",
}


def summary(conn: Connection, tenant_id: str) -> dict:
    totals = conn.execute(
        """SELECT (SELECT count(DISTINCT member_id) FROM member_versions WHERE tenant_id = %(t)s) AS source_records,
                  (SELECT count(*) FROM golden_members WHERE tenant_id = %(t)s) AS golden_members,
                  (SELECT count(*) FROM golden_members WHERE tenant_id = %(t)s AND opted_out) AS opted_out,
                  (SELECT count(*) FROM claims WHERE tenant_id = %(t)s) AS claims,
                  (SELECT count(*) FROM claims c WHERE tenant_id = %(t)s AND NOT EXISTS (
                      SELECT 1 FROM member_links l WHERE l.tenant_id = c.tenant_id AND l.member_id = c.member_id)
                  ) AS claims_without_a_member,
                  (SELECT count(*) FROM dead_letters WHERE tenant_id = %(t)s) AS dead_letters""",
        {"t": tenant_id}).fetchone()
    totals["merged_records"] = totals["source_records"] - totals["golden_members"]
    flags = conn.execute(
        "SELECT flag, count(*) AS people FROM golden_members, unnest(flags) AS flag WHERE tenant_id = %s "
        "GROUP BY flag ORDER BY people DESC, flag", (tenant_id,)).fetchall()
    # A missing page would silently leave members out, so compare pages received with pages expected.
    export = conn.execute(
        """SELECT snapshot_date, count(DISTINCT page) AS pages_received, max(total_pages) AS pages_expected
           FROM ingest_runs WHERE tenant_id = %s AND kind = 'members' AND page IS NOT NULL
           GROUP BY snapshot_date ORDER BY snapshot_date DESC LIMIT 1""", (tenant_id,)).fetchone()
    runs = conn.execute(
        """SELECT run_id, kind, page, received, new_versions, replayed, dead_lettered, finished_at
           FROM ingest_runs WHERE tenant_id = %s ORDER BY finished_at DESC LIMIT 10""", (tenant_id,)).fetchall()
    return {"totals": totals, "latest_export": export, "flags": flags, "last_run": runs[0] if runs else None,
            "recent_runs": runs}


def merges(conn: Connection, tenant_id: str, limit: int) -> list[dict]:
    return conn.execute(
        "SELECT action, member_ids, rule, run_id, created_at FROM merge_events WHERE tenant_id = %s "
        "ORDER BY event_id DESC LIMIT %s", (tenant_id, limit)).fetchall()


def dead_letters(conn: Connection, tenant_id: str, limit: int) -> list[dict]:
    return conn.execute(
        "SELECT kind, reason, payload, first_run_id, created_at FROM dead_letters WHERE tenant_id = %s "
        "ORDER BY created_at DESC, payload_hash LIMIT %s", (tenant_id, limit)).fetchall()


def metrics(conn: Connection, tenant_id: str) -> str:
    """Prometheus text format."""
    found = summary(conn, tenant_id)
    lines = [f"member_service_{name} {value}" for name, value in found["totals"].items()]
    if found["last_run"]:
        lines.append(f"member_service_last_ingest_timestamp_seconds {found['last_run']['finished_at'].timestamp():.0f}")
    return "\n".join(lines) + "\n"


STYLE = """
:root { color-scheme: light dark; }
body { font: 16px/1.5 system-ui, sans-serif; max-width: 60rem; margin: 2rem auto; padding: 0 1rem; }
h1 { margin-bottom: 0; } h2 { font-size: 1.1rem; margin-top: 2rem; }
dl { display: grid; grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr)); gap: 1rem; margin: 1.5rem 0; }
dl div { border: 1px solid #8886; border-radius: .5rem; padding: .75rem 1rem; }
dt { font-size: .85rem; opacity: .75; } dd { margin: 0; font-size: 1.6rem; font-weight: 600; }
.scroll { overflow-x: auto; } table { border-collapse: collapse; width: 100%; }
th, td { text-align: left; padding: .4rem .75rem .4rem 0; border-bottom: 1px solid #8884; white-space: nowrap; }
td.n, th.n { text-align: right; font-variant-numeric: tabular-nums; }
.warn { border-left: 4px solid #c60; padding-left: .75rem; }
"""


def _table(headings: list[str], rows: list[list]) -> str:
    def cell(tag: str, value, numeric: bool) -> str:
        return f"<{tag}{' class=n' if numeric else ''}>{escape(str(value))}</{tag}>"

    numeric = [bool(rows) and isinstance(rows[0][i], int) for i in range(len(headings))]
    head = "".join(cell("th", h, n) for h, n in zip(headings, numeric))
    body = "".join("<tr>" + "".join(cell("td", v, n) for v, n in zip(row, numeric)) + "</tr>" for row in rows)
    return f"<div class=scroll><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"


def page(tenant_id: str, found: dict) -> str:
    totals, export, last = found["totals"], found["latest_export"], found["last_run"]
    cards = [("Source records", "source_records"), ("People", "golden_members"), ("Duplicates merged", "merged_records"),
             ("Opted out", "opted_out"), ("Claims", "claims"), ("Rejected records", "dead_letters")]
    parts = [f"<h1>Ingest status</h1><p>Tenant: {escape(tenant_id)}. Counts only; no member data is shown here.</p>"]
    if last is None:
        parts.append("<p class=warn>Nothing has been ingested yet.</p>")
    else:
        parts.append(f"<p>Last ingest: <strong>{last['finished_at']:%d %b %Y, %H:%M} UTC</strong></p>")
    if export:
        got, expected = export["pages_received"], export["pages_expected"]
        complete = expected is None or got >= expected
        parts.append(f"<p{'' if complete else ' class=warn'}>Export of {export['snapshot_date']:%d %b %Y}: "
                     f"{got} of {expected or '?'} pages received{'' if complete else '. Some members are missing.'}</p>")
    parts.append("<dl>" + "".join(f"<div><dt>{label}</dt><dd>{totals[k]}</dd></div>" for label, k in cards) + "</dl>")
    if found["flags"]:
        parts.append("<h2>Data to check</h2>" + _table(
            ["Issue", "People"], [[NOTES.get(f["flag"], f["flag"]), f["people"]] for f in found["flags"]]))
    if found["recent_runs"]:
        parts.append("<h2>Recent ingests</h2>" + _table(
            ["Finished (UTC)", "File", "Received", "New", "Replayed", "Rejected"],
            [[f"{r['finished_at']:%d %b %H:%M:%S}", r["kind"] + (f", page {r['page']}" if r["page"] else ""),
              r["received"], r["new_versions"], r["replayed"], r["dead_lettered"]] for r in found["recent_runs"]]))
    parts.append('<p><a href="/docs">API documentation</a></p>')
    return ("<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            f"<title>Ingest status</title><style>{STYLE}</style><body>{''.join(parts)}</body></html>")

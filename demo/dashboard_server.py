"""Serve the local dashboard and its read-only inquiry API."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import mimetypes
import os
import re
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

if __package__:
    from .sqlite_store import DEFAULT_DB, ROOT
else:
    from sqlite_store import DEFAULT_DB, ROOT


DASHBOARD = ROOT / "apps" / "web" / "dashboard"
ASSETS = {
    "/": "index.html",
    "/index.html": "index.html",
    "/style.css": "style.css",
    "/dashboard.js": "dashboard.js",
    "/sources.js": "sources.js",
    "/sources.css": "sources.css",
    "/media.js": "media.js",
    "/media.css": "media.css",
    "/worklist.js": "worklist.js",
    "/worklist.css": "worklist.css",
    "/worklist-sample.js": "worklist-sample.js",
}
SORTS = {
    "newest": "i.received_at DESC, i.id DESC",
    "oldest": "i.received_at ASC, i.id ASC",
    "score_desc": "d.risk_score IS NULL, d.risk_score DESC, i.received_at DESC, i.id DESC",
    "score_asc": "d.risk_score IS NULL, d.risk_score ASC, i.received_at DESC, i.id DESC",
}
FILTERS = {
    "all": "",
    "attention": "d.verdict IN ('manual_review', 'decline')",
    "complete": "d.verdict IN ('proceed', 'proceed_with_conditions')",
}
JOIN = """
FROM inquiry AS i
LEFT JOIN decision AS d ON d.id = (
    SELECT latest.id FROM decision AS latest
    WHERE latest.inquiry_id = i.id
    ORDER BY latest.created_at DESC, latest.id DESC
    LIMIT 1
)
LEFT JOIN party AS p ON p.id = d.party_id
"""
REQUIREMENT = "CASE WHEN json_valid(i.requirement_json) THEN i.requirement_json END"
BUYER = f"""COALESCE(
    NULLIF(p.display_name, ''),
    NULLIF(json_extract({REQUIREMENT}, '$.buyer_name'), ''),
    NULLIF(json_extract({REQUIREMENT}, '$.buyer.company_name'), '')
)"""
COUNTRY = f"""COALESCE(
    NULLIF(p.country, ''),
    NULLIF(json_extract({REQUIREMENT}, '$.buyer_country'), ''),
    NULLIF(json_extract({REQUIREMENT}, '$.buyer.country'), '')
)"""
SELECT = f"""
SELECT i.id, i.case_id AS caseId, i.received_at AS receivedAt,
       {BUYER} AS buyer, {COUNTRY} AS country,
       json_extract({REQUIREMENT}, '$.amount_usd') AS amount,
       COALESCE(
           json_extract({REQUIREMENT}, '$.payment_terms'),
           json_extract({REQUIREMENT}, '$.extracted.payment_terms_requested')
       ) AS payment,
       d.id AS decisionId, d.status AS reviewStatus,
       d.verdict, d.risk_score AS score, d.hard_stops_json AS hardStops,
       d.missing_json AS missing, d.conditions_json AS conditions
"""
CITATIONS = """
SELECT d.id AS decisionId, e.id, e.source, e.retrieved_at AS retrievedAt,
       e.summary, e.kind
FROM json_each(:decision_ids) AS page
JOIN decision AS d ON d.id = page.value
JOIN inquiry AS i ON i.id = d.inquiry_id AND i.run_id = d.run_id
JOIN json_each(
    CASE WHEN json_valid(d.evidence_ids_json) THEN
         CASE WHEN json_type(d.evidence_ids_json) = 'array' THEN d.evidence_ids_json END
    END
) AS cited
JOIN evidence AS e
  ON e.id = cited.value AND e.run_id = d.run_id AND e.party_id = d.party_id
WHERE cited.type = 'text' AND e.is_sensitive = 0
GROUP BY d.id, e.id
ORDER BY d.id, MIN(cited.key)
"""


def parse_day(value: str, name: str) -> date | None:
    if not value:
        return None
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError(f"{name} must be YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{name} must be a valid date") from None


def parse_int(value: str, name: str, maximum: int) -> int:
    if not re.fullmatch(r"[0-9]{1,9}", value) or not 1 <= int(value) <= maximum:
        raise ValueError(f"{name} must be an integer from 1 to {maximum}")
    return int(value)


def as_list(value: str | None) -> list:
    try:
        result = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    return result if isinstance(result, list) else []


def query_inquiries(db_path: Path, query: str) -> dict:
    if len(query) > 4096:
        raise ValueError("Query string is too long")
    values = parse_qs(query, keep_blank_values=True, max_num_fields=16)
    defaults = {
        "q": "", "from": "", "to": "", "sort": "newest", "filter": "all",
        "page": "1", "page_size": "25",
    }
    for key, supplied in values.items():
        if key not in defaults or len(supplied) != 1:
            raise ValueError("Invalid or repeated query parameter")
        defaults[key] = supplied[0]

    search = defaults["q"].strip()
    if len(search) > 200:
        raise ValueError("q must be at most 200 characters")
    start = parse_day(defaults["from"], "from")
    end = parse_day(defaults["to"], "to")
    if start and end and start > end:
        raise ValueError("from must be on or before to")
    sort = defaults["sort"]
    filter_by = defaults["filter"]
    if sort not in SORTS or filter_by not in FILTERS:
        raise ValueError("Invalid sort or filter")
    page = parse_int(defaults["page"], "page", 999_999_999)
    page_size = parse_int(defaults["page_size"], "page_size", 100)

    predicates = []
    parameters = {}
    if FILTERS[filter_by]:
        predicates.append(FILTERS[filter_by])
    if start:
        predicates.append("i.received_at >= :start")
        parameters["start"] = start.isoformat()
    if end:
        predicates.append("i.received_at < :end")
        parameters["end"] = (end + timedelta(days=1)).isoformat() if end < date.max else "9999-12-31Z"
    if search:
        columns = ("i.case_id", "i.id", BUYER, COUNTRY)
        predicates.append("(" + " OR ".join(f"instr(lower({column}), lower(:search)) > 0" for column in columns) + ")")
        parameters["search"] = search
    where = "WHERE " + " AND ".join(predicates) if predicates else ""
    count_source = JOIN if search or filter_by != "all" else "FROM inquiry AS i"
    target = db_path.resolve()
    stat = target.stat()
    identity = hashlib.sha256(f"{target}\0{stat.st_dev}\0{stat.st_ino}".encode()).hexdigest()
    uri = target.as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        total = db.execute(f"SELECT COUNT(*) {count_source} {where}", parameters).fetchone()[0]
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, pages)
        offset = (page - 1) * page_size
        rows = []
        if offset < total:
            rows = db.execute(
                f"{SELECT} {JOIN} {where} ORDER BY {SORTS[sort]} LIMIT :limit OFFSET :offset",
                dict(parameters, limit=page_size, offset=offset),
            ).fetchall()
        citations = {}
        decision_ids = [row["decisionId"] for row in rows if row["decisionId"] is not None]
        if decision_ids:
            for row in db.execute(CITATIONS, {"decision_ids": json.dumps(decision_ids)}):
                citation = dict(row)
                decision_id = citation.pop("decisionId")
                citations.setdefault(decision_id, []).append(citation)

    items = []
    for row in rows:
        item = dict(row)
        item["citations"] = citations.get(item.pop("decisionId"), [])
        for field in ("amount", "score"):
            if isinstance(item[field], float) and not math.isfinite(item[field]):
                item[field] = None
        for field in ("hardStops", "missing", "conditions"):
            item[field] = as_list(item[field])
        items.append(item)
    return {
        "items": items, "total": total, "page": page, "pageSize": page_size,
        "databaseId": identity,
    }


class DashboardServer(ThreadingHTTPServer):
    def __init__(self, port: int, db_path: Path):
        self.db_path = db_path
        super().__init__(("127.0.0.1", port), DashboardHandler)


class DashboardHandler(BaseHTTPRequestHandler):
    def send_body(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, status: HTTPStatus, value: dict) -> None:
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_body(status, body, "application/json; charset=utf-8")

    def do_GET(self) -> None:
        # Validate Host to keep loopback data behind a local origin.
        port = self.server.server_port
        if self.headers.get("Host") not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            self.send_json(HTTPStatus.FORBIDDEN, {"error": "Use the local dashboard URL"})
            return
        try:
            url = urlsplit(self.path)
        except ValueError:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid request URL"})
            return
        if url.path == "/api/inquiries":
            try:
                result = query_inquiries(self.server.db_path, url.query)
            except ValueError as error:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            except (sqlite3.Error, OSError) as error:
                self.log_error("Inquiry query failed: %s", error)
                self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Inquiry database unavailable"})
            else:
                self.send_json(HTTPStatus.OK, result)
            return
        name = ASSETS.get(url.path)
        if name:
            try:
                body = (DASHBOARD / name).read_bytes()
            except FileNotFoundError:
                pass
            else:
                content_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
                self.send_body(HTTPStatus.OK, body, f"{content_type}; charset=utf-8")
                return
        self.send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    do_HEAD = do_GET


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path(os.environ.get("TRADEDESK_DB", DEFAULT_DB)))
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    with DashboardServer(args.port, args.db) as server:
        print(f"Dashboard http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()

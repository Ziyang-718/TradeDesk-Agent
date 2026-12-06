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
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile
from contextlib import closing
from datetime import date, datetime, timedelta
from html import escape
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

if __package__:
    from . import sandbox_pages
    from .dashboard_evidence import structured_citation
    from .sqlite_store import DEFAULT_DB, ROOT
else:
    import sandbox_pages
    from dashboard_evidence import structured_citation
    from sqlite_store import DEFAULT_DB, ROOT


DASHBOARD = ROOT / "apps" / "web" / "dashboard"
SANDBOX_DIR = DASHBOARD / "sandbox"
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
    "/evidence-card.js": "evidence-card.js",
    "/sandbox.html": "sandbox.html",
    "/sandbox.js": "sandbox.js",
    "/sandbox.css": "sandbox.css",
    "/sandbox-home.js": "sandbox-home.js",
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
       d.id AS decisionId, d.status AS reviewStatus, d.data_mode AS dataMode,
       d.verdict, d.risk_score AS score, d.hard_stops_json AS hardStops,
       d.missing_json AS missing, d.conditions_json AS conditions
"""
CITATIONS = """
SELECT d.id AS decisionId, e.id, e.source, e.retrieved_at AS retrievedAt,
       e.summary, e.kind, e.collector_version AS collectorVersion, e.license, e.valid_until AS validUntil,
       e.is_simulated AS isSimulated,
       CASE WHEN e.kind IN ('sanctions_screen', 'trade_flow') THEN e.facts_json END AS factsJson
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
SOURCE_CITATIONS = """
SELECT c.evidence_id AS evidenceId, c.id, c.kind, c.source_uri AS sourceUri,
       c.publisher, c.title, c.quote, c.locator_json AS locator,
       c.retrieved_at AS retrievedAt, c.license, c.confidence, c.is_simulated AS isSimulated
FROM json_each(:evidence_ids) AS page
JOIN citation AS c ON c.evidence_id = page.value
JOIN evidence AS e ON e.id = c.evidence_id
WHERE e.is_sensitive = 0
ORDER BY c.evidence_id, c.retrieved_at DESC, c.id
"""
DECISION_COMPONENTS = """
   ((c.kind = 'rules' AND c.name = 'risk_rules' AND c.version = d.rules_version)
 OR (c.kind = 'engine' AND c.name = 'rules_eval' AND c.version = d.engine_version))
"""
PUBLIC_EVIDENCE_FIELDS = """
    id, kind, subject, source, tool, tool_version, collector_version, summary,
    confidence, retrieved_at, valid_until, license, is_simulated
"""
PUBLIC_CITATION_FIELDS = """
    c.id, c.evidence_id, c.kind, c.source_uri, c.publisher, c.title, c.quote,
    c.locator_json, c.language, c.retrieved_at, c.accessed_at, c.license,
    c.sha256, c.confidence, c.is_simulated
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


def parse_utc_boundary(value: str, name: str) -> str | None:
    if not value:
        return None
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value):
        raise ValueError(f"{name} must be an ISO UTC timestamp at whole-second precision")
    try:
        datetime.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{name} must be a valid UTC timestamp") from None
    # The prefix includes both fractional and whole-second stored timestamps.
    return value[:-1]


def as_list(value: str | None) -> list:
    try:
        result = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    return result if isinstance(result, list) else []


def query_inquiries(db_path: Path, query: str, *, allow_export: bool = False) -> dict:
    if len(query) > 4096:
        raise ValueError("Query string is too long")
    values = parse_qs(query, keep_blank_values=True, max_num_fields=16)
    defaults = {
        "q": "", "from": "", "to": "", "sort": "newest", "filter": "all",
        "page": "1", "page_size": "25", "export": "", "from_at": "", "to_at": "",
    }
    for key, supplied in values.items():
        if key not in defaults or (key == "export" and not allow_export) or len(supplied) != 1:
            raise ValueError("Invalid or repeated query parameter")
        defaults[key] = supplied[0]

    search = defaults["q"].strip()
    if len(search) > 200:
        raise ValueError("q must be at most 200 characters")
    start = parse_day(defaults["from"], "from")
    end = parse_day(defaults["to"], "to")
    if start and end and start > end:
        raise ValueError("from must be on or before to")
    from_at = parse_utc_boundary(defaults["from_at"], "from_at")
    to_at = parse_utc_boundary(defaults["to_at"], "to_at")
    if (from_at or to_at) and (start or end):
        raise ValueError("Use UTC dates or UTC timestamps, not both")
    if from_at and to_at and from_at >= to_at:
        raise ValueError("from_at must be before to_at")
    sort = defaults["sort"]
    filter_by = defaults["filter"]
    if sort not in SORTS or filter_by not in FILTERS:
        raise ValueError("Invalid sort or filter")
    page = parse_int(defaults["page"], "page", 999_999_999)
    page_size = parse_int(defaults["page_size"], "page_size", 100)
    export = defaults["export"] == "xlsx"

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
    if from_at:
        predicates.append("i.received_at >= :from_at")
        parameters["from_at"] = from_at
    if to_at:
        predicates.append("i.received_at < :to_at")
        parameters["to_at"] = to_at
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
        if export:
            if total > 100_000:
                raise ValueError("Export is limited to 100,000 matching inquiries")
            rows = db.execute(
                f"{SELECT} {JOIN} {where} ORDER BY {SORTS[sort]}", parameters
            ).fetchall()
        elif offset < total:
            rows = db.execute(
                f"{SELECT} {JOIN} {where} ORDER BY {SORTS[sort]} LIMIT :limit OFFSET :offset",
                dict(parameters, limit=page_size, offset=offset),
            ).fetchall()
        citations = {}
        source_citations = {}
        evidence_versions = {}
        version_metadata = {}
        evaluation_metadata = {}
        decision_ids = [row["decisionId"] for row in rows if row["decisionId"] is not None]
        if decision_ids:
            for row in db.execute(CITATIONS, {"decision_ids": json.dumps(decision_ids)}):
                citation = dict(row)
                decision_id = citation.pop("decisionId")
                citation.update(structured_citation(citation["kind"], citation.pop("factsJson")))
                citations.setdefault(decision_id, []).append(citation)
            evidence_ids = list(dict.fromkeys(
                citation["id"] for values in citations.values() for citation in values
            ))
            if evidence_ids:
                for citation in db.execute(SOURCE_CITATIONS, {"evidence_ids": json.dumps(evidence_ids)}):
                    source_citations.setdefault(citation["evidenceId"], []).append(dict(citation))
            for row in db.execute(
                """SELECT e.id AS evidence_id, c.id, c.kind, c.name, c.version,
                          c.content_hash, c.git_commit, c.effective_from
                     FROM json_each(:evidence_ids) AS page
                     JOIN evidence e ON e.id=page.value
                     JOIN component_version c ON c.kind='collector' AND c.name=e.tool
                        AND c.version=e.collector_version
                        AND c.effective_from <= e.retrieved_at
                        AND (c.effective_to IS NULL OR e.retrieved_at < c.effective_to)
                    ORDER BY e.id, c.effective_from DESC""",
                {"evidence_ids": json.dumps(evidence_ids)},
            ):
                evidence_versions.setdefault(row["evidence_id"], []).append(dict(row))
            for row in db.execute(
                f"""SELECT d.id AS decision_id, c.kind, c.name, c.version, c.content_hash,
                          c.git_commit, c.effective_from
                     FROM json_each(:decision_ids) AS page
                     JOIN decision d ON d.id=page.value
                     JOIN component_version c ON {DECISION_COMPONENTS}
                        AND c.effective_from <= d.created_at
                        AND (c.effective_to IS NULL OR d.created_at < c.effective_to)
                    ORDER BY d.id, c.kind, c.effective_from DESC""",
                {"decision_ids": json.dumps(decision_ids)},
            ):
                version_metadata.setdefault(row["decision_id"], []).append(dict(row))
            for row in db.execute(
                """SELECT d.id AS decision_id, e.id, e.component_kind, e.component_name,
                          e.component_version, e.dataset, e.metric, e.value, e.n, e.notes, e.created_at
                     FROM json_each(:decision_ids) AS page
                     JOIN decision d ON d.id=page.value
                     JOIN eval_result e ON
                        ((e.component_kind='rules' AND e.component_name='risk_rules' AND e.component_version=d.rules_version)
                      OR (e.component_kind='engine' AND e.component_name='rules_eval' AND e.component_version=d.engine_version))
                    ORDER BY d.id, e.created_at DESC""",
                {"decision_ids": json.dumps(decision_ids)},
            ):
                evaluation_metadata.setdefault(row["decision_id"], []).append(dict(row))

    items = []
    for row in rows:
        item = dict(row)
        decision_id = item.pop("decisionId")
        item["citations"] = citations.get(decision_id, [])
        for citation in item["citations"]:
            citation["citations"] = source_citations.get(citation["id"], [])
            citation["componentVersions"] = evidence_versions.get(citation["id"], [])
        item["componentVersions"] = version_metadata.get(decision_id, [])
        item["evalResults"] = evaluation_metadata.get(decision_id, [])
        for field in ("amount", "score"):
            if isinstance(item[field], float) and not math.isfinite(item[field]):
                item[field] = None
        for field in ("hardStops", "missing", "conditions"):
            item[field] = as_list(item[field])
        items.append(item)
    result = {
        "items": items, "total": total, "page": page, "pageSize": page_size,
        "databaseId": identity,
    }
    if export:
        result["exportRows"] = items
    return result


def export_xlsx(items: list[dict]) -> bytes:
    """Create a small, dependency-free XLSX workbook using inline string cells."""
    columns = [
        ("询盘编号", "caseId"), ("买家", "buyer"), ("国家", "country"),
        ("收到时间", "receivedAt"), ("金额 USD", "amount"), ("付款条件", "payment"),
        ("建议结论", "verdict"), ("风险分数", "score"), ("数据模式", "dataMode"), ("硬停规则", "hardStops"),
        ("缺失证据", "missing"), ("推进条件", "conditions"),
        ("来源摘要", "citations"), ("组件版本", "componentVersions"),
        ("评测结果", "evalResults"),
    ]
    def value(item: dict, key: str) -> str:
        raw = item.get(key)
        if key in {"hardStops", "missing", "conditions", "citations", "componentVersions", "evalResults"}:
            return json.dumps(raw or [], ensure_ascii=False, separators=(",", ":"))
        text = "" if raw is None else str(raw)
        text = "".join(char for char in text if char in "\t\n\r" or ord(char) >= 32)
        return text[:32_767]
    rows = [[label for label, _ in columns]]
    rows.extend([[value(item, key) for _, key in columns] for item in items])
    def column_name(index: int) -> str:
        result = ""
        while index:
            index, remainder = divmod(index - 1, 26)
            result = chr(65 + remainder) + result
        return result
    sheet_rows = []
    for row_number, row in enumerate(rows, 1):
        cells = []
        for column, text in enumerate(row, 1):
            cell_ref = f"{column_name(column)}{row_number}"
            numeric = row_number > 1 and columns[column - 1][1] in {"amount", "score"}
            if numeric and text:
                try:
                    number = float(text)
                    if math.isfinite(number):
                        cells.append(f'<c r="{cell_ref}"><v>{number}</v></c>')
                        continue
                except ValueError:
                    pass
            cells.append(f'<c r="{cell_ref}" t="inlineStr"><is><t xml:space="preserve">{escape(text)}</t></is></c>')
        sheet_rows.append(f'<row r="{row_number}">{"".join(cells)}</row>')
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
             + "".join(sheet_rows) + '</sheetData></worksheet>')
    workbook = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                '<sheets><sheet name="询盘结果" sheetId="1" r:id="rId1"/></sheets></workbook>')
    parts = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '</Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>',
        "xl/workbook.xml": workbook,
        "xl/_rels/workbook.xml.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '</Relationships>',
        "xl/worksheets/sheet1.xml": sheet,
    }
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return output.getvalue()



ID_PATTERN = re.compile(r"^[A-Za-z0-9_]{3,80}$")


def _safe_id(value: str, prefix: str) -> str:
    if not ID_PATTERN.match(value or "") or not value.startswith(prefix):
        raise ValueError(f"invalid id: expected {prefix}...")
    return value


def _readonly(db_path: Path) -> sqlite3.Connection:
    uri = db_path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _as_json(value: str | None, default):
    try:
        parsed = json.loads(value or "")
    except (TypeError, ValueError):
        return default
    return parsed


def query_insights(db_path: Path, query: str) -> dict:
    """列出洞察。支持 status/kind/severity/q/limit。"""
    if len(query) > 2048:
        raise ValueError("Query string is too long")
    values = parse_qs(query, keep_blank_values=True, max_num_fields=8)
    allowed = {"status", "kind", "severity", "q", "limit"}
    params = {"status": "published", "kind": "", "severity": "", "q": "", "limit": "20"}
    for key, supplied in values.items():
        if key not in allowed or len(supplied) != 1:
            raise ValueError("Invalid or repeated query parameter")
        params[key] = supplied[0]
    if params["status"] not in {"all", "draft", "published"}:
        raise ValueError("status must be all|draft|published")
    if params["severity"] and params["severity"] not in {"info", "low", "medium", "high"}:
        raise ValueError("invalid severity")
    limit = parse_int(params["limit"], "limit", 100)
    search = params["q"].strip()
    if len(search) > 100:
        raise ValueError("q must be at most 100 characters")

    predicates, bind = [], {}
    if params["status"] != "all":
        predicates.append("status = :status")
        bind["status"] = params["status"]
    if params["kind"]:
        predicates.append("kind = :kind")
        bind["kind"] = params["kind"]
    if params["severity"]:
        predicates.append("severity = :severity")
        bind["severity"] = params["severity"]
    if search:
        predicates.append("instr(lower(title || ' ' || summary), lower(:q)) > 0")
        bind["q"] = search
    where = "WHERE " + " AND ".join(predicates) if predicates else ""

    with closing(_readonly(db_path)) as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM insight {where}", bind).fetchone()[0]
        rows = conn.execute(
            f"""SELECT id, kind, title, summary, severity, confidence, status, version,
                       playbook_version, created_at, published_at,
                       json_array_length(evidence_ids_json) AS evidence_count,
                       json_array_length(citation_ids_json) AS citation_count,
                       metrics_json
                  FROM insight {where}
                 ORDER BY created_at DESC, id DESC
                 LIMIT :limit""",
            dict(bind, limit=limit),
        ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["metrics"] = _as_json(item.pop("metrics_json"), {})
        items.append(item)
    return {"items": items, "total": total, "limit": limit}


def query_insight_detail(db_path: Path, insight_id: str) -> dict:
    """洞察详情：正文 + 证据 + 引用。"""
    insight_id = _safe_id(insight_id, "ins_")
    with closing(_readonly(db_path)) as conn:
        conn.execute("BEGIN")
        row = conn.execute("SELECT * FROM insight WHERE id = ?", (insight_id,)).fetchone()
        if not row:
            raise KeyError(insight_id)
        insight = dict(row)
        evidence_ids = _as_json(insight.pop("evidence_ids_json"), [])
        citation_ids = _as_json(insight.pop("citation_ids_json"), [])
        insight["metrics"] = _as_json(insight.pop("metrics_json"), {})
        citations = []
        if citation_ids:
            placeholders = ",".join("?" * len(citation_ids))
            citations = [dict(r) for r in conn.execute(
                f"""SELECT {PUBLIC_CITATION_FIELDS} FROM citation c
                    JOIN evidence e ON e.id=c.evidence_id AND e.is_sensitive=0
                    WHERE c.id IN ({placeholders})""", citation_ids)]
        evidence = []
        if evidence_ids:
            placeholders = ",".join("?" * len(evidence_ids))
            rows = conn.execute(
                f"""SELECT {PUBLIC_EVIDENCE_FIELDS}
                      FROM evidence WHERE is_sensitive=0 AND id IN ({placeholders})""",
                evidence_ids,
            ).fetchall()
            evidence = [dict(r) for r in rows]
    return {"insight": insight, "evidence": evidence, "citations": citations}


def query_evidence(db_path: Path, evidence_id: str) -> dict:
    """证据详情：facts envelope + 引用（原文片段）。"""
    evidence_id = _safe_id(evidence_id, "ev_")
    with closing(_readonly(db_path)) as conn:
        conn.execute("BEGIN")
        row = conn.execute(
            f"SELECT {PUBLIC_EVIDENCE_FIELDS}, facts_json FROM evidence WHERE id = ? AND is_sensitive=0",
            (evidence_id,),
        ).fetchone()
        if not row:
            raise KeyError(evidence_id)
        evidence = dict(row)
        evidence["envelope"] = _as_json(evidence.pop("facts_json"), {})
        citations = [dict(r) for r in conn.execute(
            f"""SELECT {PUBLIC_CITATION_FIELDS} FROM citation c
                WHERE c.evidence_id = ? ORDER BY c.retrieved_at, c.id""", (evidence_id,))]
    return {"evidence": evidence, "citations": citations}


class DashboardServer(ThreadingHTTPServer):
    def __init__(self, port: int, db_path: Path):
        self.db_path = db_path
        super().__init__(("127.0.0.1", port), DashboardHandler)


class DashboardHandler(BaseHTTPRequestHandler):
    def send_body(self, status: HTTPStatus, body: bytes, content_type: str, **headers: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in headers.items():
            self.send_header(name, value)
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
        if url.path.startswith(("/api/", "/sandbox-content/")) and self.headers.get("Sec-Fetch-Site") in {"cross-site", "same-site"}:
            self.send_json(HTTPStatus.FORBIDDEN, {"error": "请从本地看板访问"})
            return
        if url.path == "/api/sandbox/pages":
            try:
                items = sandbox_pages.catalog(self.server.db_path, SANDBOX_DIR)
                items.sort(key=lambda item: (item["created_at"], int(item.get("modified_ns", 0)),
                                             item["id"] if isinstance(item["id"], int) else 0), reverse=True)
                self.send_json(HTTPStatus.OK, {"items": items})
            except (sqlite3.Error, OSError):
                self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Sandbox 存储暂不可用"})
            return
        sandbox_match = re.fullmatch(r"/sandbox-content/(?:(?P<id>[0-9]{1,18})|file/(?P<file>[^/]+))/(?P<action>preview|export)", url.path)
        if sandbox_match:
            filename = unquote(sandbox_match["file"]) if sandbox_match["file"] else None
            try:
                page = (sandbox_pages.folder_page(SANDBOX_DIR, filename, include_html=True) if filename
                        else sandbox_pages.read_page(self.server.db_path, int(sandbox_match["id"])))
                if page and (str(page["id"]), sandbox_pages.revision_token(page)) in sandbox_pages.deleted_reports(self.server.db_path):
                    page = None
            except FileNotFoundError:
                page = None
            except ValueError:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "请使用不超过 2 MiB 的 UTF-8 HTML"})
                return
            except (sqlite3.Error, OSError):
                self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Sandbox 存储暂不可用"})
                return
            if page is None:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "页面已删除或不存在"})
            elif sandbox_match["action"] == "export":
                disposition = ("attachment; filename=\"sandbox.html\"; filename*=UTF-8''" + quote(filename, safe="")
                               if filename else f'attachment; filename="{page["slug"]}-v{page["revision"]}.html"')
                self.send_body(HTTPStatus.OK, sandbox_pages.export_page(page).encode("utf-8"),
                               "text/html; charset=utf-8", **{
                                   "Content-Disposition": disposition
                               })
            else:
                self.send_body(HTTPStatus.OK, page["html"].encode("utf-8"), "text/html; charset=utf-8", **{
                    "Content-Security-Policy": f"{sandbox_pages.PREVIEW_POLICY}; sandbox allow-scripts; frame-ancestors 'self'",
                    "Referrer-Policy": "no-referrer",
                })
            return
        if url.path.startswith("/api/insights/"):
            insight_id = url.path.rsplit("/", 1)[-1]
            try:
                result = query_insight_detail(self.server.db_path, insight_id)
            except ValueError as error:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            except KeyError:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "insight not found"})
            except (sqlite3.Error, OSError) as error:
                self.log_error("Insight detail failed: %s", error)
                self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Insight database unavailable"})
            else:
                self.send_json(HTTPStatus.OK, result)
            return
        if url.path == "/api/insights":
            try:
                result = query_insights(self.server.db_path, url.query)
            except ValueError as error:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            except (sqlite3.Error, OSError) as error:
                self.log_error("Insight query failed: %s", error)
                self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Insight database unavailable"})
            else:
                self.send_json(HTTPStatus.OK, result)
            return
        if url.path.startswith("/api/evidence/"):
            evidence_id = url.path.rsplit("/", 1)[-1]
            try:
                result = query_evidence(self.server.db_path, evidence_id)
            except ValueError as error:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            except KeyError:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "evidence not found"})
            except (sqlite3.Error, OSError) as error:
                self.log_error("Evidence detail failed: %s", error)
                self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Evidence database unavailable"})
            else:
                self.send_json(HTTPStatus.OK, result)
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
        if url.path == "/api/inquiries/export.xlsx":
            try:
                params = dict(parse_qs(url.query, keep_blank_values=True, max_num_fields=16))
                if any(len(values) != 1 for values in params.values()):
                    raise ValueError("Repeated export parameter")
                params["export"] = ["xlsx"]
                result = query_inquiries(self.server.db_path, urlencode(params, doseq=True), allow_export=True)
                body = export_xlsx(result["exportRows"])
            except ValueError as error:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            except (sqlite3.Error, OSError) as error:
                self.log_error("Inquiry export failed: %s", error)
                self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Inquiry database unavailable"})
            else:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Disposition", 'attachment; filename="tradedesk-inquiries.xlsx"')
                self.end_headers()
                self.wfile.write(body)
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

    def sandbox_write_allowed(self) -> bool:
        port = self.server.server_port
        host = self.headers.get("Host")
        if (host not in {f"127.0.0.1:{port}", f"localhost:{port}"}
                or self.headers.get("Origin") != f"http://{host}"):
            self.send_json(HTTPStatus.FORBIDDEN, {"error": "请从本地 Sandbox 工作区操作"})
            return False
        return True

    def read_sandbox_json(self) -> dict:
        size = int(self.headers.get("Content-Length", "0"))
        if size <= 0:
            raise ValueError
        if size > 262_144:
            raise OverflowError
        content_type = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if content_type != "application/json":
            raise ValueError
        data = json.loads(self.rfile.read(size))
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise ValueError
        return data

    def remove_sandbox_reports(self, entries: list[dict], reason: str | None = None) -> None:
        if reason is not None and not isinstance(reason, str):
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "移除原因无效"})
            return
        try:
            batch = sandbox_pages.delete_reports(
                self.server.db_path, SANDBOX_DIR, entries,
                actor="local-dashboard", reason=reason,
            )
        except ValueError as error:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
        except KeyError as error:
            self.send_json(HTTPStatus.CONFLICT, {"error": error.args[0]})
        except (sqlite3.Error, OSError):
            self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "无法写入 Sandbox 移除记录"})
        else:
            self.send_json(HTTPStatus.OK, {"removed": True, "count": len(entries), "batchId": batch})

    def restore_sandbox_reports(self, entries: list[dict]) -> None:
        try:
            count = sandbox_pages.restore_reports(self.server.db_path, entries)
        except ValueError as error:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
        except KeyError as error:
            self.send_json(HTTPStatus.CONFLICT, {"error": error.args[0]})
        except (sqlite3.Error, OSError):
            self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "无法写入 Sandbox 恢复记录"})
        else:
            self.send_json(HTTPStatus.OK, {"restored": True, "count": count})

    def do_POST(self) -> None:
        routes = {
            "/api/sandbox/pages/batch-delete",
            "/api/sandbox/pages/batch-restore",
        }
        if self.path not in routes:
            self.send_json(HTTPStatus.NOT_FOUND, {"error": "接口不存在"})
            return
        if not self.sandbox_write_allowed():
            return
        try:
            data = self.read_sandbox_json()
        except OverflowError:
            self.close_connection = True
            self.send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "请求体超过 256 KiB"})
            return
        except (ValueError, RecursionError):
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "请求格式无效"})
            return
        if self.path.endswith("batch-restore"):
            self.restore_sandbox_reports(data["items"])
        else:
            self.remove_sandbox_reports(data["items"], data.get("reason"))

    def do_DELETE(self) -> None:
        if not self.sandbox_write_allowed():
            return
        match = re.fullmatch(r"/api/sandbox/pages/(?:(?P<id>[0-9]{1,18})|file/(?P<file>[^/]+))", self.path)
        if not match:
            self.send_json(HTTPStatus.NOT_FOUND, {"error": "页面不存在"})
            return
        try:
            if match["file"]:
                page = sandbox_pages.folder_page(SANDBOX_DIR, unquote(match["file"]))
            else:
                page = sandbox_pages.read_page(self.server.db_path, int(match["id"]))
        except (FileNotFoundError, ValueError):
            page = None
        except (sqlite3.Error, OSError):
            self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Sandbox 存储暂不可用"})
            return
        if page is None:
            self.send_json(HTTPStatus.NOT_FOUND, {"error": "页面不存在"})
            return
        self.remove_sandbox_reports([{"id": str(page["id"]), "revision_token": sandbox_pages.revision_token(page)}])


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

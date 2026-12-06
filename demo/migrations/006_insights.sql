-- 006 · 洞察（insight）
-- 适用：已有 demo/tradedesk.db（v5）。新库直接执行 schema.sql。
-- 用法：sqlite3 demo/tradedesk.db < demo/migrations/006_insights.sql

BEGIN;

CREATE TABLE IF NOT EXISTS insight_run (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, scope TEXT NOT NULL DEFAULT 'all',
  params_json TEXT NOT NULL DEFAULT '{}', playbook_version TEXT, engine_version TEXT,
  data_mode TEXT, status TEXT NOT NULL DEFAULT 'running',
  stats_json TEXT NOT NULL DEFAULT '{}',
  started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), finished_at TEXT
);

CREATE TABLE IF NOT EXISTS insight (
  id TEXT PRIMARY KEY, insight_run_id TEXT NOT NULL REFERENCES insight_run(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, title TEXT NOT NULL, summary TEXT NOT NULL, body_md TEXT,
  severity TEXT NOT NULL DEFAULT 'info', confidence REAL, dedupe_key TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'draft', version INTEGER NOT NULL DEFAULT 1, supersedes_id TEXT,
  evidence_ids_json TEXT NOT NULL DEFAULT '[]', citation_ids_json TEXT NOT NULL DEFAULT '[]',
  metrics_json TEXT NOT NULL DEFAULT '{}', playbook_version TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), published_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_insight_run ON insight(insight_run_id, created_at);
CREATE INDEX IF NOT EXISTS ix_insight_status ON insight(status, severity);

CREATE TABLE IF NOT EXISTS insight_evidence (
  insight_id TEXT NOT NULL REFERENCES insight(id) ON DELETE CASCADE,
  evidence_id TEXT NOT NULL, relation TEXT NOT NULL DEFAULT 'supports',
  PRIMARY KEY (insight_id, evidence_id, relation)
);

CREATE TABLE IF NOT EXISTS retrospective (
  id TEXT PRIMARY KEY, scope TEXT NOT NULL DEFAULT 'all', window_start TEXT, window_end TEXT,
  metrics_json TEXT NOT NULL DEFAULT '{}', findings_json TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'draft',
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE IF NOT EXISTS insight_proposal (
  id TEXT PRIMARY KEY, retrospective_id TEXT REFERENCES retrospective(id),
  target_kind TEXT NOT NULL, target_name TEXT NOT NULL, current_version TEXT,
  proposed_patch_json TEXT NOT NULL, rationale TEXT, status TEXT NOT NULL DEFAULT 'proposed',
  applied_component_id TEXT, applied_commit TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), decided_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_proposal_status ON insight_proposal(status, created_at);

CREATE VIEW IF NOT EXISTS v_insight_published AS
SELECT i.id, i.kind, i.title, i.severity, i.confidence, i.version, i.playbook_version,
       i.published_at, (SELECT COUNT(*) FROM insight_evidence e WHERE e.insight_id = i.id) AS evidence_refs
  FROM insight i WHERE i.status = 'published';

CREATE VIEW IF NOT EXISTS v_insight_provenance AS
SELECT i.id, i.insight_run_id, i.kind, i.title, i.status, i.version, i.playbook_version,
       i.dedupe_key, json_array_length(i.evidence_ids_json) AS evidence_count,
       json_array_length(i.citation_ids_json) AS citation_count, i.metrics_json, i.created_at
  FROM insight i;

CREATE VIEW IF NOT EXISTS v_proposal_queue AS
SELECT p.id, p.target_kind, p.target_name, p.current_version, p.status, p.rationale,
       p.retrospective_id, p.created_at
  FROM insight_proposal p WHERE p.status = 'proposed' ORDER BY p.created_at;

CREATE VIEW IF NOT EXISTS v_retrospect_summary AS
SELECT r.id, r.scope, r.window_start, r.window_end, r.status,
       json_array_length(r.findings_json) AS findings,
       (SELECT COUNT(*) FROM insight_proposal p WHERE p.retrospective_id = r.id) AS proposals,
       r.created_at
  FROM retrospective r;

INSERT OR REPLACE INTO schema_migration(version, name, applied_by)
VALUES (6, '006_insights', 'A');

COMMIT;

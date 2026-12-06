-- 005 · 版本、引用与可追溯性
-- 适用：已有 demo/tradedesk.db（v4）。新库直接执行 schema.sql。
-- 用法：sqlite3 demo/tradedesk.db < demo/migrations/005_versioning_citations.sql

BEGIN;

-- 1) 证据补充：许可、有效期、采集器版本
ALTER TABLE evidence ADD COLUMN license TEXT;
ALTER TABLE evidence ADD COLUMN valid_until TEXT;
ALTER TABLE evidence ADD COLUMN collector_version TEXT;

-- 2) 决策补充：版本号、上一版指针、变更原因、数据模式
ALTER TABLE decision ADD COLUMN engine_version TEXT;
ALTER TABLE decision ADD COLUMN decision_version INTEGER NOT NULL DEFAULT 1;
ALTER TABLE decision ADD COLUMN supersedes_decision_id TEXT;
ALTER TABLE decision ADD COLUMN change_reason TEXT;
ALTER TABLE decision ADD COLUMN data_mode TEXT NOT NULL DEFAULT 'fixture';

-- 3) 评估补充：引擎/权重/阈值/特征/代码版本
ALTER TABLE risk_assessment ADD COLUMN engine_version TEXT;
ALTER TABLE risk_assessment ADD COLUMN weights_hash TEXT;
ALTER TABLE risk_assessment ADD COLUMN thresholds_hash TEXT;
ALTER TABLE risk_assessment ADD COLUMN feature_version TEXT;
ALTER TABLE risk_assessment ADD COLUMN code_commit TEXT;
ALTER TABLE risk_assessment ADD COLUMN data_mode TEXT NOT NULL DEFAULT 'fixture';

-- 4) 新表
CREATE TABLE IF NOT EXISTS component_version (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, version TEXT NOT NULL,
  content_hash TEXT NOT NULL, git_commit TEXT, config_json TEXT NOT NULL DEFAULT '{}',
  effective_from TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  effective_to TEXT, supersedes_id TEXT, status TEXT NOT NULL DEFAULT 'active',
  notes TEXT, created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_component ON component_version(kind, name, version, content_hash);
CREATE INDEX IF NOT EXISTS ix_component_lookup ON component_version(kind, name, effective_from DESC);

CREATE TABLE IF NOT EXISTS citation (
  id TEXT PRIMARY KEY, evidence_id TEXT NOT NULL REFERENCES evidence(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, source_uri TEXT NOT NULL, publisher TEXT, title TEXT, quote TEXT,
  locator_json TEXT NOT NULL DEFAULT '{}', language TEXT, retrieved_at TEXT NOT NULL,
  accessed_at TEXT, license TEXT, sha256 TEXT, confidence REAL,
  is_simulated INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_citation_evidence ON citation(evidence_id);
CREATE INDEX IF NOT EXISTS ix_citation_source ON citation(source_uri);
CREATE TRIGGER IF NOT EXISTS trg_citation_no_update BEFORE UPDATE ON citation
BEGIN SELECT RAISE(ABORT, 'citation is immutable: insert a new row instead'); END;

CREATE TABLE IF NOT EXISTS artifact (
  sha256 TEXT PRIMARY KEY, media_type TEXT, bytes INTEGER, storage_ref TEXT NOT NULL,
  source_url TEXT, license TEXT, created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE IF NOT EXISTS agent_run (
  id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES run(id) ON DELETE CASCADE, task_id TEXT,
  agent TEXT NOT NULL, agent_version TEXT, kind TEXT, model TEXT,
  model_params_json TEXT NOT NULL DEFAULT '{}', prompt_name TEXT, prompt_version TEXT,
  prompt_hash TEXT, input_hash TEXT, output_hash TEXT, tokens_in INTEGER, tokens_out INTEGER,
  cost_usd REAL, latency_ms INTEGER, status TEXT NOT NULL DEFAULT 'ok', error TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS ix_agent_run ON agent_run(run_id, agent, created_at);

CREATE TABLE IF NOT EXISTS match_candidate (
  id TEXT PRIMARY KEY, run_id TEXT NOT NULL, party_id TEXT, query TEXT NOT NULL,
  algorithm TEXT NOT NULL, algorithm_version TEXT, threshold REAL, candidates_json TEXT NOT NULL,
  chosen_entity_id TEXT, chosen_list_id TEXT, chosen_score REAL, decision TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS ix_match_run ON match_candidate(run_id, party_id);

CREATE TABLE IF NOT EXISTS eval_result (
  id TEXT PRIMARY KEY, component_kind TEXT NOT NULL, component_name TEXT NOT NULL,
  component_version TEXT NOT NULL, dataset TEXT NOT NULL, metric TEXT NOT NULL,
  value REAL NOT NULL, n INTEGER, run_id TEXT, notes TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS ix_eval_component ON eval_result(component_kind, component_name, created_at);

CREATE TABLE IF NOT EXISTS schema_migration (
  version INTEGER PRIMARY KEY, name TEXT NOT NULL, checksum TEXT,
  applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), applied_by TEXT
);

-- 5) 历史数据回填
UPDATE decision SET decision_version = 1 WHERE decision_version IS NULL;
UPDATE decision SET data_mode = 'fixture' WHERE data_mode IS NULL;

INSERT OR REPLACE INTO schema_migration(version, name, applied_by) VALUES
  (1, '001_evidence_snapshot', 'A'),
  (2, '002_dashboard_indexes', 'A'),
  (3, '003_trade_flow', 'A'),
  (4, '004_evidence_simulated', 'A'),
  (5, '005_versioning_citations', 'A');


-- 6) 视图（与 schema.sql 保持一致）
DROP VIEW IF EXISTS v_component_current;
CREATE VIEW v_component_current AS
SELECT c.kind, c.name, c.version, c.content_hash, c.effective_from, c.status
  FROM component_version c
 WHERE c.status = 'active' AND c.effective_to IS NULL
   AND c.id = (SELECT c2.id FROM component_version c2
                WHERE c2.kind = c.kind AND c2.name = c.name
                  AND c2.status = 'active' AND c2.effective_to IS NULL
                ORDER BY c2.effective_from DESC, c2.rowid DESC LIMIT 1);

DROP VIEW IF EXISTS v_citation_index;
CREATE VIEW v_citation_index AS
SELECT c.id, c.evidence_id, e.kind AS evidence_kind, e.subject,
       c.kind AS citation_kind, c.source_uri, c.quote, c.retrieved_at, c.is_simulated, c.confidence
  FROM citation c JOIN evidence e ON e.id = c.evidence_id;

DROP VIEW IF EXISTS v_evidence_provenance;
CREATE VIEW v_evidence_provenance AS
SELECT e.id, e.run_id, e.party_id, e.kind, e.subject, e.tool, e.tool_version,
       e.collector_version, e.source, e.retrieved_at, e.valid_until, e.is_simulated, e.license,
       (SELECT COUNT(*) FROM citation c WHERE c.evidence_id = e.id) AS citations,
       e.payload_sha256
  FROM evidence e;

DROP VIEW IF EXISTS v_decision_history;
CREATE VIEW v_decision_history AS
SELECT d.inquiry_id, i.case_id, d.decision_version, d.verdict, d.risk_score, d.risk_band,
       d.rules_version, d.engine_version, d.data_mode, d.evidence_snapshot_id,
       d.supersedes_decision_id, d.change_reason, d.status, d.created_at
  FROM decision d JOIN inquiry i ON i.id = d.inquiry_id;

DROP VIEW IF EXISTS v_version_lineage;
CREATE VIEW v_version_lineage AS
SELECT a.kind, a.name, a.version, a.content_hash, a.effective_from,
       b.version AS supersedes_version, a.status, a.notes
  FROM component_version a
  LEFT JOIN component_version b ON b.id = a.supersedes_id;

COMMIT;

-- 001 · 决策版本化：加入 evidence snapshot
-- 背景：docs/13-abc-parallel-work-plan.md §4 —— decision 唯一键缺少 snapshot，
--       证据刷新后用同一规则重算会撞唯一约束，或被迫覆盖旧 decision，破坏可重放。
-- 适用：已有 demo.db（CREATE TABLE IF NOT EXISTS 不会给旧表加列）。
-- 用法：sqlite3 demo/demo.db < demo/migrations/001_evidence_snapshot.sql
-- 新库直接执行 schema.sql 即可，无需本迁移。

BEGIN;

CREATE TABLE IF NOT EXISTS evidence_snapshot (
  id              TEXT PRIMARY KEY,
  run_id          TEXT NOT NULL REFERENCES run(id) ON DELETE CASCADE,
  party_id        TEXT NOT NULL,
  evidence_ids_json TEXT NOT NULL,
  evidence_hash   TEXT NOT NULL,
  frozen_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  UNIQUE(party_id, evidence_hash)
);

ALTER TABLE decision ADD COLUMN evidence_snapshot_id TEXT REFERENCES evidence_snapshot(id);
ALTER TABLE risk_assessment ADD COLUMN evidence_snapshot_id TEXT REFERENCES evidence_snapshot(id);

DROP INDEX IF EXISTS ux_decision_inquiry;
CREATE UNIQUE INDEX IF NOT EXISTS ux_decision_version
  ON decision(inquiry_id, rules_version, evidence_snapshot_id);

DROP VIEW IF EXISTS v_case_status;
CREATE VIEW v_case_status AS
SELECT i.run_id, i.case_id, i.status AS inquiry_status,
       d.verdict, d.risk_score, d.risk_band, d.status AS decision_status,
       (SELECT COUNT(*) FROM evidence e WHERE e.party_id = d.party_id) AS evidence_count,
       (SELECT COUNT(*) FROM tool_call t WHERE t.run_id = i.run_id) AS tool_calls,
       i.created_at
FROM inquiry i
LEFT JOIN decision d ON d.id = (
  SELECT d2.id FROM decision d2
   WHERE d2.inquiry_id = i.id
   ORDER BY d2.created_at DESC
   LIMIT 1
);

COMMIT;

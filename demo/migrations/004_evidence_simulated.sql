-- 004 · 证据真实性标记
-- 背景：cases.example.json 的 mock_evidence 是合成数据，但 source 字段写的是真实 URI
--       （rdap://…、dns://…），看起来像抓取结果。加显式标记，避免把 fixture 当成审计证据。
-- 用法：sqlite3 demo/tradedesk.db < demo/migrations/004_evidence_simulated.sql

BEGIN;

ALTER TABLE evidence ADD COLUMN is_simulated INTEGER NOT NULL DEFAULT 0;

-- 历史数据回填：fixture 的来源前缀 / 本地名单
UPDATE evidence
   SET is_simulated = 1
 WHERE source LIKE 'fixture://%'
    OR source LIKE 'local://%'
    OR source LIKE 'rdap://%'
    OR source LIKE 'dns://%'
    OR source LIKE 'mx://%';

COMMIT;

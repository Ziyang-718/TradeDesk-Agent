-- 003 · 采集器参考数据：贸易流水
-- 背景：data_scraping/ 的 comtrade / eurostat / china_customs 输出的是「参考数据集」，
--       不是按买家的一条条证据。先落成可查询的表，再由 DD agent 生成 per-case evidence。
-- 用法：sqlite3 demo/tradedesk.db < demo/migrations/003_trade_flow.sql

BEGIN;

CREATE TABLE IF NOT EXISTS trade_flow (
  id          TEXT PRIMARY KEY,
  source      TEXT NOT NULL,
  reporter    TEXT,
  partner     TEXT,
  hs_code     TEXT,
  flow        TEXT,
  period      TEXT,
  value       REAL,
  currency    TEXT,
  qty         REAL,
  qty_unit    TEXT,
  extra_json  TEXT NOT NULL DEFAULT '{}',
  fetched_at  TEXT,
  raw_ref     TEXT,
  ingested_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  UNIQUE(source, reporter, partner, hs_code, flow, period, currency)
);

CREATE INDEX IF NOT EXISTS ix_trade_lookup ON trade_flow(partner, hs_code);

COMMIT;

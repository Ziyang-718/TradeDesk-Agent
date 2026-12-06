-- TradeDesk 1-Day Demo · SQLite schema (WAL)
-- 用途：多智能体协作总线 + 领域表 + 证据/决策/审计
-- 约定：JSON 字段存 TEXT；时间存 ISO-8601 UTC 字符串（strftime('%Y-%m-%dT%H:%M:%fZ','now')）
-- 启动：sqlite3 demo/demo.db < demo/schema.sql

PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;

-- ============================================================
-- 1. 运行与总线
-- ============================================================

CREATE TABLE IF NOT EXISTS run (
  id            TEXT PRIMARY KEY,              -- run_<ulid>
  kind          TEXT NOT NULL,                 -- demo | smoke | replay
  status        TEXT NOT NULL DEFAULT 'running', -- running | done | failed
  started_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  finished_at   TEXT,
  meta_json     TEXT NOT NULL DEFAULT '{}'
);

-- 任务队列：claim 用 UPDATE ... RETURNING，lease 到期可被重新领取
CREATE TABLE IF NOT EXISTS task (
  id            TEXT PRIMARY KEY,
  run_id        TEXT NOT NULL REFERENCES run(id) ON DELETE CASCADE,
  kind          TEXT NOT NULL,                 -- intake | due_diligence | decision | quote
  agent         TEXT NOT NULL,                 -- intake | dd | decision | any
  status        TEXT NOT NULL DEFAULT 'queued',-- queued | leased | done | failed | dead
  priority      INTEGER NOT NULL DEFAULT 0,
  payload_json  TEXT NOT NULL DEFAULT '{}',
  result_json   TEXT,
  error         TEXT,
  attempts      INTEGER NOT NULL DEFAULT 0,
  max_attempts  INTEGER NOT NULL DEFAULT 3,
  claimed_by    TEXT,
  lease_until   TEXT,
  created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  updated_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS ix_task_pick ON task(agent, status, priority DESC, created_at);
CREATE INDEX IF NOT EXISTS ix_task_run  ON task(run_id, status);

-- Agent 间消息（观察协作过程用，也用于解耦）
CREATE TABLE IF NOT EXISTS message (
  id             TEXT PRIMARY KEY,
  run_id         TEXT NOT NULL REFERENCES run(id) ON DELETE CASCADE,
  from_agent     TEXT NOT NULL,
  to_agent       TEXT NOT NULL,                -- 广播用 '*'
  kind           TEXT NOT NULL,                -- requirement_ready | evidence_ready | decision_ready | ...
  correlation_id TEXT,
  payload_json   TEXT NOT NULL DEFAULT '{}',
  created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS ix_msg_run ON message(run_id, created_at);

-- 可观测日志（控制台直接读这张表画时间线）
CREATE TABLE IF NOT EXISTS agent_log (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id     TEXT NOT NULL,
  agent      TEXT NOT NULL,
  level      TEXT NOT NULL DEFAULT 'info',     -- info | warn | error
  event      TEXT NOT NULL,                    -- claimed | tool_call | rule_hit | verdict | degrade
  detail_json TEXT NOT NULL DEFAULT '{}',
  ts         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS ix_log_run ON agent_log(run_id, ts);

-- ============================================================
-- 2. 领域表
-- ============================================================

CREATE TABLE IF NOT EXISTS inquiry (
  id            TEXT PRIMARY KEY,
  run_id        TEXT NOT NULL REFERENCES run(id) ON DELETE CASCADE,
  case_id       TEXT NOT NULL,
  channel       TEXT NOT NULL,                 -- email | web_form | manual
  raw_text      TEXT NOT NULL,
  received_at   TEXT NOT NULL,
  requirement_json TEXT,                       -- 抽取结果（B 的 IntakeAgent 写）
  status        TEXT NOT NULL DEFAULT 'received', -- received|parsed|dd_running|decided|failed
  created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_inquiry_case ON inquiry(run_id, case_id);
CREATE INDEX IF NOT EXISTS ix_inquiry_received ON inquiry(received_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS party (
  id            TEXT PRIMARY KEY,
  run_id        TEXT NOT NULL REFERENCES run(id) ON DELETE CASCADE,
  display_name  TEXT,
  email         TEXT,
  domain        TEXT,
  country       TEXT,                          -- ISO2
  meta_json     TEXT NOT NULL DEFAULT '{}',
  created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS ix_party_domain ON party(domain);

-- 证据：写入后不可变（触发器强制），修正必须新增一条
CREATE TABLE IF NOT EXISTS evidence (
  id            TEXT PRIMARY KEY,              -- ev_<ulid>
  run_id        TEXT NOT NULL REFERENCES run(id) ON DELETE CASCADE,
  party_id      TEXT REFERENCES party(id),
  kind          TEXT NOT NULL,                 -- domain_whois|dns_mx|sanctions_screen|company_registry|vat_check|trade_flow|product
  subject       TEXT NOT NULL,
  source        TEXT NOT NULL,                 -- whois://rdap.org 等
  tool          TEXT NOT NULL,
  tool_version  TEXT NOT NULL DEFAULT '0.1.0',
  facts_json    TEXT NOT NULL DEFAULT '{}',    -- 归一化字段，规则直接读
  summary       TEXT NOT NULL DEFAULT '',
  confidence    REAL NOT NULL DEFAULT 0.0,
  raw_ref       TEXT,                          -- cache/<tool>/<hash>.json
  payload_sha256 TEXT,
  snapshot_date TEXT,                          -- 离线名单快照日期
  retrieved_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  is_sensitive  INTEGER NOT NULL DEFAULT 0,
  UNIQUE(run_id, kind, subject, payload_sha256)
);
CREATE INDEX IF NOT EXISTS ix_ev_party ON evidence(party_id, kind);

CREATE TRIGGER IF NOT EXISTS trg_evidence_immutable
BEFORE UPDATE ON evidence
BEGIN
  SELECT RAISE(ABORT, 'evidence is immutable: insert a new row instead');
END;

CREATE TABLE IF NOT EXISTS tool_call (
  id          TEXT PRIMARY KEY,
  run_id      TEXT NOT NULL,
  tool        TEXT NOT NULL,
  subject     TEXT,
  status      TEXT NOT NULL,                   -- ok | degraded | error | cache
  latency_ms  INTEGER NOT NULL DEFAULT 0,
  cost_usd    REAL NOT NULL DEFAULT 0,
  cache_hit   INTEGER NOT NULL DEFAULT 0,
  error_code  TEXT,
  evidence_id TEXT,
  created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS ix_tool_run ON tool_call(run_id, created_at);

CREATE TABLE IF NOT EXISTS risk_assessment (
  id             TEXT PRIMARY KEY,
  run_id         TEXT NOT NULL,
  party_id       TEXT NOT NULL,
  rules_version  TEXT NOT NULL,
  evidence_snapshot_id TEXT REFERENCES evidence_snapshot(id),
  dimension_json TEXT NOT NULL DEFAULT '{}',   -- {identity: 55, compliance: 0, ...}
  total_score    REAL,
  band           TEXT,                         -- low|medium|high|critical
  hard_stops_json TEXT NOT NULL DEFAULT '[]',
  missing_json   TEXT NOT NULL DEFAULT '[]',
  evidence_ids_json TEXT NOT NULL DEFAULT '[]',
  created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

-- 冻结的证据快照：C 的规则只读快照，不读"最新 evidence"，
-- 保证「同一快照 + 同一规则版本 → 同一结论」，且证据刷新后可重新评估。
CREATE TABLE IF NOT EXISTS evidence_snapshot (
  id              TEXT PRIMARY KEY,            -- snap_<hash>
  run_id          TEXT NOT NULL REFERENCES run(id) ON DELETE CASCADE,
  party_id        TEXT NOT NULL,
  evidence_ids_json TEXT NOT NULL,             -- 有序 evidence id 列表
  evidence_hash   TEXT NOT NULL,               -- 对 (id,facts,published_at) 稳定序列化后的 sha256
  frozen_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  UNIQUE(party_id, evidence_hash)
);

CREATE TABLE IF NOT EXISTS decision (
  id            TEXT PRIMARY KEY,
  run_id        TEXT NOT NULL,
  inquiry_id    TEXT NOT NULL REFERENCES inquiry(id),
  party_id      TEXT NOT NULL REFERENCES party(id),
  verdict       TEXT NOT NULL,                 -- proceed|proceed_with_conditions|manual_review|decline
  risk_score    REAL,
  risk_band     TEXT,
  evidence_snapshot_id TEXT REFERENCES evidence_snapshot(id),
  hard_stops_json TEXT NOT NULL DEFAULT '[]',
  conditions_json TEXT NOT NULL DEFAULT '[]',
  narrative_json  TEXT NOT NULL DEFAULT '{}',
  missing_json    TEXT NOT NULL DEFAULT '[]',
  evidence_ids_json TEXT NOT NULL DEFAULT '[]',
  rules_version TEXT NOT NULL,
  status        TEXT NOT NULL DEFAULT 'auto_proposed', -- auto_proposed|confirmed|overridden
  reviewed_by   TEXT,
  review_reason TEXT,
  created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
-- 同一询盘可有多版决策（新证据快照 = 新版本），旧行不可 UPDATE；
-- 用 v_case_status / current_decision_id 指向当前版本。
CREATE UNIQUE INDEX IF NOT EXISTS ux_decision_version
  ON decision(inquiry_id, rules_version, evidence_snapshot_id);
CREATE INDEX IF NOT EXISTS ix_decision_latest
  ON decision(inquiry_id, created_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS audit_event (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id      TEXT,
  actor       TEXT NOT NULL,                   -- agent:intake | user:risk01 | system
  action      TEXT NOT NULL,                   -- inquiry.created | evidence.added | decision.confirmed ...
  target_type TEXT,
  target_id   TEXT,
  before_json TEXT,
  after_json  TEXT,
  trace_id    TEXT,
  created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS ix_audit_target ON audit_event(target_type, target_id);

-- Audit is an append-only ledger. Reviews are represented by new events/rows.
CREATE TRIGGER IF NOT EXISTS trg_audit_no_update
BEFORE UPDATE ON audit_event
BEGIN
  SELECT RAISE(ABORT, 'audit_event is append-only');
END;
CREATE TRIGGER IF NOT EXISTS trg_audit_no_delete
BEFORE DELETE ON audit_event
BEGIN
  SELECT RAISE(ABORT, 'audit_event is append-only');
END;

-- Assessment rows are versioned snapshots; corrections create a new assessment.
CREATE TRIGGER IF NOT EXISTS trg_assessment_no_update
BEFORE UPDATE ON risk_assessment
BEGIN
  SELECT RAISE(ABORT, 'risk_assessment is append-only');
END;
CREATE TRIGGER IF NOT EXISTS trg_assessment_no_delete
BEFORE DELETE ON risk_assessment
BEGIN
  SELECT RAISE(ABORT, 'risk_assessment is append-only');
END;

-- ============================================================
-- 3. 外部响应缓存（离线演示 / 成本控制）
-- ============================================================

CREATE TABLE IF NOT EXISTS cache (
  key         TEXT PRIMARY KEY,                -- <tool>:<sha256(subject+params)>
  tool        TEXT NOT NULL,
  subject     TEXT,
  status      TEXT NOT NULL DEFAULT 'ok',
  body_json   TEXT NOT NULL,
  sha256      TEXT,
  fetched_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  expires_at  TEXT
);
CREATE INDEX IF NOT EXISTS ix_cache_tool ON cache(tool, fetched_at);

-- ============================================================
-- 4. 静态参照表（由 demo/fetch_data.py 灌入）
-- ============================================================

CREATE TABLE IF NOT EXISTS free_email_domains (domain TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS disposable_domains (domain TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS country_risk (
  country TEXT PRIMARY KEY,                    -- ISO2
  level   TEXT NOT NULL,                       -- low|medium|high
  note    TEXT
);
CREATE TABLE IF NOT EXISTS hs_category (
  hs_prefix TEXT PRIMARY KEY,
  category  TEXT NOT NULL,
  requires_inspection INTEGER NOT NULL DEFAULT 0
);

-- 制裁名单（脱敏后仅存索引所需字段）
CREATE TABLE IF NOT EXISTS sanctions_entity (
  list_id    TEXT NOT NULL,                    -- ofac | eu | un | uk
  entity_id  TEXT NOT NULL,
  schema     TEXT,                             -- Person | Company | Vessel ...
  name       TEXT NOT NULL,
  name_norm  TEXT NOT NULL,                    -- 小写去符号，供匹配
  aliases    TEXT,
  countries  TEXT,
  dataset    TEXT,
  PRIMARY KEY (list_id, entity_id)
);
CREATE INDEX IF NOT EXISTS ix_sanctions_norm ON sanctions_entity(name_norm);
CREATE VIRTUAL TABLE IF NOT EXISTS sanctions_fts USING fts5(
  name, aliases, entity_id UNINDEXED, list_id UNINDEXED, tokenize='unicode61'
);

-- 离线数据快照元信息（决策里要写清用的是哪天的名单）
CREATE TABLE IF NOT EXISTS dataset_meta (
  name        TEXT PRIMARY KEY,               -- ofac_sdn | os_sanctions | static
  source_url  TEXT,
  snapshot_date TEXT,
  rows        INTEGER,
  bytes       INTEGER,
  loaded_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

-- ============================================================
-- 5. 便捷视图（控制台直接查）
-- ============================================================

CREATE VIEW IF NOT EXISTS v_case_status AS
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

CREATE VIEW IF NOT EXISTS v_agent_activity AS
SELECT run_id, agent, event, COUNT(*) AS n, MAX(ts) AS last_ts
FROM agent_log
GROUP BY run_id, agent, event;

-- ============================================================
-- 6. 任务领取示例（A 在 bus.py 里实现同一语义）
-- ============================================================
-- UPDATE task
--    SET status='leased', claimed_by=:agent,
--        lease_until=strftime('%Y-%m-%dT%H:%M:%fZ','now','+60 seconds'),
--        attempts=attempts+1, updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
--  WHERE id = (
--        SELECT id FROM task
--         WHERE status='queued' AND (agent=:agent OR agent='any')
--         ORDER BY priority DESC, created_at
--         LIMIT 1)
-- RETURNING *;
--
-- 心跳：UPDATE task SET lease_until=...+60s WHERE id=? AND claimed_by=?;
-- 回收：UPDATE task SET status='queued', claimed_by=NULL, lease_until=NULL
--        WHERE status='leased' AND lease_until < strftime('%Y-%m-%dT%H:%M:%fZ','now');
-- 失败：attempts<max_attempts → 'queued'，否则 'dead'。

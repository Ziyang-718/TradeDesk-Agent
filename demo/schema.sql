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
  is_simulated  INTEGER NOT NULL DEFAULT 0,   -- 1 = fixture 合成，不是真实抓取
  license       TEXT,                        -- 数据许可（CC-BY-NC-4.0 / public-domain / internal）
  valid_until   TEXT,                        -- 证据有效期（过期需复检）
  collector_version TEXT,                    -- 采集器版本（B 的实现版本）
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
  engine_version TEXT,
  weights_hash   TEXT,                       -- 权重表内容哈希
  thresholds_hash TEXT,                      -- 阈值表内容哈希
  feature_version TEXT,                      -- 特征/映射版本
  code_commit    TEXT,
  data_mode      TEXT NOT NULL DEFAULT 'fixture',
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
  engine_version TEXT,                       -- 规则引擎实现版本
  decision_version INTEGER NOT NULL DEFAULT 1,
  supersedes_decision_id TEXT,               -- 上一版决策（重算产生新版本）
  change_reason TEXT,                        -- 为什么产生新版本
  data_mode     TEXT NOT NULL DEFAULT 'fixture', -- fixture|live|mixed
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
-- 4.5 采集器参考数据：贸易流水（data_scraping/ 的输出）
-- ============================================================

CREATE TABLE IF NOT EXISTS trade_flow (
  id          TEXT PRIMARY KEY,
  source      TEXT NOT NULL,                  -- comtrade | eurostat | china_customs
  reporter    TEXT,                           -- 申报国 ISO2/ISO3
  partner     TEXT,                           -- 伙伴国/目的地
  hs_code     TEXT,
  flow        TEXT,                           -- X/M 或 import/export
  period      TEXT,                           -- 2023 / 2024-01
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

-- ============================================================
-- 4.6 版本、引用与可追溯性
-- ============================================================

-- 组件版本：规则/提示词/模型/采集器/解析器/数据集/映射表，任何"会产生结论"的东西都要有版本
CREATE TABLE IF NOT EXISTS component_version (
  id             TEXT PRIMARY KEY,
  kind           TEXT NOT NULL,               -- schema|rules|engine|prompt|model|collector|agent|parser|dataset|normalizer
  name           TEXT NOT NULL,               -- rules-0.1.0 / domain-intel / decide-prompt
  version        TEXT NOT NULL,
  content_hash   TEXT NOT NULL,               -- 文件或配置的内容哈希
  git_commit     TEXT,
  config_json    TEXT NOT NULL DEFAULT '{}',
  effective_from TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  effective_to   TEXT,                        -- NULL = 当前生效
  supersedes_id  TEXT,
  status         TEXT NOT NULL DEFAULT 'active', -- active|retired|experimental
  notes          TEXT,
  created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_component ON component_version(kind, name, version, content_hash);
CREATE INDEX IF NOT EXISTS ix_component_lookup ON component_version(kind, name, effective_from DESC);

-- 引用（citation）：结论要能回到"原文那一段"，而不是只回一个 URL
CREATE TABLE IF NOT EXISTS citation (
  id           TEXT PRIMARY KEY,
  evidence_id  TEXT NOT NULL REFERENCES evidence(id) ON DELETE CASCADE,
  kind         TEXT NOT NULL,                 -- api_field|web_page|list_row|document|manual
  source_uri   TEXT NOT NULL,                 -- 精确 URL / rdap:// / sqlite://
  publisher    TEXT,
  title        TEXT,
  quote        TEXT,                          -- 原文片段（citations 的核心）
  locator_json TEXT NOT NULL DEFAULT '{}',    -- {"json_pointer":"/entity/status"} | {"page":3,"line":12}
  language     TEXT,
  retrieved_at TEXT NOT NULL,
  accessed_at  TEXT,
  license      TEXT,
  sha256       TEXT,                          -- quote 或原文哈希
  confidence   REAL,
  is_simulated INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_citation_evidence ON citation(evidence_id);
CREATE INDEX IF NOT EXISTS ix_citation_source ON citation(source_uri);

CREATE TRIGGER IF NOT EXISTS trg_citation_no_update
BEFORE UPDATE ON citation
BEGIN
  SELECT RAISE(ABORT, 'citation is immutable: insert a new row instead');
END;

-- 内容寻址的原始载荷（证据的 raw_ref 指向这里）
CREATE TABLE IF NOT EXISTS artifact (
  sha256      TEXT PRIMARY KEY,
  media_type  TEXT,
  bytes       INTEGER,
  storage_ref TEXT NOT NULL,                  -- demo/raw/... 或对象存储 key
  source_url  TEXT,
  license     TEXT,
  created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

-- Agent/LLM 调用记录：模型、提示词、输入输出哈希、token、成本
CREATE TABLE IF NOT EXISTS agent_run (
  id             TEXT PRIMARY KEY,
  run_id         TEXT NOT NULL REFERENCES run(id) ON DELETE CASCADE,
  task_id        TEXT,
  agent          TEXT NOT NULL,
  agent_version  TEXT,
  kind           TEXT,                        -- extract|screen|decide_narrative|market
  model          TEXT,
  model_params_json TEXT NOT NULL DEFAULT '{}',
  prompt_name    TEXT,
  prompt_version TEXT,
  prompt_hash    TEXT,
  input_hash     TEXT,
  output_hash    TEXT,
  tokens_in      INTEGER,
  tokens_out     INTEGER,
  cost_usd       REAL,
  latency_ms     INTEGER,
  status         TEXT NOT NULL DEFAULT 'ok',  -- ok|fallback|error
  error          TEXT,
  created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS ix_agent_run ON agent_run(run_id, agent, created_at);

-- 实体匹配候选：保留"为什么判成这个主体"，而不是只留最终分数
CREATE TABLE IF NOT EXISTS match_candidate (
  id              TEXT PRIMARY KEY,
  run_id          TEXT NOT NULL,
  party_id        TEXT,
  query           TEXT NOT NULL,
  algorithm       TEXT NOT NULL,              -- fts5+difflib / rapidfuzz
  algorithm_version TEXT,
  threshold       REAL,
  candidates_json TEXT NOT NULL,              -- [{name, list_id, score}]
  chosen_entity_id TEXT,
  chosen_list_id  TEXT,
  chosen_score    REAL,
  decision        TEXT,                       -- auto_hit|no_hit|manual_review
  created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS ix_match_run ON match_candidate(run_id, party_id);

-- 评测结果：把指标绑到组件版本上，才能比较"新版是否更好"
CREATE TABLE IF NOT EXISTS eval_result (
  id              TEXT PRIMARY KEY,
  component_kind  TEXT NOT NULL,
  component_name  TEXT NOT NULL,
  component_version TEXT NOT NULL,
  dataset         TEXT NOT NULL,
  metric          TEXT NOT NULL,
  value           REAL NOT NULL,
  n               INTEGER,
  run_id          TEXT,
  notes           TEXT,
  created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS ix_eval_component ON eval_result(component_kind, component_name, created_at);

-- 迁移台账（user_version 只给一个数字，这里记谁在什么时候应用了什么）
CREATE TABLE IF NOT EXISTS schema_migration (
  version    INTEGER PRIMARY KEY,
  name       TEXT NOT NULL,
  checksum   TEXT,
  applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  applied_by TEXT
);

-- ============================================================
-- ============================================================
-- 4.7 洞察（insight）：读取库 → 生成结论 → 写回库
-- ============================================================

CREATE TABLE IF NOT EXISTS insight_run (
  id              TEXT PRIMARY KEY,
  kind            TEXT NOT NULL,
  scope           TEXT NOT NULL DEFAULT 'all',
  params_json     TEXT NOT NULL DEFAULT '{}',
  playbook_version TEXT,
  engine_version  TEXT,
  data_mode       TEXT,
  status          TEXT NOT NULL DEFAULT 'running',
  stats_json      TEXT NOT NULL DEFAULT '{}',
  started_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  finished_at     TEXT
);

CREATE TABLE IF NOT EXISTS insight (
  id              TEXT PRIMARY KEY,
  insight_run_id  TEXT NOT NULL REFERENCES insight_run(id) ON DELETE CASCADE,
  kind            TEXT NOT NULL,
  title           TEXT NOT NULL,
  summary         TEXT NOT NULL,
  body_md         TEXT,
  severity        TEXT NOT NULL DEFAULT 'info',
  confidence      REAL,
  dedupe_key      TEXT NOT NULL UNIQUE,
  status          TEXT NOT NULL DEFAULT 'draft',
  version         INTEGER NOT NULL DEFAULT 1,
  supersedes_id   TEXT,
  evidence_ids_json TEXT NOT NULL DEFAULT '[]',
  citation_ids_json TEXT NOT NULL DEFAULT '[]',
  metrics_json    TEXT NOT NULL DEFAULT '{}',
  playbook_version TEXT,
  created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  published_at    TEXT
);
CREATE INDEX IF NOT EXISTS ix_insight_run ON insight(insight_run_id, created_at);
CREATE INDEX IF NOT EXISTS ix_insight_status ON insight(status, severity);

CREATE TABLE IF NOT EXISTS insight_evidence (
  insight_id  TEXT NOT NULL REFERENCES insight(id) ON DELETE CASCADE,
  evidence_id TEXT NOT NULL,
  relation    TEXT NOT NULL DEFAULT 'supports',
  PRIMARY KEY (insight_id, evidence_id, relation)
);

CREATE TABLE IF NOT EXISTS retrospective (
  id            TEXT PRIMARY KEY,
  scope         TEXT NOT NULL DEFAULT 'all',
  window_start  TEXT,
  window_end    TEXT,
  metrics_json  TEXT NOT NULL DEFAULT '{}',
  findings_json TEXT NOT NULL DEFAULT '[]',
  status        TEXT NOT NULL DEFAULT 'draft',
  created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE IF NOT EXISTS insight_proposal (
  id                 TEXT PRIMARY KEY,
  retrospective_id   TEXT REFERENCES retrospective(id),
  target_kind        TEXT NOT NULL,
  target_name        TEXT NOT NULL,
  current_version    TEXT,
  proposed_patch_json TEXT NOT NULL,
  rationale          TEXT,
  status             TEXT NOT NULL DEFAULT 'proposed',
  applied_component_id TEXT,
  applied_commit     TEXT,
  created_at         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  decided_at         TEXT
);
CREATE INDEX IF NOT EXISTS ix_proposal_status ON insight_proposal(status, created_at);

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

CREATE VIEW IF NOT EXISTS v_component_current AS
SELECT c.kind, c.name, c.version, c.content_hash, c.effective_from, c.status
  FROM component_version c
 WHERE c.status = 'active'
   AND c.effective_to IS NULL
   AND c.id = (
        SELECT c2.id FROM component_version c2
         WHERE c2.kind = c.kind AND c2.name = c.name
           AND c2.status = 'active' AND c2.effective_to IS NULL
         ORDER BY c2.effective_from DESC, c2.rowid DESC
         LIMIT 1);

CREATE VIEW IF NOT EXISTS v_citation_index AS
SELECT c.id, c.evidence_id, e.kind AS evidence_kind, e.subject,
       c.kind AS citation_kind, c.source_uri, c.quote, c.retrieved_at,
       c.is_simulated, c.confidence
  FROM citation c
  JOIN evidence e ON e.id = c.evidence_id;

CREATE VIEW IF NOT EXISTS v_evidence_provenance AS
SELECT e.id, e.run_id, e.party_id, e.kind, e.subject, e.tool, e.tool_version,
       e.collector_version, e.source, e.retrieved_at, e.valid_until,
       e.is_simulated, e.license,
       (SELECT COUNT(*) FROM citation c WHERE c.evidence_id = e.id) AS citations,
       e.payload_sha256
  FROM evidence e;

CREATE VIEW IF NOT EXISTS v_decision_history AS
SELECT d.inquiry_id, i.case_id, d.decision_version, d.verdict, d.risk_score,
       d.risk_band, d.rules_version, d.engine_version, d.data_mode,
       d.evidence_snapshot_id, d.supersedes_decision_id, d.change_reason,
       d.status, d.created_at
  FROM decision d
  JOIN inquiry i ON i.id = d.inquiry_id
 ORDER BY d.inquiry_id, d.decision_version DESC;

CREATE VIEW IF NOT EXISTS v_version_lineage AS
SELECT a.kind, a.name, a.version, a.content_hash, a.effective_from,
       b.version AS supersedes_version, a.status, a.notes
  FROM component_version a
  LEFT JOIN component_version b ON b.id = a.supersedes_id;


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

-- 洞察相关视图
CREATE VIEW IF NOT EXISTS v_insight_published AS
SELECT i.id, i.kind, i.title, i.severity, i.confidence, i.version,
       i.playbook_version, i.published_at,
       (SELECT COUNT(*) FROM insight_evidence e WHERE e.insight_id = i.id) AS evidence_refs
  FROM insight i
 WHERE i.status = 'published';

CREATE VIEW IF NOT EXISTS v_insight_provenance AS
SELECT i.id, i.insight_run_id, i.kind, i.title, i.status, i.version,
       i.playbook_version, i.dedupe_key,
       json_array_length(i.evidence_ids_json) AS evidence_count,
       json_array_length(i.citation_ids_json) AS citation_count,
       i.metrics_json, i.created_at
  FROM insight i;

CREATE VIEW IF NOT EXISTS v_proposal_queue AS
SELECT p.id, p.target_kind, p.target_name, p.current_version, p.status,
       p.rationale, p.retrospective_id, p.created_at
  FROM insight_proposal p
 WHERE p.status = 'proposed'
 ORDER BY p.created_at;

CREATE VIEW IF NOT EXISTS v_retrospect_summary AS
SELECT r.id, r.scope, r.window_start, r.window_end, r.status,
       json_array_length(r.findings_json) AS findings,
       (SELECT COUNT(*) FROM insight_proposal p WHERE p.retrospective_id = r.id) AS proposals,
       r.created_at
  FROM retrospective r;

# TradeDesk 数据库架构（SQLite · demo v6）

> 最后核对：2026-12-06 11:30 ｜ 文件：`demo/tradedesk.db` ｜ 大小 5.1 MB ｜ `PRAGMA user_version = 6`
> 定位：**本地演示与开发库**，不是生产库。正式版按 ADR-0007 迁到 PostgreSQL + 对象存储。

## 1. 一句话架构

单文件 SQLite（WAL）承担三件事：**agent 任务总线**、**证据/决策的事实库**、**版本与引用的审计库**。
所有写入经由唯一入口 `demo/sqlite_store.py::Store`，B/C 的 agent 不直接持有数据库连接。

```
渠道 / fixture
   │  seed.py（建 run + intake 任务）
   ▼
Runner ──claim──► Agent.handle(task, bus)
   │                  │ Intake: inquiry + party + requirement
   │                  │ DD:     evidence(+citation) → freeze_snapshot
   │                  │ Decision: rules → assessment + decision(+version)
   ▼                  ▼
            SQLite（WAL，单写者）
   │
   ├── dashboard_server（只读）→ 看板
   └── history.py（只读）→ 决策历史 / 引用 / 匹配依据
```

## 2. 设计原则

| # | 原则 | 落地方式 |
| --- | --- | --- |
| 1 | **单写者** | 只有 `Store` 打开写连接；agent 通过 `bus.py` 操作 |
| 2 | **证据不可变** | `trg_evidence_immutable`：`UPDATE evidence` 直接报错，修正只能插新行 |
| 3 | **快照冻结** | `evidence_snapshot` 固化证据 ID 列表 + 哈希；规则只读快照，不读"最新" |
| 4 | **决策版本化** | 唯一键 `(inquiry_id, rules_version, evidence_snapshot_id)`；重算产生新 `decision_version`，旧行保留 |
| 5 | **引用可追溯** | `citation` 存原文片段 + locator，而不是只存 URL |
| 6 | **审计只追加** | `audit_event`、`risk_assessment` 禁止 UPDATE/DELETE |
| 7 | **数据真实性显式** | `evidence.is_simulated`、`run.meta.data_mode`、`citation.is_simulated` |
| 8 | **版本即一等公民** | 规则/引擎/采集器/提示词全部登记到 `component_version` |

## 3. 对象总览

| 类型 | 数量 | 说明 |
| --- | --- | --- |
| 主表 | 33 | 含 FTS5 虚表 `sanctions_fts` |
| FTS 影子表 | 5 | `sanctions_fts_*`，由 SQLite 自动维护 |
| 视图 | 11 | 看板、审计、洞察的只读视图 |
| 触发器 | 6 | 不可变约束 |
| 索引 | 22 个命名索引 | 其中 3 个唯一；另有 3 处表级 UNIQUE 约束 |

## 4. 表分组

### 4.1 运行与总线（5）

| 表 | 主键 | 用途 | 关键字段 |
| --- | --- | --- | --- |
| `run` | `id` | 一次批处理 | `kind`、`status`、`meta_json`（含 `data_mode`） |
| `task` | `id` | 任务队列 | `agent`、`status`（queued/leased/done/failed/dead）、`attempts`、`lease_until` |
| `message` | `id` | agent 间消息 | `from_agent`→`to_agent`、`kind`、`correlation_id` |
| `agent_log` | 自增 | 可观测事件流 | `event`、`level`、`detail_json` |
| `tool_call` | `id` | 外部/内部工具调用账本 | `tool`、`status`、`latency_ms`、`cost_usd`、`cache_hit`、`evidence_id` |

> 领取语义：`UPDATE ... WHERE status='queued' ... RETURNING *`，`lease_until` 同时充当重试退避的 not-before。

### 4.2 业务（4）

| 表 | 主键 | 用途 |
| --- | --- | --- |
| `inquiry` | `id` | 询盘主记录；`requirement_json` 存抽取结果；唯一 `(run_id, case_id)` |
| `party` | `id` | 交易对手（按 `domain` 去重） |
| `risk_assessment` | `id` | 规则评估（append-only）：维度分、总分、命中规则、缺失项 |
| `decision` | `id` | 对外结论；`decision_version`、`supersedes_decision_id`、`change_reason`、`data_mode` |

### 4.3 证据与引用（4）

| 表 | 用途 | 说明 |
| --- | --- | --- |
| `evidence` | 唯一事实来源 | `facts_json` 为稳定 envelope：`schema_version / facts / field_sources / missing_fields`；`payload_sha256` 支持幂等；`is_simulated`、`license`、`valid_until`、`collector_version` |
| `evidence_snapshot` | 冻结的证据集合 | `evidence_ids_json` + `evidence_hash`，唯一 `(party_id, evidence_hash)` |
| `citation` | 结论引用的原文片段 | `quote`、`locator_json`（json_pointer/page/line/cell）、`source_uri`、`license`、`is_simulated`；**不可 UPDATE** |
| `artifact` | 内容寻址的原始载荷 | `sha256` 主键、`storage_ref`；当前为空（原始文件仍在磁盘） |

### 4.4 参考数据（7）

| 表 | 行数（当前） | 来源 |
| --- | --- | --- |
| `sanctions_entity` | 19,630 | OFAC SDN（可扩展到 EU/UN/OpenSanctions） |
| `sanctions_fts` | 19,630 | FTS5 虚表，供候选召回 |
| `trade_flow` | 44 | Comtrade 36 + Eurostat 8 |
| `country_risk` | 53 | 自建国家风险分级 |
| `free_email_domains` | 46 | 免费邮箱域 |
| `disposable_domains` | 40 | 一次性邮箱域 |
| `hs_category` | 21 | HS→品类 + 是否需验货 |
| `dataset_meta` | 3 | 数据集快照日期/行数/来源 |

> `trade_flow` 唯一键：`(source, reporter, partner, hs_code, flow, period, currency)`，重复导入幂等。

### 4.5 版本与治理（5）

| 表 | 用途 | 关键点 |
| --- | --- | --- |
| `component_version` | 规则/引擎/提示词/模型/采集器/解析器/数据集版本 | `content_hash`、`effective_from/to`、`supersedes_id`、`status` |
| `agent_run` | 每次 agent 调用 | `agent_version`、`model`、`prompt_version/hash`、输入输出哈希、token、成本、耗时 |
| `match_candidate` | 实体匹配依据 | `candidates_json`、`threshold`、`chosen_*`、`decision` |
| `eval_result` | 指标绑版本 | `component_*`、`dataset`、`metric`、`value`、`n` |
| `schema_migration` | 迁移台账 | `version`、`name`、`checksum`、`applied_at`、`applied_by` |

### 4.6 审计与缓存（2）

- `audit_event`：append-only（禁 UPDATE/DELETE），记录 `actor / action / target / before / after / trace_id`。
- `cache`：外部响应缓存，键 `tool:sha256(params)`，带 `expires_at`。


### 4.7 洞察（6）

| 表 | 用途 | 关键点 |
| --- | --- | --- |
| `insight_run` | 一次洞察生成/回溯运行 | `kind`、`scope`、`playbook_version`、`engine_version`、`data_mode`、`stats_json` |
| `insight` | 洞察正文 | `dedupe_key`（唯一，幂等）、`severity`、`status`(draft/published)、`version`、`evidence_ids_json`、`citation_ids_json`、`metrics_json` |
| `insight_evidence` | 洞察 ↔ 证据关系 | `relation`：supports / contradicts / context |
| `retrospective` | 历史回溯结果 | `metrics_json`、`findings_json`、窗口时间 |
| `insight_proposal` | 可执行改进提案 | `target_kind`、`proposed_patch_json`、`status`、`applied_commit`（真实 Git SHA） |

## 5. 关系图

```mermaid
erDiagram
    run ||--o{ inquiry : "run_id"
    run ||--o{ task : "run_id"
    run ||--o{ message : "run_id"
    run ||--o{ evidence : "run_id"
    run ||--o{ agent_run : "run_id"

    inquiry ||--o{ decision : "inquiry_id"
    party ||--o{ evidence : "party_id"
    party ||--o{ evidence_snapshot : "party_id"
    party ||--o{ match_candidate : "party_id"

    evidence ||--o{ citation : "evidence_id"
    evidence_snapshot }o--o{ evidence : "evidence_ids_json"

    evidence_snapshot ||--o{ risk_assessment : "evidence_snapshot_id"
    evidence_snapshot ||--o{ decision : "evidence_snapshot_id"

    component_version ||--o| component_version : "supersedes_id"
    decision ||--o| decision : "supersedes_decision_id"

    sanctions_entity ||--|| sanctions_fts : "list_id+entity_id"
    trade_flow }o--o{ party : "partner_country"
```

## 6. 数据流（一次案例）

```
1. seed         run(meta.data_mode) + task(intake)
2. intake       inquiry(requirement_json) + party
3. dd           evidence ×N（幂等：run_id+kind+subject+payload_sha256）
                  └─ citation ×N（quote + locator）
                evidence_snapshot（冻结 ID 列表 + hash）
4. decision     risk_assessment（rules/engine/weights/thresholds 哈希）
                decision（verdict + decision_version + supersedes + change_reason）
                tool_call / agent_run / audit_event
5. insight      insight_run → insight（读决策/证据/贸易流水，写 dedupe_key 幂等）
6. retro        retrospective → insight_proposal（回溯指标 → 可执行提案）
7. evolve       proposal → playbook 新版本 + component_version + git commit
8. 只读消费      v_decision_history / v_insight_published / v_proposal_queue
```

## 7. 不变量与约束

| 约束 | 实现 |
| --- | --- |
| 证据不可改 | `trg_evidence_immutable` |
| 引用不可改 | `trg_citation_no_update` |
| 评估不可改/删 | `trg_assessment_no_update/delete` |
| 审计不可改/删 | `trg_audit_no_update/delete` |
| 同案唯一 | `ux_inquiry_case(run_id, case_id)` |
| 决策版本唯一 | `ux_decision_version(inquiry_id, rules_version, evidence_snapshot_id)` |
| 组件版本唯一 | `ux_component(kind, name, version, content_hash)` |
| 证据幂等 | `UNIQUE(run_id, kind, subject, payload_sha256)` |
| 快照复用 | `UNIQUE(party_id, evidence_hash)` |
| 贸易流水幂等 | `UNIQUE(source, reporter, partner, hs_code, flow, period, currency)` |

## 8. 视图（只读）

| 视图 | 用途 |
| --- | --- |
| `v_case_status` | 看板主查询：询盘 + 最新决策 + 证据数 |
| `v_decision_history` | 决策版本链与原因 |
| `v_evidence_provenance` | 证据来源 + 引用数 + 真实性 |
| `v_citation_index` | 引用检索（URI / 片段 / 时间） |
| `v_component_current` | 当前生效的组件版本 |
| `v_version_lineage` | 版本继承链 |
| `v_agent_activity` | 每个 agent 的事件聚合 |
| `v_insight_published` | 已发布洞察 + 证据引用数 |
| `v_insight_provenance` | 洞察的来源/版本/引用计数 |
| `v_proposal_queue` | 待处理的改进提案 |
| `v_retrospect_summary` | 回溯结果概览 |

## 9. 数据真实性与模式

| 标记 | 取值 | 含义 |
| --- | --- | --- |
| `evidence.is_simulated` | 0 / 1 | 1 = fixture 合成，不是真实抓取 |
| `citation.is_simulated` | 0 / 1 | 同上，引用级 |
| `decision.data_mode` | `fixture` / `live` / `mixed` | 本次结论的数据基础 |
| `run.meta_json.data_mode` | 同上 | 批次级 |

当前库：`citation` 23 条（fixture 18、真实 5），`decision.data_mode = fixture`。

## 10. 容量与维护

| 项 | 现状 / 建议 |
| --- | --- |
| 文件大小 | 5.0 MB（其中制裁名单约占 4.5 MB） |
| WAL | `journal_mode=WAL`，`synchronous=NORMAL`；备份前先 `PRAGMA wal_checkpoint(TRUNCATE)` |
| 备份 | `copy demo\tradedesk.db demo\backups\tradedesk-YYYYMMDD.db`（单文件即可拷走） |
| 重建 | `python -m demo.run --all --fresh`：审计/评估 append-only 不能删行，所以整库重建，再从 `demo/raw/` + `data_scraping/data/output/` 恢复参考数据 |
| 仅重灌参考数据 | `python -m demo.ingest --dir data_scraping/data/output` |
| 迁移 | 新库直接 `schema.sql`；旧库按 `demo/migrations/00x_*.sql` 顺序执行，并写 `schema_migration` |
| 体积控制 | `citation` 只存 ≤2KB 片段；原文按 sha256 进 `artifact`；`agent_run` 建议保留 180 天 |

## 11. 常用查询

```sql
-- 看板主表：每个案例的最新结论
SELECT * FROM v_case_status ORDER BY created_at DESC;

-- 某案例的决策版本与变更原因
SELECT decision_version, verdict, risk_score, rules_version, engine_version,
       data_mode, supersedes_decision_id, change_reason
  FROM v_decision_history WHERE case_id = 'C4_sanctions';

-- 证据 → 引用（原文片段）
SELECT p.kind, p.subject, c.source_uri, c.quote, c.locator_json
  FROM v_evidence_provenance p
  JOIN citation c ON c.evidence_id = p.id
 WHERE p.party_id = 'pty_...';

-- 某次运行的 agent 轨迹
SELECT agent, agent_version, kind, latency_ms, status
  FROM agent_run WHERE run_id = 'run_...' ORDER BY created_at;

-- 实体匹配失败排查
SELECT query, decision, threshold, candidates_json
  FROM match_candidate WHERE decision = 'no_hit' ORDER BY created_at DESC LIMIT 20;
```

## 12. 迁移历史

| 版本 | 迁移 | 内容 |
| --- | --- | --- |
| 1 | `001_evidence_snapshot` | 证据快照 + 决策版本化（唯一键加 snapshot） |
| 2 | `002_dashboard_indexes` | 看板索引 |
| 3 | `003_trade_flow` | 采集器参考数据表 |
| 4 | `004_evidence_simulated` | 证据真实性标记 + 历史回填 |
| 5 | `005_versioning_citations` | 引用、组件版本、agent_run、匹配候选、评测、迁移台账 |
| 6 | `006_insights` | 洞察、回溯、提案（`insight*` / `retrospective`） |

新增迁移的规则：**只加不改**（加表/加列/加索引），破坏性变更走新表 + 双写迁移；每次迁移必须在 `schema_migration` 落一行。

## 12.5 代码模块布局

| 模块 | 职责 |
| --- | --- |
| `demo/store/base.py` | 连接/初始化/事务 + `CoreStore`（run/audit/cache/log） |
| `demo/store/{inquiry,evidence,decision,tasks,versions,insight,reference}.py` | 按领域拆分的 mixin |
| `demo/store/store.py` | `Store` 组合入口 |
| `demo/sqlite_store.py` | 兼容层（re-export），旧 import 不改 |

## 13. 与正式版映射

| demo（SQLite） | 生产（PostgreSQL） |
| --- | --- |
| `demo/tradedesk.db` | RDS/自建 PG + Alembic |
| `sanctions_fts` | `pg_trgm` / 独立检索服务 |
| `artifact.sha256` + 本地路径 | 对象存储（S3/MinIO）+ 内容寻址 |
| `task` 表队列 | Redis/SQS + worker |
| `agent_run` | + OpenTelemetry trace_id |
| WAL 单写者 | MVCC 多写者 + 连接池 |

字段契约以 `packages/contracts` 为准，**不要把 SQLite 表结构直接当 API 契约**。

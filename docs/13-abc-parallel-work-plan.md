# 13 · ABC 并行开发协作与一致性计划

> 用途：明日 A/B/C 同时开发时作为临时工作协议。它按本次分工覆盖 `docs/06-team-ownership.md` 中与职责不一致的部分；长期 owner 矩阵需在联调后统一更新。核心原则：**一个 DB owner、一个证据写入口、一个版本化事实契约**。

## 1. 明日分工和改动边界

| 人员 | 主责 | 可直接改 | 不直接改 |
| --- | --- | --- | --- |
| A | 系统骨架、SQLite schema/迁移、写入仓库/API、看板/联调 | `demo/schema.sql`、`demo/sqlite_store.py`、`apps/api/`、`apps/web/`、本协议中的数据契约 | B/C 的爬虫或规则实现细节 |
| B | 各外部来源采集器/爬虫，负责取数与来源质量 | 自己负责的 `packages/tools/adapters/`、相应 fixtures、来源说明 | 数据库 schema、直接写 DB、修改规则判决口径 |
| C | 从标准化 DB 快照读取数据，建立风险维度、规则评估和解释输出 | `packages/rules/`、`demo/risk_rules.v0.1.yaml`（新增版本文件优先）、规则评测夹具 | 爬虫、直接改表结构、覆盖原始 evidence |

任何跨所有权文件先提变更提案，owner 评审后再动手。不要多人同时编辑 `docs/04-contracts.md`、`demo/schema.sql`、同一 YAML 或同一迁移文件。每项任务指定一位 owner；其他人用 fixture/mock 并行。

## 2. 数据流：采集和决策解耦

```mermaid
flowchart LR
  B[ B · 来源采集器 ] -->|ToolResult / EvidenceDraft| W[A · 唯一写入口]
  W -->|短事务、幂等追加| DB[(SQLite WAL)]
  DB -->|固定 evidence snapshot| C[C · 规则与评分]
  C -->|AssessmentCandidate| W
  W -->|assessment + decision + audit| DB
  DB --> UI[A · API / 看板]
```

- B 的采集器只返回 `ToolResult`/`EvidenceDraft`，不持有业务数据库连接；抓取、解析、网络重试都在 DB 事务外完成。
- A 是 SQLite 唯一写入者，提供批量 evidence 写入和 assessment/decision 写入的仓库方法。任何 worker 不可绕过仓库直接写业务表。
- C 只读某个已冻结的 evidence snapshot，输出结构化评估候选；A 校验契约、关联键、规则版本及幂等键后，在单一短事务中落库并追加审计。
- SQLite 单机 WAL 不等于多写者数据库。多个进程同时写仍会争用锁；明日先用单一 writer/写队列，不靠增加 busy timeout 解决逻辑竞争。

## 3. 冻结的数据契约

### 3.1 采集结果 / 证据

跨模块只传 `docs/04-contracts.md` 定义的 `ToolResult` 和 `EvidenceDraft`，数据库行采用现有 `evidence` 表。`facts_json` 采用稳定 envelope：

```json
{
  "schema_version": "evidence.domain_whois.v1",
  "facts": {"domain_age_days": 3650, "registrar": "Example Registrar"},
  "field_sources": {"domain_age_days": "rdap.created_at"},
  "missing_fields": []
}
```

约束：

1. `kind` 标识证据类型；`facts` 只包含归一化、可由规则读取的标量/列表；来源、抓取时间、工具名和版本、原始载荷 hash、快照日期放在 evidence envelope/列中。
2. 每个抓取字段保留来源依据；字段没取到用 `null` 并列入 `missing_fields`，绝不伪装为 `0`、`false` 或空结果。
3. 外部响应原文只保存在 cache/object store；B 交付 payload hash 和 `raw_ref`，不把大段 HTML 或敏感原文塞进 facts。
4. 一个 evidence row 写入后不可 UPDATE。更正或刷新新增 ID；相同 `run_id + kind + subject + payload_sha256` 重放应幂等。
5. 新增抓取字段先以可选字段交付，不能让旧 consumer 因缺字段崩溃。破坏性重命名必须升 `schema_version`，同步 fixture、契约和 C 的映射。

### 3.2 C 的规则输入 / 输出

- C 的输入是 `(inquiry, party, evidence_snapshot)`：快照包含明确的 evidence IDs、各源 `retrieved_at/snapshot_date`、字段缺失清单；评估期间不读“最新 evidence”动态视图。
- 风险维度与抓取字段分离：采集字段属于 evidence facts；identity/compliance/contactability/financial/market 是规则层计算结果。增加风险维度不要求加一列 SQL，但必须升规则版本并声明权重、输入字段、缺失策略。
- 每个 dimension 输出 `score | unknown`、`weight`、`input_evidence_ids`、`reason_codes`。缺字段保持 unknown；必填证据缺失触发 HS-07 并封顶 `manual_review`。
- C 的输出至少包含 `schema_version`、`rules_version`、`evidence_snapshot_id`、dimension scores、total、hard stops、floors、conditions、missing evidence、verdict、可追溯输入 evidence IDs。verdict 必须由确定性 rules 包生成，不能由 LLM 或 UI 改写。
- 不允许 `risk_assessment`/`decision` 仅按 inquiry 或 rules version 去重；相同规则对新证据快照可以重新评估，旧版本保留用于重放。

## 4. 明日开工前的 DB 闸门

### 必须解决的 schema / 契约冲突

`docs/02-architecture.md` §7.3 规定 decision 幂等键为 `(inquiry_id, rule_engine_version, evidence_snapshot_id)`；当前 `demo/schema.sql` 的 `decision` 表缺少 `evidence_snapshot_id`，且唯一索引是 `(inquiry_id, rules_version)`。如果不修正，证据更新后用相同规则重算会撞唯一约束，或不得不覆盖旧 decision，破坏可重放性。

**A 在 B/C 开始写入前**做一个 schema change 提案：为 decision / risk assessment 增加 snapshot ID，补充稳定的 evidence snapshot 记录（或明确以 canonical evidence ID 列表 hash 为 snapshot ID），将唯一约束改成 `(inquiry_id, rules_version, evidence_snapshot_id)`；增加 SQLite 迁移/旧库兼容策略，不可只改 `CREATE TABLE IF NOT EXISTS` 后假设既有库自动更新。C 评审风险语义，B 确认 evidence 写入能提供完整快照。若明早无法冻结，三人都只使用独立临时库与 fixtures，不向共享 DB 写入。

### 其他冻结项

- `decision` 在 domain model 写作 1:1，但决策重放需要多版本；将关系明确为“current decision 指针 + 多条不可变决策版本”，不要对旧记录 UPDATE。
- `tool_call.cost_usd` 和 `evidence.confidence` 可用浮点；交易金额不得用 float。询盘金额保存 Decimal 字符串 + currency；规则读取前显式校验币种/换算来源。
- SQLite `facts_json` 是可演进 JSON，但它不是无 schema。每个 `kind` 的 facts schema version 必须可识别；不按新增字段频繁加 SQL 列，也不能无版本任意改 JSON key。
- 静态源数据有自身版本与 `dataset_meta.snapshot_date`；决策快照须能指出名单版本/日期。不能只记录“查过 sanctions”。

## 5. 防止并行冲突的日程

1. **共同 20 分钟契约走查**：以 C1–C4 fixture 手工串一次 `B ToolResult → A 写 evidence → C snapshot 评估 → A 写 decision`；确认必填字段、null 行为、幂等键、错误 envelope。
2. **冻结 v0.1 字段**：把冻结字段/枚举/样例写入契约文件并标注 owner。新需求先加可选字段；破坏性变更暂停相关 consumer，经 A/B/C 明确评审再升 schema version。
3. **并行开发**：B 用 JSON fixtures 交付采集器；C 用同一组契约 fixtures 写规则；A 独立完成 schema / repository / UI。共享 DB 仅由 A 管理，其他人本地库互不覆盖。
4. **集成顺序**：先 B 提交一条 ToolResult fixture → A 落库并能按 snapshot 查询 → C 读取相同 snapshot 输出候选 → A 原子保存 assessment/decision/audit → 看板核对 evidence lineage。
5. **每个 PR/交接必须附**：改动文件、schema/契约版本、幂等键、缺失字段语义、fixture 路径、如何重放、已知限制。禁止只发“我改了 DB 字段”而不说明 consumer。

## 6. 并行风险检查表

| 风险 | 早期信号 | 规避办法 / 责任人 |
| --- | --- | --- |
| 两个 worker 同时写导致锁冲突/半批数据 | `database is locked`、同一批只写入部分 evidence | B 不写 DB；A 单 writer，批量 evidence 单事务、短事务；完整失败则整体回滚。 |
| B 改字段名，C 规则静默读不到 | score 变 null 或规则突然不命中 | facts schema version + field source map + CI fixture；变更需 C review。 |
| 新字段 null 被当成 0/false | 风险分数被错误拉低 | null/unknown 独立语义；缺失字段显式进 missing，必填缺失触发 HS-07。 |
| C 在采集过程中读到半套证据 | 同一评估重跑结果不同 | A 冻结 evidence snapshot；C 只读该 snapshot，不读 latest。 |
| 相同规则版本拒绝新证据重算 | unique constraint 冲突或覆盖旧行 | 决策唯一键包含 evidence snapshot ID；先解决第 4 节 schema 闸门。 |
| 抓取源降级仍返回旧缓存却标 fresh | 来源时间与事实不一致 | ToolResult 标 status/cache_hit；保存 fetched/retrieved 时间、TTL、snapshot_date；C 按策略拒绝过期证据。 |
| 共享目录互相覆盖 | 同一文件出现在多个 PR | 模块单 owner；跨域走提案/PR；不共用临时数据库，fixture 作为并行边界。 |
| 规则、前端各自计算 verdict | 同一 case 页面和 API 结论不一致 | verdict 仅由 `packages/rules` 生成；前端只展示。 |

## 7. 合并 DoD

- [ ] A/B/C 使用同一版 contract fixture；B 输出不直接访问 DB。
- [ ] A 可以幂等保存证据，失败整批回滚；原始 evidence/audit/assessment 不能被改写。
- [ ] C 对固定 snapshot + 固定规则版本可重放相同输出；输出解释含 rule IDs 与 evidence IDs。
- [ ] 新增字段缺失、工具 degraded、过期快照至少各有 fixture；缺证据不能得到 `proceed`。
- [ ] schema 迁移说明新库和既有 `demo.db` 的行为；不可用 `CREATE TABLE IF NOT EXISTS` 代替迁移。
- [ ] 看板展示数据时间、规则版本、缺失项和结论来源；不会基于异步加载顺序自己合成结论。

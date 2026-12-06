# SQLite 本地数据与写入协议 v0.1

本协议落实 `docs/07-decisions.md` ADR-0008：SQLite 是本地 demo/原型总线，不是正式服务数据库。正式产品仍按 ADR-0007 使用 PostgreSQL、Redis、对象存储。

## 约定

- 数据库路径默认 `demo/tradedesk.db`，通过 `TRADEDESK_DB` 覆盖；禁止把客户真实数据或原始名单提交到 Git。
- 每个连接启用 `foreign_keys=ON`、`busy_timeout=5000`；初始化时设 WAL。时间统一 UTC ISO-8601，JSON 使用 UTF-8 紧凑序列化。
- 金额以十进制字符串和 ISO 货币码写入；禁止将 float 作为金额事实源。策略计算所需的 `amount_usd` 可由规则输入转换，但持久化保留原始精度。
- 每个写事务设置 `trace_id`、`actor`，并同时追加 `audit_event`。证据和决策评估只追加新版本，不原地覆盖。

## 写入步骤

1. 校验调用方契约和 `schema_version`；为一次逻辑写入生成稳定 `idempotency_key`。
2. 开启短事务；写业务行、关联证据 ID、版本/幂等键和审计事件。
3. 对重试以唯一键冲突作为已处理：读取既有行并返回，不重复追加副作用。不同 payload 却复用同一键时返回冲突。
4. 提交后再发消息/唤醒 worker。SQLite 写锁期间不做网络、LLM 或长时间计算。

## 任务总线

- 领取使用单条 `UPDATE ... WHERE id=(SELECT ...) RETURNING *`，筛选 `queued` 且 agent 匹配的任务；租约用 UTC 时间并增加 `attempts`。
- worker 完成/失败更新必须匹配 `id + claimed_by + status='leased'`。租约过期可回收；达到 `max_attempts` 转 `dead`。
- 消息以稳定 message ID 幂等插入。`agent_log` 是 append-only 观测记录，不作为业务事实来源。

## 不变量

- `evidence`、`audit_event`、`risk_assessment`、`decision` 通过触发器禁止 UPDATE/DELETE；人工复核以新 `decision`/review 事件表达。
- `decision.verdict` 只能由规则执行器写入；每条决策必须关联 rules version、输入证据 ID、缺失证据和命中规则。
- 原始响应仅落 `demo/cache/` 或对象存储；数据库保存路径、哈希和来源。UI 不直接读取原始敏感内容。
- 任何资料不足、工具降级或主体不确定都必须保留缺失项，并由规则封顶 `manual_review`。

## 迁移方向

SQLite schema 只服务于 demo 与开发夹具。正式 API 使用 SQLAlchemy/Alembic 和 PostgreSQL；跨存储字段以 `packages/contracts` 为准，禁止把 SQLite 表结构直接当 API 契约。

## ABC 并行开发边界

当采集器、风控算法和平台同时开发时，爬虫只返回 `ToolResult/EvidenceDraft`，不直连业务 DB；平台提供唯一写仓库；规则引擎读取由 evidence ID 列表固定的快照。不得在同一个共享 SQLite 文件上做多 writer 并行开发。字段/dimension 变更流程、决策 snapshot 键和集成顺序见 [ABC 并行开发计划](13-abc-parallel-work-plan.md)。

## 实现状态（A，2026-12-06）

| 协议要求 | 落地位置 | 验证 |
| --- | --- | --- |
| 唯一写入入口 | `demo/sqlite_store.py::Store` | `demo/tests/test_store.py` |
| 证据幂等追加 | `Store.append_evidence`（`run_id+kind+subject+payload_sha256`） | `test_evidence_is_idempotent` |
| 证据不可变 | `trg_evidence_immutable` + 新行修订 | `test_evidence_cannot_be_updated` |
| 快照冻结、同集合同 ID | `Store.freeze_snapshot` / `load_snapshot` | `test_snapshot_is_idempotent_and_ordered` |
| 决策按快照版本化 | `ux_decision_version` + `save_decision` | `test_decision_versions_by_snapshot` |
| 任务领取/租约/重试/dead | `Store.claim*` / `heartbeat` / `fail` | `test_task_claim_fail_and_dead`、`test_task_retry_requeues_with_backoff` |
| 审计 append-only | `trg_audit_no_update/delete` | `test_audit_is_append_only` |
| agent 只经总线 | `demo/bus.py`（不暴露 SQL） | `test_agent_log_and_messages_written` |

已知偏差：`decision` 行的 `status`（复核/推翻）允许 UPDATE，以保证人工复核留痕；
决策的**结论内容**不覆盖，新证据一律新增版本行。

一键验证：`python -m pip install -r requirements-dev.txt`，然后 `python -m pytest demo/tests -q`（全绿，含新增 sandbox 用例）＋ `python -m demo.run --all --fresh`。

# 16 · 元数据与版本化（Meta / Versioning）

> 目标：任何一条结论都能回答四个问题——**用哪版规则算的？哪版采集器抓的？引用了哪段原文？和上一版差在哪？**
> 对应实现：schema v5（`demo/schema.sql`）+ `demo/migrations/005_versioning_citations.sql`，代码在 `demo/sqlite_store.py`。

## 1. 一个结论由什么组成

```
decision
 ├─ decision_version / supersedes_decision_id / change_reason / data_mode
 ├─ evidence_snapshot  ← 冻结的证据集合（证据不可变）
 │    └─ evidence × N
 │         ├─ tool + tool_version + collector_version + license + valid_until
 │         ├─ payload_sha256 + raw_ref（原始载荷）
 │         └─ citation × N（原文片段 + locator + 来源）
 └─ risk_assessment
      ├─ rules_version（规则文件版本）
      ├─ engine_version（规则引擎实现哈希）
      ├─ weights_hash / thresholds_hash / feature_version
      └─ data_mode（fixture | live）
```

同一询盘重算不会覆盖旧结论：新证据 → 新快照 → 新 `decision_version`，旧行保留，`supersedes` 指向前一版。

## 2. 新增表

| 表 | 作用 | 关键字段 |
| --- | --- | --- |
| `citation` | **引用**：结论要回到原文那一段，不是只回 URL | `quote`、`locator_json`（json_pointer/page/line/cell）、`source_uri`、`retrieved_at`、`license`、`sha256`、`is_simulated` |
| `component_version` | 组件版本登记（规则/引擎/提示词/模型/采集器/解析器/数据集） | `kind`、`name`、`version`、`content_hash`、`effective_from/to`、`supersedes_id`、`status` |
| `agent_run` | 每次 agent/LLM 调用 | `agent_version`、`model`、`prompt_version/hash`、`input_hash`、`output_hash`、`tokens_*`、`cost_usd`、`latency_ms`、`status` |
| `match_candidate` | 实体匹配的候选与阈值（为什么判成这个主体） | `query`、`algorithm`、`threshold`、`candidates_json`、`chosen_*`、`decision` |
| `eval_result` | 指标绑到组件版本，才能比较新版好坏 | `component_kind/name/version`、`dataset`、`metric`、`value`、`n` |
| `artifact` | 内容寻址的原始载荷 | `sha256`、`media_type`、`storage_ref`、`license` |
| `schema_migration` | 迁移台账（谁在何时应用了什么） | `version`、`name`、`checksum`、`applied_at` |

## 3. 新增列

| 表 | 列 | 用途 |
| --- | --- | --- |
| `evidence` | `license` | 数据许可（OFAC 公共领域 / CC-BY-NC / Eurostat） |
| | `valid_until` | 证据有效期，过期必须复检 |
| | `collector_version` | 采集器实现版本（与 `tool_version` 区分：工具 v0.1 但解析器 v3） |
| `decision` | `decision_version` | 同询盘的版本号，从 1 递增 |
| | `supersedes_decision_id` | 上一版指针，形成版本链 |
| | `change_reason` | 为什么出新版（新证据/规则变更/人工复核） |
| | `data_mode` | fixture / live / mixed，一眼看出结论是否可信 |
| `risk_assessment` | `engine_version`、`weights_hash`、`thresholds_hash`、`feature_version`、`code_commit`、`data_mode` | 重放时校验"同输入同输出" |

## 4. 还值得保留但尚未实现的 meta data

按价值排序，建议后续补：

| # | 元数据 | 为什么值得 | 落点 |
| --- | --- | --- | --- |
| 1 | **人工复核动作**：谁、何时、基于哪版决策、改了什么、理由 | 推翻率是唯一能证明系统有用的指标 | `review_action`（新表） |
| 2 | **提示词全文 + 渲染参数** | 只有 hash 无法复现"当时到底发了什么" | `prompt_artifact`（artifact + version） |
| 3 | **外部 API 响应头**：HTTP 状态、限流剩余、缓存命中、重试次数 | 判断"数据是新鲜还是缓存" | `tool_call` 加列 |
| 4 | **证据修订链** | 证据不可变，但需要知道"这条替代了哪条" | `evidence.supersedes_id` |
| 5 | **实体解析的人工裁决** | 同名公司匹配错误是最常见事故 | `match_candidate.review` 或 `review_action` |
| 6 | **数据保留期 / PII 分级** | 合规要求；决定哪些证据到期删除 | `evidence.pii_level`、`retention_days` |
| 7 | **评测数据集版本** | 指标变化可能来自数据集变化，而非模型变好 | `eval_result.dataset_version` |
| 8 | **成本账本聚合** | 按 run/agent/工具归因 | 已有 `tool_call.cost_usd`，补视图 |
| 9 | **规则命中明细表** | 现在规则命中在 JSON 里，SQL 不好聚合 | `rule_hit`（新表：rule_id、inputs、evidence_ids） |
| 10 | **数据源快照日期/版本** | 制裁名单每天更新，决策必须记录用了哪天 | 已有 `dataset_meta`，建议进决策快照 |

## 5. 检索方式

CLI：

```bash
python -m demo.history --case C4_sanctions          # 决策历史 + 证据 + 引用
python -m demo.history --case C4_sanctions --matches # 实体匹配候选与阈值
python -m demo.history --components                  # 当前生效的组件版本
python -m demo.history --migrations                  # schema 迁移台账
```

SQL 常用查询：

```sql
-- 某询盘的所有决策版本及变更原因
SELECT decision_version, verdict, risk_score, rules_version, engine_version,
       data_mode, supersedes_decision_id, change_reason, created_at
  FROM v_decision_history WHERE case_id = 'C4_sanctions';

-- 某条证据引用了哪些原文
SELECT c.source_uri, c.quote, c.locator_json, c.retrieved_at, c.is_simulated
  FROM citation c WHERE c.evidence_id = 'ev_...';

-- 当前所有组件版本（用于"本次跑的是哪版"）
SELECT kind, name, version, content_hash, effective_from FROM v_component_current;

-- 某次 run 里 agent 的耗时与模型
SELECT agent, agent_version, model, prompt_version, latency_ms, status
  FROM agent_run WHERE run_id = 'run_...' ORDER BY created_at;

-- 匹配失败/误配排查
SELECT query, decision, threshold, candidates_json FROM match_candidate
 WHERE decision = 'no_hit' ORDER BY created_at DESC LIMIT 20;

-- 指标随版本变化
SELECT component_version, metric, value, created_at FROM eval_result
 WHERE component_name = 'risk_rules' ORDER BY created_at;
```

## 6. 版本升级流程

1. 改规则 → 新版本文件（`risk_rules.v0.2.yaml`，不原地改）。
2. `register_component(kind="rules", name="risk_rules", version="rules-0.2.0", content_hash=...)`：
   - 同 `kind+name+version+hash` 幂等；
   - 新版本自动把旧版 `effective_to=now, status=retired`，并写 `supersedes_id`。
3. 重跑案例 → 新 `decision_version`，`change_reason` 记录规则/引擎/快照。
4. 用 `eval_result` 记录新版本指标，和旧版本对比。
5. 需要回滚时：把旧版重新登记为 active（不删历史），决策链仍保留。

## 7. 体积与保留策略

- 引用只存片段（≤2KB）+ locator，原文进 `artifact`（按 sha256 去重），不会随引用数线性膨胀。
- 每次决策约新增：1 条 assessment、1 条 decision、N 条 evidence/citation（N=证据数）。
- demo 数据量（4 案例）当前：23 evidence / 23 citation / 12 agent_run / 3 component，库 4.7MB（其中 4.5MB 是 19,630 条制裁名单）。
- 建议：`agent_run` 保留 180 天，`citation` 与 `decision` 永久保留（审计需要），`artifact` 按许可决定（CC-BY-NC 数据不可长期分发）。

## 8. 与正式版的映射

| demo（SQLite） | 正式版（Postgres） |
| --- | --- |
| `citation` | 同表 + 分区（按 retrieved_at 月） |
| `component_version` | 同表 + `git_commit` 外键 |
| `agent_run` | 同表 + OpenTelemetry trace_id |
| `artifact` | 对象存储 + 表内 key |
| `eval_result` | 同表 + 时间序列（Grafana） |

## 9. 验收

```bash
python -m pytest demo/tests -q        # 30 passed（含 test_meta.py 6 个）
python -m demo.run --all --fresh
python -m demo.history --case C1_de_distributor
```

当前实跑结果：`citation=23`（其中 fixture 18、真实 5）、`component_version=3`、`agent_run=12`、`match_candidate=4`、`decision_version=1`（每案例首版）、`schema_migration=1..5`。

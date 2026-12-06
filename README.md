# TradeDesk-Agent

外贸**交易可行性决策**工作台：把一条询盘变成「可发的报价 + 有证据的买家背调 + 可辩护的决策」。

> 范围：询盘应答 + 客户背调 → 输出 `proceed / proceed_with_conditions / manual_review / decline`。
> 不做：获客群发、商品运营投放、订单履约、支付、无人工自动外发。

## 文档地图

| 文档 | 内容 |
| --- | --- |
| [docs/01-scope.md](docs/01-scope.md) | 范围取舍、非目标、用户故事、成功指标、合规红线 |
| [docs/02-architecture.md](docs/02-architecture.md) | 分层架构、时序、技术选型、降级矩阵、可观测性 |
| [docs/03-domain-model.md](docs/03-domain-model.md) | 实体与状态机、证据模型、**决策规则与评分** |
| [docs/04-contracts.md](docs/04-contracts.md) | 工具契约、API、图状态、事件、契约测试 |
| [docs/05-roadmap.md](docs/05-roadmap.md) | **4 阶段 12 周**、每阶段交付与验收门 |
| [docs/06-team-ownership.md](docs/06-team-ownership.md) | **3 人分工**、所有权矩阵、协作节奏、风险控制 |
| [docs/07-decisions.md](docs/07-decisions.md) | ADR 与待决问题 |
| [docs/08-demo-day-plan.md](docs/08-demo-day-plan.md) | **1 天 Demo**：小时级分工、集成门、演示脚本、兜底 |
| [docs/09-data-sources.md](docs/09-data-sources.md) | **数据源实测**：可用性/延迟/配额/替代方案 |
| [docs/10-risk-strategy-v0.1.md](docs/10-risk-strategy-v0.1.md) | **风控 v0.1**：8 条硬停 + 五维评分 + 4 个案例 |
| [docs/11-sqlite-write-protocol.md](docs/11-sqlite-write-protocol.md) | SQLite 写入协议（唯一 writer / 证据不可变） |
| [docs/12-architecture-skills.md](docs/12-architecture-skills.md) | 架构 skill 的使用边界（DB 变更、规则接入、看板契约） |
| [docs/13-abc-parallel-work-plan.md](docs/13-abc-parallel-work-plan.md) | ABC 并行一致性计划（数据流、冻结契约、合并 DoD） |
| [docs/14-day1-roadmap.md](docs/14-day1-roadmap.md) | **Day-1 路线图**：A/B/C 泳道图 + Gantt（含 PNG） |
| [docs/15-risk-signal-apis.md](docs/15-risk-signal-apis.md) | **风险信号 API 选型**：按维度选源、字段映射、优先级与合规 |
| [docs/16-metadata-versioning.md](docs/16-metadata-versioning.md) | **元数据与版本化**：引用、组件版本、决策历史与检索 |
| [docs/db/README.md](docs/db/README.md) | **数据库架构**：28 张表、数据流、不变量、维护与迁移 |

## 1 天 Demo 资产（`demo/`）

```bash
python demo/sources_probe.py     # 10 个数据源连通性（含重试）
python demo/fetch_data.py        # 预取 OFAC/OpenSanctions + 建 SQLite
python demo/rules_eval.py --selftest   # 4 个案例的规则自检（离线，应 4/4 PASS）
```

`schema.sql`（SQLite 总线）、`risk_rules.v0.1.yaml`、`rules_eval.py`、`cases.example.json` 可当天直接用，见 [demo/README.md](demo/README.md)。

## 架构一页图

```
渠道(邮箱/表单/WhatsApp) → API → Inquiry Graph ──→ 报价草稿(带引用) → 人工审核 → 发送
                                    │
                                    └→ DD Graph → 工具(WHOIS/DNS/SSL/MX/制裁/技术栈/工商)
                                                   → 证据库(不可变+快照)
                                                   → 规则引擎(硬停+五维评分) → 决策 → 人工复核 → 审计
```

三条硬约束：

1. **事实只来自证据**，LLM 只做抽取与叙述；
2. **判决由确定性规则引擎给出**，同一证据 + 同一规则版本必须得到同一结论；
3. **对外动作必须人工确认**，所有动作 append-only 留痕。

## 仓库结构

```
apps/
  api/           FastAPI 服务（入口/鉴权/审计/SSE）        Owner: A
  worker/        异步与定时任务（背调、复检、同步）          Owner: A
  web/           React 控制台（询盘台/报价审核/背调/决策）    Owner: A
packages/
  contracts/     跨模块 Pydantic 模型（导出 JSON Schema）    共享
  orchestration/ LangGraph 图与状态                        Owner: A（逻辑归 B/C）
  tools/         工具运行时 + 各外部能力适配器               Owner: C（RAG/发信归 B）
  rules/         规则 DSL、评分、条件库                      Owner: C
  llm/           模型网关、提示词、结构化输出校验             Owner: B
contracts/       由 packages/contracts 导出的 JSON Schema
evals/           评测集与指标（询盘抽取 / 检索 / 背调 / 决策）
infra/           docker-compose、迁移、部署脚本
docs/            设计文档
```

## 快速开始（P0 完成后）

```bash
cp .env.example .env
make up          # docker compose: postgres+pgvector, redis, minio, api, web, worker
make migrate     # alembic upgrade head
make seed        # 导入夹具产品库与仿真询盘
make test        # lint + type + unit + contracts-check（离线，不联网）
```

## Skills

| Skill | 用途 | 状态 |
| --- | --- | --- |
| [skills/skill-forge](skills/skill-forge) | 创建/评测/工业化部署/自进化 Skill 的元技能 | 已有 |
| [skills/tradedesk-insight](skills/tradedesk-insight) | 读库生成可追溯洞察、按需刷新数据、历史回溯并迭代 playbook | v0.1.0 |

```bash
python skills/tradedesk-insight/scripts/insight.py doctor
python skills/tradedesk-insight/scripts/insight.py generate --scope all --dry-run
```

## 当前状态

设计 + 可运行 Demo（v0.1）：4 案例端到端跑通，24+ 测试全绿。

> ⚠️ 数据真实性：制裁名单（19,630 条）与贸易流水（44 条）来自真实 API；4 条询盘与买家背调证据是 synthetic fixture，is_simulated=1 标记，**不可当作已完成核验**。详见 [demo/README.md](demo/README.md#数据真实性重要)。

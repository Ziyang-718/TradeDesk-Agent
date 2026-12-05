# 02 · 系统架构（Architecture）

## 1. 架构原则

| # | 原则 | 落地约束 |
| --- | --- | --- |
| A1 | **证据优先** | 事实性字段只能来自 `evidence_item`，LLM 只做抽取/归纳/叙述，不产出事实 |
| A2 | **判决与叙述分离** | 结论由确定性规则引擎给出；LLM 只写解释与建议条件。同一证据+同一规则版本 → 同一结论 |
| A3 | **工具契约统一** | 所有外部能力（WHOIS/DNS/SSL/制裁/技术栈/工商/RAG/发信）实现同一个 `Tool` 接口，可 mock、可录制、可缓存 |
| A4 | **契约先行** | 跨人协作只通过 `packages/contracts` 的 Pydantic/JSON Schema 进行，先改契约再改实现 |
| A5 | **人在环** | 外发、拒单、高风险放行必须人工确认，动作写审计流水 |
| A6 | **可重放** | 证据快照 + 规则版本 + 模型版本可回放，支持决策复盘与回归评测 |
| A7 | **降级不阻塞** | 任一外部工具失败 → 标记 `degraded`，进入 `missing_evidence`，结论最多到 `manual_review`，不静默放行 |

## 2. 分层视图

```mermaid
flowchart TB
  subgraph CH["渠道层 Channels"]
    EM["邮箱 IMAP/SMTP"]
    WA["WhatsApp Business API"]
    WF["Web 表单 / Webhook"]
  end

  subgraph API["接入层 API (FastAPI)"]
    ING["Ingest / Webhook"]
    REST["REST /v1"]
    SSE["SSE 事件流"]
    AUTH["认证与 RBAC"]
  end

  subgraph ORCH["编排层 Orchestration (LangGraph)"]
    G1["Inquiry Graph<br/>解析→检索→草稿"]
    G2["DueDiligence Graph<br/>采集→规则→决策"]
    HITL["Human-in-the-loop 节点<br/>草稿审核 / 决策复核"]
    JOBS["异步任务 Worker<br/>重试 / 定时复检"]
  end

  subgraph TOOLS["工具层 Tool Registry"]
    T1["domain-intel: whois/dns/mx/ssl"]
    T2["email-verify: MX/SMTP/一次性邮箱"]
    T3["sanctions: OpenSanctions 离线库"]
    T4["techstack: Wappalyzer"]
    T5["registry: 企查查/工商(可选)"]
    T6["rag: 产品库混合检索"]
    T7["mailer: 发送(需审批)"]
    MOCK["Mock Provider（离线开发/评测）"]
  end

  subgraph DATA["数据层"]
    PG[("PostgreSQL<br/>业务数据 + 证据 + 审计")]
    VEC[("pgvector<br/>产品/文档向量")]
    OBJ[("对象存储<br/>原始载荷快照")]
    RD[("Redis<br/>缓存 / 队列 / 限流")]
  end

  subgraph WEB["Web 控制台 (React)"]
    W1["询盘工作台"]
    W2["报价审核"]
    W3["背调报告"]
    W4["决策看板 / 审计查询"]
  end

  EM --> ING
  WA --> ING
  WF --> ING
  ING --> PG
  ING --> ORCH
  ORCH --> TOOLS
  TOOLS --> OBJ
  TOOLS --> RD
  ORCH --> PG
  G1 --> T6
  G2 --> T1 & T2 & T3 & T4 & T5
  HITL --> T7
  REST --> PG
  REST --> SSE
  W1 & W2 & W3 & W4 --> REST
```

## 3. 组件职责

| 组件 | 职责 | 不负责 |
| --- | --- | --- |
| `apps/api` | HTTP 入口、鉴权、参数校验、事务、审计写入、SSE 推送 | 业务编排逻辑、外部调用 |
| `apps/worker` | 异步/定时任务（背调采集、复检、批量回填）、重试与限流 | 同步请求路径上的逻辑 |
| `apps/web` | 业务员/风控的操作台：审核、查看证据、决策复核 | 任何业务判定 |
| `packages/orchestration` | LangGraph 图定义、节点、状态机、检查点 | 具体工具实现 |
| `packages/tools` | 统一 `Tool` 运行时、注册表、缓存、限流、Mock、录制回放 | 业务规则 |
| `packages/rules` | 硬停规则、维度打分、结论合成、规则版本管理 | 数据采集、文本生成 |
| `packages/contracts` | 所有跨模块 Pydantic 模型 + 导出的 JSON Schema | 任何实现 |
| `packages/llm` | 模型客户端、提示词注册、结构化输出校验、成本计量 | 事实来源 |

## 4. 主流程时序

```mermaid
sequenceDiagram
  autonumber
  participant C as 渠道
  participant A as API
  participant O as Inquiry Graph
  participant R as RAG(产品库)
  participant H as 业务员
  participant D as DD Graph
  participant T as Tools
  participant E as Rules
  participant W as 风控

  C->>A: 询盘邮件/表单
  A->>A: 落库 + 去重 + 买家主体匹配
  A->>O: 触发解析
  O->>O: 语言识别 + 需求抽取(LLM, 结构化)
  O->>R: 检索产品/MOQ/价格/交期
  R-->>O: Top-K + 引用
  O->>O: 报价草稿(带引用) + 风险预判
  O-->>H: 草稿进入审核队列
  A->>D: 并行触发背调(为草稿提供风险上下文)
  D->>T: 域名/邮箱/制裁/技术栈/工商
  T-->>D: ToolResult + evidence
  D->>E: 规则评估(硬停→维度分→结论)
  E-->>D: verdict + conditions + missing_evidence
  H->>A: 修改并审批草稿
  A->>C: 发送(留痕)
  W->>A: 查看背调报告与决策
  W->>A: 复核/推翻 → 审计
```

关键点：**背调与报价并行**。业务员不必等背调完成才看到草稿，但`decline` 结论会实时挂到草稿上作为发送前阻断提示。

## 5. 技术选型

| 层 | 选型 | 理由 | 替代方案 |
| --- | --- | --- | --- |
| 编排 | **LangGraph** | 显式状态机、检查点/断点续跑、原生 HITL 中断，适合审批流与可重放 | CrewAI（角色对话难审计）、Dify（低代码，难定制规则边界） |
| 后端 | FastAPI + Pydantic v2 | 契约即代码，OpenAPI 自动生成，团队上手快 | Django（重）、NestJS（与 LLM 生态分离） |
| ORM/迁移 | SQLAlchemy 2 + Alembic | 成熟，迁移可控 | Prisma（跨语言开销） |
| 存储 | PostgreSQL 16 + pgvector | 业务+向量一体，少一个组件；证据与业务同库便于事务 | 独立向量库（MVP 过重） |
| 队列 | Redis + ARQ | 轻量异步任务，够用 | Celery（重）、Kafka（过重） |
| 前端 | React + Vite + TS + TanStack Query + Tailwind/shadcn | 审核台交互密集，SPA 足够 | Next.js（需要 SSR 才划算） |
| LLM | LiteLLM 统一网关（多模型可切换，含本地 Ollama） | 避免锁定；成本与降级可切换 | 直连单厂商 SDK |
| 观测 | structlog + OpenTelemetry + 每次调用的 `tool_call_log` | 成本与失败可归因 | 仅日志 |
| 部署 | Docker Compose（试点单机） | 私有化交付简单 | K8s（v2） |
| 测试 | pytest + **pytest-recording(VCR)** + 契约测试 | 外部接口录制回放，保证离线可跑、评测可复现 | 仅 mock（易失真） |

## 6. 数据存储划分

- **PostgreSQL**：业务实体、证据元数据、规则评估、决策、审计事件、工具调用账本。
- **pgvector**：产品库、公司资料、历史报价的向量；与业务同库，检索结果可直接 join 业务表做权限过滤。
- **对象存储（本地 MinIO / 文件系统）**：原始响应快照（HTML/JSON/PDF）、邮件原文、附件。库中只存 `object_key` + `sha256`。
- **Redis**：工具结果缓存（按 TTL）、异步队列、外部 API 限流令牌桶、SSE 广播。

## 7. 关键机制

### 7.1 工具运行时（Tool Runtime）
每次调用统一落 `tool_call_log`：`tool, version, subject, cache_hit, status, latency_ms, cost_usd, error_code, evidence_ids`。提供三种 Provider：`live`（真实）、`record`（录制）、`mock`（固定夹具）。开发与 CI 默认 `mock`，评测用录制回放，生产用 `live` 且失败降级。

### 7.2 缓存与复检
- WHOIS/DNS/SSL：TTL 7 天；制裁名单：TTL 24 小时（名单每日更新）；技术栈：TTL 30 天；邮箱验证：TTL 90 天。
- 定时复检：`manual_review` 且超过 7 天未处理的买家，worker 自动重跑关键步骤。

### 7.3 幂等与去重
- 入站消息以 `(channel, external_message_id)` 唯一键去重。
- 背调以 `(party_id, tool, subject, snapshot_hash)` 复用证据，避免重复计费。
- 决策以 `(inquiry_id, rule_engine_version, evidence_snapshot_id)` 唯一，保证重放一致。

### 7.4 降级矩阵

| 故障 | 行为 |
| --- | --- |
| 制裁名单库不可用 | 结论封顶 `manual_review`，`missing_evidence` 标注 `compliance:sanctions`，页面红标 |
| 工商/技术栈不可用 | 对应维度记 `unknown`，总分按可用权重归一，结论封顶 `manual_review` |
| LLM 超时/限流 | 重试 2 次 → 返回模板化草稿并标记 `draft_mode=fallback`，不阻塞背调 |
| 发送失败 | 保留草稿版本，审计记录失败原因，人工重发 |

## 8. 安全与权限

- RBAC：`sales`（询盘/草稿）、`risk`（背调/决策）、`admin`（规则/配置/审计导出）。
- 所有写操作带 `actor_id`，审计事件 append-only（禁止 UPDATE/DELETE 权限）。
- 敏感字段（邮箱、电话、联系人证件）在展示层脱敏，导出需二次确认。
- 外部抓取的 User-Agent/频率受配置约束，遵守 robots 与 ToS 白名单。

## 9. 可观测性

- 关键 SLI：询盘解析 P95、背调端到端 P95、工具失败率、单询盘成本、决策分布。
- 每次请求贯穿 `trace_id`，串联 API → Graph → Tool → LLM 调用。
- 每日成本报表（按工具/模型/租户）。

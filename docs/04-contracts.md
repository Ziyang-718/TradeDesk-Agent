# 04 · 接口与契约（Contracts）

> 契约是三人并行的前提。**任何跨模块改动，先改 `packages/contracts` + 本文件，再改实现**；契约变更需 1 名非作者 reviewer 同意。

## 1. 分层契约

| 层 | 契约 | 位置 |
| --- | --- | --- |
| 工具层 | `ToolRequest / ToolResult` | `contracts/tool.schema.json` |
| 领域层 | `Inquiry / Party / Evidence / Decision` | `contracts/*.schema.json` |
| 服务层 | REST + OpenAPI + SSE 事件 | `contracts/openapi.yaml`（由 FastAPI 生成，评审后固化） |
| 图状态 | `InquiryState / DDState`（LangGraph TypedDict） | `packages/orchestration/state.py` |

版本策略：`v1` 内只做向后兼容新增；破坏性改动升 `schema_version`，并在 `docs/07-decisions.md` 记录。

## 2. 工具契约（所有外部能力的统一形状）

### 2.1 接口

```python
class Tool(Protocol):
    name: str            # "domain-intel"
    version: str         # "0.3.1"
    input_schema: type[BaseModel]
    output_schema: type[BaseModel]
    ttl_seconds: int
    cost_hint_usd: float

    async def run(self, req: BaseModel, ctx: ToolContext) -> ToolResult: ...
```

```python
class ToolContext(BaseModel):
    trace_id: str
    run_id: str
    timeout_s: float = 15
    allow_cache: bool = True
    provider: Literal["live", "record", "mock"] = "live"

class ToolResult(BaseModel):
    status: Literal["ok", "degraded", "error"]
    data: dict | None = None                 # 归一化字段
    evidence: list[EvidenceDraft] = []       # 0..n
    confidence: float = 0.0
    cost_usd: float = 0.0
    latency_ms: int = 0
    error: ToolError | None = None           # code/message/retryable
    cache_hit: bool = False
```

### 2.2 约束

1. `status != ok` 时必须给出 `error.code`，且**不得伪造 data**。
2. `evidence` 的 `facts` 必须只含字符串/数字/布尔/列表，禁止嵌套自由文本导致规则无法解析。
3. 每个 Tool 必须提供 `mock` 夹具（`packages/tools/fixtures/<tool>/`），CI 只用 mock，禁止联网。
4. Tool 内部重试上限 2 次，退避 0.5s/1.5s；超时由 `ToolContext.timeout_s` 控制。
5. 工具实现不得访问业务数据库，只能通过 `ToolContext` 与返回值交互（便于单测与替换）。

### 2.3 v1 工具清单与归属

| Tool | 能力 | 外部依赖 | Owner |
| --- | --- | --- | --- |
| `domain-intel` | WHOIS/RDAP、域名年龄、DNS、MX、SSL | RDAP 公共接口 | Dev C |
| `email-verify` | MX 存在性、SMTP RCPT 探测、一次性邮箱库、免费邮箱判定 | 自建黑白名单 + SMTP | Dev C |
| `sanctions-screen` | OFAC SDN / EU / UN / OpenSanctions 离线匹配 | 每日同步离线数据 | Dev C |
| `techstack` | Wappalyzer 指纹识别 | 本地库 | Dev C |
| `company-registry` | 企查查/天眼查/OpenCorporates（可选启用） | 官方 API | Dev C |
| `product-rag` | 产品库混合检索（BM25+向量+rerank） | pgvector | Dev B |
| `mailer` | 发信（IMAP/SMTP 或事务邮件 API） | 邮箱凭据 | Dev B |
| `inbound-mail` | IMAP 增量拉取、附件解析 | 邮箱凭据 | Dev B |
| `llm-structured` | 结构化抽取（JSON Schema 约束） | LiteLLM | Dev B（封装：Dev A） |

## 3. 服务层 API（v1 最小集）

| Method | Path | 用途 | 角色 |
| --- | --- | --- | --- |
| POST | `/v1/inquiries` | 入站询盘（渠道 webhook / 手工录入） | sales, system |
| GET | `/v1/inquiries?status=&q=` | 列表/检索 | sales, risk |
| GET | `/v1/inquiries/{id}` | 详情（含消息、草稿、决策摘要） | sales, risk |
| POST | `/v1/inquiries/{id}/parse` | 重新解析 | sales |
| POST | `/v1/quotes/draft` | 生成报价草稿 | sales |
| PATCH | `/v1/quotes/{id}` | 修改草稿（生成新 version） | sales |
| POST | `/v1/quotes/{id}/approve` | 审批 | sales |
| POST | `/v1/quotes/{id}/send` | 发送（需已 approve + 决策非 decline） | sales |
| POST | `/v1/parties/{id}/checks` | 触发背调（async） | risk, system |
| GET | `/v1/parties/{id}/evidence` | 证据列表 | risk |
| GET | `/v1/evidence/{id}/payload` | 原始载荷（签名 URL） | risk |
| GET | `/v1/decisions/{id}` | 决策详情 | sales, risk |
| POST | `/v1/decisions/{id}/review` | 人工确认/推翻（必填理由） | risk |
| GET | `/v1/audit?target=` | 审计查询 | admin, risk |
| GET | `/v1/events` (SSE) | 状态推送 | all |
| GET | `/healthz` `/readyz` `/metrics` | 运维 | infra |

统一响应包：

```json
{ "data": {...}, "meta": { "trace_id": "...", "ts": "..." } }
{ "error": { "code": "RULE_BLOCKED", "message": "决策为 decline，禁止发送", "details": {...} } }
```

错误码约定：`VALIDATION_*`(400) / `UNAUTHENTICATED`(401) / `FORBIDDEN`(403) / `NOT_FOUND`(404) / `CONFLICT`(409) / `RESOURCE_INSUFFICIENT`(422) / `RULE_BLOCKED`(423) / `UPSTREAM_DEGRADED`(503)。

### 3.1 关键业务不变量（后端强制，不依赖前端）

1. `quote.send` 前必须存在 `decision`，且 `verdict != decline`；`manual_review` 时允许发送但草稿需带风险提示（可配置为阻断）。
2. `decision.verdict` 由规则引擎写入，API **不得**接受外部传入 verdict。
3. `decision.status=overridden` 必须带 `reason`（≥ 10 字符）与 `actor_id`。
4. 任何 `evidence_item` 写入后不可修改，只能追加新版本。
5. 金额一律 `Decimal` + ISO 货币码，禁止 float 入库。

## 4. 图状态契约（LangGraph）

```python
class InquiryState(TypedDict, total=False):
    inquiry_id: str
    raw_message_id: str
    language: str
    extracted: ExtractedRequirement | None
    extraction_confidence: float
    product_candidates: list[ProductHit]
    draft: QuoteDraft | None
    decision: Decision | None      # 只读引用，由背调图写入
    warnings: list[str]
    errors: list[str]

class DDState(TypedDict, total=False):
    run_id: str
    party_id: str
    inquiry_id: str | None
    steps: list[StepState]
    evidence_ids: list[str]
    dimension_scores: dict[str, float]
    missing: list[str]
    assessment: RiskAssessment | None
    decision: Decision | None
```

约束：图节点必须幂等；状态只存 ID 与结构化摘要，不存大对象（放对象存储）。

## 5. 事件契约（SSE / Webhook）

```json
{
  "type": "inquiry.parsed | quote.drafted | dd.completed | decision.updated | quote.sent",
  "occurred_at": "2026-12-05T09:15:02Z",
  "trace_id": "tr_...",
  "payload": { "id": "...", "status": "..." },
  "version": 1
}
```

## 6. 契约测试

- 每个 Tool 有 JSON 夹具驱动的契约测试（`packages/tools/tests/contract_*`）。
- API 使用 `schemathesis` 或最小 OpenAPI 快照测试，防止无意破坏前端。
- `packages/contracts` 导出的 JSON Schema 与 `contracts/*.schema.json` 必须一致（CI 校验 `make contracts-check`）。

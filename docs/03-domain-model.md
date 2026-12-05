# 03 · 领域模型与决策规则

## 1. 核心实体

```
inquiry 1─n message
inquiry n─1 party(buyer)
party 1─n company
party 1─n contact
party 1─n check_run 1─n check_step
check_run 1─n evidence_item
party 1─n risk_assessment (每次评估一版)
inquiry 1─n quote 1─n quote_version
inquiry 1─1 decision
* ─n audit_event
```

| 实体 | 关键字段 | 说明 |
| --- | --- | --- |
| `inquiry` | `id, channel, external_id, received_at, language, status, buyer_party_id, current_decision_id` | 询盘主记录，一入站消息一询盘（后续同类对话归并到 `thread_id`） |
| `message` | `inquiry_id, direction, channel, body_text, raw_object_key, sent_at` | 双向消息留痕 |
| `party` | `id, type=buyer, primary_email, primary_domain, display_name, country, status` | 交易对手；同一实体多个邮箱走 `contact` |
| `company` | `party_id, legal_name, registry_id, country, domain, address, employee_band, founded_at, source_evidence_ids[]` | 工商/公开信息主体 |
| `contact` | `party_id, name, title, email, phone, linkedin_url, source_evidence_ids[]` | 决策人 |
| `product` | `sku, name, category, specs_json, moq, tiers[{qty, price, currency}], lead_time_days, certifications[], status` | 报价唯一事实源 |
| `quote` / `quote_version` | `inquiry_id, version, currency, incoterms, lines[], total, status, evidence_refs[], approved_by, sent_at` | 版本化，从不覆盖 |
| `check_run` | `id, party_id, trigger, status, started_at, finished_at, evidence_snapshot_id, cost_usd` | 一次背调执行 |
| `check_step` | `run_id, tool, subject, status, attempt, latency_ms, error_code, evidence_id` | 单步状态（可重试） |
| `evidence_item` | `id, kind, subject, source, tool_version, retrieved_at, ttl_expires_at, summary, payload_object_key, payload_sha256, confidence, is_sensitive` | **唯一事实来源** |
| `evidence_snapshot` | `id, party_id, evidence_ids[], evidence_hash, frozen_at` | 冻结的证据集合；规则只读快照，保证「同快照 + 同规则 → 同结论」 |
| `risk_assessment` | `id, party_id, rule_engine_version, evidence_snapshot_id, dimension_scores, total_score, band, created_at` | 可重放，一快照一版 |
| `decision` | `id, inquiry_id, verdict, risk_score, risk_band, evidence_snapshot_id, hard_stops[], conditions[], narrative, missing_evidence[], status, reviewed_by` | **版本化**：`(inquiry_id, rules_version, evidence_snapshot_id)` 唯一；旧版本不 UPDATE，`current_decision_id` 指向当前版本 |
| `audit_event` | `id, actor_type, actor_id, action, target_type, target_id, before, after, trace_id, at` | append-only |

## 2. 状态机

```mermaid
stateDiagram-v2
  [*] --> received
  received --> parsing
  parsing --> parsed: 抽取成功
  parsing --> parse_failed: 低置信/多义
  parsed --> drafted
  drafted --> in_review
  in_review --> sent: 业务员批准
  in_review --> drafted: 退回修改
  sent --> closed
  parse_failed --> in_review: 人工补录

  state "背调" as DD {
    [*] --> queued
    queued --> collecting
    collecting --> scored: 必填证据齐/降级完成
    collecting --> degraded: 工具失败
    degraded --> scored
    scored --> [*]
  }

  state "决策" as DEC {
    [*] --> auto_proposed
    auto_proposed --> confirmed: 风控复核
    auto_proposed --> overridden: 风控推翻(必填理由)
    confirmed --> [*]
    overridden --> [*]
  }
```

> `decision.status` 与 `verdict` 正交：`verdict` 是机器结论，`status` 是人工确认状态。v1 中 `verdict=proceed|decline` 未确认前不得对外发送。

## 3. 证据模型

```json
{
  "id": "ev_01J...",
  "kind": "domain_whois",
  "subject": "acme-trading.com",
  "source": "whois://rdap.verisign.com",
  "tool": "domain-intel",
  "tool_version": "0.3.1",
  "retrieved_at": "2026-12-05T09:12:33Z",
  "ttl_expires_at": "2026-12-12T09:12:33Z",
  "summary": "注册于 2026-08-14（113 天），注册商 Namecheap，隐私保护开启",
  "facts": { "created_at": "2026-08-14", "age_days": 113, "registrar": "Namecheap", "privacy": true },
  "payload_object_key": "evidence/2026/12/05/ev_01J....json",
  "payload_sha256": "9f2c...",
  "confidence": 0.95,
  "is_sensitive": false
}
```

规则：`facts` 是已归一化、可被规则引擎直接读取的结构；`summary` 供人看；原始载荷必须落对象存储以保证可重放。

## 4. 决策规则规范（v1）

### 4.1 判决档位

| verdict | 含义 | 对外行为 |
| --- | --- | --- |
| `proceed` | 可正常推进 | 允许按常规条款报价 |
| `proceed_with_conditions` | 可做，但须附加条件 | 报价自动带条件（预付款比例、信用证、验货） |
| `manual_review` | 证据不足或有疑点 | 挂起，风控必须人工处理 |
| `decline` | 不建议交易 | 阻断发送，需合规官二次确认 |

### 4.2 硬停规则（Hard Stops，优先级最高，命中即覆盖分数）

| ID | 条件 | 结论 | 说明 |
| --- | --- | --- | --- |
| HS-01 | 制裁/出口管制名单命中（买方主体、域名、联系人任一） | `decline` | 需合规官复核，v1 不允许自动放行 |
| HS-02 | 收款账户户名 ≠ 公司主体（业务员录入的收款信息比对） | `manual_review` | 典型诈骗信号 |
| HS-03 | 免费邮箱（gmail/yahoo/outlook/163/qq 等）且订单金额 > $5,000 | `manual_review` | 参考材料中的经典规则 |
| HS-04 | 域名注册 < 180 天且订单金额 > $2,000 | `manual_review` | 新注册空壳风险 |
| HS-05 | 邮箱域名与公司官网域名不一致且无企业邮箱（MX 缺失） | `manual_review` | 冒名风险 |
| HS-06 | 目的国在受限清单 / 产品含双用途管控项 | `manual_review` | 需合规人工判定 |
| HS-07 | 必填证据缺失（见 4.4） | 封顶 `manual_review` | 防止「证据不足却放行」 |

### 4.3 维度打分（0–100，分越高风险越大）

| 维度 | 权重 | 输入信号 |
| --- | --- | --- |
| identity 主体真实性 | 25 | WHOIS 年龄、隐私保护、工商注册存在性、主体-域名一致性 |
| compliance 合规 | 30 | 制裁/PEP 命中、受限国家、产品管制 |
| contactability 可达性 | 15 | MX/SMTP 验证、企业邮箱、联系人可验证性、WhatsApp 活跃 |
| financial 财务可信 | 20 | 订单金额 vs 公司规模、支付方式、历史成交/纠纷、收款主体一致 |
| technical 技术痕迹 | 10 | 技术栈（Wappalyzer）、官网质量、SSL、是否有真实业务站点 |

合成：`total = Σ(weight_i × score_i) / Σ(weight_i)`（缺失维度按剩余权重归一）。

### 4.4 必填证据集（completeness gate）

`domain_whois`、`dns_mx`、`sanctions_screen`、`email_verify`。数量级越大要求越高：金额 > $20,000 时追加 `company_registry`。

### 4.5 分数→结论映射（无硬停时）

| total_score | verdict |
| --- | --- |
| < 25 | `proceed` |
| 25–49 | `proceed_with_conditions` |
| 50–69 | `manual_review` |
| ≥ 70 | `decline`（仍需合规官确认） |

### 4.6 条件库（conditions）

| code | 触发场景 | 建议条款 |
| --- | --- | --- |
| `COND_ADVANCE_PAYMENT` | 首次交易 / 中等风险 | 30–50% T/T 预付款 |
| `COND_LC` | 金额大且主体新 | 不可撤销即期信用证 |
| `COND_THIRD_PARTY_INSPECTION` | 质量敏感品类 | 出货前第三方验货 |
| `COND_ESCROW` | 高风险但客户资质可查 | 第三方托管 |
| `COND_BANK_ACCOUNT_VERIFY` | 收款信息变更 | 双渠道核验收款账户 |
| `COND_MANUAL_SIGN` | 合同盖章/法人签字 | 纸质合同回传 |

### 4.7 规则引擎实现约束

- 规则以 YAML/JSON 声明式定义，字段 → 阈值可配置，**规则版本号进决策记录**。
- 每条规则必须返回 `rule_id`、`severity`、`fired`、`inputs_evidence_ids`。
- 单元测试覆盖：每条规则 ≥ 1 正例 + 1 反例；边界值（179/180 天、$4,999/$5,000）必测。
- 禁止规则内部调用 LLM。

## 5. 决策输出示例

```json
{
  "decision_id": "dec_01J9...",
  "inquiry_id": "inq_01J9...",
  "party_id": "pty_01J9...",
  "verdict": "proceed_with_conditions",
  "risk_score": 42.5,
  "risk_band": "medium",
  "dimension_scores": {
    "identity": 55, "compliance": 0, "contactability": 35,
    "financial": 60, "technical": 20
  },
  "hard_stops": [],
  "conditions": [
    { "code": "COND_ADVANCE_PAYMENT", "description": "首次交易，建议 30% T/T 预付款" }
  ],
  "missing_evidence": [],
  "narrative": {
    "lang": "zh",
    "summary": "买家主体真实（域名 3 年、企业邮箱可用），未命中制裁名单；公司规模与订单金额基本匹配。建议接单并要求预付款。",
    "key_points": ["域名注册 2023-04，非新注册", "企业邮箱 MX 校验通过", "美国公司注册记录存在"]
  },
  "rule_engine_version": "rules-1.0.0",
  "evidence_snapshot_id": "snap_01J9...",
  "created_at": "2026-12-05T09:15:02Z"
}
```

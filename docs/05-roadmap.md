# 05 · 阶段路线图（12 周 / P0–P4 五个阶段）

> 假设：3 名全职工程师、单租户私有部署、v1 无多租户。每个阶段末尾有一次**可演示 + 可验收**的门禁（Gate），未过不进入下一阶段。

```
W1     W2  W3  W4      W5  W6  W7      W8  W9  W10     W11  W12
P0 ── P1 ────────── P2 ─────────── P3 ──────────── P4 ──────
契约   询盘闭环        背调流水线       决策与评审台      硬化+试点
```

## P0 · 契约与骨架（W1，第 1 周）

**目标：让三个人在第 2 周能并行写代码而互不阻塞。**

| 交付 | 内容 | Owner |
| --- | --- | --- |
| 仓库骨架 | 单仓多包（`apps/` `packages/` `contracts/` `evals/`）、uv/poetry 环境、ruff+mypy+pytest、pre-commit | Dev A |
| 契约 v0.1 | `contracts/*.schema.json` + `packages/contracts` Pydantic 模型 + `Tool` 协议 | 三人评审，Dev A 落 |
| 运行底座 | `docker-compose.yml`（pg+pgvector、redis、minio、api、web、worker）、`.env.example`、`Makefile` | Dev A |
| 数据模型 | Alembic 初始迁移（14 张核心表，见 `docs/03-domain-model.md` §1） | Dev A |
| Mock 工具 | `domain-intel` / `sanctions-screen` / `email-verify` / `product-rag` 的 mock provider + 夹具 | Dev C（域/名单）、Dev B（RAG） |
| 夹具数据 | 10 条仿真询盘（中/英/西语）、20 条产品、5 个买家（1 正常、1 制裁命中、1 新域名、1 免费邮箱、1 主体与收款不一致） | Dev B + Dev C |
| CI | lint + type + unit + contracts-check，PR 必过 | Dev A |
| 评测框架 | `evals/` 目录 + runner 骨架 + 指标定义（F1/覆盖率/一致率/成本） | Dev A（框架）/ 全员填用例 |

**Gate P0**：`make up && make test` 全绿；`docker compose up` 后 `/healthz` 可用；契约冻结 v0.1；三人各自能跑通一个 hello-world 节点。

## P1 · 询盘应答闭环（W2–W4）

**目标：US-1、US-2 可用；即使背调没做完，业务员也能干活。**

| 任务 | 明细 | Owner | 依赖 |
| --- | --- | --- | --- |
| 入站接驳 | IMAP 增量拉取、Web 表单 webhook、消息去重、附件落对象存储 | Dev B | P0 契约 |
| 解析与抽取 | 语言识别、`ExtractedRequirement` 结构化抽取（LLM+Schema 约束）、置信度低转人工 | Dev B | 契约 |
| 产品库 | Excel/CSV 导入、SKU 归一、价格阶梯、MOQ、交期；pgvector 入库 | Dev B | P0 |
| 检索 | BM25 + 向量混合检索 + rerank + 引用定位（精确到行/单元格） | Dev B | 产品库 |
| 报价草稿 | 模板 + 多语言（中/英）+ 价格/MOQ/交期**只从检索结果取**，生成引用 | Dev B | 检索 |
| 工作台 UI | 询盘列表、详情、草稿编辑器、引用侧栏、发送前确认 | Dev A | API |
| 编排 | `Inquiry Graph`（received→parsed→drafted→in_review），检查点与重试 | Dev A | 契约 |
| 发信 | 审批后发送、失败重试、发送留痕 | Dev B | Dev A 的审批流 |
| 审计 | 解析/修改/审批/发送事件写入 | Dev A | P0 |
| 评测 | 抽取 F1、检索 recall@5、草稿事实一致率 | Dev B | 评测框架 |

**Gate P1（Demo）**：导入一条真实格式的英文询盘邮件 → 30 秒内出结构化需求 + 报价草稿 → 业务员改一处 → 审批 → 发出 → 审计可查。抽取 F1 ≥ 0.85，事实错误 ≤ 2/10。

## P2 · 客户背调流水线（W5–W7）

**目标：US-3 可用；证据链完整、可追溯、失败可降级。**

| 任务 | 明细 | Owner | 依赖 |
| --- | --- | --- | --- |
| 工具：域名 | RDAP/WHOIS、域名年龄、DNS、MX、SPF/DMARC、SSL 证书与到期 | Dev C | Tool 协议 |
| 工具：邮箱 | MX 校验、SMTP RCPT、免费/一次性邮箱判定、与域名一致性 | Dev C | 同上 |
| 工具：合规 | OpenSanctions/OFAC/EU/UN 离线库导入、模糊匹配 + 阈值、命中解释 | Dev C | 数据源 |
| 工具：技术栈 | Wappalyzer 指纹、官网可达性、页面质量信号 | Dev C | 同上 |
| 工具：工商 | OpenCorporates/企查查适配器（可开关）、主体-域名一致性 | Dev C | 同上 |
| 证据存储 | `evidence_item` 全链路：写入、快照、摘要、TTL、签名 URL 查看 | Dev C + Dev A（表/接口） | P0 迁移 |
| 异步执行 | `DD Graph` + worker 任务、并发限流、重试退避、成本账本 | Dev A | 队列 |
| 缓存 | 按 Tool TTL 缓存、快照复用、`snapshot_hash` | Dev A | Dev C 契约 |
| 报告 UI | 证据时间线、字段-来源对照、原始载荷抽屉、缺失项高亮 | Dev A | API |
| 评测 | 字段覆盖率、工具失败率、单买家成本、制裁漏判=0 | Dev C | 评测框架 |

**Gate P2（Demo）**：对 3 个买家（正常/新域名/制裁）各跑一次背调，报告字段齐全、每条可点开原始载荷；断网/超时场景降级为 `degraded` 且不崩溃；单买家成本 ≤ ¥1.5。

## P3 · 决策引擎与评审台（W8–W10）

**目标：US-4、US-5 可用；机器给结论，人能复核，结论可重放。**

| 任务 | 明细 | Owner | 依赖 |
| --- | --- | --- | --- |
| 规则引擎 | 声明式规则 DSL（YAML）、规则版本、命中解释、边界测试 | Dev C | P2 证据 |
| 评分 | 五维加权、缺失归一、硬停覆盖、分数→结论映射 | Dev C | 规则引擎 |
| 条件库 | 6 类条件模板 + 与订单金额/风险档的映射 | Dev C | 评分 |
| 叙述生成 | LLM 只写 summary/keypoints，输入为规则输出+证据摘要，禁止新事实（后校验） | Dev B | 决策契约 |
| 决策 API/状态 | 生成、复核、推翻（必填理由）、审计、SSE 推送 | Dev A | 契约 |
| 评审台 UI | 决策卡片、规则命中高亮、证据跳转、一键附加条件到报价 | Dev A | API |
| 发送闸门 | `decline` 阻断、`manual_review` 提示、条件自动写入草稿 | Dev A + Dev B | 决策 |
| 重放 | 证据快照 + 规则版本 → 重算，断言一致 | Dev A | 快照 |
| 评测 | 30 买家金标一致率 ≥ 85%、硬停漏判 0、人工推翻率统计 | Dev C | 金标集 |

**Gate P3（Demo）**：同一询盘在「正常买家/新域名买家/制裁买家」三种情境下分别产出 `proceed` / `manual_review` / `decline`；风控复核可推翻并留痕；重放结果与原始一致。

## P4 · 硬化与试点（W11–W12）

| 任务 | Owner |
| --- | --- |
| 安全：密钥管理、RBAC 收敛、审计导出、PII 脱敏审查 | Dev A |
| 性能：背调并发、缓存命中率、P95 达标（解析 < 10s，背调 < 60s） | Dev A |
| 成本：模型路由（小模型做抽取、大模型做叙述）、缓存、成本报表 | Dev B |
| 稳定性：降级演练（制裁库不可用、LLM 超时、邮件服务器拒绝）、告警 | Dev A |
| 评测集扩充：50 询盘 / 30 买家 / 200 条工具夹具，CI 回归 | Dev B + Dev C |
| 文档：部署手册、运维手册、规则调参指南、用户手册 | 三人各写本域 |
| 试点：20 条真实询盘 + 10 个真实买家，收集人工推翻案例 | 全员 |

**Gate P4（发布）**：核心指标全部达标（见 `docs/01-scope.md` §5）；降级演练通过；试点无重大误判；部署文档让一个新人 2 小时内能起环境。

## 里程碑一览

| 里程碑 | 时间 | 判定 |
| --- | --- | --- |
| M0 契约冻结 | W1 末 | 三人可并行 |
| M1 询盘可用 | W4 末 | 业务员能独立完成一条询盘 |
| M2 背调可用 | W7 末 | 证据可查看、可降级 |
| M3 决策闭环 | W10 末 | 判决+复核+重放 |
| M4 试点发布 | W12 末 | 指标达标、可交付部署 |

## 排期风险与缓冲

- 外部数据源（企查查/LinkedIn）资质与 ToS 审批可能卡住 → **P2 默认只做 WHOIS/DNS/SSL/制裁/Wappalyzer，境内工商为可选开关**，不阻塞主线。
- 规则标定依赖专家时间 → P2 期间就要预约风控专家做 2 次共 4 小时的标定会。
- 若 W10 仍未达标，**砍 P4 的 UI 打磨，保评测与降级**（功能可后补，信任不可后补）。

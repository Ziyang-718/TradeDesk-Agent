# 08 · 1 天 Demo 计划（3 人并行）

> 目标不是「做完系统」，而是**当天能演**：4 条真实询盘进来，多智能体协作跑出可解释的交易可行性决策，现场能看到 agent 之间怎么传、证据从哪来、规则为什么命中。
> 交付形态：一条命令 + 一个控制台页面 + 一份可复现的录像。

## 1. Demo 成功标准（只认这 6 条）

1. **一条命令启动**：`python -m demo.run`（或 `streamlit run demo/console.py`），不依赖 Docker/Postgres/外部队列。
2. **4 个案例**跑出 4 种结论：`proceed` / `proceed_with_conditions` / `manual_review` / `decline`。
3. **多智能体可见**：控制台实时显示 `Intake → DueDiligence → Decision` 三类 agent 的任务领取、消息、耗时（同一条 trace）。
4. **每条结论可辩护**：≥3 条证据（含来源与抓取时间）+ 命中规则 ID + 缺失证据清单。
5. **断网能演**：`--replay` 模式读取当天上午录制的真实响应，结论与联网时一致。
6. **总时长 ≤ 5 分钟**，单案例 ≤ 60 秒。

## 2. Demo 版技术约定（与正式版的差异）

| 项 | Demo 选择 | 正式版 | 原因 |
| --- | --- | --- | --- |
| 存储 | **SQLite（WAL）** 单文件 | PostgreSQL + pgvector | 零运维，拷贝即迁移 |
| Agent 协作 | **SQLite 任务表 + 消息表**（claim/lease/heartbeat） | LangGraph + 队列 | 一天内可控、可观察 |
| 运行时 | 单进程 asyncio，多 agent 协程 | 独立 worker | 无部署成本 |
| UI | Streamlit（轮询 SQLite） | React 控制台 | 1 小时能出效果 |
| LLM | OpenAI 兼容接口（DeepSeek 等）+ **模板兜底** | LiteLLM 网关 | 无 key 也能演 |
| 外部数据 | 6 个免费源 + 2 个离线名单文件 | 工具运行时 + 缓存/限流 | 已验证可用 |
| 鉴权/多租户 | 不做 | 必须 | 演示不涉及 |

**代码预算**：≤3000 行 Python，单 venv，`requirements.txt` 锁版本。超了就砍功能，不加依赖。

## 3. 前置准备（D-1 必须完成，30 分钟）

> 已提前交付（本次设计产出）：`demo/schema.sql`、`demo/risk_rules.v0.1.yaml`、`demo/rules_eval.py`（4/4 PASS）、`demo/sources_probe.py`、`demo/fetch_data.py`、`demo/cases.example.json`。
> D-1 只剩**验证 + 换真实主体**，不再从零搭。

| # | 事项 | Owner | 完成标准 |
| --- | --- | --- | --- |
| P1 | 拉代码、建 venv、装依赖（httpx/streamlit/rapidfuzz/litellm/pydantic） | A | `python demo/sources_probe.py` 全绿 |
| P2 | 预取名单：`python demo/fetch_data.py`（OFAC 5.8MB + OpenSanctions 83MB） | C | `data/ofac_sdn.csv`、`data/os_sanctions.csv` 存在 |
| P3 | 定 4 个案例的真实主体/域名/邮箱/金额/HS | B + C | 写进 `demo/cases.json`，域名与公司须真实可查 |
| P4 | LLM key 与兜底模板确认 | A | `.env` 配好；无 key 时 `LLM_MODE=template` 能出结果 |
| P5 | 网络出口确认（公司代理是否会拦 DoH/RDAP） | A | probe 报告存 `demo/reports/probe_d-1.json` |

## 4. 当天时间表（09:00–18:00）

| 时间 | A · 框架与编排 | B · 询盘与市场数据 | C · 背调与风控 | 同步点 |
| --- | --- | --- | --- | --- |
| 09:00–09:30 | 全员 kickoff：过 4 案例、冻结 3 个契约、认领目录 | | | **G0 契约冻结** |
| 09:30–10:30 | `schema.sql` 已就绪 → 直接建库；写 `bus.py`（claim/lease/retry）+ `Agent` 基类 + runner；用 2 个假 agent 跑通"生产者-消费者" | 4 条询盘素材（`cases.example.json` 改真实主体）+ 产品 CSV（含 SKU/MOQ/价格阶梯/交期/HS）+ 抽取 Schema | 后台下名单（`fetch_data.py`）；建 FTS5 索引；静态表已就绪 | 10:30 A 必须能跑 `demo.run --smoke` |
| 10:30–11:30 | LLM 网关（结构化输出 + 超时 + 模板兜底）+ 调用缓存（按 prompt hash）+ trace_id 贯穿 | `IntakeAgent`：解析询盘 → 结构化需求 → 写 task；规则兜底（正则提金额/邮箱/HS） | 工具适配器第一批：GLEIF、VIES、RDAP、DoH → 统一 `EvidenceEnvelope` | — |
| 11:30–12:00 | 打通 B 的 fixture → bus → C 的 mock evidence（先不联网） | 产出 4 条 fixture task 交给 A | 产出 4 份 mock evidence 交给 A | **G1 竖切跑通（硬门）** |
| 12:00–13:30 | 午餐 + 各自修 G1 暴露的问题（不排新功能） | | | — |
| 13:30–15:00 | `DecisionAgent` 接规则执行器（`rules_eval.py` 可作参考实现）；事件流写入 `agent_log`；控制台 v1（三栏：询盘 / 证据 / 决策） | `MarketTool`：Comtrade 3 案例 × 3 年；缓存到 `cache/`；报价草稿模板（数字只取产品表 + 引用） | 制裁匹配（FTS 取候选 + rapidfuzz 打分）+ 规则 YAML 加载 + 评分/结论/条件/缺失证据 | — |
| 15:00–15:30 | 控制台加「规则命中高亮 + 证据抽屉」 | 案例数据核对（金额、HS、国家） | 4 案例预期分核对 | — |
| 15:30–16:00 | **G2 端到端联调**：4 案例联网跑，允许慢，不允许崩 | | | **G2 4 案例出结论** |
| 16:00–16:45 | `--replay` 模式 + 降级展示（超时/失败标灰而非报错）+ 录屏 | 演示话术：商品与市场部分 | 演示话术：风控与证据部分 | — |
| 16:45–17:15 | 彩排 1 次（计时），修脚本级问题 | | | **G3 彩排通过** |
| 17:15–17:45 | 录屏备份 + 提交 + 写 `demo/README` 的「已知问题」 | | | **G4 录像落盘** |
| 17:45–18:00 | buffer（当天任何未完成项在此收口，不带到明天） | | | — |

> 关键路径是 **A 的 bus（10:30）**。A 若 10:30 未跑通，立即降级：先写 `demo/run.py` 单进程顺序编排（Intake→DD→Decision 直接函数调用，SQLite 只做持久化），把"多智能体"降级为"多角色、可观察"，下午再补消息表。**演示效果优先于架构纯度。**

## 5. G0 必须冻结的 3 个契约（09:30 前定稿，之后只加字段）

```python
# demo/contracts.py
class InquiryJob(BaseModel):
    case_id: str
    channel: Literal["email","web_form","manual"]
    raw_text: str
    attachments: list[str] = []
    received_at: datetime

class Requirement(BaseModel):
    case_id: str
    buyer_name: str | None
    buyer_email: str | None
    buyer_domain: str | None
    buyer_country: str | None      # ISO2
    amount_usd: Decimal | None
    currency: str = "USD"
    hs_code: str | None
    product: str | None
    qty: float | None
    incoterms: str | None
    payment_terms: str | None
    confidence: float

class EvidenceEnvelope(BaseModel):
    evidence_id: str
    kind: str
    subject: str
    source: str
    tool: str
    retrieved_at: datetime
    facts: dict
    summary: str
    confidence: float
    raw_ref: str | None            # cache 文件路径 = 原始载荷
```

目录所有权（当天不越界）：

```
demo/
  contracts.py  bus.py  schema.sql  run.py  console.py     # A
  agents/intake.py  sources/comtrade.py  products.csv  cases.json  # B
  agents/dd.py  agents/decision.py  sources/*.py  rules/*.yaml  data/  # C
  cache/      # 共享只读，写入按 agent 前缀
  reports/    # 共享
```

## 6. 三个集成门（过不了就降级，不加班硬扛）

| 门 | 时间 | 判定 | 过不了怎么办 |
| --- | --- | --- | --- |
| **G1** | 12:00 | B 产出一条 task → C 的 mock evidence 入库 → A 的 runner 跑完 → 控制台看到 1 条记录 | 改为单进程直接调用；agent 表只保留日志用途 |
| **G2** | 16:00 | 4 案例联网出 4 种结论，单案例 ≤60s | 关掉慢源（Comtrade/Wayback），用缓存；只保 3 个硬信号（域名年龄/制裁/邮箱） |
| **G3** | 17:15 | 按演示脚本完整走一遍，不超 6 分钟 | 砍掉报价草稿段落，只演示背调+决策 |

## 7. 演示脚本（5–6 分钟）

| 时间 | 动作 | 讲解要点 |
| --- | --- | --- |
| 0:00 | 一句话背景 | 「外贸询盘进来，系统 60 秒内回答：这单能不能做、凭什么」 |
| 0:30 | 案例 C1（德国，正常） | 三栏联动：Intake 抽出金额/HS → DD 调 GLEIF/VIES/RDAP → Decision `proceed` |
| 2:00 | 案例 C3（新域名+免费邮箱） | 红标 HS-03/04；结论 `manual_review`，并显示**缺什么证据**（不是"模型不确定"） |
| 3:20 | 案例 C4（制裁命中） | 高置信匹配 → `decline`，硬停覆盖分数；点开原始名单行与匹配分 |
| 4:10 | 案例 C2（大额） | `proceed_with_conditions` + LC/验货条款；Comtrade 近 3 年进口趋势图 |
| 5:10 | 重放 | 同一证据快照重跑 → 同一结论；说明「可审计」 |
| 5:40 | 收尾 | 下一步：接 AEO/工商、接 CRM、规则扩到 20 条 |

## 8. 兜底方案（按优先级）

1. **响应缓存**：所有外部调用落 `cache/<tool>/<hash>.json`，`--replay` 直接读，演示与网络解耦。
2. **LLM 模板兜底**：无 key/超时 → 用规则抽取 + 模板文案，页面标 `template`，结论不受影响。
3. **慢源降级**：Comtrade 超 8s → 显示 `cached` 的上次结果并标灰。
4. **名单缺失**：OpenSanctions 未下完 → 只用 OFAC 5.8MB，页面标注 `lists: OFAC only`。
5. **最后手段**：播放 G4 录屏，同时保留现场跑 C1/C4 两个最稳案例。

## 9. 当天禁止事项

- 不引入 Docker、Postgres、Redis、消息队列、前端构建链。
- 不做登录、权限、多租户、移动端、i18n。
- 不追求"全球主体覆盖"，只做已验证的 4 类源。
- 不在 16:00 后加新功能。
- 不现场抓 Amazon / LinkedIn / 企查查（反爬 + ToS）。
- 不为了让某个案例好看而改阈值（改规则要写理由，进 `rules/CHANGELOG`）。

## 10. 当天结束时的交付物

| 交付 | 判定 |
| --- | --- |
| `demo/` 可运行代码（一条命令启动） | G3 通过 |
| `demo/reports/` 4 案例的运行报告（JSON + 截图） | 含每案例证据与规则命中 |
| `demo/cache/` 真实响应快照 | `--replay` 可离线复现 |
| 5 分钟演示录像 + 话术稿 | G4 落盘 |
| 已知问题清单（≤10 条，带影响与下一步） | 写入 `demo/README` |

## 11. 与正式路线的关系

Demo 是**验证假设**：①外贸场景确实需要「证据化可行性决策」；②规则引擎 + 背调数据能在 60 秒内给结论；③业务员/风控愿意用这个界面。
Demo 的代码**不进入正式产品**（SQLite 总线、Streamlit、单进程协程都不保留），但以下资产直接复用：`demo/contracts.py` 的字段设计、`demo/sources/*.py` 的适配逻辑、`demo/rules/*.yaml` 的规则口径、`demo/cases.json` 的评测素材。

见 `docs/07-decisions.md` ADR-0008。

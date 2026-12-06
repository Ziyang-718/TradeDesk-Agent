# demo/ · 1 天演示的可运行资产

配套文档：[一天计划](../docs/08-demo-day-plan.md) ｜ [数据源](../docs/09-data-sources.md) ｜ [风控 v0.1](../docs/10-risk-strategy-v0.1.md)

这里放的是**当天可直接用**的东西：SQLite schema、数据预取脚本、连通性探测脚本、规则 YAML。Agent 代码由 A 在当天写进 `demo/`，目录约定见计划 §5。

## 5 分钟跑通（D-1 或当天 09:00）

```bash
# 1) 探测 10 个数据源（含重试，约 20 秒）
python demo/sources_probe.py --json demo/reports/probe.json

# 2) 预取制裁名单 + 建库（OFAC 5.9MB / 约 20 秒；全量 OpenSanctions 83MB）
python demo/fetch_data.py --only ofac          # 最快，够演示
python demo/fetch_data.py                      # 含 OpenSanctions，约 2 分钟

# 3) 规则自检：4 个案例必须 4/4 PASS（不依赖网络）
python demo/rules_eval.py --selftest
```

预期：`probe` 最后打印 `all good`；库里 `ofac: 19630`（2026-12-05 快照）。

## 文件说明

| 文件 | 用途 | Owner |
| --- | --- | --- |
| `schema.sql` | 总线表 + 领域表 + 视图 + 触发器（证据不可变） | A |
| `sources_probe.py` | 连通性/延迟/结构自检；`--extended` 追加 6 个备选源，`--domain` 查域名年龄 | A/C |
| `fetch_data.py` | 下载 OFAC/OpenSanctions，灌静态表，建 FTS5 | C |
| `risk_rules.v0.1.yaml` | 8 条硬停 + 2 条底线 + 五维评分 + 条件库（受限 Python 表达式） | C |
| `rules_eval.py` | 规则求值参考实现 + 4 案例自检（`--selftest`） | C |
| `data/` | 免费邮箱、一次性邮箱、国家风险、HS 品类（人工可改） | B/C |
| `migrations/` | 增量迁移（旧库升级用；新库直接 `schema.sql`） | A |
| `render_roadmap.py` | 用本地 mermaid + Chrome 把 `docs/14-day1-roadmap.md` 渲染成 PNG | A |
| `cases.example.json` | 4 个案例模板（B 复制为 `cases.json` 并换成真实主体） | B |
| `raw/` | 原始名单 CSV（不入 git） | C |
| `reports/` | probe 结果、运行报告（不入 git） | 共享 |
| `cache/` | 外部响应快照，`--replay` 用（不入 git） | 共享 |

## SQLite 写入入口

本地数据库仍遵循 ADR-0008，只用于 demo/开发，不作为正式产品数据库。初始化新库：

```bash
python demo/sqlite_store.py
```

默认文件为 `demo/tradedesk.db`；可以通过 `TRADEDESK_DB` 或显式调用 `initialize(path)` 改变路径。`sqlite_store.connect()` 统一设置 WAL、外键和 busy timeout；`transaction()` 提供短事务；`insert_message()` 按稳定消息 ID 幂等写入，ID 被不同 payload 重用时会报冲突。外部调用必须在事务之外执行。写入约定见 `docs/11-sqlite-write-protocol.md`。

首次初始化会创建表和索引，但不会覆盖或清空既有数据库。不要把真实客户资料、密钥或原始制裁名单提交到仓库。

## 本地询盘看板

在仓库根目录启动 HTTP 服务，再打开 [本地看板](http://127.0.0.1:8000/)。

```bash
python demo/dashboard_server.py --db demo/tradedesk.db
```

省略 `--db` 时读取 `TRADEDESK_DB` 或默认库 `demo/tradedesk.db`。可用 `--port` 指定端口。服务以只读模式打开 SQLite 文件。新建库时会创建看板索引，已有库可选用 SQLite 命令行补充索引。

```bash
sqlite3 demo/tradedesk.db ".read demo/migrations/002_dashboard_indexes.sql"
```

`GET /api/inquiries` 支持以下查询参数，可组合使用。

- `q` 在询盘 ID、案例 ID、买家名称和国家中匹配字面子串，ASCII 字母不区分大小写。
- `from`、`to` 为 UTC 日期，格式为 `YYYY-MM-DD`，包含首尾日期。数据库中的 `received_at` 按 schema 约定保存为 ISO-8601 UTC 字符串。
- `from_at`、`to_at` 接受整秒 UTC 时间戳，包含起点、排除终点，与日期参数二选一。「导出今天」使用浏览器本地的两个午夜换算为 UTC 后查询。
- `sort` 可用 `newest`（默认）、`oldest`、`score_desc`、`score_asc`，按评分排序时，空评分排在最后。
- `filter` 可用 `all`（默认）、`attention`（人工复核和拒绝）、`complete`（可推进和有条件推进）。
- `page` 从 1 开始，超出末页时返回末页。`page_size` 默认 25，最多 100。响应返回 `items`、`total`、`page`、`pageSize` 和供看板识别本地库的 `databaseId`。

每条询盘读取创建时间最新的决策，时间相同则按决策 ID 降序选择。`reviewStatus` 展示该决策的复核状态，`citations` 仅展示该决策显式引用、同一运行与买家且未标记敏感的证据摘要。暂无决策时，判定、评分和复核状态均为空。

## 后端链路（A）：契约 → 单写入口 → 总线 → runner

```
case fixture
   │  seed.py：建 run + intake 任务
   ▼
Runner（单进程调度器）──claim_any──► Agent.handle(task, bus)
   │                                     │
   │ Intake: inquiry + party + requirement
   │ DD:     evidence 落库 → freeze_snapshot
   │ Decision: rules_eval → assessment + decision（同事务）
   ▼
SQLite（tradedesk.db）──► dashboard_server → 看板
```

```bash
# 4 个案例跑通（离线，用 cases.example.json 的 mock_evidence）
python -m demo.run --all --fresh

# 只跑一个案例，验证管道
python -m demo.run --smoke

# 跑完直接起看板
python -m demo.run --all --serve --port 8000

# 后端测试（16 个用例）
python -m pytest demo/tests -q
```

| 文件 | 职责 |
| --- | --- |
| `contracts.py` | `Requirement` / `EvidenceDraft` / `Assessment` / `DecisionDraft`，facts envelope 与证据哈希 |
| `sqlite_store.py` | **唯一写入入口**：证据批量幂等追加、冻结快照、决策版本化、任务队列、审计、缓存、静态表查询 |
| `bus.py` | Agent 视角：`claim/complete/fail/emit/log/enqueue`，B/C 不碰 SQL |
| `runner.py` | 单进程调度器，按 `task.kind` 分发；`idle_timeout` 后退出；单任务异常不终止整个 run |
| `seed.py` | 案例 → run + intake 任务；`seed_and_run()` 一键跑完 |
| `agents/base.py` | `Agent` 抽象：`name` + `kinds` + `handle()` |
| `agents/reference.py` | Intake/DD/Decision 的**参考实现**（mock 证据 + 规则判定），B/C 用真实实现替换 |
| `run.py` | CLI：`--all/--smoke/--case/--fresh/--serve/--json` |

**边界**：B 只返回 `EvidenceDraft`，C 只返回 `Assessment + DecisionDraft`；两者都不打开业务库连接，落库由 A 的 Store 在一次短事务里完成。证据行不可 UPDATE（触发器），修订必须新插一条并由新快照引用。

`--fresh` 会重建整库并从 `demo/raw/` 重新灌名单——因为 audit/assessment 是 append-only，不能删行。

## 采集器 → 数据库（B 的爬虫接入）

`data_scraping/` 里的脚本产出 JSON，本层负责归一化落库：

```bash
# 1) B 跑采集器（示例，输出在 data_scraping/data/output/*.json）
cd data_scraping
python comtrade_fetch.py --reporters CHN --partners DE,FR,US,CU --hs 9405,3924,8516 \
       --flows X --periods 2021,2022,2023 --batch-periods 1
python eurostat_comext_fetch.py --reporters DE,FR --partners CN --products 9405,3924 --flows 1 --time 2022,2023
cd ..

# 2) 灌进 SQLite（幂等，可重复跑）
python -m demo.ingest --dir data_scraping/data/output

# 3) 重跑案例：DD agent 会优先用库里的数据生成 trade_flow / sanctions evidence
python -m demo.run --all --fresh
```

| 采集器输出 | 落库位置 | 消费方式 |
| --- | --- | --- |
| UN Comtrade | `trade_flow`（ISO3→ISO2 归一，USD） | `trade_flow_summary(partner, hs)` → `trade_flow` evidence |
| Eurostat Comext | `trade_flow`（EUR，flow 1/2→M/X） | 同上（按来源优先 Comtrade，避免混币种） |
| 中国海关手工导出 | `trade_flow`（中文国别→ISO2） | 同上 |
| OpenSanctions | `sanctions_entity` + `sanctions_fts` | `sanctions_best_match(name)` → `sanctions_screen` evidence |

**优先级**：有库内数据就用库（`source=sqlite://…`），没有才回落到 `cases.json` 里的 `mock_evidence`。
这样 B 的采集器一上线，案例自动从"模拟"切换到"真实数据"，不需要改 agent 代码。

`--fresh` 会重建整库并自动从 `demo/raw/` + `data_scraping/data/output/` 恢复参考数据。

## 看板 API（只读）

| 端点 | 说明 |
| --- | --- |
| `GET /api/inquiries` | 询盘列表（q / from / to / sort / filter / page） |
| `GET /api/inquiries/export.xlsx` | 导出当前筛选结果 |
| `GET /api/insights` | 洞察列表（status=all|draft|published，默认 published；kind/severity/q/limit） |
| `GET /api/insights/<id>` | 洞察详情：正文 + evidence + citations |
| `GET /api/evidence/<id>` | 证据详情：facts envelope + 引用原文片段 |

只读连接（`mode=ro`），Host 校验只允许本机。错误语义：参数错误 400、ID 不存在 404、库不可用 503。

## Store 模块结构

`demo/sqlite_store.py` 现在是兼容层，实现拆到 `demo/store/`：

| 模块 | 内容 |
| --- | --- |
| `base.py` | 连接/初始化/事务/helper + `CoreStore`（run、audit、cache、log） |
| `inquiry.py` | `InquiryMixin`：询盘与交易对手 |
| `evidence.py` | `EvidenceMixin`：证据、引用、快照 |
| `decision.py` | `DecisionMixin`：评估、决策、版本链 |
| `tasks.py` | `TaskQueueMixin`：claim/lease/retry |
| `versions.py` | `VersionMixin`：组件版本、agent_run、匹配候选、评测 |
| `insight.py` | `InsightMixin`：洞察、回溯、提案 |
| `reference.py` | `ReferenceMixin`：制裁、贸易流水、静态表 |
| `store.py` | `Store(...)` 组合上述 mixin |

旧 import（`from demo.sqlite_store import Store`）保持不变；新代码建议 `from demo.store import Store`。

## 元数据与版本（可追溯）

每次运行都会记录：

- `decision_version`：同一询盘重算时递增，旧版本保留
- `rules_version` / `engine_version`：规则文件版本 + 规则引擎实现哈希
- `data_mode`：fixture / live，一眼看出结论是否可信
- `citation`：原文片段 + locator（json_pointer / page / line）+ 来源与许可
- `agent_run`：agent 版本、输入输出哈希、耗时、状态
- `match_candidate`：实体匹配候选、阈值、最终选择

```bash
python -m demo.history --case C4_sanctions           # 决策历史 + 证据 + 引用
python -m demo.history --case C4_sanctions --matches # 实体匹配候选
python -m demo.history --components                  # 当前生效的组件版本
python -m demo.history --migrations                  # schema 迁移台账
```

设计说明与「还值得保留哪些 meta data」见 [docs/16-metadata-versioning.md](../docs/16-metadata-versioning.md)。
数据库表结构、数据流、不变量与维护方式见 [docs/db/README.md](../docs/db/README.md)。

## 数据真实性（重要）

库里的数据是**混合体**，必须分清：

| 类别 | 来源 | 真实性 | 标记 |
| --- | --- | --- | --- |
| 制裁名单 19,630 条 | OFAC `sdn.csv` 下载 | ✅ 真实 | `is_simulated=0` |
| 贸易流水 44 条 | Comtrade / Eurostat API | ✅ 真实 | `is_simulated=0` |
| 4 条询盘 + 买家主体 | `cases.example.json` 手写 | ❌ 合成 | `run.meta.data_mode=fixture` |
| 域名/邮箱/工商证据 18 条 | fixture 里的 `mock_evidence` | ❌ 合成 | `is_simulated=1`，`source=fixture://…` |

**为什么要标记**：fixture 的 `source` 原本写成 `rdap://…`、`dns://…`，看起来像抓取结果。2026-12-06 的核对显示这与现实不符：

| 域名 | fixture 声称 | 实际 |
| --- | --- | --- |
| carrefour.com | 注册 1996（10100 天） | 注册 1995-10-25（11364 天），MX 存在 |
| hansa-gmbh.de | 企业 MX，注册 2014 | **无 MX**（收不到企业邮件），RDAP 超时 |
| global-home-supply-ltd.com | 注册 45 天 | **未注册**（RDAP 404） |
| anglocaribbean-ltd.com | 注册 90 天 | **未注册**（RDAP 404） |

所以：**C1/C3/C4 的背调证据目前是捏造的，C2 的域名真实但注册日期是编的**。演示时若展示"已核验"，属于误导。

当前处理：
1. 合成证据一律 `is_simulated=1` + `source` 前缀 `fixture://`，看板/导出可据此打标；
2. `run.meta.data_mode=fixture`，决策页应显示"夹具数据"横幅；
3. 真实采集器接入后，DD agent 会优先写 `is_simulated=0` 的证据，逐步替换。

**要变成真数据**，还需要 B 补三个实体级采集器：`domain-intel`（RDAP+DoH）、`company-registry`（GLEIF/VIES/FR）、`sanctions-db`（已有，走本地库）。这三个接上后，把 `cases.example.json` 的 `mock_evidence` 删掉即可全真。

## 已验证的踩坑（当天直接避开）

1. **FTS5 的 AND 语义会漏**：`MATCH '"NATIONAL" "BANK" "OF" "CUBA"'` 只要有一个词不在名称里就返回 0。正确做法：FTS 用 OR/前缀取候选 200 条，再用 `rapidfuzz.fuzz.token_set_ratio` 打分，取 max。
2. **GLEIF 名称检索跨辖区**：查 `Siemens` 首条是南非实体。必须加 `filter[entity.legalAddress.country]` 或 `filter[entity.jurisdiction]`，并把候选列表展示出来。
3. **网络瞬时断连**：实测同一批请求会出现 `SSL: UNEXPECTED_EOF` / `RemoteDisconnected`，重试 1–2 次即恢复。所有外部调用必须带重试 + 缓存，否则彩排会突然挂。
4. **法国 API 会 429**：连续调用 `recherche-entreprises` 会触发限流，必须串行 + 退避 + 缓存。
5. **证据表不可 UPDATE**：schema 有触发器，修正证据要插新行（`supersedes` 语义在正式版，demo 直接新 id）。
6. **不要现场抓 Amazon/LinkedIn/企查查**：反爬 + ToS，403 一次就演砸。商品侧用产品 CSV（或 Open Food Facts），市场侧用 Comtrade。

## 演示前 checklist

- [ ] `probe` 全绿（或已知哪几个走缓存）
- [ ] `demo.db` 里有 ofac（+ 可选 os）记录
- [ ] `cases.json` 四个案例的主体/域名/邮箱真实可查
- [ ] `--replay` 能独立跑通（拔网线演练一次）
- [ ] 控制台能同时看到 4 条 case 的状态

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
| `sources_probe.py` | 10 个源连通性/延迟/结构自检，`--domain` 可查域名年龄 | A/C |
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

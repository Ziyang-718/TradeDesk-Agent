---
name: tradedesk-insight
description: Use when the user asks to generate, publish, retrospect, or evolve insights from the TradeDesk SQLite database, or to refresh its reference data via the crawlers. 读取数据库生成可追溯洞察并写回，支持数据刷新、历史回溯与 playbook 版本化迭代。
---
# TradeDesk Insight v0.1：读库 → 洞察 → 写回 → 回溯迭代

**核心契约**
1. **先 doctor，再动手**：库版本 < 6、缺 insight 表、Git 不可用时，明确报错，不"假装跑通"。
2. **洞察必须可追溯**：每条 insight 落库时带 `evidence_ids` / `citation_ids` / `dedupe_key` / `playbook_version`；没有证据的结论只能标 `info`。
3. **幂等**：同一批数据重复 generate 不产生重复洞察（`dedupe_key` 唯一）。
4. **不把成功当有效**：`generate` 成功只代表写入成功；质量由 `retrospect` 的指标与人工复核判断。
5. **自进化必须留真实 Git SHA**：`evolve` 走白名单 + 回归测试 + `git commit`；任一步失败就回滚并报错，不伪称已版本化。
6. **数据真实性显式**：fixture 证据（`is_simulated=1`）不能当作已核验；发布时保留 `data_mode`。

## 适用 / 不适用

适用：从 `demo/tradedesk.db` 出经营/风控洞察；按需刷新制裁与贸易数据；对历史决策做回溯并产出改进提案；迭代 playbook 版本。

不适用：实时交易决策、无数据库的纯文本分析、需要人工法律判断的合规结论。

## 0. 环境闸门

```bash
python skills/tradedesk-insight/scripts/insight.py doctor
```
必须全部 `OK`（`git_clean` 为 WARN 时可继续，但 `evolve` 前必须先提交）。

## 1. 看数据（只读）

```bash
python skills/tradedesk-insight/scripts/insight.py snapshot --out /tmp/snapshot.json
```
输出库版本、行数、制裁/贸易来源、fixture 比例。**不写库**。

## 2. 按需刷新数据（会调用爬虫）

```bash
# 先看命令，不执行
python skills/tradedesk-insight/scripts/insight.py refresh --targets trade --dry-run

# 实际执行：爬虫 → data_scraping/data/output → demo.ingest → SQLite
python skills/tradedesk-insight/scripts/insight.py refresh --targets trade,sanctions
```
规则：任一爬虫非零退出 → **不执行 ingest**，避免把旧数据当新数据；制裁 bulk 下载约 83MB，注意时间与许可（CC-BY-NC）。

## 3. 生成洞察（写 insight / insight_run）

```bash
# 先看会写什么
python skills/tradedesk-insight/scripts/insight.py generate --scope all --dry-run

# 写入草稿
python skills/tradedesk-insight/scripts/insight.py generate --scope all

# 只做某一类 / 某案例
python skills/tradedesk-insight/scripts/insight.py generate --scope case:C4_sanctions --kinds risk_concentration,coverage_gap

# 写入并直接发布
python skills/tradedesk-insight/scripts/insight.py generate --scope all --publish
```
四种洞察：`risk_concentration`（风险集中度）、`coverage_gap`（证据覆盖）、`market_trend`（国别×HS 趋势）、`ops_health`（过期证据/工具异常）。

## 4. 回溯（写 retrospective + proposal）

```bash
python skills/tradedesk-insight/scripts/insight.py retrospect --days 30 --auto-propose
```
产出：指标（人工介入率、fixture 占比、缺失证据分布、过期证据）+ findings + 可执行的 proposal。

## 5. 迭代 playbook（必须 Git 提交）

```bash
# 先 dry-run 看补丁与版本
python skills/tradedesk-insight/scripts/insight.py evolve --proposal <prop_id> --dry-run

# 应用：写新 playbook → 跑回归 → git add 白名单 → commit
python skills/tradedesk-insight/scripts/insight.py evolve --proposal <prop_id>
```
成功输出真实 `commit` SHA 与 `component_version`；失败回滚 playbook，proposal 保持 `proposed`。
**不 push 远端，不触碰白名单外的文件。**

## 6. 查看状态

```bash
python skills/tradedesk-insight/scripts/insight.py status
```

## 边界与暂停条件

- `git_clean` 有改动时 `evolve` 拒绝执行——先由人提交。
- `target_kind != playbook` 的 proposal（如规则阈值）**不会自动应用**，需人工改 `demo/risk_rules.v0.1.yaml` 并走 rules 版本流程。
- 没有 LLM 时仍可运行：v0.1 的洞察全部由确定性 SQL 生成，不含生成式文本；若需要叙事增强，后续版本加 `narrative` 字段与 prompt 版本。
- 任何"已发布"都只代表 `status=published`，不代表业务上已验证；质量以 `retrospect` 指标 + 人工复核为准。

## 参考

- 契约与状态机：[references/contracts.md](references/contracts.md)
- playbook 与指标定义：[references/playbook.md](references/playbook.md)
- 自进化与 Git 规则：[references/evolution.md](references/evolution.md)
- 验收与已知限制：[references/evaluation.md](references/evaluation.md)

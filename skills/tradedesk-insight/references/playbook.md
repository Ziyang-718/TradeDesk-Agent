# Playbook 与洞察指标

`assets/playbook.json` 是唯一策略源。代码只执行 playbook；改策略 = 改 playbook + 走 `evolve`。

## 顶层字段

| 字段 | 含义 |
| --- | --- |
| `version` | 策略版本，`evolve` 自动递增 |
| `engine_version` | 脚本内容哈希，代码改动后自动更新 |
| `thresholds` | 所有判断阈值（见下） |
| `required_evidence_kinds` | 判定"证据齐全"的最小集合 |
| `data_policy.require_live_for_publish` | 是否要求 live 数据才能发布 |
| `insight_kinds` | 四类洞察的开关与前置条件 |
| `retrospect.window_days` | 默认回溯窗口 |
| `evolution.whitelist/check` | 自进化允许改的路径与回归命令 |

## 阈值

| 键 | 默认 | 触发 |
| --- | --- | --- |
| `manual_review_rate_warn` | 0.35 | 回溯时人工介入率过高 |
| `fixture_ratio_warn` | 0.5 | fixture 证据占比过高 |
| `evidence_coverage_warn` | 0.8 | 证据覆盖率过低 |
| `stale_evidence_days` | 90 | 证据过期判定 |

## 洞察类型

| kind | 输入 | 指标 | 默认严重度逻辑 |
| --- | --- | --- | --- |
| `risk_concentration` | 每案最新决策 | `attention_rate`、`avg_score`、命中硬停 | ≥50% high，≥25% medium |
| `coverage_gap` | evidence + risk_assessment | `coverage_ratio`、`missing_by_kind`、`fixture_ratio` | 覆盖率 < 阈值 high |
| `market_trend` | trade_flow | 国别×HS 的最新两期变化、Top 下滑/增长 | 最大跌幅 ≤ -20% medium |
| `ops_health` | evidence + tool_call | 过期证据、工具失败、artifact 行数、缓存行数 | 有异常 medium |

## 新增一类洞察的步骤（v0.2 预期）

1. 在 `build_insights()` 增加分支，返回同样的 dict（含 `evidence_ids`、`metrics`）。
2. 在 playbook `insight_kinds` 注册开关与前置条件。
3. 在 `tests/` 增加一条确定性用例。
4. `generate --kinds <new_kind>` 验证后，再让默认 kinds 包含它。

# 验收与已知限制

## 代码可判定的属性（tests 覆盖）

| 属性 | 用例 |
| --- | --- |
| doctor 能识别库版本与缺失表 | `test_doctor_detects_schema` |
| snapshot 行数与库一致 | `test_snapshot_counts` |
| 四类洞察都能生成，且带 metrics | `test_build_insights` |
| 同输入重复生成不重复写（dedupe） | `test_generate_dedupes` |
| publish 只改 draft → published | `test_publish` |
| retrospect 产出指标与 findings | `test_retrospect` |
| fixture 占比高时产出 proposal | `test_proposal_for_fixture` |
| evolve dry-run 不改文件 | `test_evolve_dry_run` |
| 版本号递增规则 | `test_bump_version` |
| cp1252 控制台不崩溃 | `test_cli_encoding`（子进程 + `PYTHONIOENCODING=cp1252`） |
| 缺库时退出码 2 且无 traceback | `test_cli_encoding.test_missing_db_is_env_error_without_traceback` |

运行（标准库 unittest，无需 pytest）：

```bash
python -m unittest discover -s skills/tradedesk-insight/tests -v
```

## 代码不能判定的（必须人工）

- 洞察文案是否有业务价值（v0.1 是模板化文本，不做生成式叙事）；
- `severity` 是否与业务风险感受一致；
- proposal 是否值得采纳（机器只能证明"可应用且不破坏测试"）；
- 回溯窗口选择是否合理。

## 已知限制（v0.1）

1. 无 LLM 叙事；纯 SQL + 模板。
2. `market_trend` 只比较相邻两期，不做季节性/汇率归一。
3. `retrospect` 的窗口过滤以 `decision.created_at` 为准，历史重算会产生多条版本（只取最新）。
4. `refresh` 依赖 `data_scraping/` 的脚本参数约定；参数变化需同步 playbook `refresh.defaults`。
5. `evolve` 只能自动改 playbook；规则阈值仍需人工。
6. 没有真实 A/B 对照：本 skill 的验收是确定性检查 + 人工评审，不能声称为"已证明有效"。

## 建议的后续评测（v0.2）

- 准备 20 条历史案例作为金标，测 `risk_concentration` 与人工判断的一致率；
- 对同一批数据跑 v0.1 与 v0.2 的洞察，人工盲评 A/B；
- 把指标写入 `eval_result`，与 playbook 版本绑定，观察迭代是否真的变好。

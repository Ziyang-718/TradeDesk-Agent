# 契约与状态机

## 状态机（v0.1）

```
doctor ──(OK)──► snapshot ──► refresh? ──► generate ──► publish
                                                │
                                                ▼
                                          retrospect ──► proposal
                                                            │
                                                            ▼
                                                       evolve(dry-run ──► apply)
```

- **禁止跳步**：`evolve` 只接受 `status in (proposed, accepted)` 的 proposal；`apply` 前必须通过 `dry_run` 评审与回归测试。
- **禁止伪造**：没有实际 `git commit` 时，不得把 proposal 标记为 `applied`。
- **失败不回滚数据**：`refresh` 失败不 ingest；`evolve` 失败回滚 playbook 文件，proposal 保持 `proposed`。

## 产物契约

| 产物 | 位置 | 必须字段 |
| --- | --- | --- |
| 数据快照 | stdout / `--out` | `db`、`db_bytes`、`schema_version`、`tables`、`reference`、`business` |
| 洞察运行 | `insight_run` | `kind`、`scope`、`playbook_version`、`engine_version`、`data_mode`、`status`、`stats_json` |
| 洞察 | `insight` | `dedupe_key`（唯一）、`evidence_ids_json`、`citation_ids_json`、`metrics_json`、`severity`、`status`、`version` |
| 洞察-证据 | `insight_evidence` | `(insight_id, evidence_id, relation)` |
| 回溯 | `retrospective` | `window_start/end`、`metrics_json`、`findings_json` |
| 提案 | `insight_proposal` | `target_kind`、`target_name`、`current_version`、`proposed_patch_json`、`status`、`applied_commit` |

## 不变量

1. `insight.dedupe_key = sha256(scope + kind + metrics)` 前 40 位；同输入重复生成只跳过，不新增。
2. 一条洞察的 `citation_ids_json` 只能来自其 `evidence_ids_json` 对应的 citation。
3. `published` 是状态位，不是质量证明；`data_mode=fixture` 的洞察允许发布但必须标注。
4. `insight_run.status` 只能 `running → done|failed`，不得回退。
5. `proposal.applied_commit` 必须是真实 Git SHA（40 位十六进制），否则视为未应用。

## 版本语义

- `playbook.version`：策略版本，`evolve` 按 patch 递增（0.1.0 → 0.1.1）。
- `insight.playbook_version`：生成该洞察时使用的策略版本。
- `component_version(kind=playbook)`：每次 evolve 登记，`content_hash` 为 playbook 内容哈希。
- `engine_version`：`scripts/insight.py` 内容哈希前 12 位，代码变化即变化。

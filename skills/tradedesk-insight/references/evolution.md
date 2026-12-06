# 自进化与 Git 规则

## 闭环

```
generate（写洞察） → retrospect（算指标 + findings） → proposal（机器可应用补丁）
     ▲                                                        │
     └──────────── evolve（改 playbook + 回归 + commit） ◄─────┘
```

## evolve 的前置条件

1. proposal `status in (proposed, accepted)`；
2. `target_kind == playbook`（其他目标需人工处理，v0.1 不自动改规则 YAML）；
3. `git` 可用；
4. `skills/tradedesk-insight` 目录无未提交改动；
5. 回归命令通过（默认 `pytest skills/tradedesk-insight/tests -q`）。

任一不满足：退出码非 0，**不写 playbook、不提交、不改 proposal 状态**。

## 提交内容

- 白名单：`skills/tradedesk-insight/assets/`、`VERSION`、`CHANGELOG.md`；
- 不推送远端，不触碰白名单外的文件；
- 提交信息：`evolve(tradedesk-insight): <target> -> v<version>`；
- 提交后读取 `git rev-parse HEAD` 写入 `insight_proposal.applied_commit`。

## 能力边界（必须如实告知）

- 宿主允许直接编辑文件时，本 skill **无法强制**所有改动都走 `evolve`；只能保证"通过 wrapper 的改动有 commit"。
- 若 `git commit` 成功但 push 失败，本地版本仍是有效检查点；远端同步由人负责。
- 回滚：`git revert <sha>` 恢复 playbook；DB 中的 `component_version` 保留两版，`v_component_current` 取最新。
- 失败重试：playbook 已回滚、proposal 仍为 `proposed`，修复后可重新 `evolve`。

## 为什么 v0.1 不自动改规则

规则变更会影响所有已发布决策，必须走 `demo/risk_rules.v0.1.yaml` 的新版本 + `rules_eval` 回归 + 人工评审。自动改规则风险高于收益，故 `retrospect` 对 `manual_review_high` 只产出 finding，不产出 playbook 补丁。

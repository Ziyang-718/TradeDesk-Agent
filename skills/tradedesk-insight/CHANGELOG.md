# Changelog

## [0.1.0] - 2026-12-06

首个框架版本（framework-first，不追求洞察质量）：

- 命令：`doctor / snapshot / refresh / generate / publish / retrospect / evolve / status`
- 四类确定性洞察：风险集中度、证据覆盖、市场趋势、运行健康
- 洞察落库：`insight_run`、`insight`、`insight_evidence`、`retrospective`、`insight_proposal`
- 幂等：`dedupe_key` 唯一；同数据重复生成只跳过
- 可追溯：洞察携带 `evidence_ids` / `citation_ids` / `playbook_version` / `engine_version`
- 自进化：`retrospect --auto-propose` → `evolve` 走白名单 + 回归 + `git commit`，写真实 SHA
- 数据库：schema v6（`demo/migrations/006_insights.sql`）

已知限制：无 LLM 叙事；只自动应用 playbook 补丁；未做真实 A/B。

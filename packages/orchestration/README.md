# packages/orchestration · LangGraph 编排

**Owner: A**（状态、检查点、重试、中断）｜ 节点业务逻辑由 B（Inquiry 图）/ C（DD 图）实现

## 两张图
### Inquiry Graph
```
received → normalise → detect_language → extract_requirement
        → match_buyer → retrieve_products → draft_quote
        → (interrupt) human_review → send_quote → close
```
- 抽取置信度 < 阈值 → 直接进 `parse_failed`，不生成草稿
- 草稿生成后**并行**触发 DD（不阻塞人工审核）
- 发送前检查 `decision.verdict`，`decline` 时拒绝并提示

### DueDiligence Graph
```
queued → fanout(domain, email, sanctions, techstack, registry)
      → join → normalise_evidence → completeness_gate
      → score_dimensions → apply_hard_stops → verdict → narrative → persist
```

## 约束
- 节点必须幂等，重跑不产生重复证据（相同 `snapshot_hash` 复用）
- 状态里只存 ID 与结构化摘要；原始载荷进对象存储
- 使用 checkpointer（Postgres）支持中断恢复
- `interrupt()` 用于人工闸门；恢复后从断点继续
- 每个节点返回 `{state_patch, warnings}`，不抛业务异常；技术异常重试后转 `degraded`

## 测试
- 图级测试用 mock provider 跑三条路径：正常 / 工具全失败 / 硬停命中

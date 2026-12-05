# apps/worker · 异步任务

**Owner: A** ｜ 任务参数由 C（背调）/ B（接驳与生成）定义

## 职责
- 执行 `DD Graph` 长任务（背调外部调用慢、需重试）
- 定时任务：制裁名单每日同步、证据 TTL 过期标记、`manual_review` 超 7 天复检
- 并发限流（按外部 API）、失败重试（指数退避）、成本账本写入

## 约束
- 任务必须幂等：以 `run_id` / `(party_id, tool, subject, snapshot_hash)` 为幂等键
- 失败不静默：`check_step.status=failed` + `error_code`，进入 `missing_evidence`
- 不在 worker 里写业务规则，规则只来自 `packages/rules`

## 目录约定
```
worker/
  app.py            # ARQ/队列启动
  jobs/             # run_due_diligence.py sync_sanctions.py recheck_stale.py
  scheduler.py
  tests/
```

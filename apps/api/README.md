# apps/api · FastAPI 服务

**Owner: A** ｜ Reviewer: B（询盘域）/ C（证据与决策域）

## 职责
- REST `/v1/*`、SSE `/v1/events`、`/healthz`、`/metrics`
- RBAC（`sales` / `risk` / `admin`）、审计写入（append-only）
- 触发图执行（仅投递任务，不内含业务逻辑）
- 业务不变量强制（见 `docs/04-contracts.md` §3.1），尤其是：
  - 发送前必须有 decision 且 `verdict != decline`
  - `verdict` 不接受外部写入
  - 推翻决策必须带 ≥10 字符理由

## 目录约定
```
api/
  main.py            # app 装配、中间件、异常映射
  deps.py            # DB session、当前用户、trace_id
  routers/           # inquiries.py quotes.py parties.py decisions.py audit.py events.py
  services/          # 事务性编排（不调 LLM、不直接抓外网）
  schemas/           # 只 re-export packages.contracts，禁止本地重复定义
  security/          # authn/authz
  tests/
```

## P0 任务
- [ ] `/healthz` `/readyz` 可用
- [ ] Alembic 初始迁移（14 张核心表）
- [ ] 统一错误响应与 trace_id 中间件
- [ ] OpenAPI 快照测试

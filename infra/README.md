# infra/ · 部署与本地环境

**Owner: A**

```
infra/
  docker-compose.yml     # postgres(pgvector) / redis / minio / api / web / worker
  Dockerfile.api
  Dockerfile.web
  .env.example
  Makefile               # up down migrate seed test eval contracts-check
  migrations/            # Alembic（在 apps/api 下引用）
  seed/                  # 夹具产品库、仿真询盘
```

## 目标
- 一条命令起全套：`make up`
- 新人 2 小时内可在本机跑通 Demo（P4 Gate 指标之一）
- 生产：单机 compose + 反向代理 + 每日备份（pg_dump + 对象存储快照）

## 环境变量（示例）
```bash
DATABASE_URL=postgresql+asyncpg://tradedesk:***@localhost:5432/tradedesk
REDIS_URL=redis://localhost:6379/0
OBJECT_STORE_ENDPOINT=http://localhost:9000
LLM_PROVIDER=mock            # mock | openai | ollama | ...
SANCTIONS_INDEX_PATH=./data/sanctions/openlabels
TOOL_PROVIDER=mock           # live | record | mock
ENABLE_COMPANY_REGISTRY=false
```

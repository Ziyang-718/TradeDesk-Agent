# contracts/ · 跨模块契约（唯一真相源）

这些 JSON Schema 由 `packages/contracts`（Pydantic v2）**导出生成**，不手工维护。用途：

1. 前端（TypeScript）据此生成类型，不猜字段；
2. 外部系统/评测脚本消费；
3. CI 校验 `export → contracts/` 无差异（`make contracts-check`）。

| 文件 | 契约 | 消费者 |
| --- | --- | --- |
| `inquiry.schema.json` | 询盘与抽取结果 | API、Web、抽取图 |
| `evidence.schema.json` | 证据条目 | Tool、规则引擎、背调报告 UI |
| `tool.schema.json` | 工具统一返回 | 所有 Tool、编排层 |
| `decision.schema.json` | 交易可行性决策 | 规则引擎、评审台、审计 |
| `openapi.yaml` | 服务 API（FastAPI 生成，评审后固化） | 前端、集成方 |

**变更规则**：破坏性改动需升 `schema_version` 并写 ADR；`v1` 内只允许向后兼容的新增字段（`additionalProperties: false` 的部分需放宽时才改）。

# packages/tools · 工具运行时与适配器

**Owner: C**（域名/邮箱/制裁/技术栈/工商）｜ **B**：`product-rag`、`inbound-mail`、`mailer`｜ **A**：运行时骨架（注册表/缓存/限流/录制）

## 运行时能力
| 能力 | 说明 |
| --- | --- |
| Registry | `@register_tool` 装饰器，按 name+version 解析 |
| Provider | `live` / `record` / `mock`（CI 默认 mock，评测用录制回放） |
| Cache | 按 Tool `ttl_seconds` + `(tool, subject, input_hash)`；Redis 实现 |
| Rate limit | 每 Tool 令牌桶，配置化 |
| Ledger | 每次调用落 `tool_call_log`（成本/延迟/状态） |
| Timeout/Retry | `ToolContext.timeout_s`；内部重试 ≤2，退避 0.5s/1.5s |

## 目录约定
```
tools/
  base.py           # Tool 协议、ToolContext、ToolResult 组装
  registry.py
  providers/        # live.py record.py mock.py
  adapters/
    domain_intel.py email_verify.py sanctions.py techstack.py
    company_registry.py product_rag.py inbound_mail.py mailer.py
  fixtures/<tool>/  # 录制夹具（JSON），CI 唯一外部数据来源
  tests/contract_*.py
```

## 铁律
1. `status != ok` 必须给 `error.code`，**禁止伪造 data**。
2. `evidence.facts` 只放扁平可解析字段；解析失败标 `PARSE_ERROR` 而不是丢字段。
3. 工具不访问业务 DB（只通过 `ToolContext` 与返回值交互）。
4. 每个 adapter 必须有：正例、404/超时、限流、畸形响应四种测试。
5. 新增外部字段 → 重录夹具 + 更新契约 + 更新规则可读路径。

## P0/P1 先做
- [ ] `Tool` 协议与 mock provider
- [ ] `domain-intel`（RDAP + DNS + MX + SSL）
- [ ] `email-verify`（免费/一次性邮箱判定 + MX/SMTP）
- [ ] `sanctions-screen`（OpenSanctions 离线索引 + 模糊匹配阈值）

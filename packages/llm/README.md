# packages/llm · 模型网关与提示词

**Owner: B**

## 职责
- LiteLLM 统一客户端：多模型路由（抽取用小模型、叙述用大模型）、重试、超时、成本计量
- 结构化输出：强制 JSON Schema 约束（`response_format` / 工具调用），失败重试 2 次后降级
- 提示词注册表：`prompts/<task>/<version>.md`，每次调用记录 `prompt_version` + `model`
- **事实回查**：草稿生成后，逐项比对产品库数据（价格/MOQ/交期），不一致即拒绝输出

## 允许 LLM 做的事
| 任务 | 输出 | 校验 |
| --- | --- | --- |
| 需求抽取 | `ExtractedRequirement` | JSON Schema + 置信度阈值 |
| 检索查询改写 | 查询串/产品别名 | 只用于 RAG |
| 报价草稿文案 | 多语言正文 + 引用槽位 | 数字回查产品库，必须命中引用 |
| 决策叙述 | `narrative.summary/key_points` | 输入仅规则输出+证据摘要；不得出现新事实（关键词/实体比对） |

## 禁止
- 产出 `verdict`、分数、证据 facts
- 自由发挥价格、交期、认证
- 读取未脱敏 PII 到第三方模型（可配置红线字段）

## 成本控制
- 默认小模型做抽取与改写，大模型只做最终陈述
- 相同输入的抽取结果缓存 7 天
- 每条询盘成本记入 `tool_call_log`

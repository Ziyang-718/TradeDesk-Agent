# 架构 Skills 使用边界

Skills 是重复工作流程的操作说明，不是新的业务规则源。当前阶段只沉淀可复用、可执行检查的架构工作流；业务字段与结论仍以 contracts、ADR 和规则 YAML 为准。

## 数据库变更

触发：新增/修改持久化字段、索引、约束、迁移或数据写入路径。

流程：先读 `docs/02-architecture.md`、`docs/03-domain-model.md`、`docs/04-contracts.md` 和 ADR；明确 SQLite demo 或 PostgreSQL production 目标；检查 append-only、幂等、外键、金额 Decimal、UTC 和数据敏感度；提出兼容迁移及回滚方案；实现后列出 schema diff 和验证命令。不得未经确认改写或删除用户数据。

## 风险规则/证据接入

触发：接入新数据源、调整证据字段、规则阈值、硬停或结论合成。

流程：只使用 `docs/09-data-sources.md` 已验证/授权字段；保留 null 与 0 的区别；列出来源、快照时间、缺失行为；规则输出 rule ID、命中输入及 evidence IDs；硬停优先于分数，缺证据封顶 `manual_review`；更新规则版本及正反边界案例。不得让 LLM 写 verdict，也不得用未经授权的来源自动放行。

## 看板与 API 契约

触发：新增控制台页面、API 字段或决策交互。

流程：先定角色和读取/写入权限；前端只渲染后端结论，不计算分数/ verdict；每项结论能回到规则、证据与来源时间；缺失证据清楚可见；确认、推翻、发送等危险操作展示影响并要求理由/二次确认；契约变更先改 `packages/contracts` 与文档。

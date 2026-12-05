# packages/contracts · 跨模块契约

**共享所有权** ｜ 变更需 1 名非作者 reviewer 同意（破坏性改动需 ADR）

## 内容
- Pydantic v2 模型：`Inquiry`、`ExtractedRequirement`、`Party`、`Company`、`Contact`、`EvidenceItem`、`ToolResult`、`RiskAssessment`、`Decision`、`AuditEvent`
- 图状态 `InquiryState` / `DDState` 的结构定义（不含逻辑）
- 枚举：`Verdict`、`RiskBand`、`EvidenceKind`、`RuleId`、`ConditionCode`、`ErrorCode`
- 导出脚本 `export_schemas.py` → `contracts/*.schema.json`

## 铁律
1. **唯一真相源**：其他包只能 import 这里，禁止本地复制字段定义。
2. 金额用 `Decimal`，序列化为字符串；禁止 float。
3. 时间统一 UTC ISO-8601，字段名带 `_at`。
4. `v1` 内只做向后兼容新增；`additionalProperties` 保持严格。
5. 每个模型必须有 `schema_version` 或所属包版本，便于重放时识别。

## 校验
```bash
make contracts-check   # 重新导出并与 contracts/ 比对，有差异则失败
```

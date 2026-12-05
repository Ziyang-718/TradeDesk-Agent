# packages/rules · 规则引擎与评分

**Owner: C**（判决口径只有 C 能改）｜ Reviewer: A（工程性）、业务/风控专家（口径）

## 结构
```
rules/
  engine.py          # 规则加载、执行、命中解释、版本快照
  scoring.py         # 五维加权、缺失归一、硬停覆盖
  verdict.py         # 分数→结论映射、conditions 选择
  dsl/
    v1.0.0.yaml      # 声明式规则（阈值可配）
  tests/
    test_hard_stops.py
    test_scoring_boundaries.py   # 179/180 天、4999/5000、69/70 分
    test_verdict_mapping.py
```

## 规则 DSL 草案
```yaml
version: rules-1.0.0
hard_stops:
  - id: HS-04
    when: "evidence.domain_age.age_days < 180 and inquiry.amount_usd > 2000"
    verdict: manual_review
    severity: medium
    message: "域名注册不足 180 天且订单金额较大"
scoring:
  dimensions:
    identity:      { weight: 25 }
    compliance:    { weight: 30 }
    contactability:{ weight: 15 }
    financial:     { weight: 20 }
    technical:     { weight: 10 }
thresholds:
  proceed: 25
  proceed_with_conditions: 50
  manual_review: 70
```

## 铁律
1. **规则内部禁止调用 LLM**；输入只能是归一化 facts 与业务字段。
2. 每次评估输出 `rule_id / fired / inputs_evidence_ids`，缺一不可。
3. 规则版本号进入决策记录；改规则必须新增版本文件，不原地修改。
4. 必填证据缺失时结论封顶 `manual_review`，且 `missing_evidence` 非空。
5. 硬停命中即覆盖分数（除 HS-07 只封顶）。
6. 每条规则至少 1 正例 + 1 反例 + 1 边界用例。

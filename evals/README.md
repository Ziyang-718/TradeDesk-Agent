# evals/ · 评测集与指标

**共享**：谁改链路谁补用例；评测集与开发集分离，至少 20% 由业务/风控盲测。

```
evals/
  datasets/
    inquiries/        # 50 条标注询盘（zh/en/es），含期望抽取字段
    buyers/           # 30 个买家（正常/新域名/免费邮箱/制裁/主体不一致）
    products/         # 200 SKU 夹具产品库
  golden/
    decisions.jsonl   # 专家金标 verdict + 理由 + 期望命中规则
  runner.py           # 统一跑批：加载数据集 → 走 mock/录制 provider → 产出指标
  reports/            # 每次运行的指标快照（CI 存档）
```

## 指标定义

| 指标 | 计算 | 目标 |
| --- | --- | --- |
| 抽取字段 F1 | 按字段（SKU/数量/目标价/术语/目的国）micro-F1 | ≥ 0.90 |
| 检索 recall@5 | 正确 SKU 是否在 top5 | ≥ 0.95 |
| 草稿事实错误率 | 数字/条款与产品库不一致的行数 / 总行数 | ≤ 2% |
| 背调字段覆盖率 | 必填证据齐备的买家 / 总数 | ≥ 85% |
| 决策一致率 | 与金标 verdict 相同的买家 / 总数 | ≥ 85% |
| 硬停漏判 | 金标为 HS 而系统未命中 | **0** |
| 单询盘成本 | 模型 + 工具账本合计 | ≤ ¥3 |

## 运行
```bash
make eval            # 全量，离线（mock/录制），CI 每次 PR 跑 smoke 子集
make eval-report     # 生成 Markdown 报告到 evals/reports/<date>.md
```

## 铁律
- CI 禁止联网；外部响应必须来自夹具。
- 指标只能变好或持平，回退需在 PR 说明原因并获 reviewer 同意。
- 新增硬停规则必须同时新增金标用例，否则不算完成。

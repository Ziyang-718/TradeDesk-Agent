# 11 · Day-1 路线图（A/B/C 三条泳道）

> 对应 [docs/08-demo-day-plan.md](08-demo-day-plan.md) 的小时级计划，这里把它画成图。
> **当前进度**：A 已开始数据库（`schema.sql` 已跑通，15 表 + FTS + 证据不可变触发器）；可视化控制台进行中。B、C 尚未开工。
> 图例：🟩 已完成 ｜ 🟨 进行中 ｜ ⬜ 待办 ｜ 🟪 同步门禁 ｜ 红色虚线 = 风险 ｜ 灰色虚线 = 跨角色交接

![上午：契约 → 骨架 → 第一刀竖切](assets/day1-1-morning.png)

![下午：真数据 → 判决 → 彩排](assets/day1-2-afternoon.png)

![时间线与门禁](assets/day1-3-gantt.png)

> 图由 `demo/render_roadmap.py` 用本地 mermaid + Chrome 生成（不依赖外部渲染服务）；下面保留 mermaid 源码，方便在 GitHub / VS Code / mermaid.live 里改。

## 1. 上午：契约 → 骨架 → 第一刀竖切（09:00–12:00）

```mermaid
flowchart LR
  classDef done fill:#d1fae5,stroke:#059669,stroke-width:2px,color:#064e3b
  classDef wip fill:#fef3c7,stroke:#d97706,stroke-width:2px,color:#78350f
  classDef todo fill:#f1f5f9,stroke:#94a3b8,color:#334155
  classDef gate fill:#e0e7ff,stroke:#4f46e5,stroke-width:2px,color:#312e81
  classDef sync fill:#ffffff,stroke:#64748b,stroke-dasharray:4 3,color:#0f172a

  subgraph GC["C · 背调与风控"]
    direction TB
    C1["09:30 预取名单<br/>fetch_data.py · OFAC 19630 条"]:::todo
    C2["09:50 FTS5 + 匹配基线<br/>候选召回 + rapidfuzz"]:::todo
    C3["10:20 工具四件套<br/>GLEIF / VIES / RDAP / DoH"]:::todo
    C4["11:10 mock evidence<br/>统一 EvidenceEnvelope"]:::todo
    C5["11:40 规则 YAML 加载<br/>8 硬停 + 2 底线"]:::todo
    C1 --> C2 --> C3 --> C4
    C4 --> C5
  end

  subgraph GB["B · 询盘与市场数据"]
    direction TB
    B1["09:30 4 个案例真实主体<br/>产品 CSV · HS 映射"]:::todo
    B2["09:55 IntakeAgent<br/>抽取金额 / HS / 邮箱 / 国家"]:::todo
    B3["10:40 fixture task<br/>写入 SQLite task 表"]:::todo
    B4["11:00 Comtrade 市场工具<br/>3 案例 × 3 年"]:::todo
    B5["11:20 报价草稿模板<br/>数字只取产品表"]:::todo
    B1 --> B2 --> B3
    B3 --> B4 --> B5
  end

  subgraph GA["A · 平台与编排"]
    direction TB
    A1["09:30 建库<br/>schema.sql · 15 表 · WAL"]:::done
    A2["09:45 控制台骨架<br/>Streamlit 三栏 + 轮询"]:::wip
    A3["10:20 bus.py<br/>claim / lease / retry"]:::todo
    A4["10:50 Agent 基类 + runner<br/>多协程消费任务"]:::todo
    A5["11:30 LLM 网关 + 缓存<br/>无 key 走模板兜底"]:::todo
    A1 --> A2 --> A3 --> A4 --> A5
  end

  H1["交接<br/>① B 的 task<br/>② C 的 evidence"]:::sync
  B3 -.-> H1
  C4 -.-> H1

  G0{{"09:30 G0<br/>契约冻结 + 目录认领"}}:::gate
  G1{{"12:00 G1<br/>竖切跑通（硬门）"}}:::gate
  G0 -.-> C1
  G0 -.-> B1
  G0 -.-> A1
  A5 --> G1
  H1 -.-> A4
```

**上午的关键判断**：G1 只要求「B 的 task → C 的 mock evidence → A 的 runner → 控制台看到 1 条记录」。不联网、不接真数据，先把管道打通。A 因为数据库提前完成，多出的 30 分钟投到 `bus.py` 和 `--replay`，G1 风险下降。

## 2. 下午：真数据 → 判决 → 彩排（13:30–18:00）

```mermaid
flowchart LR
  classDef done fill:#d1fae5,stroke:#059669,stroke-width:2px,color:#064e3b
  classDef wip fill:#fef3c7,stroke:#d97706,stroke-width:2px,color:#78350f
  classDef todo fill:#f1f5f9,stroke:#94a3b8,color:#334155
  classDef gate fill:#e0e7ff,stroke:#4f46e5,stroke-width:2px,color:#312e81
  classDef risk fill:#fee2e2,stroke:#dc2626,stroke-width:2px,color:#7f1d1d,stroke-dasharray:5 4

  subgraph GC2["C · 背调与风控"]
    direction TB
    C6["13:30 制裁匹配<br/>FTS 候选 + rapidfuzz 打分"]:::todo
    C7["14:10 评分 / 结论 / 条件<br/>+ 缺失证据"]:::todo
    C8["15:00 4 案例调参<br/>rules_eval --selftest 4/4"]:::todo
    C9["16:00 解释文本<br/>规则 ID + 证据指针"]:::todo
    C6 --> C7 --> C8 --> C9
  end

  subgraph GB2["B · 询盘与市场数据"]
    direction TB
    B6["13:30 市场趋势数据<br/>Comtrade 落缓存"]:::todo
    B7["14:15 草稿 + 引用<br/>价格 / MOQ / 交期回查"]:::todo
    B8["15:00 案例校准<br/>金额 · HS · 国家核对"]:::todo
    B9["16:00 演示话术<br/>商品与市场段落"]:::todo
    B6 --> B7 --> B8 --> B9
  end

  subgraph GA2["A · 平台与编排"]
    direction TB
    A6["13:30 DecisionAgent<br/>接 rules_eval.py"]:::todo
    A7["14:30 控制台增强<br/>证据抽屉 + 规则高亮"]:::todo
    A8["15:30 --replay + 降级<br/>超时标灰不报错"]:::todo
    A9["16:45 彩排 + 录屏"]:::todo
    A6 --> A7 --> A8 --> A9
  end

  G2{{"16:00 G2<br/>4 案例出 4 种结论"}}:::gate
  G3{{"17:15 G3<br/>彩排 ≤6 分钟"}}:::gate
  G4{{"17:45 G4<br/>录像落盘"}}:::gate

  C8 --> G2
  B8 --> G2
  A8 --> G2
  G2 --> A9
  A9 --> G3
  G3 --> G4

  R1["风险：慢源<br/>Comtrade / Wayback 超 8s"]:::risk
  R2["风险：C3 无真实新域名<br/>需 B 提前筛"]:::risk
```

## 3. 时间线与门禁（Gantt）

```mermaid
gantt
  title TradeDesk Day-1 · 2026-12-06
  dateFormat HH:mm
  axisFormat %H:%M
  todayMarker off

  section 全员
  G0 契约冻结           :g0, 09:00, 30m
  G1 竖切跑通           :milestone, g1, 12:00, 0m
  G2 四案例联调         :milestone, g2, 16:00, 0m
  G3 彩排               :milestone, g3, 17:15, 0m
  G4 录像               :milestone, g4, 17:45, 0m

  section A 平台
  建库 schema.sql       :done, a1, 09:30, 15m
  控制台骨架            :active, a2, 09:45, 35m
  bus.py 总线           :a3, 10:20, 30m
  Agent 基类 + runner   :a4, 10:50, 40m
  LLM 网关 + 缓存       :a5, 11:30, 30m
  DecisionAgent         :a6, 13:30, 60m
  控制台增强            :a7, 14:30, 60m
  replay + 降级         :a8, 15:30, 60m
  彩排 + 录屏           :a9, 16:45, 60m

  section B 询盘
  案例与产品数据        :b1, 09:30, 25m
  IntakeAgent           :b2, 09:55, 45m
  fixture task          :b3, 10:40, 20m
  Comtrade 工具         :b4, 11:00, 20m
  草稿模板              :b5, 11:20, 40m
  市场趋势              :b6, 13:30, 45m
  草稿 + 引用           :b7, 14:15, 45m
  案例校准              :b8, 15:00, 60m
  话术                  :b9, 16:00, 45m

  section C 风控
  名单预取              :c1, 09:30, 20m
  FTS5 + 匹配基线       :c2, 09:50, 30m
  工具四件套            :c3, 10:20, 50m
  mock evidence         :c4, 11:10, 20m
  规则加载              :c5, 11:40, 20m
  制裁匹配              :c6, 13:30, 40m
  评分 / 结论           :c7, 14:10, 50m
  四案例调参            :c8, 15:00, 60m
  解释文本              :c9, 16:00, 45m
```

## 4. 当前进度与调整（A 已提前开工）

| 角色 | 当前状态 | 提前带来的调整 |
| --- | --- | --- |
| **A** | 🟩 数据库已完成（`schema.sql` 跑通，含 15 表、FTS5、证据不可变触发器、`v_case_status` 视图）；🟨 控制台可视化进行中 | 省下的 30 分钟投入到 `bus.py` 的 lease/retry 和 `--replay`，这两项是 G2 现场稳定性的关键 |
| **B** | ⬜ 未开始 | 09:30 第一件事不是写代码，而是**把 4 个案例换成真实主体**（`cases.example.json` → `cases.json`），否则 16:00 一定卡在数据上 |
| **C** | ⬜ 未开始 | `fetch_data.py` 可以 09:30 立刻后台跑（OFAC 约 20s，OpenSanctions 约 2 分钟），不要等总线 |

> A 的可视化一旦能显示 `v_case_status`，B/C 的 mock 数据就能立刻"看得见"，联调会快很多——这是今天最划算的一笔投入。

## 5. 一句话版

```
A：库 ✅ → 看板 → 总线 → runner → 决策接入 → 离线可演
B：真主体 → 抽取 → 喂任务 → 市场数据 → 报价草稿 → 话术
C：名单 → 匹配 → 四工具 → mock 证据 → 规则 → 调参到 4/4
```

**今天只保三件事**：G1 竖切通、G2 四档结论、G3 断网也能演。其他全部可以让路。

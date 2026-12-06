# Sandbox 展示 Agent

展示 Agent 负责处理临时图表、专题分析和非常规数据展示。接到此类需求后，由主 Agent 把展示目标和数据范围交给展示 Agent。生成页面通过看板导航打开，也可直接访问 `/sandbox.html?page=<页面标识>`。

## 可复用的业务数据

| 队友交付 | 适合沉淀到看板 | 适合在 Sandbox 迭代 |
| --- | --- | --- |
| 询盘、判定、证据快照和原文引用 | 每日复核队列与证据追溯 | 按买家、市场或 HS 编码制作临时对比页 |
| 组件版本、评测结果 | 决策版本和指标的记录 | 按组件版本和评测数据集制作差异报告 |
| 洞察、复盘及提案表 | 已发布洞察与待处理提案 | 按多条洞察做专题简报，串联时间、指标与出处 |

## 展示任务操作约定

1. 确认用户的数据范围，通过已有只读查询取数。询盘按 `GET /api/inquiries` 的筛选和分页读取。已发布洞察使用下方命令。保留可回查的询盘、洞察或证据 ID，标明快照日期及统计口径。
2. 生成单文件 UTF‑8 HTML。将展示所需的数据作为快照嵌入，样式和交互使用内联 CSS 与 JavaScript。动态文本使用 `textContent` 或 HTML 转义。预览 iframe 使用隔离来源，页面通过嵌入数据渲染。
3. 使用稳定页面标识发布。补充或更正页面时沿用该标识，发布会生成新版本。把工作区链接和版本号交还给主 Agent。

```powershell
python -m demo.sandbox_pages --db demo/tradedesk.db insights --limit 25
python -m demo.sandbox_pages --db demo/tradedesk.db publish market-review report.html --title "市场风险专题"
python -m demo.sandbox_pages --db demo/tradedesk.db list
```

上述命令供接到展示任务的 Agent 调用。用户从工作区刷新、导出和删除。标准业务动作仍由现有服务和 Agent 执行，展示页面通过预先提取的快照工作。页面归档保存在业务库旁的 `*.sandbox.sqlite` 文件中。每份页面上限为 2 MiB。

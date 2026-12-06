# Sandbox 展示 Agent

展示 Agent 负责处理临时图表、专题分析和非常规数据展示。接到此类需求后，由主 Agent 把展示目标和数据范围交给展示 Agent。生成页面通过看板导航打开，也可直接访问 `/sandbox.html?item=<报告ID>`（精确到版本）；`?page=<slug>` 打开该 slug 的最新版本。

## 可复用的业务数据

| 队友交付 | 适合沉淀到看板 | 适合在 Sandbox 迭代 |
| --- | --- | --- |
| 询盘、判定、证据快照和原文引用 | 每日复核队列与证据追溯 | 按买家、市场或 HS 编码制作临时对比页 |
| 组件版本、评测结果 | 决策版本和指标的记录 | 按组件版本和评测数据集制作差异报告 |
| 洞察、复盘及提案表 | 已发布洞察与待处理提案 | 按多条洞察做专题简报，串联时间、指标与出处 |

## 展示任务操作约定

1. 确认用户的数据范围，通过已有只读查询取数。询盘按 `GET /api/inquiries` 的筛选和分页读取。已发布洞察使用下方命令。保留可回查的询盘、洞察或证据 ID，标明快照日期及统计口径。
2. 生成单文件 UTF‑8 HTML。将展示所需的数据作为快照嵌入，样式和交互使用内联 CSS 与 JavaScript。动态文本使用 `textContent` 或 HTML 转义。预览 iframe 使用隔离来源，页面通过嵌入数据渲染。
3. 将 HTML 放入 `apps/web/dashboard/sandbox/`，刷新首页或 Sandbox 即可发现。目录文件按修改时间排序；如需保留多个版本，使用下方发布命令或另存为不同文件名。

```powershell
python -m demo.sandbox_pages --db demo/tradedesk.db insights --limit 25
python -m demo.sandbox_pages --db demo/tradedesk.db publish market-review report.html --title "市场风险专题"
python -m demo.sandbox_pages --db demo/tradedesk.db list
```

首页和 Sandbox 工作区通过本地看板服务读取目录和历史归档。打开首页、刷新页面或从其他标签页返回时会重新读取目录。直接双击 `index.html` 时，可以使用「浏览本地 HTML 文件」查看目录。通过发布命令生成的历史归档保存在业务库旁的 `*.sandbox.sqlite` 文件中。每份页面上限为 2 MiB。

首页可移除最新报告，Sandbox 归档可跨搜索勾选并一次移除最多 200 份。移除是「从工作台隐藏」，按报告和版本记录到 `*.sandbox.sqlite` 的 `sandbox_report_deletion` 表（不写业务库），同一批使用同一个批次 ID，并记录操作者与可选原因；源文件与归档原件保留。移除后可通过「撤销移除」立即恢复（`POST /api/sandbox/pages/batch-restore`），恢复记录保留 `restored_at`。同名目录文件更新后会作为新版本显示。展示风格见 [tradedesk-sandbox Skill](../skills/tradedesk-sandbox/SKILL.md)。

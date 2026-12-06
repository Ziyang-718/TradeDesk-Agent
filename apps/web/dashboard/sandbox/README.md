# Sandbox 报告目录

把单文件 UTF-8 HTML 放到这个目录。通过本地看板服务打开首页，刷新后会列出最新报告。在 Sandbox 工作区可预览、导出或移除目录中的报告；移除只隐藏、不删除源文件，可立即撤销。整份 HTML 上限为 2 MiB，报告可使用内联样式与脚本。

交付前运行：

```bash
python skills/tradedesk-sandbox/scripts/check_page.py apps/web/dashboard/sandbox/<file>.html
```

# Skills 目录

本目录存放 TradeDesk-Agent 可复用的 Agent Skill。**Skill 是工作流说明与可执行检查，不是业务规则源**；业务字段与结论仍以 `docs/`、`packages/contracts` 和规则 YAML 为准（见 [docs/12-architecture-skills.md](../docs/12-architecture-skills.md)）。

## 目录

| Skill | 版本 | Owner | 用途 | 触发场景 | 评测状态 |
| --- | --- | --- | --- | --- | --- |
| [tradedesk-insight](tradedesk-insight) | 0.1.0 | A | 读库生成可追溯洞察、刷新数据、回溯、迭代 playbook | 经营洞察、风险简报、数据刷新、复盘、playbook 迭代 | 10 条 unittest + 6 条 CLI evals；**无触发评测** |
| [tradedesk-sandbox](tradedesk-sandbox) | 0.1.0 | A | Sandbox 报告的视觉风格、证据展示和发布约定 | 临时 HTML 专题、风险调研、可视化 | 9 条 unittest + 5 条 evals（check_page）；无触发评测 |
| [skill-forge](skill-forge) | 0.2.0（candidate） | B | 创建/评测/自进化/工业化交付 Agent Skill | 明确要创建或改进一个可复用 Skill | 22 条 unittest（受限环境需可写临时目录）；无触发评测 |
| [statistical-pipeline-forge](statistical-pipeline-forge) | 0.4.0 | C | 统计建模 Pipeline 与生产化框架 | 可复现研究、多实验编排、统计验证 | unittest（未纳入统一 runner）；无触发评测 |
| [_shared](_shared) | — | 共享 | 编码安全的 CLI 出口、exit code、临时目录检查 | 被上述 skill 的脚本导入 | 由各 skill 测试覆盖 |

> 评测状态与 [docs/18-skill-upgrade-plan.md](../docs/18-skill-upgrade-plan.md) 的计划一致：触发评测、安全审计、统一 runner 属于 P1/P2，尚未落地。

## 安装到 Agent

Skill 只有被 Agent 发现才会触发。本仓库的 skill 不会自动出现在 `~/.agents/skills`，需要显式安装：

```bash
python skills/install.py list                       # 看仓库里有哪些 skill
python skills/install.py install --dry-run          # 预览将创建哪些链接
python skills/install.py install                    # 链接到 ~/.agents/skills
python skills/install.py install tradedesk-insight  # 只装一个
python skills/install.py uninstall                  # 只删除本仓库创建的链接
```

- 默认用符号链接（Windows 无权限时退化为 junction）；`--copy` 复制一份，适合只读环境。
- `--force` 只会替换**指向本仓库的链接**，不会删除真实目录。
- 自定义目标：`--target /path/to/skills`。

## 运行前检查

```bash
python skills/tradedesk-insight/scripts/insight.py doctor
python skills/tradedesk-insight/scripts/insight.py doctor --json
```

`doctor` 会检查 Python 版本、仓库根、UTF-8 输出、临时目录可写、playbook、数据库 schema、测试运行器与 Git 状态；有阻断项时退出码为 `2`。

## 测试

```bash
python -m unittest discover -s skills/tradedesk-insight/tests -v
python -m unittest discover -s skills/skill-forge/tests -v
python -m unittest discover -s skills/statistical-pipeline-forge/tests -v
```

`tradedesk-insight` 已从 pytest 迁到标准库 `unittest`，无需额外依赖。

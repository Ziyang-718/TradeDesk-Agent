# 设计参考（2026-11-05 核查）

1. Anthropic Skills / skill-creator：测试用例、用户评审、迭代、可以用时的基准与触发优化。https://github.com/anthropics/skills/blob/main/skills/skill-creator/SKILL.md
2. obra/superpowers / writing-skills：RED/GREEN/REFACTOR、先失败、压力场景、规避模型绕过规则。https://github.com/obra/superpowers/blob/main/skills/writing-skills/SKILL.md
3. OpenAI Skills / skill-creator：渐进披露、触发元数据、脚本 vs 指令、上下文成本。https://github.com/openai/skills/blob/main/skills/.system/skill-creator/SKILL.md
4. Agent Skills Specification：SKILL.md 格式、frontmatter、可选目录。https://agentskills.io/specification

以上为方法论借鉴，并非复制源码；本包 Python 代码与中文规则为独立实现。

## 0.2.0 候选版对照审核（2026-11-30）

| 一手材料 | 对本工厂的设计影响 | 可以检查的结果 |
|---|---|---|
| [Agent Skills specification](https://agentskills.io/specification) | 保留 SKILL.md、references、scripts、assets 和按需加载；manifest 与 skillctl 作为本项目扩展 | 生成物放在与 frontmatter name 相同的源目录 |
| [Anthropic skill-creator](https://github.com/anthropics/skills/blob/main/skills/skill-creator/SKILL.md) | 修改已有 Skill 时可用旧版作基线，同题比较。验收绑定候选内容是本项目额外实现 | 独立工作树、候选变化使旧评测失效 |
| [Ansible check mode](https://docs.ansible.com/projects/ansible/latest/playbook_guide/playbooks_checkmode.html) | 写操作先提供计划；模拟后仍需实际执行 | 首次 dry-run 后没有运行目录，实跑验证查询和状态 |
| [uv locking and syncing](https://docs.astral.sh/uv/concepts/projects/sync/) | 发布前发现锁漂移就失败；有外部依赖时显式核对声明与清单 | 篡改配置或制品字节会使检查失败 |
| [git-worktree](https://git-scm.com/docs/git-worktree) | 让发布版本和候选分支分别占用工作目录 | 回归检查候选 commit 变化、原工作树内容与 HEAD 保持原值 |
| [MLflow parent/child runs](https://mlflow.org/docs/latest/ml/traditional-ml/tutorials/hyperparameter-tuning/part1-child-runs/) | 在复杂调参任务中用父实验组织候选运行，记录参数与证据 | 工程手册给出蒸馏实验记录字段；此版未接入 MLflow 服务 |
| [SLSA provenance](https://slsa.dev/spec/v1.2/provenance) | 下一版可记录构建输入、来源和出包者，并在客户侧验证 | 现有清单仅提供字节核对；发行者签名与来源核验待实现 |

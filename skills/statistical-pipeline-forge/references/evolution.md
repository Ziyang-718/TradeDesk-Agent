# 从 Skill Forge 继承的改良机制

保留四项：先探测可迁移性；能力契约独立于实现；修改由证据支持；检查点可回滚。不要把原 Forge 的端到端能力或证书直接算成本实现功能。

将候选拆为 invariant（调度/配置/产物通病）和 domain（统计假设/诊断/建模表示）两类。为同一任务冻结输入数据、切分、预算、版本和 seed，比较上一方案与候选。检查接口兼容、科学错误、运行成本、可解释性与图表可用性，不只比较单一 accuracy。

如修改模型族、估计目标、缺失机制或因果表示，生成 architecture decision record：旧表示的失败证据、新表示、适用范围、假设变化、兼容策略、统计风险、回退条件。以训练/验证或独立仿真检验；final test 不参与自动改良循环。元优化本身也可能过拟合，应保留跨任务/跨数据集验证。

经验按任务族/数据生成机制/指标/运行时/预算隔离。可借用经验但需重新验证；旧证据只追加勘误。修改公共包需语义版本、迁移器和两种语言契约回归；不能悄悄修改所有实验历史。

区分 candidate、checkpoint、scientifically-reviewed、production-validated、deployed。自动提交或测试通过均不代替统计审查。未跑的独立 A/B 记录为 not-run；人工视觉质量单独评审。

来源：用户附件 skill-forge-v0.3.zip 的 SKILL.md、references/portability.md、contracts.md、evaluation.md、evolution.md、rsi.md、lineage.md。本特化重新实现轻量 CLI，不复制原 CLI，不声称等价支持其 RSI/certificate/release 命令。

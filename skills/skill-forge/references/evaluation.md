# Anthropic Eval + Superpowers TDD 融合验收

## RED：先看真实失败（Superpowers）

对 code judge，**先编写与自测判定器**（至少一个应通过、一个应失败的 fixture），再开始无 Skill baseline；禁止把“判定器脚本不存在”当成 RED 失败。判定器约定退出码 0=通过、1=断言失败、2 及以上=环境/测试器损坏。

每个 case 写用户原始请求、预期输出、判据、干扰因素与负样本。测试应包括意外情况（缺资料、用户催促跳过检查、混合权限、表面成功但内容有误）。**在写目标 Skill 前**用独立上下文不加载 Skill，完整保存产物。为行为约束类 Skill 记录模型的逃避理由或错误回复，不要用臆测代替。

如果 baseline 没有失败，优先考虑普通 Prompt / 不新增 Skill。如果没有独立子智能体、不能获得对照模型输出，说明 TDD 缺口；不能声称“实测证明有效”。

## GREEN：运行有 Skill 的同题测试（Anthropic）

1. 与 baseline 一样的输入与工具边界；尽量固定模型、参数、外部数据快照及运行顺序。
2. 如支持重复运行，至少多次并记录成功率分布、Token 和运行耗时；若没有真实 API 账单或调用日志，留空，**绝不估算伪数据**。
3. 只对确定性指标写 code evaluator。例如 Markdown 标题结构、JSON Schema、链接是否有效、数据表行数、禁止敏感字段、脚本真实通过。对图文表达效果、论点新颖与可读性使用人工评审。
4. 对触发测试，使用应触发与不应触发的真实输入；缺少宿主触发日志时标为“未验证”，不要将 description 静态检查说成触发成功。

## REFACTOR：问题 → 修补 → 回归（Superpowers）

- 收集失败、绕过理由、代码错误和用户 feedback。
- 修改 Skill 的最少必要规则、示例或工具；不要堆砌假想约束。
- 同样输入重新执行；保留原失败作为回归样例，重复直至候选可用。
- 自动测试需要负样本：故意破坏期望格式，证明判定器确实报红；禁止仅做存在性测试。

## 人工 A/B（无法用代码可靠判断时）

- 同一输入，两个隔离条件：无 Skill/上一版 Skill（baseline）和新 Skill（candidate）。
- 用 `scripts/blind_ab.py` 生成匿名 A/B 输出；映射文件单独私藏，在评分完成前不揭盲。
- 请用户给 1–5 分，说明是否满足输入目标、有无严重错误、改动建议。保留真实用户原话，分数不等于客观真理。
- 分开报告自动化检查和人工评分，主观改进不能覆盖代码回归失败。
- 问用户：“这些测试代表真实任务吗？你希望再试哪些困难场景？现在算 good enough 吗？”

## evals.json 结构

```json
{
  "cases": [
    {"id":"format", "prompt":"生成报告", "expected":"包含摘要和出处", "judge":"code",
     "argv":["python", "scripts/check_report.py", "{artifact_dir}/report.md"]},
    {"id":"tone", "prompt":"为同事讲解", "expected":"通顺易懂", "judge":"human",
     "reason_not_automatable":"语气自然与表达清晰需要审阅"}
  ]
}
```

`argv` 是本机真实执行的命令，执行前必须审查。`{artifact_dir}` 指向用户准备好的 `baseline/<case_id>/` 或 `candidate/<case_id>/`。程序不会自动调用模型：Agent 必须通过可用模型执行机制先生成两组产物。一个 case 可拆成 code 和 human 两个指标，不要把两类判据混在一个真假值里。

## 通过门槛

- 计划里的 baseline 与 candidate 均有实际记录；至少一个 baseline 失败以支持 RED 说法。
- 所有自动化候选 case 必须通过；若主观评审较 baseline 退化，不可无声忽略。
- 用户确实看过实验结果并明确认为 good enough，才能进入发布阶段。
- 没有实测样本，最多称“静态审查或工具链自测完成”，不得称“模型行为改善已验证”。

## 可选多次运行的 Anthropic 风格统计

对有独立运行环境的 case，重复相同条件的测试；使用 `run-tests --export /tmp/trials.jsonl` 追加**真实观测**，或者由运行器按 `{"case":"...","side":"baseline|candidate","passed":true,"duration_seconds":1.2,"tokens":1300}` 逐行写入 JSONL。然后：

```bash
python "$FORGE_DIR/scripts/benchmark.py" --input /tmp/trials.jsonl --min-trials 3
```

会按 case 和条件报告样本量、成功率、成功率差（百分点）、耗时均值与样本标准差（如果有记录）、平均 Token（如果有记录）。这是描述统计，不能自动消除模型采样随机性、输入不一致和小样本偏差。没有实际观测就不填假值。只有 `--export` 记录程序验收耗时；如要比较**整个模型任务耗时**应由真实 Agent runner 另行记录，不能混淆。

0.2 起，run-tests 导出 evaluator_seconds，单独汇总为 mean_evaluator_seconds。duration_seconds 留给实际 Agent 任务。旧版 JSONL 如由 run-tests 导出，请先把 duration_seconds 改名为 evaluator_seconds，并排除判定器异常的记录。

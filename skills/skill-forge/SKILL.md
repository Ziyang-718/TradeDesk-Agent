---
name: skill-forge
description: Use when a user asks to create, turn a repeated workflow into, test, improve, self-evolve, package, or deploy an agent Skill, including when deciding whether a Skill is worthwhile. 支持创建、评测、改进、工业化部署、离线迁移和审核智能体 Skill。
---
# Skill Forge：先判断必要性，再测试驱动创建，用户验收后发布
**核心契约**：不要把每个请求都变成 Skill；不要把成功运行误当有效；不要把自进化承诺误当成已发生的 Git 提交。
> 安装后，以本目录为 `FORGE_DIR`。以下命令中的 `python "$FORGE_DIR/scripts/forge.py"` 代表使用本 Skill 内的脚本。`--root` 是**待创建的目标 Skill** 独立目录，不是 Skill Forge 的目录。

## 工业化交付入口

先确定目标 Skill 的实际业务请求和支持环境。普通提示词和脚本使用 L0/L1 路线。客户现场需要重复部署与迁移时使用 L2 路线。

- 直接体验：`python3 scripts/forge.py example --root /tmp/demo/case-catalog` 生成可独立搬运的离线案例查询 Skill。在生成的目录运行 `python3 skillctl deploy --auto` 和 `python3 skillctl lookup ASCEND-001`。
- 创建目标：完成下方 RED，在 DRAFT 阶段用 `scaffold --root TARGET` 引入示范实现，再替换成实际业务逻辑。逐项声明已实现的 capabilities，记录支持矩阵与实际运行证据。
- 验收：`audit-industrial --root TARGET` 静态核验，随后实跑两次部署、一次业务请求、一次异目录恢复及一次回滚。外部模型或镜像的制品目录用 `--artifacts DIR` 传入。验收、失败判据和评分口径见 [工业交付手册](references/industrial.md)。
- 历史现场经验按 [结构化案例](references/cases/ASCEND-001.json) 记录。发布前检查 [本次审核和剩余缺口](TEST_REPORT.md)。

## 0. 必要性闸门：在写 SKILL.md 之前
1. 提炼用户要反复完成的工作及输入、产出、判据、禁止事项、触发条件与反触发条件。
2. **判断是否值得做 Skill**：跨任务复用？非显然的判断或步骤？需要稳定的执行和知识？相比普通 Prompt、项目规则、SOP、代码脚本有可证明的收益？参见 [references/decision.md](references/decision.md)。
3. **不值得做**：给出具体替代方法、原因和预计差异，停下并问用户“仍要做成 Skill 吗？”在收到明确回复之前不得创建目标 Skill、评测计划、版本或初始化目标仓库。
4. 值得做：说明理由，启动项目。`python "$FORGE_DIR/scripts/forge.py" init --root TARGET`，然后 `assess --root TARGET --decision build --reason '...'`。若不值得做，`assess --decision not-needed` 仅可在用户明确要求留审计记录时运行，通常直接停下即可；明确确认后 `reconfirm --user-quote '用户原话'`。
5. 不要伪造用户回复。工具参数只能记载用户回复，无法认证是谁说的。

## 1. RED：先建立反例，再起草
**来自 Superpowers 的 TDD**：在没有新 Skill 时先运行压力样例，记录实际失败、绕过理由，再针对失败写规则，而非先写长指南。
- 设计 3–5 个真实代表性任务，包括易成功样本、压力样本和**不该触发该 Skill**的负样本；行为约束类样本组合 3 种以上干扰，例如急迫、权限不足、互相冲突的目标。
- 对每个任务明确可判定的预期；**先编写并用正负 fixture 自测代码判定器，再跑 RED 基线**，不能把判定器损坏记为失败。把**代码能严格检查的属性**与**必须人工判断的质量**分别标注。只要一部分可编码，就写对应脚本；不要让代码假装能判断创意/真实性/价值判断。
- `python "$FORGE_DIR/scripts/forge.py" plan --root TARGET --file /path/to/evals.json`；格式见 [assets/evals.example.json](assets/evals.example.json)。
- 在**未加载目标 Skill**的独立上下文中完成 baseline 并记录证据：代码用 `run-tests --side baseline --artifacts BASELINE_DIR`；主观用 `record --side baseline ...`。
- 基线没有失败：重新评估必要性，不能捏造 RED。无法创建独立上下文时，标为限制并请用户参与对照测试，不能称已实现独立 A/B。
- 基线全部就绪且确有失败后 `draft --root TARGET`。参见 [references/evaluation.md](references/evaluation.md)。

## 2. GREEN：最小实现 + 因需编排
- 起草 `TARGET/SKILL.md`，必须有合法 YAML `name` 和 `description`；description 描述**何时触发**而不是复制全套流程。按需加 `references/`、`scripts/`、`assets/`；不能为了凑三文件而加入空目录。
- 入口紧凑、引用按需加载；限定权限、输入输出、禁区、错误处理、可追溯产物。需要严格一致/高风险处理时写确定性代码，允许判断自由时用文本规则。
- **一主多从不是必需**：单 Agent 能完成则不拆；复杂任务需要分工时，独立上下文及文件/状态交接必须由宿主真实支持，不能仅靠 Prompt 声称隔离。
- 涉及多阶段任务时用状态/契约记录合法迁移、失败重试、幂等性、产物有效性（哈希、依赖版本），不能简单假设“文件存在 = 完成”。参见 [references/contracts.md](references/contracts.md)。
- 启动候选验证：`python "$FORGE_DIR/scripts/forge.py" begin-eval --root TARGET`。

## 3. 验收路线：代码优先，主观 A/B + 用户反馈兜底
对每一个可自动化属性，**写真实可运行的验收代码**（而非只写“检查一下”）：schema、路径、安全禁区、数据口径、构建、输出、单测、异常样本、上下游有效性、触发条件的可观测代理指标。把每个命令写入 `evals.json` 的 `argv`，使用 `run-tests --side candidate --artifacts CANDIDATE_DIR`。
人工领域：写作质量、策略选择、信息是否贴题、视觉表现、主观可用性，采用同题 **A/B**（无 Skill 或上一个发布版 vs 候选版），尽量盲测，邀请用户逐项评分并留下原话；代码不能代替用户判断。可以调用 `python "$FORGE_DIR/scripts/blind_ab.py"` 制作匿名对照。记录 `record --side candidate ...`。
- `review --root TARGET` 汇总每个样例的通过率、退化、人工分数变化、代码测试失败。不要宣布“有效”而隐藏负样本；若运行环境没有多 agent/模型调用能力，直说只做了静态/代码检查，邀请用户跑真实 A/B。
- **主动邀请用户参与实验验收**：展示 A/B 产物、对应指标、失误与尚未验证之处，问“你觉得已达到 good enough，还是希望再改？”
- 候选文件改变或旧状态缺少内容指纹时，执行 `recheck --root TARGET`，再 begin-eval 和重跑。
- 用户要改：`feedback --decision improve --user-quote '...'`，进入 REFACTOR，修复失败和绕过路径，回归所有样例。
- 用户明确说 **good enough** 且自动化测试无失败/退化：`feedback --decision good-enough --user-quote '...'`。未得到用户明确认可，**禁止给目标 Skill 打发布 tag**。

## 4. RELEASE：用户批准后才版本化
- `python "$FORGE_DIR/scripts/forge.py" preflight --root TARGET`，确认 Git、可写权限、作者信息、仓库位置与风险。
- 用户批准后才能 `release --root TARGET --version v0.1.0 --init-git`；此命令显式暂存白名单目录、提交并打 annotated tag。已有 Git 仓库可省略 `--init-git`。不推送远端，不触碰用户其他仓库。
- 交付安装说明、依赖、测试报告、已知局限、版本与回滚命令；永远不要打包 `.env`、客户数据、密钥和原始试验私有数据。

## 5. SELF-EVOLUTION：主动 commit，不要仅凭文字承诺
每次曾经发布过的 Skill 通过自进化修改自身（包括反馈后的修订），**必须调用统一修改入口**，而不是直接编辑：
```bash
python "$FORGE_DIR/scripts/forge.py" experiment --root TARGET --dest /tmp/candidate/目标原目录名
python "$FORGE_DIR/scripts/forge.py" evolve --root /tmp/candidate/目标原目录名 \
  --message "fix trigger false-positive" \
  --check "python -m unittest discover -s tests" \
  -- python scripts/make_change.py
```
该入口执行修改命令 → 运行约定回归测试 → 检查文件白名单 → `git add` 明确路径 → `git commit`；若不能运行自动验收，可显式指定 `--manual-review-required`：**提交标记为待人工评审的检查点，不是新发布版本**。候选工作树从已发布提交创建。每次改动后重新 A/B → 用户反馈 → 另一个版本号 `release`。
**必须事先做环境预检**：如果 Git 不可用、没有提交者身份、仓库不可写、工作区不干净、宿主不允许执行脚本，告知用户无法保证自动 commit 并停止声称具备自进化持久化。即使预检全部通过，**纯 SKILL.md 契约也无法强迫拥有直接写权限的 Agent 通过入口**。除非宿主外部强制只通过该入口修改，告知用户“只保证通过 wrapper 的修改自动 commit；其他修改路径无法保证”。详见 [references/evolution.md](references/evolution.md)。

## 错误边界与暂停条件
- 否决建 Skill → 询问并暂停；无 RED 实证 → 不可声称 TDD 完成；无法自动测的事项 → 人工 A/B；用户未认可 → 不得 release/tag；自进化 Git 失败 → 明确报错、保留待人工处理修改，不伪称提交成功。
- 即使本 Skill 的 CLI 输出 PASS，也不能替代真实模型执行、评测器独立性、用户授权；不能自动获取未提供的模型 API/权限。
- 需要完整命令、评分量表、安全界限时阅读对应 references；不要凭摘要跳过。

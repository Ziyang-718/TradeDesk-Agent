# Skill Forge（草案，等待实际 Agent 验收）

用途：这是一个**创建/评测/演化其他 Skill 的 Skill**。只依赖 Python 3.9+ 标准库；自动版本化另需 Git。本工具不提供模型 API，也不假装 CLI 能替代真正的 Agent 实验。

## 0.2.0 候选版

快速试用：在工厂目录运行 `python3 scripts/forge.py example --root /tmp/demo/case-catalog`，进入生成的目录，依次运行 `python3 skillctl deploy --auto`、`python3 skillctl lookup ASCEND-001`。完整的双目录演练和昇腾适配指引见 [工业交付手册](references/industrial.md)，修复和实测证据见 [审核报告](TEST_REPORT.md)。

## 安装

解压后，把 `skill-forge/` 文件夹放入目标智能体支持的 Skill 目录（以宿主文档为准）。例如支持 Agent Skills 规范的客户端可使用 `~/.agents/skills/skill-forge/`，部分 Claude Code 安装使用 `~/.claude/skills/skill-forge/`。不能保证所有平台都自动扫描这些目录；可直接把 `SKILL.md` 交给智能体阅读并调用脚本。

不要把本包里未打包的用户数据移入 Skills 目录。用户实际制作的**目标 Skill**应在独立工作目录中。SKILL.md 中 `FORGE_DIR` 为本 Skill 目录，由 Agent 在当前系统解析，不是需设置的全局环境变量。

## 快速使用

假设 Skill Forge 目录是 `/path/to/skill-forge`，目标目录是 `/work/my-skill`：

```bash
python /path/to/skill-forge/scripts/forge.py init --root /work/my-skill
python /path/to/skill-forge/scripts/forge.py assess --root /work/my-skill --decision build --reason "跨项目重复流程，已出现多次失败"
python /path/to/skill-forge/scripts/forge.py plan --root /work/my-skill --file /path/to/my-plan.json
# 先写好目标项目内的 code evaluator，并用通过/失败两类 fixture 自测其有效性
# 准备 /work/baseline/<case-id>/ 里真实的无 Skill 模型产物
python /path/to/skill-forge/scripts/forge.py run-tests --root /work/my-skill --side baseline --artifacts /work/baseline
# 人工 cases 用 record --side baseline ...
python /path/to/skill-forge/scripts/forge.py draft --root /work/my-skill
# 此时才写 /work/my-skill/SKILL.md 和可自动化判断器
python /path/to/skill-forge/scripts/forge.py begin-eval --root /work/my-skill
# 准备 /work/candidate/<case-id>/ 里带 Skill 的模型产物
python /path/to/skill-forge/scripts/forge.py run-tests --root /work/my-skill --side candidate --artifacts /work/candidate
# 人工 cases 用 record --side candidate ...
python /path/to/skill-forge/scripts/forge.py review --root /work/my-skill
# 出示报告，邀请用户反馈。用户觉得不够好 => feedback --decision improve
# 用户明确认为已 good enough：
python /path/to/skill-forge/scripts/forge.py feedback --root /work/my-skill --decision good-enough --user-quote "可以了，满足要求"
python /path/to/skill-forge/scripts/forge.py preflight --root /work/my-skill
python /path/to/skill-forge/scripts/forge.py release --root /work/my-skill --version v0.1.0 --init-git
```

详细 CLI 用 `python scripts/forge.py <子命令> --help`，选项包括 `record`, `evolve`, `status`, `reconfirm`。

**用户不同意先做 Skill**：不要初始化目录；先说明 Prompt、SOP、代码脚本等替代方案并重新询问。需要留下审计记录时，`assess --decision not-needed` 会使流程停在 `WAIT_RECONFIRM`，明确确认后才允许 `reconfirm`。

## 自动与人工评测

`assets/evals.example.json` 是**示例评测计划**，不是通用质量测试器。里面的 `scripts/check_report.py` 指的是**目标 Skill 项目里的脚本**，需要 Agent 根据任务实际编写。Agent 必须先判别哪部分有客观判定标准，再写对应真实验证器；不可自动化的部分通过 A/B 输出给用户评分。

使用 `scripts/blind_ab.py` 可将两组案例生成匿名 A/B 对照；映射文件必须独立保管，用户评分后再揭盲。验收脚本只能判断预先定义的属性，并不证明模型真的正确使用 Skill 或用户已经满意。

## 自进化的诚实边界

`forge.py preflight` 检查 Git 身份、仓库及执行条件。`forge.py evolve` 是**确定性修改-检查-自动提交**入口；它可以保证通过该入口的成功修改留下 Git SHA，但如果目标智能体还具有任意文件写入能力，就可能绕过入口，提示词契约和 Git hooks 均不足以强制所有自我修改 commit。这种情况下工具必然警告用户，不能声称强保证。

**发布版**必须等用户确认；`evolve` 产生的 commit 只是待评审检查点，修改后重新进行 A/B 和反馈，才能打下一个版本 tag。

## 此交付包的实际验收状态

这是 Skill Forge 的可运行**候选草案**。作者可对代码运行单元/集成测试，但没有在你的实际智能体宿主里跑过独立无 Skill / 有 Skill 的模型实验，也没有获得你对结果的 good enough 确认。因此**尚未创建发布 Git tag**，也不宣称真实触发机制已验证。

## 参考资料

见 `references/sources.md`，含 Anthropic、Superpowers、OpenAI、Agent Skills 的具体链接。

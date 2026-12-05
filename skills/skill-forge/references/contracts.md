# 工作流状态契约与产物有效性

## 有穷状态机（由 scripts/forge.py 执行闸门）

INTAKE → (值得) RED；INTAKE → (不值得) WAIT_RECONFIRM → (用户明确回复) RED。

RED = 已设计压力样例，先跑没有 Skill 的 baseline；只有存在真实失败才可进入 DRAFT。

DRAFT = 写最小实现并针对失败修改。DRAFT → EVAL (`begin-eval`)。

EVAL = 收集候选执行结果，同时要求 baseline 与候选样例完整对应。EVAL → AWAIT_FEEDBACK (`review`)。

AWAIT_FEEDBACK → DRAFT（用户要求修改）或 APPROVED（用户明确 good enough，且无失败/退化）。

APPROVED → RELEASED (`release` 成功：提交 + 版本 tag)。

RELEASED → experiment（独立候选工作树）→ EVAL（`evolve` 自动 Git 提交检查点，重新收集 A/B 与用户认可）。

**禁止跳步**：没有明确用户认可，不能发布。没有实际 Git SHA，不能说成功 commit。自动提交检查点不等于用户验收发布。

## 产物契约建议

每个步骤尽可能保存：`stage_id`、`input_sha256`、`producer_version`、`dependency_hashes`、`output_paths`、`output_sha256`、`validator_result`、`timestamp`、`retry_count`、`status`。

开始下一阶段前重新检查依赖版本和输出哈希；上游变化应让下游缓存失效。生成脚本应使用原子写入、幂等键、唯一运行 ID，失败记录为失败，不用存在性冒充成功。

简化团队阶段交接可使用：`STATUS / FILES / DID / LEFT`，但这些是**汇报字段**不是执行隔离机制。复杂流水线需宿主可验证的 fork/独立权限和真正的状态后端。

## 自进化契约（可检验范围）

前置条件：至少已有一次 RELEASED 版本（后续 DRAFT/EVAL 修订亦适用）、Git 可用、用户配置可提交、独立仓库且工作区干净、编辑命令通过 wrapper、可执行审核代码或用户明确接受人工评审。

不变量：一个成功的 wrapper 修改必须返回实际 Git commit SHA；未提交时脚本必须给出失败/警告；不能误写“已版本化”。

外部假设：宿主必须**禁止绕过 wrapper 的写入**才能实现“任何自进化都必定 commit”。本包不能自行证明或施加这个权限约束。Preflight 永远明确报告此能力缺口，不会制造虚假的强保证。

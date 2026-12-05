---
name: statistical-pipeline-forge
description: 设计、建立、改进统计学建模 Pipeline 与生产化框架，管理多个具有独立 Git、.env、Python/R 依赖和数据来源的实验，支持有记录的数据清理、训练专用预处理、预测时点审计、标签沿袭、统计推断与受众解释。用于可复现研究、多实验编排、统计验证、可迁移框架、可视化诊断、模型交付与证据驱动架构改良；不用于仅解释统计概念或单次计算。
---
# Statistical Pipeline Forge

基于用户提供的 Skill Forge v0.3 的 portability-first、capability contract、evidence 与 lineage 思路，建立统计工作流特化版本。将工作空间管理、科学决策和可替换执行后端分离；不依赖原 Skill Forge 已安装。不要把通用 skill-forge 改写成统计框架或把各实验塞进 skill 自身目录。

## 默认工作方式
1. 盘点已有实验与基础设施；编辑前确认目标 experiment_id、根路径、数据权限与当前配置。优先复用已有 Git、依赖管理、调度与报告体系，不自动迁移历史数据。
2. 区分预测、解释、因果、描述、实验设计与仿真。建立 analysis-plan：问题、估计目标、观测/分配单位、时间范围、假设、切分、指标、缺失值、偏倚、功效或精度、决策阈值。未明确者作可见假设，不能用高预测精度代替因果识别。
3. 先设计契约与 DAG，再选框架；多阶段/非回归/混合语言需求先读 [system-architecture.md](references/system-architecture.md) 与 [pipeline-protocol.md](references/pipeline-protocol.md)，选择旧回归适配器或新声明式pipeline，不把所有任务硬塞进回归指标；阅读 [architecture.md](references/architecture.md) 与 [statistics.md](references/statistics.md)；有清理需求读 [cleaning.md](references/cleaning.md)，解释/推断任务读 [inference.md](references/inference.md)，交付前读 [review.md](references/review.md)。默认选最小可维护层级，避免同时引入全部工具。
4. 用 `scripts/statforge.py init --workspace WORK --id ID --engine python|r` 创建独立实验；先运行 `doctor`，再连接真实数据。模板只含明确标记的合成数据；禁止在真实数据不可用时静默替换。真实CSV/TSV回归可用 `bind` 后复用同一 `run`，阅读 [batch-adapter.md](references/batch-adapter.md)，不能声称它支持全部模型族。
5. 为每个任务明确输入 schema、数据版本、输出、验收与资源预算；通过适配器实现纯函数核心和 I/O 边界。Python/R 交换标准化数据、指标与图表，不跨运行时共享进程状态。
6. 先建立失败用例再实施：数据泄漏、跨实验环境污染、路径迁移、数据变化导致旧产物失效、R 不可用、诊断异常。基线未执行就标记未执行；不能虚构 RED、A/B 或收益。
7. 运行并检验结果；每次形成 manifest、数据/代码哈希、版本、诊断、效应与不确定性、图表和失败记录。每个主要结论提供“通俗问题—正式估计目标—额外约束—证据—结论边界”解释卡，明确降维或清理改变了什么。任何结论均链接到 run_id，生成带单位、分母与不确定性说明的可视化。
8. 使用 [production.md](references/production.md) 完成生产准入；demo 成功只标记 demo。区分通过软件测试、统计方案获支持、生产环境实测和部署完成。
9. 用 [evolution.md](references/evolution.md) 改良接口与表示；保留旧契约迁移器和可比较证据。架构改进不能反复窥视最终测试集。

## 多实验边界
- 工作空间仅存注册表与跨实验摘要；一个实验一个根目录、Git、`.env`、数据来源 manifest、锁文件、运行历史。禁止共享可写工作目录或环境变量字典。
- 原始数据只读；来源记录 URI 的脱敏标识、版本、查询/快照、许可证和提取时间。路径相对于实验根；远程连接的秘密只在运行时引用。
- 每次子进程使用独立 cwd 与显式环境 allowlist；禁止 `source .env`、`shell=True`、全局 `os.environ.update()` 与猜测用户凭据。`.env` 不提供强安全隔离；互不信任的代码须使用宿主沙箱/OS 账号/容器。
- `init` 创建空 `.env` 与 `.env.example`、独立 Git，不下载数据、不装包、不连接远端。`run` 只执行用户可信任的本地 pipeline，不是任意代码沙箱。
- 依赖共享限只读缓存及有版本的公共包；实验数据、日志、临时输出、模型文件不可隐式共享。跨实验比较必须检查任务、数据快照、切分、指标定义和单位。

## 脚本使用
使用当前 Python 调用本 skill 内 `scripts/statforge.py`。Python 是总控工具，R 模型实际在独立 Rscript 子进程执行。

```text
python scripts/statforge.py init --workspace /work/studies --id demand --engine python
python scripts/statforge.py init --workspace /work/studies --id trial --engine r
python scripts/statforge.py doctor --workspace /work/studies --id trial
python scripts/statforge.py run --workspace /work/studies --id demand
python scripts/statforge.py dashboard --workspace /work/studies
```

`run` 支持 `--python PATH` / `--rscript PATH` 与 `--timeout SECONDS`。Python 默认优先实验 `.venv`，否则使用当前解释器（研究/demo便捷模式，非隔离环境）；生产须明确锁定环境。R 缺失时报 blocker，不能改用 Python 冒充。`doctor` 不安装依赖；明确区分模板、缺锁文件、运行时可用性。`.env` 仅接受键值字面量，不展开 shell、变量或多行文本。

## 交付契约
- 给出架构理由、分析计划、可运行入口、环境恢复命令、数据来源、DAG、诊断报告、测试与局限、生产准入结果和回滚步骤。
- 默认每个实验都有可导出的静态 HTML 概览、机器可读 CSV/JSON；复杂诊断用 Python matplotlib/plotly 或 R ggplot2，Quarto 整合报告。阅读 [visualization.md](references/visualization.md)。
- 初始模板为合成OLS；新增research模式支持受信任Python/R回归适配器的统一运行与输出校验、CSV/TSV画像/显式清理及训练专用中位数/标准化。它不自动选择科学模型、不认证推断；没有实现通用调度器、缓存恢复、线上服务、自动因果识别或自动部署。
- 阅读 [runtime.md](references/runtime.md) 选择 uv/renv/targets 等后端。只在需要时查询官方当前文档，不硬编码机器路径和包的“最新”版本。

## 当前验证范围
阅读 [validation.md](references/validation.md) 获取已跑的回归与未验证范围。扩展后运行 `python -m unittest discover -s tests -v`；在有 R 的环境补跑双语言一致性测试。生产 stage JSON Schema 模板位于 `assets/stage-contract.schema.json`，轻量demo/research runner 未接入该完整生产契约。

## 融合模块与新入口（0.4.0）
阅读 [upstream-integration.md](references/upstream-integration.md) 查看已下载审阅的8个上游模块、采纳的7个模块、许可、不可变来源和取舍。仅需方法细节时按需打开 `assets/upstream` 原文快照，不整包加载，不执行上游安装/联网/上传或营销指令，不继承其自报版本和测试结果。

```text
python scripts/data_quality.py profile --input data/raw/input.csv --output reports/profile.json
python scripts/data_quality.py clean --input data/raw/input.csv --recipe config/cleaning.json --output data/derived/clean.csv --ledger reports/cleaning-ledger.json
python scripts/data_quality.py fit-preprocess --input data/derived/clean.csv --splits config/split.csv --features x1 x2 --target y --output config/preprocess-state.json
python scripts/data_quality.py transform --input data/derived/clean.csv --state config/preprocess-state.json --output data/derived/transformed.csv
python scripts/statforge.py bind --workspace WORK --id ID --data data/raw/input.csv --entrypoint src/analysis.py
python scripts/statforge.py run --workspace WORK --id ID
```

清理配方每步写reason，原始数据不可覆盖；异常值标记不等于删除，默认不去重、不猜类型、不全表填补。先按独立单位/时间分割，CV每折重新学习预处理。单次填补不支持推断不确定性传播。未知缺失代码、量纲和观测单位先登记未知；不足以决定科学操作时只暂停依赖该信息的部分，继续独立质检。

## 代码质量加固（0.5.0）
修改执行工具时先读 [code-quality.md](references/code-quality.md)，以失败输入验证契约，不能用已有测试数量代替覆盖分析。新增输出禁止并发覆盖；清理配方拒绝未知键；预处理状态必须完整校验，防止重复变换；下游采用派生表前验证清理ledger及hash。既有0.4.0合法CLI/状态保持可用，含拼写错误、重复特征或bool参数的旧状态现在明确拒绝。真实运行的快照、输出与失败追踪以当前batch-adapter.md和validation.md为准。

## 架构适配（0.6.0）
单阶段旧回归使用bind/run；多阶段与不同任务族使用plan/run-pipeline。新编排核不选择模型，不要求残差或系数文件；阶段通过命名输入、显式needs、JSON参数和版本化产物契约衔接。不同估计目标/数据快照/切分/单位的实验不得因共用engine而直接排名。

先评估任务规模、独立单位、数据量、依赖环境、失败影响及迁移约束，再决定粒度。不要把每个小函数拆为stage；只在需要独立环境、可验收产物、昂贵重算或责任边界时拆。并行/缓存/重试/恢复仅在明确需求和验证后新增；当前实现是本地顺序DAG，不宣称分布式或跨OS全面支持。环境不兼容时拆独立实验，避免自动升级整个工作空间。

## 时点安全与预测验收（0.7.0）
先读 [prediction-safety.md](references/prediction-safety.md)。区分 `spatial_interpolation`、`nowcast`、`forecast`、`spatiotemporal_forecast`；不得用空间留出成绩代替未来预测。真实预测实验必须使用 `config/pipeline.json` 的 `study` 协议：声明预测时点、目标时域、分组/时间切分、特征发布与修订时间；按历史可得版本审计。无法取得历史发布/修订版本时，只做回顾分析并明确限制，不把最新修订快照认证为历史回测。

- 使用 `init --prediction-example` 获取明确合成的、可运行的分阶段预测范例；Python-only演示，不替代真实模型或R实现。
- 用 `scripts/study_guard.py` 审计预测元数据。`run-pipeline` 接入 `study` 时自动执行协议与时间审计；未通过则不执行拟合。未来预测要求滚动时间/时空切分，训练和调参标签在最终预测前已到达，训练标签不能穿越调参预测时点。
- 为source/product声明 `public/development/final-labels/mixed-labels`，为stage声明 `prepare/split/fit/select/evaluate/report`。拟合与选择不得接收最终/混合标签；评估产物保持最终标签沿袭。只允许split阶段显式分离混合标签。先分离文件/入口，再拟合、选择、冻结、评估；禁止在同一模型搜索阶段打开最终标签。
- 每个预测样本/特征记录 `feature_time/available_at/vintage_at`；以真实可得时间而非仅事件日期判定。已知未来日历等变量可声明known_ahead；未来观测与标签不能冒充known_ahead。全期样本纳入规则、目标清理、监督式特征与历史修订同样可能前视，必须另外审查。
- 旧版无study实验仍可执行，但只标记 `scientific_status=not_evaluated`。`protocol_checks_passed`只表示声明及元数据检查通过，不表示统计有效、真实发布时间已认证、泄露已完全排除或生产获准。非预测任务继续使用各自统计方案，不套用预测协议。
- 失败时检查阶段外的私有有界日志（默认每流1MiB、权限0600）；不得把原始日志自动嵌入共享报告或归档。使用 `scripts/run_evidence.py RUN_DIR` 重验DAG运行证据。禁止通过手改manifest把失败改成成功；修复后新建run。
- 为具体项目执行未来数据追加、最终标签扰动、输入重排等不变性测试；只检查协议声明不能替代对特征构建代码的测试。读 [validation.md](references/validation.md) 了解本轮已测与未测边界。

## 旧入口与大文件补强（0.7.1）
读 [operator-feedback.md](references/operator-feedback.md)。在旧bind/run与DAG报告顶部显示方案声明、估计目标、单位、切分轴和实际时间范围；未填方案不阻断旧实验，但必须显著显示未声明，不能把执行成功当作预测验证。doctor显示推荐入口；用 `doctor --smoke` 验证实际子进程临时文件/缓存可写。

对大CSV先用 `data_quality.py profile-stream` 完整流式画像，数值列显式声明；旧清理/预处理上限不自动取消，不因工具上限改变科学粒度。旧bind支持显式 `--streaming`、`--aux`/`--aux-metadata` 和 `--splits`/`--split-axis`/`--time-column`，确保辅助数据与切分也被登记。时间范围重叠是否违规取决于任务，不能把合法同期空间插值一律称为泄露。

非零退出保持failed，产物正确只作独立诊断。修复后新建run，或用 `replay --run-id` 基于归档数据/代码生成新运行；环境未完整重建必须明确标注，不自动公开日志。init生成的4个安全契约测试只是可执行骨架，仍需接入项目真实代码。机器交换数值用全精度，展示舍入留在报告层。

## 任务与验证语义（0.8.0）

读 [validation-semantics.md](references/validation-semantics.md)。分类、重采样推断和无监督任务走plan/run-pipeline；声明`scientific-v1` JSON产物，参照`assets/scientific-result.json`，无需伪造回归产物。此契约检查任务/估计目标声明、实际拟合特征角色、指标范围与方向、基线、聚合、独立单位、选择范围和不确定性说明；不自动验证声明真实性或区间覆盖率。预测仍需study时点协议。根报告与manifest展示声明及flags，执行成功、元数据检查和科学有效性继续分开。

负结果合法：未超过基线只能标记和解释，不能自动拒绝为坏科学。高相关不能自动判泄露；不同测试人群不能直接归因成绩差异。项目测试必须检查真实折内预处理/特征选择、最终标签扰动、未来数据追加；AUC/AP聚合、稀有事件阈值、配对bootstrap、覆盖率仿真和高维负对照各按任务设计。当前重采样/无监督契约只校验声明，不冒称完整科学协议。

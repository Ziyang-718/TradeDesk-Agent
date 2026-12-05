# 架构与契约

## 控制层和执行层
工作空间 registry.json → 实验 experiment.json → 契约化 stages → 语言适配器 → 不可变 runs → 可视化和准入。
工作空间注册表仅包含 id 与相对根路径；不要把各实验作为一个 uv workspace 的成员来强制共用锁文件。默认每实验一个仓库；确需 monorepo 时用显式 profile，说明隔离差异。

采用 ports/adapters：领域核心只接收表/数组/模型参数，数据读取、密钥、日志、对象存储、追踪和 UI 各自置于适配器。公共算法抽成有版本 Python package / R package；复用包而不是复制 notebook。

## 建议完整 DAG
source snapshot → schema/quality → split assignment → training-only preprocessing → fit/tune → held-out evaluate → diagnostics/sensitivity → report → package → shadow/canary → monitor。
EDA 与质量检查可访问原始数据，但模型选择不得使用留出结果；监督式预处理在每个 CV fold 内拟合。数据关系与随访时间优先于随机切分。

## 生产阶段接口
输入：schema_version、experiment_id、run_id、stage_id、父 artifact hashes、输入 URI+checksum、参数、随机种子、runtime/lock digest、资源限制。
输出：状态、artifact URI+checksum+media type、统计量定义、单位、样本量、警告、开始结束时间和错误分类。
状态 pending/running/succeeded/failed/blocked/cancelled；训练成功不自动晋升 validated 或 deployed。
幂等键覆盖代码、依赖、输入数据、参数与上游 hashes；缺失哈希时不复用缓存。stage 失败只重试瞬态 I/O，统计失效和 schema 错误不得无脑重试。

## 路径与持久化
数据 data/raw（只读）、data/derived；src/python、src/r；contracts、config；runs/<uuid>；reports；tests。
run 先写 running manifest，成功/失败均落盘，写临时 JSON 再原子替换。并发创建使用唯一目录；注册表修改需要互斥（示例 CLI 拒绝并发写锁，不自动删除陈旧锁）。完整调度应使用支持事务/租约的存储。
数据锁、代码锁和依赖锁必须区分；Git 不负责大数据版本控制。跨机器迁移：搬运仓库和 registry，相对路径不变；数据 URI 通过配置映射重新挂载，重新核验 checksum。

## 可插拔升级
小实验：显式 CLI + 文件契约；R 主导：targets；复杂异构 DAG：选择一个符合团队运维能力的调度器；已有追踪平台优先复用。批处理优先于不必要的 API 服务；API 推理核心与离线训练复用同一变换包。不要为简单 GLM 引入整个微服务体系。

生产契约模板位于 `assets/stage-contract.schema.json`；需在选择的调度后端接入 JSON Schema 校验（包括 format checker）和跨字段状态检查，例如 succeeded 必须有有效 outputs 与 ended_at。这个模板不等于已接入 runner：轻量 demo manifest 采用独立的 schema_version=1 和内置校验，勿把两种 schema 混用。


## 0.4.0兼容补充
原schema_version=1 demo仍有效；新增mode=research及显式bind，只覆盖regression-v1产物，见batch-adapter.md。新增数据质量工具独立于Python/R模型后端，以CSV/JSON交换；非生产stage schema实现。新建analysis-plan扩展清理、估计目标变化和解释卡字段，旧计划保留未记录状态，不能补写成事前指定。


## 0.6.0实际实现入口
多任务族与多阶段系统设计见system-architecture.md，机器可执行格式与演示见pipeline-protocol.md。旧regression runner保留，新pipeline_engine与pipeline_contracts不导入旧CLI或模型库。原stage-contract.schema.json仍是生产契约模板，不等于本地pipeline.json v1；禁止把两者的能力混称。

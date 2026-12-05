# 工程交付手册

## 选择目标和入口

工厂本身使用 `scripts/forge.py`。目标的 `skillctl` 负责业务资源。现成模板的业务是离线案例查询；替换业务时同时更换运行逻辑、锁、权限、输入输出契约和验收样例。公开规范约束技能发现和加载，本工厂自定义 manifest、lock、生命周期和成熟度分级。

| 使用场景 | 实际入口 | 验收 |
|---|---|---|
| 了解离线部署 | `forge.py example --root /tmp/demo/case-catalog`（新目录） | 用下文查询和迁移复现 |
| 新建交付型 Skill | 原流程达到 DRAFT，再 `forge.py scaffold --root TARGET` | 模板与既有目标文件重名时报错，保留原文件 |
| 审核交付包 | `forge.py audit-industrial --root TARGET [--artifacts DIR]` | 核对身份、版本、入口、配置模板、迁移 schema、文件摘要及已声明外部制品 |
| 验收后内容变化 | `forge.py recheck --root TARGET`，再 begin-eval、复跑候选、review、feedback | 基线保留，候选记录清空；新内容需要新证据 |
| 已发布目标继续实验 | `forge.py experiment --root TARGET --dest /tmp/iteration/目标原目录名` | evolve 指向新工作树；主目录继续运行原版本 |

### 一次完整的离线演练

在解压出的 skill-forge 目录内执行，使用 Linux、Python 3.9+ 和一个新的临时目录。这里用 Python 调用入口以兼容会丢失可执行位的解压工具。

```bash
set -eu
demo=$(mktemp -d)
src="$demo/source/case-catalog"
dst="$demo/target/case-catalog"
python3 scripts/forge.py example --root "$src"
python3 scripts/forge.py audit-industrial --root "$src"
# 在首次部署前复制干净发行包，模拟目标端收到相同版本。
mkdir -p "$demo/target"
cp -a "$src" "$dst"
python3 "$src/skillctl" discover
python3 "$src/skillctl" doctor
python3 "$src/skillctl" deploy --auto --dry-run
python3 "$src/skillctl" deploy --auto
python3 "$src/skillctl" deploy --auto
python3 "$src/skillctl" lookup ASCEND-001
python3 "$src/skillctl" export --output "$demo/transfer.json"
python3 "$dst/skillctl" import "$demo/transfer.json"
python3 "$dst/skillctl" validate
python3 "$dst/skillctl" deploy --profile brief
python3 "$dst/skillctl" lookup ASCEND-001
python3 "$dst/skillctl" rollback
python3 "$dst/skillctl" lookup ASCEND-001
```

第二次部署应返回 changed=false。brief 查询只含 id、status；回滚后恢复 summary 且 revision 等于首次部署。跨机需把相同发行包、transfer.json 和已声明的外部制品送往目标端。迁移摘要覆盖部署数据，可识别误配或损坏；发行者身份认证应另用受信发布渠道或签名。首次部署没有回滚点。运行状态损坏时命令报错，从干净目录用发行包及此前导出的迁移文件恢复。

### 目标设计决策

| 等级 | 适合交付什么 | 升级需要的证据 |
|---|---|---|
| L0 | 提示词、人工操作 | 真实触发与反触发样例 |
| L1 | 重复执行的工具 | 代码验证器，成功、异常输入各一例 |
| L2 | 可独立安装的能力 | 干净环境部署、业务请求、重跑无副作用、导出导入、恢复原版本 |
| L3 | 多环境适配与修复 | 每个已支持组合的实机验收；故障注入、修复后业务检查 |
| L4 | 能提出并评估候选的能力 | 预算约束、隔离试验、未见任务、可追溯晋级和回退 |

通用接口可以按需增加 configure、repair、cleanup。示例将 configure 合入 deploy；只支持 Linux/CPU，discover 的命令可见性只用于资产盘点。发布时只声明已实现的动作。运行日志、状态、密钥、模型与评测原件存于发布目录之外或受排除的运行目录，Git 忽略规则与发布白名单需联合验证。模板的 .env 只接受 CASE_PROFILE，全程按键值解析。

### 离线交付与昇腾适配

manifest.yaml 使用 JSON 对象语法（YAML 1.2 子集），工厂审计器只读取这个子集。可在 manifest 的 dependencies 中登记 `{"name":"model-a","kind":"model"}`，在 skill.lock 的 dependencies 中登记相同名称，以及 version、file、sha256。摘要填写实际制品文件的 SHA-256；校验容器导出的 tar 时，其文件摘要与 OCI manifest digest 分开记录。无依赖时使用两个空数组。内置校验器处理 model、image、wheel、skill、other 五类文件，可流式校验大型文件。它核验已列制品的字节；依赖闭包由项目包管理器生成。模型分片需全部列出并纳入清单。适配器也应在目标主机启动前重验。

| 环境字段 | 采集和验证方法 | 失败处理 |
|---|---|---|
| CPU、设备型号、设备可见性 | 记录 arch、设备枚举、目标进程所见设备和显存 | 明确返回 unsupported 或 unknown；CPU 回退须在业务契约约定 |
| 昇腾软件栈 | 记录驱动、固件、CANN、框架与插件版本、镜像 digest、通信拓扑；对照对应发行版的兼容矩阵 | 保留缺失字段；禁止自动升级宿主驱动 |
| 真正可用 | 用固定小请求验输出、模型标识和错误码；规定并发与输入/输出长度后记录 TTFT、生成速率 | 探测成功只表示设备或命令可见 |
| LoRA 热切换 | 对 base、adapter A、adapter B 各发独立请求，验证 adapter 路由、业务标签、卸载后错误和 base 可用 | 切换失败时还原原 adapter 注册并复测；先快照，再开流量 |
| 迁移与密钥 | 公共配置白名单、离线制品摘要、机器本地注入凭据 | 遇到版本或模型指纹不匹配停止导入，保留目标原状态 |

### 经验、实验与发布

使用 `references/cases/ASCEND-001.json` 作为经验卡。分别记录事实、原因、修复和验证。observed 对应观测，hypothesis 对应待验原因。verified 需要可重放证据；reproduced 需要标识不同环境；失效时保留记录并标 deprecated。成功升级一个组件不构成根因证明。

蒸馏调参时，先按来源、近重复簇或会话分组，再划分训练、开发验证和封存测试集。每个候选关联父实验、基线发行版、数据摘要、随机种子、Rank、学习率、步数、设备时和运行日志。每轮用开发集选择候选；冻结候选后由独立评估方跑封存集。一次阴性结论也进入实验记录。达到预设设备时或最大试验数就停。Git worktree 隔离工作文件；GPU、网络和凭据的隔离由执行环境配置。

工业化评分用 `python3 scripts/scorecard.py observations.json`。metrics 的键为 deploy、compatibility、correctness、recovery、replay、efficiency、maintainability。每项填 passed、total 和 evidence 引用。例如 replay 的 total 是规定的重试/中断场景数；compatibility 的 total 是事前声明的目标组合数；efficiency 的单次成功必须满足预定时延与设备时预算。分数按用户提供的 25/20/20/10/10/10/5 权重计算。gates 需要 security、integrity、critical_regression 三项，每项填布尔 passed 和 evidence。观察缺失，输出 incomplete；硬门槛失败，输出 blocked。退出码依次为 0（已评分）、1（未完成或阻断）、2（输入错误）。评分器汇总传入数据，证据真实性由审核者核验。

# 可执行的多pipeline协议

## 快速演示（明确合成数据）
```text
python scripts/statforge.py init --workspace WORK --id descriptive --pipeline-example
python scripts/statforge.py plan --workspace WORK --id descriptive
python scripts/statforge.py run-pipeline --workspace WORK --id descriptive
python scripts/statforge.py dashboard --workspace WORK
```
新增模板只有显式--pipeline-example才创建。默认init、bind、run及旧实验保持行为；不自动迁移。模板的profile→summarize→render给出描述统计，不输出伪造回归残差或系数。通用DAG无需bind，只需独立pipeline配置及来源哈希；bind仍只服务旧回归适配器。

## 定义示例
```json
{
  "schema_version": 1,
  "id": "study",
  "max_seconds": 600,
  "sources": {"cohort": {"path": "data/raw/cohort.csv", "sha256": "REPLACE_WITH_ACTUAL_64_HEX_SHA256"}},
  "stages": [
    {"id": "prepare", "engine": "python", "entrypoint": "src/prepare.py",
     "inputs": {"raw": {"source": "cohort"}},
     "params": {"seed": 2026},
     "products": {"clean": {"path": "clean.csv", "contract": {"type": "table-v1", "required_columns": ["x", "y"], "min_rows": 2}}}},
    {"id": "analyze", "engine": "r", "entrypoint": "src/analyze.R", "needs": ["prepare"],
     "inputs": {"data": {"stage": "prepare", "product": "clean"}},
     "products": {"effects": {"path": "effects.csv", "contract": {"type": "table-v1", "required_columns": ["term", "estimate"]}}}}
  ]
}
```
这是配置片段，不是已执行R模型。示例source哈希必须实际计算；不要伪造。自定义spec使用--spec config/other.json。每个产物恰一个唯一相对路径，只有指定needs的上游产物可被引用。禁止环、未知依赖、自依赖、未声明输出、未知契约、非相对POSIX路径。最多64stage、32source、每stage32product，参数JSON上限64KiB；stage/总执行预算有限且不超过3600秒。CLI --timeout另外作为每stage的上限（默认120秒），实际取stage预算、CLI上限和剩余总预算的最小值。

## 子进程接口
- SF_INPUTS：JSON文件路径；内容为输入别名→本轮快照/上游产物的绝对路径，脚本读取内容后访问文件。
- SF_PARAMS：JSON参数文件路径，不是shell文本，不做eval。
- SF_RUN_DIR：本stage的out目录，子进程cwd也在此，只写声明产物。
- SF_STAGE_ID、SF_SEED：阶段标识与传入种子；模型库具体设置随机性由脚本负责。
- SF_CODE_ROOT：本轮源码快照目录；SF_PROJECT_ROOT：实验目录，显式环境激活或额外资源需登记。

不同stage用新子进程和新环境字典，Python优先CLI解释器/实验.venv，R优先CLI Rscript/可用Rscript。不会source .env，不共享全局os.environ。输入及成功产品标只读并验证哈希；这不是恶意脚本隔离。

## 产品契约
- file-v1：普通非symlink任意字节，流式hash；不推断模型或图像语义，media_type为application/octet-stream。
- json-v1：严格UTF-8 JSON对象；可声明required_keys；拒绝重复键和非有限数值，不保证效应估计合理。
- table-v1：UTF-8 CSV/TSV，唯一非空表头、矩形行；可声明required_columns及min_rows；不自动验证单位、分布或CI覆盖率。

新增一个科学任务不需要改engine：写领域入口和产物声明。新增一种结构校验器才改contract模块并增加测试；不要动态import任意第三方plugin。格式自动验收与科学审查分开记录，analysis-plan仍需估计目标、抽样/依赖、缺失、多重性和可视化解释。

## 运行证据
manifest包含实际阶段状态/needs/时间、输入hash、产物hash/bytes/media_type、配置hash、源码和metadata哈希。pipeline.json是本轮配置快照。详细输出在stages/<id>/out；每阶段输入和参数文件保留。根report.html为状态概览，统计报告由显式render stage输出；根报告失败会标记运行失败，不冒称可交付。当前不能resume、自动重试或命中缓存。

## 0.7.0 可选预测协议扩展

schema_version=1保持兼容，新增顶层study、source/product.access、stage.role；这些字段出现时严格校验。study要求显式预测角色、标签沿袭和元数据审计；完整格式与限制见 [prediction-safety.md](prediction-safety.md)。没有study的旧任务只表示执行成功，scientific_status=not_evaluated，不把描述统计/推断强塞成预测。

阶段运行使用out之外的有界私有日志与退出回执；成功运行自动调用证据核验，结束状态包括evidence_status。元数据快照补充requirements.lock、poetry.lock、Pipfile.lock。旧run无新回执不追溯认证，修复后新建run，不编辑旧manifest。

## 0.8.0 科学结果声明

可选scientific-v1产品为版本化JSON科学声明，字段、范围及限制见[validation-semantics.md](validation-semantics.md)。不替换study预测协议，不赋予科学认证；根报告与manifest展示其摘要。旧json-v1/table-v1/file-v1不变。

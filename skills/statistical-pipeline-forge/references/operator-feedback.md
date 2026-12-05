# 0.7.1 旧入口可观测性、规模路由与重放

## 目录
1. 旧分析计划与报告
2. 切分轴、时间范围和可知性
3. 失败、精度和运行环境
4. 多源登记
5. 大文件路由
6. 重放和测试骨架

## 1. 旧分析计划与报告

旧run与新run-pipeline都检查analysis-plan.json：记录plan_declared、missing_fields及安全展示用context。REPLACE/TODO/TBD、空列表和缺失关键字段不能当作已声明。兼容旧实验，因此本检查告警而不阻断；新预测study仍是严格前置检查。plan_declared=true只表示字段有内容，不代表假设、模型或结论有效。

报告顶部默认显示估计目标、任务、观测单位、目标单位、切分轴、时间窗、结论范围及n；缺失就显示“未声明/未记录”。失败运行也保留边界说明。dashboard显示方案声明状态和status_source，manual_override显著标色；没有提供手改成功的正规入口，也不能把用户声明runner当作防篡改证明。

新旧格式均可读。旧分析计划新增target_unit、split_axis、granularity_rationale、conclusion_scope；切勿为了工具上限改变科学观测粒度。真实预测请使用prediction-safety.md中的严格study协议。

## 2. 切分轴、时间范围和可知性

fit-preprocess可增加以下参数；split表仍为row,split，时间/实体来自原数据：

```text
python scripts/data_quality.py fit-preprocess --input data/raw/data.csv --splits config/splits.csv --features x --target y --entity county --split-axis entity --time-column date --output config/preprocess.json
```

- split-axis=entity：强制实体分离；计算并显示时间范围重叠，不把同期插值误判为泄露。
- split-axis=time：允许同一实体跨时间组，强制所有train目标日期早于heldout目标日期；给出as-of-column时，按heldout最早预测起点比较。
- split-axis=both：同时强制实体与时间分离。
- 不提供新参数保持旧行为；显式entity仍拒绝实体重叠。日期列允许一致的ISO日历日期或带时区时间戳；拒绝混合精度、无时区完整时间戳、缺失日期。日历日期不被冒称已认证时区/发布时间。
- time_audit记录ranges_by_split、range_overlap_with_train、time_overlap_checked、temporal_separation_enforced。as-of-column只是决策起点，不能替代逐特征available_at/vintage_at检查；feature_availability_checked始终false。

旧bind/run也可登记切分文件，使manifest和默认报告自动显示实际范围：

```text
python scripts/statforge.py bind --workspace WORK --id ID --data data/raw/data.csv --entrypoint src/analysis.py --splits config/splits.csv --split-axis entity --entity county --time-column date
```

切分文件也被哈希/快照，变化后拒绝运行。模型代码必须忠实使用这份分配；框架不能自动证明任意脚本没有另造切分。该旧适配器仍受小表解析限额；大规模、滚动多折和特征发布时间检查走声明式study。study运行默认报告按split显示prediction_at、目标起止、label_available_at范围，逐折时间安全仍由study_guard验证，不能只看合并区间推断泄露。

## 3. 失败、精度和运行环境

manifest/阶段记录区分subprocess_failed、timeout、contract_violated、artifact_refused、runtime_unavailable、setup_failed；私有日志仍保留原始traceback，绝不自动打印或声称正则已可靠脱敏。RMSE不一致时记录有限的聚合reported/recomputed/absolute_difference/tolerance，不打印行级观测或原始异常值。

**非零退出仍为failed。** 即使独立检查产物正确，也只记录artifact_diagnostic=valid_but_not_accepted并保留exit_code，不能升级为“完成”。失败可能发生在写出产物之后的必要步骤；仅凭文件齐全无法判断哪些步骤可以忽略。

```text
python scripts/statforge.py doctor --workspace WORK --id ID --smoke
```

smoke实际启动所选Python或R，测试子进程临时文件与缓存目录可写，保留私有日志；失败的CLI退出码非零，不静默绕过。env_for为未显式设置的TMPDIR/TMP/TEMP/XDG_CACHE_HOME提供实验私有.runtime目录；不覆盖用户显式设置，也不修改全局os.environ。doctor同时显示推荐路径、未填计划字段和辅助来源完整性；普通--version通过不等于smoke通过。

CSV数值推荐由csv.writer直接写float，或使用repr()/17位有效数字。JSON写有限数字。不是必须某一种格式，而是必须满足既有一致性容差；不要用%.6g展示格式代替机器交换精度，也不应通过放宽容差掩盖舍入问题。

## 4. 多源登记

旧bind可显式登记最多32份本地辅助文件；新的DAG本来就支持多源。不得把未登记的地理人口表藏在代码里后声称来源已完整审计。

```text
python scripts/statforge.py bind --workspace WORK --id ID --data data/raw/data.csv --entrypoint src/analysis.py --aux data/raw/geo.csv --aux-metadata config/aux.json
```

aux.json：

```json
{"sources":[{"path":"data/raw/geo.csv","uri":"https://example.org/geo.csv","license":"DECLARED_LICENSE","version":"DECLARED_VERSION"}]}
```

未提供说明时uri/license/version为unknown，doctor明确提示不完整，但字节仍被固定。网络URI去掉账号、查询和片段，版本应单独记录。run复制辅助源为只读快照，执行前后复核hash；SF_AUX指向别名→快照路径的JSON，别名是登记的相对路径。所有辅助数据都应从该映射读取。源变化必须重新明确绑定；不能静默刷新。当前不扫描任意Python/R字面量以“发现所有隐藏来源”，也不认证许可证声明真实性。

## 5. 大文件路由

```text
python scripts/data_quality.py profile-stream --input data/raw/Counties.csv --numeric-columns cases deaths --output reports/profile.json
```

完整逐行扫描；不受旧100000行/64MiB小表加载限制，不将前缀冒充全量。精确行数/缺失数、显式数值列的在线均值/SD/min/max；浮点矩为数值近似。每列最多保留1000个distinct值，超额给出下界和unique_exact=false；不声称精确分位数、IQR、全行重复数，也不猜所有列为数值。前后核验输入hash，变化则拒绝。

旧bind可明确--streaming，仅把绑定阶段改为流式CSV结构检查，不认证领域模型代码已经流式化；输出与清理/预处理仍有各自规模限制。真正大规模多阶段模型应走run-pipeline、file-v1及专用分块/列式领域适配器，保留聚合定义、改变的估计目标和粒度选择理由。不要为了让工具能跑而换统计问题。

## 6. 重放和测试骨架

```text
python scripts/statforge.py replay --workspace WORK --id ID --run-id ORIGINAL_RUN_ID
```

使用原始输入/辅助文件/切分及代码快照，在replays下创建**新**实验运行，不覆盖旧manifest，dashboard会收录。归档hash不匹配时拒绝执行；失败快照完整时也可复现失败。代码和数据来自归档，但运行环境使用当前实验allowlist和.env；秘密不会被归档，依赖和历史环境未自动恢复。manifest明确environment_recreated=false及当前runner策略；必要时显式--python/--rscript选择可用解释器。不能宣称“同环境精确重放”。原始日志仍为私有文件，命令不会自动公开stderr。

init默认生成4个可执行安全契约示例测试：未来训练日期、跨split实体、heldout扰动后scaler不变、伪造RMSE。辅助实现复制到tests/_forge并固定在初始化版本。这些通过**不表示项目的自定义特征和模型通过了泄露测试**；将真实特征构建与模型选择接入测试再作项目级结论。旧项目不自动回填、也不覆盖其现有tests。

辅助映射的读取方式（SF_AUX是文件路径，不是inline JSON）：

```python
import json, os
from pathlib import Path
aux = json.loads(Path(os.environ['SF_AUX']).read_text())
geo_path = Path(aux['data/raw/geo.csv'])
```

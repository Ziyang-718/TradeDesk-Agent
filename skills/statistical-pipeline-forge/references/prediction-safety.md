# 预测协议、时间可得性与标签交付边界

## 目录
1. 任务与成绩单
2. 可运行入口与协议
3. 审计CSV
4. 数据流边界
5. 日志、证据与兼容性
6. 项目级验收与限制

## 1. 任务与成绩单

分别报告未见地点同期回顾插值（spatial_interpolation）、当前未完整报告目标的估计（nowcast）、未来预测（forecast）、未见地点未来预测（spatiotemporal_forecast）。日期、目标单位、目标区间、权重、测试地点和信息集不同的RMSE不能直接排名。

`horizon_seconds`定义预测发出时点到目标区间结束的秒数；未来任务必须为正，测试行必须精确匹配。nowcast的horizon_seconds为0，目标结束不晚于发出时点。若业务要求可变时域，分开定义协议，不隐式宽松匹配。

## 2. 可运行入口与协议

```text
python scripts/statforge.py init --workspace /absolute/studies --id demo --prediction-example
python scripts/statforge.py doctor --workspace /absolute/studies --id demo
python scripts/statforge.py plan --workspace /absolute/studies --id demo
python scripts/statforge.py run-pipeline --workspace /absolute/studies --id demo
python scripts/run_evidence.py /absolute/studies/experiments/demo/runs/RUN_ID
```

此例明确合成、仅Python标准库、fit→select→evaluate→render。生成train、validation、test_features、test_labels四份分离文件，不需要任何联网或真实数据。用作接口示例，精确线性关系不代表真实预测能力。真实实验保留协议/角色，替换来源、模型和验收。

pipeline.json增加可选study字段：

```json
{"study":{"protocol":"config/study.json","observations":"observation-metadata","availability":"feature-availability"}}
```

observations/availability是已声明source的名字，其元数据中不应放目标数值。协议和CSV均参与快照/哈希。协议严格字段如下（完整可运行内容由prediction-example生成）：

- schema_version=1。
- task：四种任务之一；question、observation_unit、baseline、scope必须有实际内容；拒绝REPLACE/TODO/TBD占位开头。
- target：name、unit、horizon_seconds。
- split：scheme（group/spatial_block/rolling_time/space_time）、entity_column、time_column。后两者记录原表映射；审计表使用下一节固定规范列名。
- availability_policy：as_of或retrospective。
- vintage_policy：as_released/latest_revised/unknown。nowcast和未来预测必须as_of+as_released；后两者只允许回顾插值。
- features：每项name、kind（observed/known_ahead）、lag_seconds、future_window_seconds、uses_labels。observed在as_of下不得负滞后/未来窗口；known_ahead不能使用标签。
- primary_metrics：非空name/unit列表；assumptions：非空文本列表。
- fold_cutoffs：fold→带时区ISO时间。未来预测/nowcast必填；不使用机器本地时区猜测。

## 3. 审计CSV

observations.csv一行一个预测样本，固定必需列：

```text
prediction_id,entity_id,split,fold,prediction_at,target_start,target_end,label_available_at
```

- prediction_id全表唯一，多折重复样本显式加fold后缀；split为train/validation/test。
- 每折至少有train和test；group、spatial_block、space_time不允许同一entity跨split。spatial_block还必须有block_id并禁止同一块跨split；无法由经纬度自动认证block构造的科学合理性。
- train/validation标签及其目标结束不得晚于fold cutoff。若有validation，所有训练标签必须在该折最早validation预测时点已经可得；否则历史调参也看到了未来。
- test的prediction_at等于fold cutoff；未来任务的目标开始不早于预测发出时间，目标结束精确匹配horizon。
- target_start<=target_end<=label_available_at。已有标签的历史行仍填写其真实发布时点，而非抓取时间。

availability.csv一行一个实际使用的预测样本—特征，必须完整覆盖观察行×声明特征，不允许重复：

```text
prediction_id,feature,feature_time,available_at,vintage_at,label_source_split
```

- feature_time是特征所对应的观测/日历时点；available_at是该值可被使用的实际发布时间；vintage_at是采用值的版本发布时间。
- as_of要求available_at和vintage_at均不晚于prediction_at。observed的feature_time不得晚于prediction_at−lag_seconds，也不能在事件发生前宣称已发布。
- known_ahead允许未来事件时间，例如公开日历；依然要求预测前已经可得。
- uses_labels=true的特征必须声明label_source_split=train；其余必须none。测试/验证标签不能充当输入标签来源。
- 按标准库csv逐行审计；每份CSV默认500000行硬限，超额明确失败。大项目按完整独立回测单元分区并保留每区证据，不把前缀冒充全量；当前并非分布式或无限规模审计。
- 元数据有界存储在内存，用于跨行键、覆盖和实体校验；不会读取或拟合目标数值。

独立调用：

```text
python scripts/study_guard.py --protocol config/study.json --observations data/observations.csv --availability data/availability.csv --output reports/study-audit.json
```

## 4. 数据流边界

有study时，sources/products必须声明access；stages必须声明role。

| access | 含义 |
|---|---|
| public | 允许交付模型的特征/公开元数据；并非“互联网上公开”即天然无泄露 |
| development | 训练/调参标签及其派生产物 |
| final-labels | 最终测试标签和基于其得到的评估产物 |
| mixed-labels | 尚未分离开发和最终标签的原表 |

fit/select不能接收final-labels或mixed-labels；prepare不能接收final-labels。除split外，阶段不得把最终/混合标签沿袭降级；development不能变public。最终评估必须依赖拟合及已声明的模型选择；同一源路径不能通过不同access别名绕过交付限制。evaluate的输出全部保留final-labels属性，不能经report再反馈给select。split是受信任、需人工审查的去分类边界，仅负责固定规则分配与文件分离，不拟合模型。

这是声明数据流与子进程输入交付约束：不把最终标签路径写入fit/select的SF_INPUTS。它**不是操作系统沙箱**；同一用户的受信任脚本仍可通过宿主路径访问其他文件。把标签文件谎称public、伪造发布时间、在split中进行模型搜索，都超出自动认证能力。需要真正保密时，使用独立账号/容器/评估服务，并另做实施验证。

## 5. 日志、证据与兼容性

每次DAG执行的stage在out之外生成logs/{stdout.log,stderr.log,receipt.json}。默认每个流最多保留1MiB，同时继续排空超额输出避免管道阻塞；日志权限0600、目录0700。日志可能含凭据、路径或数据，不自动打印、不内嵌报告、不随默认产物分享。receipt记录退出码、超时、保存字节数、截断标志与哈希。

旧regression runner也保留private-logs，兼容旧入口，仍不接入新的预测审计；真实预测应迁至run-pipeline。旧无study的DAG标记scientific_status=not_evaluated；有study审计通过标记protocol_checks_passed。协议审计失败不会执行阶段代码；不能把execution succeeded解释为科学结论成立。

run_evidence.py重验新DAG快照、源码、元数据、产物、日志回执、报告与study审计；失败回执和成功manifest矛盾时拒绝。旧无回执记录不能追溯补认证。哈希不是签名，同一权限操作者能改写全部证据；本功能检测一致性，不能证明抵抗恶意篡改。

运行时编排、契约、时间审计及证据核验模块也保存在run的runner目录并记录哈希；可使用该目录的run_evidence.py核验历史运行，避免只留下项目模型源码而丢失当时的检查实现。

requirements.lock与常见锁文件被快照；锁文件存在不代表干净环境恢复已经实测。

## 6. 项目级验收与限制

真实项目还必须完成：最终标签扰动不改变模型选择、追加未来数据不改变已发出历史预测、输入顺序变化不改变滞后/连接、迟发修订不改变修订前快照。每折重新拟合监督式预处理、样本筛选与特征选择；审查“至少有80周记录”等依赖未来存续的纳入规则。不能只在报告中称已防泄露。

此版本检查声明与元数据，**不检查任意模型代码是否忠实使用其声明**，不自动选择空间缓冲距离，不检验因果识别，不估计空间相关置信区间，不认证发布时间真实性。空间块、时间外推、时空联合测试分别报告。若只有最新修订快照，将结果命名为回顾分析，不能制造历史可得版本。

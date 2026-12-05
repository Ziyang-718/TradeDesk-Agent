# 统一research回归批处理入口

原demo行为保持。真实数据脚本不再绕开runner时，可显式绑定：
```text
python scripts/statforge.py bind --workspace WORK --id ID --data data/raw/input.csv --entrypoint src/analysis.py
python scripts/statforge.py run --workspace WORK --id ID --timeout 300
```

bind不下载数据、不猜目标、不写模型，要求源数据和受信任入口均在实验内；入口位于src，Python/R后缀与引擎匹配。绑定记录源数据sha256，保留同源已有来源/许可元数据；换源时将旧绑定另存previous_binding，并将mode改为research；不说明数据一定来自真实世界，也不认证其来源/许可。已有授权的自定义脚本使用SF_DATA输入快照、SF_RUN_DIR输出、SF_SEED种子。数据原始性和含义由data dictionary说明。

目前只实现regression-v1，不是通用建模平台：
- metrics.json包含正整数n_train/n_test、非负rmse，可附加有限数值指标；字符串/NaN/Infinity拒绝。
- residuals.csv列恰为observed,predicted,residual，行数等于n_test，逐行检查y-pred=residual，独立重算RMSE。
- coefficients.csv至少含term,estimate，term唯一非空、估计有限；可附加CI等列，但额外列的统计合法性尚未自动校验。

每次创建新run，复制输入及src树，记录源码逐文件哈希与入口哈希，执行独立子进程；沿用显式环境allowlist、超时、输出校验、秘密抑制和成功/失败manifest、静态报告。无R时blocked，不冒充。脚本仍可访问原实验cwd内文件，因此不是只准访问快照的沙箱；额外输入必须由适配器申报/哈希。模型选择、split完整性、CI覆盖率、业务指标与数据权限不由输出契约自动保证。

不会自动将旧项目切换到research，必须检查入口符合契约再bind。旧analysis-plan.json兼容；新字段缺失时标注未记录，不自动补称已验证。迁移旧项目可在src放薄适配器包装已有核心逻辑，但不要保留两套相互矛盾的实际执行说明。


## 0.5.0追踪与产物加固
run目录创建后立即写最小running manifest，之后输入/源码/元数据快照或执行失败都会写failed及结束时间。源指纹preflight失败仍在创建run之前拒绝。复制输入后核验绑定哈希并标记只读，执行后再次核验；只读不是对恶意pipeline的沙箱。

metadata保存当时experiment.json、analysis-plan.json、data-sources.json及存在的依赖声明/锁，manifest记录metadata_sha256。不存在的锁不伪造；requirements-observed.txt只是实际顶层版本记录，不是传递依赖锁。所有正常附加run产物（含图表和ledger）均纳入artifacts；输入、入口/源码树、metadata和manifest由各自字段处理。该记录不能替代申报额外数据源、验证环境或科学检查。

打开产物前拒绝符号链接与非普通文件，CSV启用strict且每行列数必须与唯一表头一致。report.html由runner保留，以排他创建写入；自定义报告使用其他文件名。剩余额外系数列仍不自动认证统计意义；文件检查不是抵御任意恶意进程并发置换的OS沙箱。

## 0.7.1 可观测性与数值精度

报告和manifest显式给出plan_declared、未填字段、估计目标/单位/切分轴/时间范围与n。缺少切分元数据时必须显示未记录；不能从文件名或脚本注释猜测。完整入口见[operator-feedback.md](operator-feedback.md)。

residuals.csv建议csv.writer直接写float或repr()/`.17g`，不以`%.6g`展示精度交换模型数值。逐行一致性使用rel_tol=1e-8/abs_tol=1e-7；独立RMSE使用rel_tol=1e-7/abs_tol=1e-8。超过容差拒绝并记录有限聚合差值；不自动放宽标准。没有要求唯一文本序列化方式。

非零退出即使产物契约通过仍failed，artifact_diagnostic独立记录；不允许把环境报错自动降级为成功。私有日志、doctor --smoke及基于快照的新run重放用于定位。旧入口辅助源、切分文件可单独登记/快照；大输入绑定可显式--streaming，但不代表自定义代码已流式化。

# Python/R 与环境迁移

| 内容 | Python | R |
|---|---|---|
| 项目隔离 | 每实验 .venv + pyproject.toml + uv.lock | 每实验 renv 项目库 + renv.lock |
| 领域包 | sklearn/statsmodels/PyMC 按任务选 | stats/tidymodels/lme4/brms 按任务选 |
| DAG | 先显式函数/CLI，再按需要选后端 | targets 支持依赖感知 DAG |
| 可视化 | matplotlib/plotly | ggplot2/plotly |
| 报告 | Quarto + Jupyter | Quarto + knitr |

开发时实际解析依赖并生成锁；不得编造锁文件。Python 恢复使用 `uv sync --locked`，保留 pyproject 和 lock 一致性检查；`--frozen` 跳过新鲜度检查，不作通用生产默认。R 在项目目录执行 `renv::init()`、实际安装包、`renv::snapshot()`；恢复执行 `renv::restore(prompt=FALSE)`。模板没有锁文件，生产准入必须标为未满足。

混合语言优先独立进程，以 CSV/JSON（小数据）或 Arrow/Parquet（含 schema，较大数据）交换；明确 NA/NaN/NULL、int64、factor/ordered、时区 UTC、日期、编码和列顺序。模型序列化分语言管理，不能假设 pickle/RDS 跨语言通用，也不能加载不可信模型。

Rscript `--vanilla` 避免隐式用户启动配置；使用 renv 时必须由项目启动脚本显式 source 项目 renv/activate.R，再核验 `.libPaths()` 与 lock。无 R 时标记 blocked；不要让总控工具通过 reticulate 悄悄共享全局 Python。

探测 OS、arch、CPU/BLAS、Python/R/Quarto 版本、locale、系统库、可写路径、可执行文件和 lock 状态。跨系统只报告实测行；依赖锁不保证二进制/系统库可用。不要自动修改系统库或全局 R/Python 环境。默认无 Docker 也可运行；容器仅为可选部署适配器。

官方依据（2026-11-13 核对）：
- https://docs.astral.sh/uv/concepts/projects/sync/
- https://rstudio.github.io/renv/index.html
- https://docs.ropensci.org/targets/
- https://quarto.org/docs/projects/profiles.html

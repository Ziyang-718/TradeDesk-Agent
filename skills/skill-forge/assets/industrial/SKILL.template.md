---
name: case-catalog
description: 按案例编号离线查询工程现象及其证据状态，或在 Linux 上部署、验证和迁移这个本地案例目录。
---
# 离线工程案例目录

以本文件所在目录为工作目录。首次运行 `python3 skillctl deploy --auto`，用 `python3 skillctl lookup ASCEND-001` 查案例。返回 JSON。保留记录的证据等级，引用 observed 案例时只复述已观察的现象。

- 环境检查用 `python3 skillctl doctor`。配置取值顺序为命令行、进程变量 CASE_PROFILE、同目录 .env、默认 full。brief 只返回编号与状态。
- 预览变更用 `python3 skillctl deploy --profile brief --dry-run`。部署后运行 `python3 skillctl validate` 并抽查一条真实查询。
- 迁移时在源端运行 `python3 skillctl export --output /tmp/catalog-transfer.json`。在另一份相同发行包中运行 `python3 skillctl import /tmp/catalog-transfer.json`，再查询同一 ID。
- `python3 skillctl rollback` 恢复本目录内上一次成功变更前的快照。首次部署无上一版。回滚消费一次检查点。
- 运行需要 Python 3.9+ 和 Linux 本地可写文件系统；迁移文件只含包身份、版本、配置档名与部署摘要。修改案例后需重新生成锁并重新验收。

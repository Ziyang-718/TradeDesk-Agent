# 19 · Sandbox 特性与 `tradedesk-sandbox` Skill 评审

> 快照：2026-12-06 23:2x，工作区未提交状态。队友仍在编辑（相关文件 mtime 23:19–23:21），合并前请以最新文件复核。
> 范围：`demo/sandbox_pages.py`、`demo/dashboard_server.py`、`demo/schema.sql`、`apps/web/dashboard/*`、`docs/17-sandbox-agent.md`、`skills/tradedesk-sandbox/`。
> 结论：方向是对的（目录草稿 + 归档双模式、隔离预览、墓碑删除、独立 skill），但有三个硬问题要先处理：**写协议、迁移一致性、测试空白**。

## 1. 观察到的改动

| 文件 | 改动 | 评价 |
| --- | --- | --- |
| [demo/sandbox_pages.py](../demo/sandbox_pages.py) | 目录扫描、`catalog`、墓碑删除、批量删除、文件名/大小/UTF-8 校验 | 边界检查扎实；删除语义需说清 |
| [demo/dashboard_server.py](../demo/dashboard_server.py) | 目录+归档合并目录、`file/<name>` 预览/导出/删除、批量删除、Origin/Host 校验 | 路由与 CSRF 防护合理 |
| [demo/schema.sql:463](../demo/schema.sql#L463) | 新增 `sandbox_report_deletion` | **缺迁移**，且写主库 |
| `apps/web/dashboard/*` | 首页 Sandbox 面板、批量勾选、删除、`file://` 降级 | 交互完整；URL 契约需统一 |
| [docs/17-sandbox-agent.md](../docs/17-sandbox-agent.md) | 改为目录投放 + 墓碑删除说明 | 与实现基本一致 |
| [skills/tradedesk-sandbox/SKILL.md](../skills/tradedesk-sandbox/SKILL.md) | 19 行：艺术方向 + 数据交付约定 | 方向对，缺可执行检查 |
| `apps/web/dashboard/sandbox/carrefour-risk-research.html` | Carrefour 风险调研页 | 证据引用做得好；缺 fixture 徽标 |

队友还更新了 [skills/README.md](../skills/README.md) 的目录表，把新 skill 纳入（版本仍为空）。

## 2. 做得好的地方

- **路径安全**：`folder_page_path` 同时拒绝路径分隔符、隐藏文件、超长名、symlink 和超 2 MiB；预览只走白名单路由，`sandbox/` 目录没有暴露为静态路径。
- **隔离**：预览响应带 CSP（`default-src 'none'` + `sandbox allow-scripts`）和 `frame-ancestors 'self'`，iframe 再叠一层 `sandbox`，没有同源脚本能力。
- **删除不销毁原件**：墓碑 + 保留源文件，确认文案明确写了「源文件和历史原件会保留」，比直接 `rm` 稳。
- **批量删除有上限与冲突检测**：1–200、重复项拒绝、stale token 返回 409。
- **报告内容克制**：公开来源与数据库证据分栏、给出 evidence/citation ID、明确「未独立重跑制裁筛查」「不能推断订单规模」，符合「事实只来自证据」。
- **skill 保持轻量**：19 行、只讲判断与约定，没有把 docs 全文抄进正文。

## 3. 建议

### P0-1 删除记录不应直写业务库

[docs/11-sqlite-write-protocol.md:38](../docs/11-sqlite-write-protocol.md#L38) 规定「平台提供唯一写仓库、不得在共享 SQLite 上多 writer」；[:44](../docs/11-sqlite-write-protocol.md#L44) 的唯一入口是 `demo/sqlite_store.py::Store`。但 [sandbox_pages.py:57](../demo/sandbox_pages.py#L57) 的 `delete_reports` 直接 `sqlite3.connect(mode=rw)` 写主库，且没有 `trace_id`/`actor`/`audit_event`。

影响：
- 与 `Store` 的写事务竞争，破坏「唯一 writer」假设；
- 删除是产品动作，却没有审计事件，事后不可追责；
- 展示产物的生命周期绑定了业务库 schema。

建议（二选一，优先 A）：
- **A. 表迁到 `*.sandbox.sqlite`**：页面归档本来就在这个库，`catalog` 反正要读两个来源；移除 `demo/schema.sql` 的改动，业务库零侵入。
- **B. 保留在主库但走 `Store.record_sandbox_deletion()`**：同一事务写 tombstone + `audit_event`，带 `trace_id`/`actor`，并在 docs/11 记录这是唯一例外。

验收：业务库之外不再出现直接 `sqlite3.connect(...mode=rw)` 写 `sandbox_report_deletion`；删除动作有审计行。

### P0-2 迁移与文档不一致

- `demo/schema.sql` 普通表从 32 → 33（加 FTS 虚表共 34），但 [demo/store/base.py:74](../demo/store/base.py#L74) 的 `SCHEMA_VERSION` 仍是 6，`demo/migrations/` 没有 007。
- 新库靠 `schema.sql` 有表，旧库靠首次删除时 `CREATE TABLE IF NOT EXISTS` 兜底；两者 schema 版本相同、迁移台账却都没记录，[docs/16](../docs/16-metadata-versioning.md) 的版本链断了一环。
- [docs/db/README.md:43](../docs/db/README.md#L43) 仍写「主表 33」，没有 `sandbox_report_deletion` 的分组、不变量或保留策略。

建议：若选 P0-1 的 A（移到 sandbox 库），则撤回 `schema.sql` 改动，问题消失；若保留主库，必须补 `007_sandbox_deletion.sql`、`SCHEMA_VERSION=7`、`MIGRATIONS`、docs/db 数量与分组，并让 `doctor` 校验 `user_version`。

### P0-3 新代码零测试，且 demo 测试跑不起来

- `demo/tests/` 没有任何 sandbox 用例；新加的文件名校验、墓碑过滤、批量冲突、Origin 校验全是手测。
- 本机 `python -m unittest discover -s demo/tests` 的结果是 5 个模块全部 `ModuleNotFoundError: pytest`；[docs/11:56](../docs/11-sqlite-write-protocol.md#L56) 的「16 passed」无法复现，仓库也没有 `requirements-dev.txt`。

建议至少补 8 条（标准库 unittest 即可，不必引入 pytest）：

1. `../`、`%2e%2e%2f`、绝对路径、含 `\` 的文件名全部拒绝；
2. symlink 文件拒绝预览；
3. >2 MiB 拒绝，恰好 2 MiB 通过；
4. 非 UTF-8 文件返回 400/不展示；
5. 墓碑后目录文件从 `catalog` 消失，改 mtime 后作为新版本出现；
6. 删除不存在的 token 返回 409；
7. 重复项 / 0 项 / 201 项分别拒绝；
8. `POST` 缺 Origin、跨站 Origin、`Content-Length` 超限全部 403/400。

同时二选一：加 `requirements-dev.txt`（`pytest`）或把 `demo/tests` 迁到 unittest；更新 docs/11 的验证命令。

### P1-1 删除语义与恢复入口

「删除」实际是「从工作台隐藏」，源文件和历史原件都保留，但按钮仍叫「删除此报告」/「删除文件」（历史版本），也没有恢复入口。建议：

- 统一文案为「从工作台移除」，或在确认框首行写「不会删除磁盘文件」；
- 增加「恢复」动作（删除 tombstone 行即可），否则误删只能改库；
- 增加 `deleted_by`、`reason`、`restored_at` 与保留期（例如 30 天后清理墓碑）；
- docs/17 已写「原始文件与归档仍保留」，保持与 UI 一致。

### P1-2 URL 与文档契约

[17-sandbox-agent.md:3](../docs/17-sandbox-agent.md#L3) 仍写 `/sandbox.html?page=<页面标识>`，但新实现同时支持 `?item=<id>` 与 `?page=<slug>`，folder 的 id 是 `file:<name>`。建议明确：

- 精确到版本用 `?item=<id>`（folder 为 `file:xxx.html`），`?page=` 只保留给 slug 的默认版本；
- 在 docs/17 写清两种定位方式与「目录文件按 mtime 视为新版本」；
- 让首页「最新报告」链接使用 `?item=`，避免同名文件多版本时打开旧版。

### P1-3 `tradedesk-sandbox` 补可执行检查

现在只有 19 行说明，没有版本、没有 evals、没有脚本。建议：

- frontmatter 加 `metadata.version`、`license`、`compatibility`；description 补反触发：「不用于正式报价、决策结论或对外发送；数据口径以 tradedesk-insight 为准」。
- 新增 `scripts/check_page.py`（零依赖）：UTF-8、≤2 MiB、`<title>` 非空、无外部子资源（`<script src=`、`<link href=http`、`@import url(http`）、无 `fetch(`/`XMLHttpRequest`、fixture 标注存在。
- 新增 4–6 条 `evals/evals.json`：超 2 MiB 拒收、缺 title 告警、带外链资源报红、fixture 未标注报红、保存路径错误报红。
- 明确「目录 = 草稿，`publish` = 归档版本」，不要把两种模式混成一句「发布」。
- 与 docs/17 分工：docs/17 管操作协议与接口，SKILL.md 管风格、证据展示和检查，互相链接，避免规则漂移。

### P1-4 报告页补 fixture 徽标

`carrefour-risk-research.html` 的 C2 询盘/决策是 synthetic fixture。页面现在写「本地演示案例」，但没有显式的 `data_mode=fixture` / `is_simulated` 徽标。按 README 的「不可当作已完成核验」要求，建议首屏加醒目徽标：

> 样例数据（fixture）· 不可作为核验或对外结论

同时保留现有 evidence/citation ID 与「未重跑制裁筛查」的待办说明。

### P2 细节

- `folder_page` 只读前 16 KB 找 `<title>`，样式块很长时会退化成文件名；建议读到 `</title>` 或上限 64 KB。
- `catalog` 每次请求全量扫目录 + 两个库；当前量级没问题，文件多了再加 mtime 缓存。
- `do_POST` 未校验 `Content-Type`；建议只接受 `application/json`，与 Origin 校验一起组成最小防线。
- 墓碑永久累积；加清理策略或在 docs/17 写明保留期。
- [docs/18](18-skill-upgrade-plan.md) P2 原计划新建 `tradedesk-sandbox-view`；现在已有 `tradedesk-sandbox`，建议**增强而不是新建**，并在 docs/18 标注已被覆盖。

## 4. 合并与协作建议

当前工作区混了三类改动：P0 skills、sandbox 特性、Carrefour 报告页。建议拆成至少三个提交/PR：

1. `chore(skills): P0 encoding/doctor/install/unittest`
2. `feat(sandbox): folder catalog + tombstone delete + batch UI + skill`
3. `docs(sandbox): sample report + docs/17 contract`

理由：schema/写协议、Web、skill 分属不同 owner；混在一个提交里回滚粒度太粗。按 [docs/12](../docs/12-architecture-skills.md)，schema/写协议改动建议 A+C 双人 review；`tradedesk-sandbox` 归 A（展示与 web）。

## 5. 需要队友确认的三个问题

1. 删除记录算不算业务事实？如果只是展示层状态，应该留在 `*.sandbox.sqlite`，不要进主库。
2. 误删后是否需要恢复入口和保留期？如果需要，墓碑表要加 `restored_at`/`deleted_by`。
3. 目录草稿是否允许绕过 `publish` 直接出现在工作台？如果允许，是否要在 UI 上把「草稿」和「归档版本」明确区分（现在只有「目录文件 / vN」两个标签）？

---

## 6. 实施记录（P0 + P1，2026-12-06）

| 项 | 落地 |
| --- | --- |
| P0-1 写协议 | `sandbox_report_deletion` 迁到 `*.sandbox.sqlite`；`delete_reports` / `restore_reports` 走 `connect_pages`，业务库不再写展示状态 |
| P0-2 迁移/文档 | 撤回 `demo/schema.sql` 的新表，`SCHEMA_VERSION` 保持 6，无需 007 迁移；docs/17 改为 sandbox 库 |
| P0-3 测试 | 新增 `demo/tests/test_sandbox_pages.py`（15 例）与 `test_sandbox_api.py`（10 例，真实 HTTP）；新增 `requirements-dev.txt` |
| P1-1 删除语义 | 墓碑表增加 `deleted_by` / `reason` / `restored_at`；新增 `POST /api/sandbox/pages/batch-restore`；UI 改为「从工作台移除」并提供「撤销移除」；首页与工作台一致 |
| P1-2 URL | `?item=<id>` 精确到版本，`?page=<slug>` 打开最新版；选中报告时同步 URL；docs/17 更新 |
| P1-3 skill | `tradedesk-sandbox` 升到 0.1.0，新增 `scripts/check_page.py`、9 条 unittest、5 条 evals、反触发描述与边界章节 |
| P1-4 fixture 徽标 | 按要求跳过；`check_page` 仍对缺数据模式标注给出 warning |

验证命令：

```bash
python -m unittest demo.tests.test_sandbox_pages demo.tests.test_sandbox_api -v
python -m unittest discover -s skills/tradedesk-sandbox/tests -q
python skills/tradedesk-sandbox/scripts/check_page.py apps/web/dashboard/sandbox/carrefour-risk-research.html
```

`demo/tests` 其余 pytest 用例：`python -m pip install -r requirements-dev.txt && python -m pytest demo/tests -q`。

> 兼容性：旧实现曾在 `demo/tradedesk.db` 建过 `sandbox_report_deletion`。新代码不再读写它；当前 demo 库该表为 0 行，可忽略，若历史环境有数据需手工迁移到 `*.sandbox.sqlite`。


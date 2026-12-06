# 09 · Demo 数据源清单（已实测）

> 实测时间：2026-12-05 23:48–23:51（UTC+8），从本机直连，共 4 轮。
> 结论标记：**✅ 可用**（当天可直接接）、**⚠️ 有条件**（需 key/需降级）、**❌ 当天不接**。
> 延迟为本机实测值，客户网络可能不同，排查方法见 `demo/sources_probe.py`。
> 更完整的采集器选型（含 UK CH / ABN / SEC / EU & UN 制裁 / GDELT / urlscan / emailrep）见 [15-risk-signal-apis.md](15-risk-signal-apis.md)。

## 1. 总览

| # | 数据源 | 能力 | 鉴权 | 实测 | 用途（对应维度） | Owner |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | [GLEIF LEI API](https://api.gleif.org/api/v1/lei-records) | 全球法人主体、状态、注册地、LEI | 无 | ✅ 200 / ~2.3s | 主体真实性 identity | C |
| 2 | [EU VIES REST](https://ec.europa.eu/taxation_customs/vies/rest-api/check-vat-number) | 欧盟 VAT 号真伪 | 无 | ✅ 200 / ~1.9s | 主体真实性 identity | C |
| 3 | [API Recherche d'entreprises](https://recherche-entreprises.api.gouv.fr/search) | 法国企业：SIREN、NAF、规模、成立日、高管 | 无 | ✅ 200 / ~2.8s | 主体真实性 identity | C |
| 4 | [UK Companies House](https://developer.company-information.service.gov.uk/) | 英国公司注册 | 免费 key（即时） | ⚠️ 需 key，600 次/5min | identity 增强 | C |
| 5 | [OFAC SDN/ALT/ADD CSV](https://www.treasury.gov/ofac/downloads/sdn.csv) | 美国制裁名单（离线） | 无 | ✅ 200 / 5.8MB | 合规 compliance | C |
| 6 | [OpenSanctions `sanctions` 集合](https://data.opensanctions.org/datasets/latest/sanctions/targets.simple.csv) | OFAC+EU+UN+UK 等合并名单 | 无 | ✅ 200 / **83.5MB** | 合规 compliance | C |
| 7 | [RDAP (rdap.org)](https://rdap.org/domain/siemens.com) | 域名注册时间、注册商、状态 | 无 | ✅ 200 / ~4.4s | 域名年龄 identity | C |
| 8 | [Google DoH](https://dns.google/resolve?name=siemens.com&type=MX) | MX / TXT / SPF / DMARC | 无 | ✅ 200 / ~1.7s | 邮箱可达 contactability | C |
| 9 | [Wayback CDX](http://web.archive.org/cdx/search/cdx?url=siemens.com&output=json&limit=1) | 域名最早被归档时间 | 无 | ✅ 200 / ~4.2s | 域名历史（加分） | C |
| 10 | [UN Comtrade Public Preview](https://comtradeapi.un.org/public/v1/preview/C/A/HS) | 按 HS×国家×年的进出口额 | 无 | ✅ 200 / ~4.5s | 市场可行性 market | B |
| 11 | [Open Food Facts](https://world.openfoodfacts.org/api/v2/product/3017620422003.json) | 真实商品（条码/品牌/品类/国家） | 无 | ✅ 200 / ~1.8s | 商品库（食品/日化） | B |
| 12 | 自建静态表 | 免费邮箱域、一次性邮箱域、国家风险分级、HS→品类映射 | — | 离线 | 规则输入 | B/C |
| 13 | crt.sh | 证书透明度子域枚举 | 无 | ❌ 502（不稳定） | 不作为依赖 | — |
| 14 | Disify | 一次性邮箱检测 | 无 | ❌ 超时 27s | 用自建名单替代 | — |
| 15 | 中国海关统计平台 `stats.customs.gov.cn` | 关区/商品/国别统计 | 无 API | ❌ 504 / 强反爬 | 用 Comtrade（中国 reporter=156）替代 | — |
| 16 | 海关企业信用平台 `credit.customs.gov.cn` | AEO/信用等级 | 无 API | ❌ 412 反爬 | v1.1 人工查询或代理 | — |
| 17 | Amazon PA-API | 商品/价格/销量 | Associates 审核 + 有成交 | ❌ 当天拿不到 | 商品侧用 OFF/CSV 兜底 | — |
| 18 | 国家企业信用信息公示系统 / 企查查 | 境内工商 | 强反爬 / 付费授权 | ❌ | v1.1 正式授权 | — |

## 2. 关键实测结论

### 2.1 中国海关：无可用公开 API，用 Comtrade 等价替代

- `stats.customs.gov.cn` 返回 **504**，`credit.customs.gov.cn` 返回 **412**（反爬），均无公开 API。
- **替代方案**：UN Comtrade 的 `reporterCode=156`（中国）+ `partnerCode`（目标国）+ `cmdCode`（HS 编码）+ `period`（年份），可直接拿到「中国对某国某 HS 的出口额」。
- 实测：`?reporterCode=156&period=2023&partnerCode=0&cmdCode=9405&flowCode=X` → 200，`count=1`，字段含 `primaryValue / netWgt / qty / partnerCode`。
- **限制**：Public Preview 每次最多 **500 行**，无 key；需要全量/多年份时申请免费订阅 key（"我的 API 门户"），key 走请求头 `Ocp-Apim-Subscription-Key`。
- **Demo 用法**：只查 3 个目标国 × 1 个 HS × 近 3 年 = 9 次调用，完全在限制内。

### 2.2 Amazon：PA-API 当天不可用，商品侧另走两条路

- PA-API 要求 Amazon Associates 账号**已审核且有成交**，无法当天开通。
- 当天可用的替代：
  1. **Open Food Facts**（已验证）：`/api/v2/product/{barcode}.json` 与 `/api/v2/search` 免费、无限流，适合食品/日化/宠物食品类目；返回品牌、品类、包装、目标国、图片。
  2. **客户自有产品 CSV**（最稳）：产品名、SKU、MOQ、价格阶梯、交期、认证——这正是报价需要的事实源。
  3. 可选：HuggingFace 的 Amazon Reviews 2023 数据集（离线抽样商品元数据），只在 B 有余力时启用。
- **不要**在现场抓 `amazon.com` 搜索页：反爬 + ToS 风险 + 一次 403 就演砸。

### 2.3 制裁名单：两份都下，优先 OpenSanctions

- `sanctions/targets.simple.csv`：**83.5MB**，表头
  `id,schema,name,aliases,birth_date,countries,addresses,identifiers,sanctions,phones,emails,program_ids,dataset,first_seen,last_seen,last_change`
  覆盖 OFAC/EU/UN/UK 等，字段齐全，适合 `SQLite FTS5 + rapidfuzz` 本地匹配。
- OFAC `sdn.csv`：**5.8MB**，`ent_num,name,remarks,country,...`，作为兜底与交叉验证。
- **许可证**：OpenSanctions 数据为 CC-BY-NC 4.0，demo 可用，商用需按其条款授权。
- 预取时间：09:30 开始后台下载（83MB 约 1–2 分钟），不阻塞开发。

### 2.4 主体核验：三源互补，不追求全球全量

| 地区 | 主源 | 能拿到什么 |
| --- | --- | --- |
| 全球（有 LEI） | GLEIF | 法定名称、状态（ACTIVE/INACTIVE）、司法辖区、注册地址、注册号、成立日期 |
| 欧盟 | VIES | VAT 号是否有效、名称/地址（部分国家返回） |
| 法国 | Recherche d'entreprises | SIREN、NAF 行业码、企业规模、成立日、高管、经营状态 |
| 英国 | Companies House | 公司状态、成立日、SIC、董事（需 key） |

**注意**：GLEIF 名称检索会跨辖区返回多条（实测 "Siemens" 首条是南非实体），必须叠加 `filter[entity.legalAddress.country]` 或 `filter[entity.jurisdiction]`，并在结果里展示候选让规则判定。

### 2.5 域名与邮箱：RDAP + DoH 足够，crt.sh/Disify 不可依赖

- RDAP 直接给 `events[registration]`，算域名年龄只需一次调用；实测 `siemens.com` → 1986-09-29，注册商 CSC Corporate Domains。
- DoH 查 MX/TXT 一次拿全，用于「企业邮箱 vs 免费邮箱」判定。
- crt.sh 实测 502、Disify 实测 27s 超时 → **从关键路径移除**，改自建 200 条一次性邮箱域名表。

### 2.6 网络实测观察（直接影响 demo 设计）

同一批请求反复跑 3 轮，观察到的**不稳定是常态**：

| 现象 | 实测 | 应对 |
| --- | --- | --- |
| 瞬时断连 | `SSL: UNEXPECTED_EOF_WHILE_READING`、`RemoteDisconnected`（单轮 10 源里出现过 4 个，重试 1–2 次全部恢复） | 所有 Tool 内置重试（1.5s/3s 退避）+ 结果缓存 |
| 延迟抖动 | RDAP 4.2–24s、OFAC CSV 9–41s、Comtrade 3.9–10s、VIES 2.0–32s | 单案例预算 60s；慢源超 8s 走缓存并标灰 |
| 法国 API 限流 | 连续请求触发 **429** | 串行 + 退避 + 当天结果缓存 |
| 中国海关站点 | `stats.customs.gov.cn` 504、`credit.customs.gov.cn` 412 | 不上关键路径，Comtrade 替代 |
| crt.sh | 502 | 移除 |

> 这不是「网络不好」，而是**演示系统必须为不可靠外部依赖设计**。`demo/sources_probe.py` 已内置重试，跑出 `all good` 才代表当天可用。

## 3. 当天接口配额与成本

| 源 | 限制 | 3 案例预估 |
| --- | --- | --- |
| GLEIF | 无 key，建议 ≤5 req/s | 6–10 次 |
| VIES | 无 key，建议串行 | 3 次 |
| FR Recherche | 无 key，建议 ≤7 req/s | 3 次 |
| RDAP | rdap.org 建议 ≤5 req/s | 3 次 |
| Google DoH | 无 key，宽松 | 6 次 |
| Comtrade | 500 行/次，无 key | 9 次 |
| 制裁 | 本地文件，0 次 | 0 |

合计 **< 40 次外部调用**，单案例耗时预估 10–15 秒（并发后）。

## 4. 复现与排障

```bash
python demo/sources_probe.py            # 表格形式打印 12 个源的连通性/延迟
python demo/sources_probe.py --json out.json   # 机器可读
python demo/fetch_data.py --only ofac   # 只预取 OFAC（5.8MB）
python demo/fetch_data.py               # 预取 OFAC + OpenSanctions + 自建表
```

若某源失败：
1. 看 `sources_probe.py` 的 `status/latency/error`；
2. 判断是否为网络出口问题（企业代理/GFW）→ 换 DoH/RDAP 通常仍可用；
3. 仍失败则走 `--replay` 缓存（`demo/cache/`），演示照常进行，页面标注 `cached`。

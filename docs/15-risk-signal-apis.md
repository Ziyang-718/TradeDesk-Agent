# 15 · 风险信号 API 选型（B 的采集器清单）

> 实测：2026-12-06 07:20（UTC+8），16 个源连通性 + 4 轮抽样。
> 目标：B 按这份清单写采集器，产出的每条 `EvidenceDraft` 都能直接落库、被 C 的规则消费。
> 相关：[09 数据源实测](09-data-sources.md)（首批 12 个已跑通）｜[10 风控 v0.1](10-risk-strategy-v0.1.md)（信号怎么用）

## 1. 结论速览

| 分类 | 源 | 说明 |
| --- | --- | --- |
| **P0 免 key，今天就能接** | GLEIF、VIES、法国企业库、RDAP、Google/Cloudflare DoH、OFAC SDN CSV、OpenSanctions bulk、EU 制裁 CSV、UN 制裁 XML、UN Comtrade、Wayback CDX、CertSpotter | 已实测 200，单案例成本 0 |
| **P1 注册即免费用** | UK Companies House（免费 key，600 次/5min）、ABN Lookup（澳洲，免费 GUID）、OpenSanctions API（注册送 2000 credits，之后 €0.05–0.10/次）、urlscan.io（免费 50 次/天）、emailrep.io（社区版 250 次/月、10 次/天） | 都要申请，1–2 天到账 |
| **P2 付费/按需** | OpenCorporates、Hunter.io、NeverBounce、Wappalyzer/BuiltWith、Panjiva/ImportGenius、Censys | 有预算再上，demo 不依赖 |
| **❌ 不要接** | LinkedIn 抓取、企查查/天眼查爬虫、Amazon PA-API、CVR.dk（403）、US Census（403）、crt.sh（502）、Disify（超时） | ToS/反爬/不可用，见 §8 |

## 2. 信号矩阵：每个维度该用哪个 API

| 维度 | 信号 | 首选 API | 备选 | 优先级 |
| --- | --- | --- | --- | --- |
| identity | 法人是否存在、状态、注册地 | GLEIF LEI | UK CH / FR / ABN / SEC | P0 |
| identity | 欧盟 VAT 号真伪 | VIES | 各国税局 | P0 |
| identity | 本地工商登记/成立时间/规模 | FR Recherche（法）、UK Companies House（英）、ABN Lookup（澳）、SEC EDGAR（美上市） | OpenCorporates（付费） | P0/P1 |
| compliance | 制裁名单命中 | OFAC SDN + EU 列表 + UN 列表（合并打分） | OpenSanctions bulk / API | P0 |
| compliance | PEP / 政治公众人物 | OpenSanctions `pep` 集合 | — | P1 |
| compliance | 世行/多边机构禁入名单 | World Bank Debarred Firms（页面，需解析） | — | P2 |
| contactability | 域名能否收信 | DoH（Google / Cloudflare） | — | P0 |
| contactability | 是否免费/一次性邮箱 | 自建表 + 域判定 | emailrep.io | P0 |
| contactability | 邮箱信誉/泄露/可疑 | emailrep.io | NeverBounce/Hunter（付费） | P1 |
| domain | 域名年龄、注册商、状态 | RDAP | WHOIS（同源） | P0 |
| domain | 证书历史/子域规模 | CertSpotter | crt.sh（不稳定） | P1 |
| domain | 站点信誉/钓鱼/恶意 | urlscan.io | Google Safe Browsing / VirusTotal（需 key） | P1 |
| domain | 网站历史存在性 | Wayback CDX | — | P0 |
| domain | 技术栈 | Wappalyzer 开源指纹（自建） | BuiltWith/Wappalyzer API（付费） | P1 |
| reputation | 负面舆情/欺诈报道 | GDELT DOC 2.0 | Google News RSS | P2 |
| market | 目标国进口规模/趋势 | UN Comtrade（中国 reporter=156） | OEC / WITS | P0 |
| financial | 上市公司财报/风险 | SEC EDGAR | Companies House accounts | P2 |
| trade | 提单/进出口记录 | ImportGenius / Panjiva（付费） | ImportYeti（抓取，ToS 风险） | ❌ demo |

## 3. API 明细（B 的实现依据）

### 3.1 主体核验

**GLEIF LEI API** — 全球法人（约 250 万实体）
```http
GET https://api.gleif.org/api/v1/lei-records?filter[entity.legalName]=HANSA&filter[entity.legalAddress.country]=DE&page[size]=5
GET https://api.gleif.org/api/v1/fuzzycompletions?field=entity.legalName&q=HANSA
```
- 鉴权：无；限额：无官方值，建议 ≤5 req/s；成本 0。
- 关键字段：`entity.legalName`、`entity.status`（ACTIVE/INACTIVE）、`entity.legalAddress.country`、`entity.creationDate`、`registration.status`、`registration.corroborationLevel`。
- **坑**：名称检索会跨辖区返回（`Siemens` 首条是南非实体），必须叠加国家/辖区过滤；同名公司多，需要"候选列表 + 人工/规则选择"。
- 映射：`EvidenceDraft(kind="company_registry", facts={lei_found, entity_status, entity_country, registry_checked, registry_found, legal_name_domain_similarity})` → C 的 `identity.*` → HS-06。

**EU VIES** — 欧盟 VAT 校验
```http
POST https://ec.europa.eu/taxation_customs/vies/rest-api/check-vat-number
{"countryCode":"DE","vatNumber":"811128135"}
```
- 鉴权：无；建议串行；成本 0。返回 `valid`、`name`、`address`（部分国家返回）。
- 坑：部分国家不稳定（返回 500 需重试）；英国已不在 VIES。
- 映射：`kind="vat_check"`，`facts={valid, vat_country, name_match}`。

**法国 Recherche d'entreprises** — 免费且信息最全
```http
GET https://recherche-entreprises.api.gouv.fr/search?q=CARREFOUR&per_page=5
```
- 鉴权：无；**会 429**，必须串行 + 退避 + 当天缓存。
- 字段：`siren`、`nom_complet`、`activite_principale`（NAF）、`categorie_entreprise`、`date_creation`、`tranche_effectif_salarie`、`etat_administratif`（A=存续）、`dirigeants`、`finances`。
- 映射：`kind="company_registry"`，`facts={registry_found, entity_status, founded_at, employee_band, siren}`。

**UK Companies House** — 需免费 key（[注册](https://developer.company-information.service.gov.uk/)），600 次/5min，超限会封 key
```http
GET https://api.company-information.service.gov.uk/company/00445790
Authorization: Basic base64(api_key:)
```
- 字段：`company_name`、`company_status`、`date_of_creation`、`sic_codes`、`registered_office_address`、`accounts`。
- 实测：无 key → 401（预期）。

**ABN Lookup（澳大利亚）** — 免费但需注册拿 GUID（[WebServiceRegistration](https://abr.business.gov.au/Documentation/WebServiceRegistration)）
```http
GET https://abr.business.gov.au/ABRXMLSearch/AbrXmlSearch.asmx/SearchByABNv202001?searchString=51824753556&guid=<GUID>
```
- 字段：ABN 状态（Active/Cancelled）、实体名、GST 注册、地址、ANZSIC。
- 价值：澳洲买家/供应商免费核验，覆盖 GLEIF 盲区。

**SEC EDGAR（美国上市公司）** — 免费，但必须带合规 UA（`Name email`），否则 403
```http
GET https://www.sec.gov/files/company_tickers.json
GET https://data.sec.gov/submissions/CIK0000320193.json
```
- 字段：CIK、SIC、注册州、财报文件、风险因素（10-K）。
- 实测：带 UA 200；本机网络偶发 TLS 断连，需重试。

**OpenCorporates** — 全球公司库，**已转付费**；仅开放数据项目可用免费 reconciliation API。demo 不接。

### 3.2 制裁与合规名单

**OFAC SDN/ALT/ADD（美国）** — 离线 CSV，5.9MB
```
https://www.treasury.gov/ofac/downloads/sdn.csv
https://www.treasury.gov/ofac/downloads/alt.csv
https://www.treasury.gov/ofac/downloads/add.csv
```
- 字段：`ent_num, name, type, program, remarks`；ALT 是别名表（必须合并，否则漏判）。
- 映射：`kind="sanctions_screen"`，`facts={match_score, matched_list:"ofac", matched_name, entity_type}`。

**EU 综合制裁名单** — 官方 CSV，**一个 URL 覆盖欧盟全部名单**
```
https://webgate.ec.europa.eu/fsd/fsf/public/files/csvFullSanctionsList_1_1/content?token=dG9rZW4tMjAxNw
```
- 返回分号分隔、含 BOM；字段 `Entity_LogicalId`、`Entity_DesignationDate`、`NameAlias_WholeName` 等。
- 实测 200；token 是公开固定值，不是密钥。

**UN 安理会综合名单** — XML
```
https://scsanctions.un.org/resources/xml/en/consolidated.xml
```
- 字段：`DATAID`、`VERSIONNUM`、`FIRST_NAME/LAST_NAME`、`UN_LIST_TYPE`、`REFERENCE_NUMBER`。

**OpenSanctions** — 合并 OFAC/EU/UN/UK 等 100+ 名单
- bulk（免费，CC-BY-NC 4.0）：`https://data.opensanctions.org/datasets/latest/sanctions/targets.simple.csv`（83.5MB）
- API（[定价](https://www.opensanctions.org/api/)）：注册送 2000 credits，之后 €0.05–0.10/次；需 key，无 key 返回 401
- 自托管 `yente`：非商用免费，数据留在本地（合规敏感场景推荐）
- 映射：合并成一个 `sanctions_screen`，`facts={match_score, matched_lists:["ofac","eu","un"], matched_name}`；**不要**每个名单各写一条给 C 增加匹配复杂度，原始载荷留在 `raw_ref`。

### 3.3 域名 / 网站 / 邮箱

| 源 | 端点 | 关键字段 | 备注 |
| --- | --- | --- | --- |
| RDAP | `https://rdap.org/domain/{d}` | `events[registration]`、`registrar`、`status`、`nameservers` | 实测 200；一次调用算域名年龄 |
| Google DoH | `https://dns.google/resolve?name={d}&type=MX` | `Answer[].data` | 先查 MX，再查 TXT（SPF/DMARC） |
| Cloudflare DoH | `https://cloudflare-dns.com/dns-query?name={d}&type=MX`（`Accept: application/dns-json`） | 同上 | Google 挂了用它 |
| Wayback CDX | `http://web.archive.org/cdx/search/cdx?url={d}&limit=1&output=json` | 最早快照时间 | 判断"网站是否真的存在过" |
| CertSpotter | `https://api.certspotter.com/v1/issuances?domain={d}&expand=dns_names` | 证书签发记录、子域 | 免费有限流，实测 200/1.2s；替代 crt.sh |
| urlscan.io | `POST https://urlscan.io/api/v1/scan/`（key） | 页面截图、DOM、恶意标记 | 免费 50 次/天（[定价](https://urlscan.io/pricing/)）；演示价值高（视觉证据） |
| emailrep.io | `GET https://emailrep.io/{email}`（key） | `reputation`、`suspicious`、`details.blacklisted`、`profiles` | 社区版 250 次/月、10 次/天（[说明](https://emailrep.io/key)） |
| GDELT DOC 2.0 | `https://api.gdeltproject.org/api/v2/doc/doc?query={q}&mode=artlist&format=json` | 文章列表、来源、tone | 免 key，**5 秒 1 次**，否则 429（实测） |

> 邮箱侧不要做 SMTP RCPT 探测：多数邮件网关会拒绝/封 IP，结果不可信。用"MX 存在 + 免费/一次性域 + 邮箱信誉"三层判断即可。

### 3.4 市场与贸易

**UN Comtrade Public Preview**
```http
GET https://comtradeapi.un.org/public/v1/preview/C/A/HS?reporterCode=156&period=2023&partnerCode=0&cmdCode=9405&flowCode=X
```
- 免 key，单次 ≤500 行；返回 `primaryValue`、`netWgt`、`qty`、`partnerCode`。
- 中国海关总署无公开 API（`stats.customs.gov.cn` 504、`credit.customs.gov.cn` 412），用 `reporterCode=156` 等价替代。
- 映射：`kind="trade_flow"`，`facts={flow_3y, trend, hs_matches_product}`。

## 4. C 的信号映射（这些 API 怎么变成规则输入）

| EvidenceDraft.kind | 关键 facts | C 的 context 路径 | 触发的规则/维度 |
| --- | --- | --- | --- |
| `company_registry` | `lei_found, entity_status, entity_country, registry_found, founded_at, employee_band` | `identity.*` | HS-06；identity 维度 |
| `vat_check` | `valid, vat_country` | `identity.vat_valid` | 建议 v0.2 新增信号（当前仅展示） |
| `domain_whois` | `domain_age_days, registrar, privacy` | `identity.domain_age_days` | HS-03；contactability 新域名加分 |
| `dns_mx` | `has_mx, has_corporate_mx, spf, dmarc` | `contactability.*` | HS-05；无 MX +60 |
| `email_verify` | `is_free_email, is_disposable, matches_company_domain` | `contactability.*` | HS-04/05 |
| `email_reputation` | `reputation, suspicious, blacklisted` | 建议 `contactability.email_risk` | v0.2 |
| `sanctions_screen` | `match_score, matched_lists, matched_name` | `compliance.sanctions_match_score` | HS-01/02 |
| `pep_screen` | `match_score` | 建议 `compliance.pep_score` | v0.2（人工复核） |
| `adverse_media` | `hit_count, top_sources, tone` | 建议 `reputation.*` | v0.2（封顶 manual_review，不做 decline） |
| `cert_history` | `first_cert_days, subdomain_count` | 建议 `identity.cert_age_days` | v0.2 |
| `website_reputation` | `malicious, phishing, score` | 建议 `domain.reputation` | v0.2 硬停候选 |
| `trade_flow` | `flow_3y, trend, hs_matches_product` | `market.*` | market 维度（无贸易流水 +25） |

> **v0.1 只消费前 8 类**。新增信号先在 C 侧标 `advisory`（只展示、不改 verdict），跑满 30 个案例再升级为硬停——避免 demo 当天因为一个新信号把四档打乱。

## 5. B 的采集器实现规范

1. **统一形状**：每个采集器 = `Tool` 适配器，输入 `subject`（域名/公司名/邮箱），输出 `list[EvidenceDraft]`；不连业务库（见 `docs/13`）。
2. **provenance 必填**：`source`（URI）、`retrieved_at`、`payload_sha256`、`raw_ref`（原始响应落 `demo/cache/`），否则证据不可审计。
3. **缺失显式化**：字段没取到写 `null` 并进 `missing_fields`，禁止用 `0/false/""` 顶替。
4. **缓存 TTL**：WHOIS/DoH 7 天；制裁名单 24h（每日同步）；企业登记 30 天；邮箱验证 30 天；GDELT 6h。缓存键 = `tool + subject + params`。
5. **限流与退避**：GLEIF ≤5/s；Companies House 600/5min；GDELT 1/5s；France API 串行。429/5xx 重试 2 次（1.5s、3s），仍失败标 `degraded`。
6. **录制回放**：每次真实调用录一份 fixture，CI 只跑 fixture；`--replay` 演示用。已有 `demo/sources_probe.py --extended` 可先验通。
7. **合并而非堆叠**：多份制裁名单在采集器内合并成一条 `sanctions_screen`，原始数据各自落 cache。
8. **单测**：每个适配器至少 4 个用例（正常 / 404 / 超时 / 畸形响应）。

## 6. 成本与配额（单案例）

| 源 | 调用数 | 成本 |
| --- | --- | --- |
| GLEIF + VIES + FR/UK + RDAP + DoH + Wayback | 8–12 次 | ¥0 |
| 制裁（离线合并） | 0 次 | ¥0 |
| Comtrade | 3 次 | ¥0 |
| CertSpotter / urlscan / emailrep（可选） | 0–3 次 | ¥0（免费额度内） |
| OpenSanctions API（若不用 bulk） | 1 次 | €0.05–0.10 |

**结论**：P0 全免费，单案例外部成本 ≈ 0；即使加上 P1 的可选源，单案例仍 < ¥1。

## 7. 优先级 backlog（给 B）

| 优先级 | 采集器 | 估时 | 产出 evidence kind |
| --- | --- | --- | --- |
| **P0** | `domain-intel`（RDAP + DoH + Wayback + CertSpotter） | 3h | `domain_whois`、`dns_mx`、`cert_history` |
| **P0** | `company-registry`（GLEIF + VIES + FR；UK/ABN 有 key 再接） | 4h | `company_registry`、`vat_check` |
| **P0** | `sanctions-screen`（OFAC + EU + UN 合并，本地索引） | 4h | `sanctions_screen` |
| **P0** | `comtrade-market`（3 案例 × 3 年） | 2h | `trade_flow` |
| **P1** | `email-reputation`（自建免费/一次性域 + emailrep 可选） | 2h | `email_verify`、`email_reputation` |
| **P1** | `website-reputation`（urlscan / Safe Browsing） | 3h | `website_reputation` |
| **P2** | `adverse-media`（GDELT，限流严格） | 3h | `adverse_media` |
| **P2** | `pep-screen`（OpenSanctions pep） | 2h | `pep_screen` |

## 8. 合规与"不要碰"

- **OpenSanctions 数据是 CC-BY-NC 4.0**：非商用免费；商用需按其[商业条款](https://www.opensanctions.org/docs/commercial/exemption/)授权。demo 可用，产品化前必须解决。
- **SEC EDGAR** 要求自定义 UA 与限速（fair access），批量抓取会被封。
- **GDELT** 明确要求 1 次/5 秒，实测并发即 429。
- **LinkedIn**：无公开 API，抓取违反 ToS，demo 不用；需要决策人数据走官方合作或付费数据商。
- **企查查/天眼查/信用中国/执行信息公开网**：无公开 API、强反爬，商用需授权；`credit.customs.gov.cn`（AEO）实测 412，只能人工查。
- **Amazon**：PA-API 要求 Associates 且有成交，当天不可得；商品侧用自有产品 CSV / Open Food Facts。
- **CVR.dk / US Census / crt.sh / Disify**：实测 403/502/超时，不进关键路径。

## 9. 复现

```bash
# 首批 12 个源 + 6 个扩展候选
python demo/sources_probe.py --extended --json demo/reports/probe-extended.json

# 快速判断某个域名能不能当 C3（新域名）案例
python demo/sources_probe.py --domain example.com
```

最近一次结果：8 个硬依赖全绿；扩展源中 `certspotter / cloudflare_doh / eu_sanctions / un_sanctions / opensanctions / sec_edgar(偶发)` 可用；`gdelt_media` 因并发被 429（串行即可）。

## 10. 采集器 → SQLite（已实现，A）

B 的脚本放 `data_scraping/`，输出 JSON；A 的接入层负责归一化落库，B 不需要碰数据库。

```bash
python -m demo.ingest --dir data_scraping/data/output   # 幂等导入
python -m demo.ingest --file xxx.json --rebuild-fts     # 指定文件
```

| 输出 `source` | 表 | 关键归一化 |
| --- | --- | --- |
| `UN Comtrade` | `trade_flow` | ISO3→ISO2（CHN→CN、DEU→DE、CUB→CU）；`primaryValue`→`value`；USD |
| `Eurostat Comext` | `trade_flow` | flow 1/2→M/X；`value_in_euros`→`value`；EUR |
| 中国海关导出 | `trade_flow` | 中文国别（美国/德国/法国…）→ISO2；`value_usd` 优先，否则 CNY |
| `OpenSanctions` | `sanctions_entity` + `sanctions_fts` | `id`→`entity_id`，name/aliases 归一化后进 FTS |

消费侧（DD agent）：
- `trade_flow_summary(partner, hs, years=3)` → `flow_3y / trend / hs_matches_product`，按来源优先 Comtrade，同一来源内不混币种；
- `sanctions_best_match(name)` → FTS 召回 + `difflib` 相似度，`match_score ≥ 0.8` 才替换 fixture 证据。

> 实测：Comtrade 36 行 + Eurostat 8 行导入后，C1/C2/C3/C4 的 `trade_flow` 证据全部变成 `sqlite://trade_flow`；
> C4 的制裁证据变成 `sqlite://sanctions_entity?list=ofac`（匹配分 1.0），四档结论保持不变。

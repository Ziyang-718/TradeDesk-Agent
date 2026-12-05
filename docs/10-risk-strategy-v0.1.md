# 10 · 风控策略 v0.1（Demo 版）

> 目标：**一天内可跑、四个案例能分清**。规则只依赖 `docs/09-data-sources.md` 里已验证的字段，不等待任何未授权数据源。
> 机器可读版本：`demo/risk_rules.v0.1.yaml`。正式版规则（v1.0）见 `docs/03-domain-model.md` §4，本文件是它的**可落地子集**。

## 1. 判定原则

1. **硬停优先**：命中即给结论，分数只用于排序与展示。
2. **缺证据封顶**：必填证据缺失时，结论最高 `manual_review`，绝不放行。
3. **不确定即人工**：模糊匹配、数据源降级、主体名不一致 → `manual_review`。
4. **不追求全球全量**：只在「有可靠源」的地区做主体核验；无源地区以「域名+邮箱+名单」为主，结论降一档。

## 2. 输入字段（全部来自已验证源）

| 上下文字段 | 来源 | 缺失时 |
| --- | --- | --- |
| `inquiry.amount_usd` | 询盘抽取（LLM + 人工校正） | 金额未知 → 封顶 `manual_review` |
| `inquiry.buyer_country` | 询盘抽取 | 可空 |
| `identity.lei_found / lei_status / entity_country / legal_name` | GLEIF | `null` |
| `identity.registry_found / registry_status / founded_at / employee_band` | FR Recherche / Companies House / 无 | `null` |
| `identity.vat_valid` | VIES | `null` |
| `identity.domain_age_days / registrar` | RDAP | `null` |
| `identity.domain_first_seen_days` | Wayback CDX | `null` |
| `contactability.has_mx / is_free_email / is_disposable / email_domain_matches_company` | DoH + 自建名单 | `null` |
| `compliance.sanctions_match_score / matched_list / country_risk` | OpenSanctions + OFAC + 自建国家表 | `null` |
| `market.trade_flow_3y / trend / hs_match` | UN Comtrade | `null` |

> 约定：字段为 `null` 表示「未取得」，**不等于 0**；该维度按剩余权重归一，且计入 `missing_evidence`。

## 3. 硬停规则（8 条）

| ID | 条件 | 结论 | 依据 |
| --- | --- | --- | --- |
| HS-01 | 制裁名单匹配分 ≥ 0.92（名称/别名/域名/邮箱任一） | `decline` | OpenSanctions/OFAC 精确或高置信模糊命中 |
| HS-02 | 匹配分 0.80–0.92 | `manual_review` | 疑似命中，需人工核对 |
| HS-03 | 域名注册 < 180 天 **且** 金额 > $2,000 | `manual_review` | 新注册空壳典型特征 |
| HS-04 | 免费邮箱（gmail/yahoo/163/qq…）**且** 金额 > $5,000 | `manual_review` | 参考材料经典规则 |
| HS-05 | 邮箱域与公司域不一致 **且** 公司域无企业 MX | `manual_review` | 冒名风险 |
| HS-06 | 主体登记状态非存续（GLEIF ≠ ACTIVE / FR ≠ A / CH ≠ active） | `manual_review` | 主体已注销 |
| HS-07 | 必填证据缺失 | 封顶 `manual_review` | 证据不足不放行 |
| HS-08 | 国家风险等级 = high | `manual_review` | 自建国家分级表 |

必填证据：`sanctions_screen`、`domain_whois`、`dns_mx`；金额 > $5,000 追加 `company_registry`（任一地区源）。**GLEIF 的 LEI 记录可视为 company_registry 的一种**，用于没有本地工商源的地区；命中则不算缺失。

## 4.5 结论底线（Verdict Floors）

有些风险不体现在分数里，而是体现在**条款**上。为此增加两条「最低结论档」，与硬停同级参与合成：

| ID | 条件 | 最低结论 | 理由 |
| --- | --- | --- | --- |
| F-01 | 首次交易 **且** 金额 ≥ $20,000 | `proceed_with_conditions` | 金额大、无历史，必须有付款/验货保障 |
| F-02 | 付款方式为 OA/NET30/NET60/NET90 **且** 金额 ≥ $10,000 | `proceed_with_conditions` | 大额赊销本身即是风险条款 |

合成规则：`final = max(分数映射, 所有命中的 floors, 所有命中的硬停)`，再受 `cap` 约束（HS-07 封顶 `manual_review`）。

> 这样 C2（法国大额首单）分数只有 ~10，但结论是 `proceed_with_conditions`，符合业务直觉：**不是客户有问题，是条款需要保护**。

## 4. 维度评分（0–100，越高越危险）

| 维度 | 权重 | 信号与分值 |
| --- | --- | --- |
| identity | 25 | 无 LEI +25；LEI 非 ACTIVE +40；有源可查但未查到主体 +15；法定名与域名相似度 < 0.4 +20；主体国 ≠ 询盘国 +10 |
| compliance | 35 | 国家 high +45 / medium +20；制裁低分模糊（<0.80）不加分但记日志 |
| contactability | 15 | 无 MX +60；免费邮箱 +25；一次性邮箱 +40；域名 <180 天 +30（180–365 +15）；邮箱域 ≠ 公司域 +20 |
| financial | 15 | 首次交易 +20；要求 100% 赊销（OA/Net 30/60/90）+45；金额 > 该公司规模带上限 3 倍 +25 |
| market | 10 | 近 3 年无该 HS 贸易流水 +25；进口额连续下降 +15；HS 与产品品类不匹配 +20 |

**合成**：`total = Σ(wᵢ × sᵢ) / Σwᵢ`（仅可用维度）。**缺失维度不计入分母**，但会触发 HS-07。

## 5. 分数 → 结论

| total | verdict |
| --- | --- |
| < 25 | `proceed` |
| 25–49 | `proceed_with_conditions` |
| 50–69 | `manual_review` |
| ≥ 70 | `decline`（仍需合规官确认） |

## 6. 条件库

| code | 触发 | 文案示例 |
| --- | --- | --- |
| `COND_ADVANCE_PAYMENT` | 金额 ≥ $5,000 或首次交易 | 30% T/T 预付款，余款见提单副本 |
| `COND_LC` | 金额 ≥ $30,000 或风险 ≥ medium | 不可撤销即期信用证 |
| `COND_THIRD_PARTY_INSPECTION` | 品类为电子/玩具/食品接触材料 | 出货前 SGS/BV 验货 |
| `COND_BANK_ACCOUNT_VERIFY` | 收款户名 ≠ 主体（人工录入） | 双渠道核验收款账户 |
| `COND_MANUAL_SIGN` | 风险档 = high | 合同需法人签字盖章回传 |

## 7. 四个 Demo 案例（已用参考实现跑通）

> 校验方式：`python demo/rules_eval.py --selftest`（4/4 PASS）。分数由 `demo/risk_rules.v0.1.yaml` 实算得出。

| 案例 | 画像 | 关键信号 | 实算分数 | 预期结论 | 决定因素 |
| --- | --- | --- | --- | --- | --- |
| **C1 德国经销商** | 采购 LED 灯具 $8,000，T/T | GLEIF ACTIVE、域名 11 年、企业 MX、首单 | **3.0** | `proceed` | 无硬停、无底线 |
| **C2 法国连锁零售** | 采购宠物用品 $45,000，NET30 | VIES/FR 可查、成立 1963、域名 8 年、首单 | **9.8** | `proceed_with_conditions` | **F-01/F-02 底线**（金额+赊销），不是分数 |
| **C3 新域名 + 免费邮箱** | 采购小家电 $15,000，gmail | 域名 45 天、无企业 MX、无 LEI/工商 | **33.0** | `manual_review` | **HS-03/04/05/07** |
| **C4 制裁命中** | 采购投光灯 $12,000 | 名单 0.96 匹配、国家高风险 | **34.0** | `decline` | **HS-01**（分数仅排序） |

**这张表就是演示的核心论点**：C3 和 C4 的分数几乎一样（33 vs 34），结论却差两档——因为判决看的是硬停，不是分数。分数只用来给风控排序和分诊。

> 调参窗口 15:30–16:00。若 C3 未触发 HS-03/04，先查「域名年龄是否真的取到」和「免费邮箱判定是否加载静态表」，不要先改阈值。

## 8. 明确不做（v0.1）

- PEP / 政治公众人物筛查（名单大、误报高，需人工口径）
- 交易流水反欺诈（付款后风险，属 v2）
- 实时黑名单订阅（demo 用离线快照，标注 `snapshot_date`）
- 出口管制商品分类（双用途判定需法务规则库）
- 机器学习评分（v0.1 必须完全可解释，一行一行能讲）

## 9. 演示时必须展示的「可辩护性」

1. 每条结论下方列出：命中规则 ID → 证据 → 原始来源链接/快照时间。
2. `manual_review` 必须显示**缺什么证据**，而不是「模型不确定」。
3. 风控人员可以一键推翻，理由必填，写入审计。

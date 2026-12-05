# 贸易制裁 & 海关数据获取脚本

只依赖 Python 3.9+ 标准库（解析 Excel 时可选安装 `openpyxl` / `xlrd`）。
所有脚本输出 UTF-8 JSON，默认写到 `data/output/`，可用 `--out` 指定路径。

| 脚本 | 数据源 | 是否需要 Key | 实测状态 (2026-12-05) |
|---|---|---|---|
| `opensanctions_fetch.py` | OpenSanctions 制裁实体 | bulk 模式不需要；api 模式需 `OPENSANCTIONS_API_KEY` | 批量文件可访问 ✅ |
| `comtrade_fetch.py` | UN Comtrade | 可选 `COMTRADE_API_KEY`（无 Key 每次最多 500 条） | 预览接口可用 ✅ |
| `eurostat_comext_fetch.py` | Eurostat Comext DS-045409 | 不需要 | 可用 ✅ |
| `china_customs_fetch.py` | 中国海关统计平台 | — | 网站有 JS 反爬 (HTTP 412) + 验证码，**不能自动抓取**，改为解析手工导出文件，或用 Comtrade 中国申报数据替代 |

## 快速开始

```bash
cd /Users/liziyang/Desktop/Project/Project

# 1) 制裁：涉及俄罗斯、且制裁理由/名称提到半导体或石油的实体
python3 opensanctions_fetch.py --countries cn --keywords semiconductor,microelectronic,petroleum

# 2) UN Comtrade：中国 2023 年对美、德出口 HS 8541/8542
python3 comtrade_fetch.py --reporters CHN --partners USA,DEU --hs 8541,8542 --flows X --periods 2023

# 3) Eurostat：德国、法国 自中国进口/出口 HS 8541/8542，2022-2023
python3 eurostat_comext_fetch.py --reporters DE,FR --partners CN --products 8541,8542 --flows 1,2 --time 2022,2023

# 4) 中国海关：先检测，再解析手工导出文件；或用 Comtrade 替代
python3 china_customs_fetch.py probe
python3 china_customs_fetch.py parse ~/Downloads/海关导出.csv
python3 china_customs_fetch.py comtrade --partners USA --hs 8541 --flows X --periods 2023
```

每个脚本 `-h` 查看全部参数。

## 注意事项

- **OpenSanctions 许可**：数据为 CC BY-NC 4.0，非商业免费；用于公司业务系统（商业用途）需购买许可：https://www.opensanctions.org/licensing/
- **OpenSanctions 不是商品管制清单**：它列的是被制裁的公司/个人/船舶等。"商品"维度是靠关键词匹配制裁理由文本实现的，只能作为辅助。HS 编码级别的禁运/两用物项清单需要另接 EU 两用物项清单、EU 833/2014 附件、美国 EAR 等。
- `sanctions` 批量文件约 80MB，首次运行会下载到 `data/raw/`，24 小时内复用缓存（`--cache-hours` 可调）。
- **Comtrade**：金额单位为美元；无 Key 时单次最多 500 条，超出会给出警告，可用 `--batch-periods 1` 拆分，或去 https://comtradedeveloper.un.org 免费注册 Key 后 `export COMTRADE_API_KEY=...`。
- **Eurostat**：金额单位为欧元；不允许无过滤整库下载，查询过大时用 `--split-by reporter|product` 拆分。当年数据为部分期间。
- **中国海关**：导出文件列名若未被识别，会保存在每条记录的 `extra` 字段并在终端提示，可在脚本 `HEADER_ALIASES` 中补充。

# 贸易数据 RAG

把 `data_scraping` 抓下来的数据（OpenSanctions 制裁实体、UN Comtrade、Eurostat Comext）切片，用 BAAI/bge-m3 转成向量，存进 Chroma，然后检索。
PDF、DOCX、TXT 等普通文档也可以入库。

嵌入模型（bge-m3）和重排模型（bge-reranker-v2-m3）都**调用在线接口**，不在本机运行，不需要下载模型。

所有命令都在 `rag` 目录下运行：

```bash
cd ~/Desktop/Project/rag
```

---

## 1. 准备

### 1.1 依赖

| 包 | 什么时候需要 |
|---|---|
| `chromadb` | 入库、查询、`stats`（只是数据库，不跑模型） |
| `docling` | 只有入库 PDF/DOCX 等普通文档时才需要 |

`python3 main.py chunk` 测试 JSON 切片时，这两个都不需要。

### 1.2 API Key（硅基流动，bge-m3 免费）

到 https://cloud.siliconflow.cn 注册并创建 API Key，然后：

```bash
export EMBED_API_KEY="你的key"
```

想每次打开终端都生效，就把这一行加到 `~/.zshrc` 末尾。

可选的环境变量（不设置就用默认值）：

| 变量 | 默认值 | 说明 |
|---|---|---|
| `EMBED_API_KEY` | 无（必填） | 嵌入接口密钥 |
| `EMBED_BASE_URL` | `https://api.siliconflow.cn/v1` | 任何 OpenAI 兼容的 `/embeddings` 接口 |
| `EMBED_MODEL` | `BAAI/bge-m3` | 嵌入模型名 |
| `RERANK_API_KEY` | 沿用 `EMBED_API_KEY` | 重排接口密钥 |
| `RERANK_BASE_URL` | `https://api.siliconflow.cn/v1` | `/rerank` 接口地址 |
| `RERANK_MODEL` | `BAAI/bge-reranker-v2-m3` | 重排模型名 |

重排接口不可用时会自动跳过重排，按向量相似度返回结果，不会报错。

### 1.3 先抓数据

切片读取的是 `../data_scraping/data/output/*.json`，所以要先运行抓取脚本（见 `data_scraping/README.md`），例如：

```bash
cd ../data_scraping
python3 opensanctions_fetch.py --countries ru --keywords semiconductor,petroleum
python3 comtrade_fetch.py --reporters CHN --partners USA,DEU --hs 8541,8542 --flows X --periods 2022,2023
python3 eurostat_comext_fetch.py --reporters DE,FR --partners CN --products 8541,8542 --flows 1,2 --time 2022,2023
cd ../rag
```

---

## 2. 命令一览

| 命令 | 作用 | 需要 API Key | 需要 chromadb |
|---|---|---|---|
| `python3 main.py chunk` | 测试切片，显示前 10 条 | 否 | 否 |
| `python3 main.py ingest` | 切片 + 嵌入 + 入库 | 是 | 是 |
| `python3 main.py trade "问题"` | 查询贸易数据 | 是 | 是 |
| `python3 main.py sanction "公司名"` | 制裁筛查 | 是 | 是 |
| `python3 main.py doc "问题"` | 查询普通文档 | 是 | 是 |
| `python3 main.py stats` | 查看每个集合有多少条 | 否 | 是 |

每个命令都可以加 `-h` 查看参数，例如 `python3 main.py trade -h`。

---

## 3. 命令详解

### 3.1 `chunk`：测试切片

只切片，不调用接口、不入库。用来检查切片结果对不对。

```bash
python3 main.py chunk                          # 全部 JSON，显示前 10 条
python3 main.py chunk -n 20                    # 显示前 20 条
python3 main.py chunk --full                   # 打印完整 metadata
python3 main.py chunk ../data_scraping/data/output/xxx.json   # 只测一个文件
python3 main.py chunk 文件.pdf                  # 测试普通文档切片（需要 docling）
```

| 参数 | 说明 |
|---|---|
| `files` | 要测试的文件，可写多个；不填就用 `data_scraping/data/output` 下全部 JSON |
| `-n` | 显示几条，默认 10 |
| `--full` | 打印完整 metadata（默认只打印主要字段） |

输出会先给统计：总块数、每个集合的块数、每种类型的块数、重复 id 数、空文本数。重复 id 和空文本都应该是 0。

### 3.2 `ingest`：入库

```bash
python3 main.py ingest                         # 入库 data_scraping/data/output 下全部 JSON
python3 main.py ingest a.json b.json           # 只入库指定文件
python3 main.py ingest 文件.pdf                 # 入库普通文档，存到 default 集合（需要 docling）
python3 main.py ingest a.json 文件.pdf          # JSON 和文档可以一起入库
```

- `.json` 按 `source` 字段走对应的切片：OpenSanctions 存到 `sanctions` 集合，Comtrade 和 Eurostat 存到 `trade` 集合。
- 其他格式（PDF、DOCX、TXT…）用 docling 切片，存到 `default` 集合。
- 同一份数据重复入库会覆盖旧记录，不会产生重复。
- 向量缓存在 `.embed_cache.json`，同样的文本不会重复请求接口。

### 3.3 `trade`：查询贸易数据

先按条件过滤，再向量召回 20 条，最后重排取前 k 条。

```bash
python3 main.py trade "中国对美出口光伏电池趋势" --partner USA --hs4 8541
python3 main.py trade "德国从中国进口半导体" --dataset eurostat --reporter DE --flow import
python3 main.py trade "2023年出口金额" --reporter CHN --year 2023 -k 10
python3 main.py trade "近几年变化" --kind summary          # 只查多年汇总块
```

| 参数 | 说明 | 例子 |
|---|---|---|
| `query` | 查询内容（中英文都可以） | `"中国对美出口趋势"` |
| `--dataset` | 数据来源 | `comtrade` / `eurostat` |
| `--reporter` | 申报国（Comtrade 用 ISO3，Eurostat 用 ISO2） | `CHN` / `DE` |
| `--partner` | 伙伴国（同上） | `USA` / `CN` |
| `--flow` | 流向 | `import` / `export` |
| `--hs_code` | 完整 HS 编码 | `854140` |
| `--hs4` | HS 前 4 位 | `8541` |
| `--year` | 年份 | `2023` |
| `--kind` | 块的类型 | `record`（单条记录）/ `summary`（多年汇总） |
| `-k` | 返回几条，默认 5 | `10` |

注意国家代码：Comtrade 的数据用 ISO3（`CHN`、`USA`），Eurostat 的数据用 ISO2（`CN`、`DE`）。

### 3.4 `sanction`：制裁筛查

```bash
python3 main.py sanction "Rosneft"
python3 main.py sanction "Rosneft" --country ru
python3 main.py sanction "Huawei" --country cn -k 10
```

| 参数 | 说明 |
|---|---|
| `name` | 公司名或人名 |
| `--country` | 国家 ISO2 代码（小写大写都可以），如 `ru`、`cn` |
| `-k` | 返回几条，默认 5 |

先找名称字面命中的实体，再补充语义相似的实体。每条结果都标注是"名称字面命中"还是"语义相似"，并附 OpenSanctions 链接。
**结果只是疑似命中，必须打开链接人工核对。**

### 3.5 `doc`：查询普通文档

```bash
python3 main.py doc "EU 833/2014 对半导体出口有什么限制"
python3 main.py doc "问题" -k 5
```

在 `default` 集合（`ingest` 进去的 PDF/DOCX 等）里召回 10 条，重排后返回前 k 条（默认 3）。

### 3.6 `stats`：查看入库情况

```bash
python3 main.py stats
```

输出每个集合（`default`、`sanctions`、`trade`）有多少条。

---

## 4. 切片说明

| 数据 | 集合 | 一个块是什么 | id 格式 |
|---|---|---|---|
| OpenSanctions | `sanctions` | 一个制裁实体；制裁理由超过 1500 字会切成几段，每段都带实体名 | `os:{实体id}:{段号}` |
| UN Comtrade | `trade` | 一行记录（某年 某国→某国 某 HS 的金额、重量、数量） | `comtrade:{申报国}-{伙伴国}-{流向}-{HS}-{期间}` |
| Eurostat Comext | `trade` | 一行记录 | `eurostat:{申报国}-{伙伴国}-{流向}-{HS}-{期间}` |
| 多年汇总 | `trade` | 同一 申报国+伙伴国+流向+HS 的多年数据和同比 | `{来源}:sum:{申报国}-{伙伴国}-{流向}-{HS}` |
| 普通文档 | `default` | docling HybridChunker 切出的一段 | `doc:{文件名}:{序号}` |

贸易数据的金额单位：Comtrade 是美元，Eurostat 是欧元（metadata 里的 `currency` 字段会标明）。

---

## 5. 文件结构

```
rag/
├── main.py            统一入口（本文件里的所有命令）
├── pipeline.py        入库函数 ingest()，main.py 会调用它，不要删
├── chunk.py           切片：普通文档（docling）+ 制裁 / Comtrade / Eurostat JSON
├── embedder.py        bge-m3 在线嵌入 + Chroma 存储
├── retriever.py       检索、过滤、重排、制裁筛查
├── prompt.py          prompt 模板（原示例，未改）
├── llm.py             大模型接口（原示例，空文件）
├── chroma_db/         向量库（入库后自动生成）
├── .embed_cache.json  向量缓存（入库后自动生成）
└── _backup_original/  修改前的原始代码备份
```

## 6. 常见问题

- **`没有找到 JSON`**：`data_scraping/data/output` 是空的，先运行抓取脚本。
- **`没有设置 EMBED_API_KEY`**：先 `export EMBED_API_KEY="你的key"`。
- **`ModuleNotFoundError: chromadb`**：入库和查询需要 chromadb；只测切片用 `main.py chunk` 不需要。
- **`ModuleNotFoundError: docling`**：只有处理 PDF/DOCX 等文档时才需要 docling。
- **想清空重来**：删掉 `chroma_db/` 文件夹再重新 `ingest`；`.embed_cache.json` 可以保留，省接口费用。
- **OpenSanctions 许可**：数据是 CC BY-NC 4.0（非商业），用在公司业务系统里需要购买授权。

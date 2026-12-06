"""统一入口（在 rag 目录下运行）。

  python3 main.py chunk                        # 测试切片：显示前 10 条 chunk（不调用接口、不需要 chromadb）
  python3 main.py chunk -n 20 --full           # 显示前 20 条，并打印完整 metadata
  python3 main.py chunk ../data_scraping/data/output/xxx.json   # 只测某个文件
  python3 main.py ingest                       # 切片 + bge-m3 嵌入 + 存入 Chroma
  python3 main.py trade "中国对美出口光伏电池趋势" --partner USA --hs4 8541
  python3 main.py sanction "Rosneft" --country ru
  python3 main.py doc "你的问题"                 # 查询普通文档（default 集合）
  python3 main.py stats                        # 查看每个集合有多少条

ingest / trade / sanction / doc 需要先 export EMBED_API_KEY="你的硅基流动密钥"
"""
import argparse
import glob
import json
import os
from collections import Counter

import chunk

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_OUTPUT = os.path.join(HERE, "..", "data_scraping", "data", "output")


def default_files():
    files = sorted(glob.glob(os.path.join(DATA_OUTPUT, "*.json")))
    if not files:
        print(f"没有找到 JSON：{os.path.abspath(DATA_OUTPUT)}，请先运行 data_scraping 里的脚本")
    return files


def load_chunks(files):
    all_chunks = []
    for path in files:
        if path.endswith(".json"):
            cs = chunk.split_json_records(path)
        else:
            cs = chunk.split_into_chunk(path)
            for i, c in enumerate(cs):
                c["id"], c["collection"] = f"doc:{os.path.basename(path)}:{i}", "default"
        print(f"[chunk] {os.path.basename(path)}: {len(cs)} 块")
        all_chunks.extend(cs)
    return all_chunks


def cmd_chunk(args):
    """测试切片是否成功：只切片，不嵌入、不入库。"""
    files = args.files or default_files()
    if not files:
        return
    chunks = load_chunks(files)
    if not chunks:
        print("切片结果为空，请检查 JSON 的 source 字段和 results 内容")
        return

    print(f"\n共 {len(chunks)} 块，按集合：{dict(Counter(c['collection'] for c in chunks))}")
    kinds = Counter(c["metadata"].get("kind") or c["metadata"].get("dataset") for c in chunks)
    print(f"按类型：{dict(kinds)}")
    dup = [k for k, v in Counter(c["id"] for c in chunks).items() if v > 1]
    print(f"重复 id：{len(dup)} 个" + (f"，例如 {dup[:3]}" if dup else "（正常）"))
    empty = sum(1 for c in chunks if not c["text"].strip())
    print(f"空文本：{empty} 块" + ("" if empty else "（正常）"))

    print(f"\n========== 前 {args.n} 条 chunk ==========")
    for i, c in enumerate(chunks[: args.n]):
        print(f"\n[{i}] id={c['id']}  collection={c['collection']}  长度={len(c['text'])}字")
        print(f"text: {c['text']}")
        if args.full:
            print("metadata: " + json.dumps(c["metadata"], ensure_ascii=False, default=str))
        else:
            keys = ("dataset", "kind", "reporter", "partner", "flow", "hs_code", "year",
                    "value", "currency", "entity_id", "countries")
            print("metadata: " + json.dumps({k: c["metadata"][k] for k in keys if k in c["metadata"]},
                                            ensure_ascii=False, default=str))


def cmd_ingest(args):
    import pipeline
    files = args.files or default_files()
    if files:
        pipeline.ingest(files)


def cmd_trade(args):
    import retriever
    filters = {f: getattr(args, f) for f in ("dataset", "reporter", "partner", "flow",
                                             "hs_code", "hs4", "kind", "year")}
    for i, c in enumerate(retriever.search_trade(args.query, top_k=args.k, **filters)):
        print(f"[{i}] {c}\n")


def cmd_sanction(args):
    import retriever
    hits = retriever.screen_sanctions(args.name, args.country, top_k=args.k)
    for i, r in enumerate(hits):
        print(f"[{i}] ({r['match']}，距离 {r['distance']:.3f}) {r['text'][:300]}\n    {r['metadata'].get('url')}\n")
    print("注意：以上只是疑似命中，请打开链接人工核对。" if hits else "没有找到相关制裁实体。")


def cmd_doc(args):
    import retriever
    retrieve_chuck = retriever.retrieve(args.query, 10)
    for i, c in enumerate(retriever.rerank(args.query, retrieve_chuck, args.k)):
        print(f"[{i}] {c}\n")


def cmd_stats(args):
    import embedder
    for col in embedder.chromadb_client.list_collections():
        name = col if isinstance(col, str) else col.name
        print(f"{name}: {embedder.get_collection(name).count()} 条")


def main():
    ap = argparse.ArgumentParser(description="贸易数据 RAG")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("chunk", help="测试切片，显示前 N 条 chunk")
    p.add_argument("files", nargs="*", help="不填则用 data_scraping/data/output 下全部 JSON")
    p.add_argument("-n", type=int, default=10, help="显示几条，默认 10")
    p.add_argument("--full", action="store_true", help="打印完整 metadata")
    p.set_defaults(func=cmd_chunk)

    p = sub.add_parser("ingest", help="切片 + 嵌入 + 入库")
    p.add_argument("files", nargs="*")
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("trade", help="查询贸易数据")
    p.add_argument("query")
    for f in ("dataset", "reporter", "partner", "flow", "hs_code", "hs4", "kind"):
        p.add_argument("--" + f)
    p.add_argument("--year", type=int)
    p.add_argument("-k", type=int, default=5)
    p.set_defaults(func=cmd_trade)

    p = sub.add_parser("sanction", help="制裁筛查")
    p.add_argument("name")
    p.add_argument("--country", help="ISO2，如 ru")
    p.add_argument("-k", type=int, default=5)
    p.set_defaults(func=cmd_sanction)

    p = sub.add_parser("doc", help="查询普通文档")
    p.add_argument("query")
    p.add_argument("-k", type=int, default=3)
    p.set_defaults(func=cmd_doc)

    p = sub.add_parser("stats", help="查看各集合条数")
    p.set_defaults(func=cmd_stats)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()

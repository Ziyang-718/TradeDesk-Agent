"""入库 + 查询示例。

用法（在 rag 目录下运行）：
  export EMBED_API_KEY="你的硅基流动密钥"
  python3 pipeline.py ingest            # 把 data_scraping/data/output/*.json 切片入库
  python3 pipeline.py ingest 文件.pdf    # 也可以入库普通文档（需要 docling），存到 default 集合
  python3 pipeline.py trade "中国对美国出口半导体器件的趋势" --partner USA --hs4 8541
  python3 pipeline.py sanction "Rosneft" --country ru
"""
import argparse
import glob
import os
from collections import defaultdict

import chunk
import embedder
import retriever

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_OUTPUT = os.path.join(HERE, "..", "data_scraping", "data", "output")


def ingest(paths):
    by_collection = defaultdict(list)
    for path in paths:
        if path.endswith(".json"):
            chunks = chunk.split_json_records(path)
        else:
            chunks = chunk.split_into_chunk(path)
            name = os.path.basename(path)
            for i, c in enumerate(chunks):
                c["id"], c["collection"] = f"doc:{name}:{i}", "default"
        print(f"[chunk] {os.path.basename(path)}: {len(chunks)} 块")
        for c in chunks:
            by_collection[c["collection"]].append(c)

    for collection_name, chunks in by_collection.items():
        text_embedding = embedder.embed_texts([c["text"] for c in chunks])
        embedder.save_embeddings(chunks, text_embedding, collection_name, ids=[c["id"] for c in chunks])


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ingest")
    p.add_argument("files", nargs="*", help="不填则入库 data_scraping/data/output 下全部 JSON")
    p = sub.add_parser("trade")
    p.add_argument("query")
    for f in ("dataset", "reporter", "partner", "flow", "hs_code", "hs4", "kind"):
        p.add_argument("--" + f)
    p.add_argument("--year", type=int)
    p.add_argument("-k", type=int, default=5)
    p = sub.add_parser("sanction")
    p.add_argument("name")
    p.add_argument("--country")
    p = sub.add_parser("doc")
    p.add_argument("query")
    args = ap.parse_args()

    if args.cmd == "ingest":
        files = args.files or sorted(glob.glob(os.path.join(DATA_OUTPUT, "*.json")))
        if not files:
            print(f"没有找到 JSON：{os.path.abspath(DATA_OUTPUT)}，请先运行 data_scraping 里的脚本")
            return
        ingest(files)
    elif args.cmd == "trade":
        filters = {f: getattr(args, f) for f in ("dataset", "reporter", "partner", "flow",
                                                 "hs_code", "hs4", "kind", "year")}
        for i, c in enumerate(retriever.search_trade(args.query, top_k=args.k, **filters)):
            print(f"[{i}] {c}\n")
    elif args.cmd == "sanction":
        for i, r in enumerate(retriever.screen_sanctions(args.name, args.country)):
            print(f"[{i}] ({r['match']}，距离 {r['distance']:.3f}) {r['text'][:300]}\n    {r['metadata'].get('url')}\n")
        print("注意：以上只是疑似命中，请打开链接人工核对。")
    elif args.cmd == "doc":
        retrieve_chuck = retriever.retrieve(args.query, 10)
        for i, c in enumerate(retriever.rerank(args.query, retrieve_chuck, 3)):
            print(f"[{i}] {c}\n")


if __name__ == "__main__":
    main()

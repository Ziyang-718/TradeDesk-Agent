import json
import os
import urllib.request
from typing import Dict, List, Optional

import embedder

# rerank 也不在本机跑模型：调用 /rerank 在线接口（默认硅基流动的 BAAI/bge-reranker-v2-m3）
#   export RERANK_API_KEY=...        # 不设置时沿用 EMBED_API_KEY
#   export RERANK_BASE_URL=...       # 默认 https://api.siliconflow.cn/v1
#   export RERANK_MODEL=...          # 默认 BAAI/bge-reranker-v2-m3
# 接口出错时不重排，直接按向量相似度顺序返回。
RERANK_API_KEY = os.getenv("RERANK_API_KEY") or os.getenv("EMBED_API_KEY", "")
RERANK_BASE_URL = os.getenv("RERANK_BASE_URL", "https://api.siliconflow.cn/v1").rstrip("/")
RERANK_MODEL = os.getenv("RERANK_MODEL", "BAAI/bge-reranker-v2-m3")


#retrieve
def search(query: str, top_k: int, collection_name: str = "default",
           where: Optional[Dict] = None, where_document: Optional[Dict] = None) -> List[Dict]:
    """返回带 metadata 的结果：[{"id", "text", "metadata", "distance"}, ...]
    where:           metadata 精确过滤，如 {"$and": [{"partner": "USA"}, {"hs4": "8541"}]}
    where_document:  文本包含过滤，如 {"$contains": "Huawei"}
    """
    collection = embedder.get_collection(collection_name)
    if collection.count() == 0:
        return []
    query_embedding = embedder.embed_chunk(query)  # transfer input to vector
    results = collection.query(
        query_embeddings=[query_embedding],
        n_results=min(top_k, collection.count()),
        where=where or None,
        where_document=where_document or None,
    )
    return [{"id": i, "text": d, "metadata": m, "distance": dist}
            for i, d, m, dist in zip(results["ids"][0], results["documents"][0],
                                     results["metadatas"][0], results["distances"][0])]


def retrieve(query: str, top_k: int, collection_name: str = "default",
             where: Optional[Dict] = None, where_document: Optional[Dict] = None) -> List[str]:
    """和原来一样只返回文本列表，方便直接交给 rerank。"""
    return [r["text"] for r in search(query, top_k, collection_name, where, where_document)]

# Test
# query = "What is X-ray disease-detection?"
# retrieve_chuck = retrieve(query,5)

# for i, chunk in enumerate(retrieve_chuck):
#   print(f'[{i}] {chunk}\n')


def build_where(**filters) -> Optional[Dict]:
    """把 build_where(partner="USA", hs4="8541", year=2023) 转成 Chroma 的 where；值为 None 的忽略。"""
    conds = [{k: v} for k, v in filters.items() if v is not None and v != ""]
    if not conds:
        return None
    return conds[0] if len(conds) == 1 else {"$and": conds}


#rerank
def _rerank_scores(query: str, docs: List[str]) -> List[float]:
    body = json.dumps({"model": RERANK_MODEL, "query": query, "documents": docs,
                       "top_n": len(docs), "return_documents": False}).encode("utf-8")
    req = urllib.request.Request(
        RERANK_BASE_URL + "/rerank", data=body,
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + RERANK_API_KEY})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    scores = [0.0] * len(docs)
    for r in data.get("results") or data.get("data") or []:
        scores[r["index"]] = float(r.get("relevance_score", r.get("score", 0.0)))
    return scores


def rerank(query: str, retrieve_chuck: List[str], top_k: int) -> List[str]:
    if not retrieve_chuck:
        return []
    try:
        scores = _rerank_scores(query, retrieve_chuck)
    except Exception as e:  # 没有 key / 网络错误：保持向量检索的顺序
        print(f"[rerank] 接口不可用，跳过重排：{e}")
        return retrieve_chuck[:top_k]
    chunk_with_score_list = [(chunk, score) for chunk, score in zip(retrieve_chuck, scores)]
    chunk_with_score_list.sort(key=lambda x: x[1], reverse=True)
    return [chunk for chunk, _ in chunk_with_score_list][:top_k]

# Test
# rerank_chuck = rerank(query, retrieve_chuck, 3)
# for i, chunk in enumerate(rerank_chuck):
#   print(f'[{i}] {chunk}\n')


# ---------------------------------------------------------------- 业务检索
def search_trade(query: str, top_k: int = 5, recall_k: int = 20, **filters) -> List[str]:
    """贸易数据：先按 metadata 过滤，再向量召回 recall_k 条，最后重排取 top_k。
    可用过滤字段：dataset(comtrade/eurostat) reporter partner flow(import/export)
                 hs_code hs2 hs4 year month currency kind(record/summary)
    例：search_trade("中国对美国出口光伏电池趋势", partner="USA", hs4="8541", kind="summary")
    """
    hits = retrieve(query, recall_k, "trade", where=build_where(**filters))
    return rerank(query, hits, top_k)


def screen_sanctions(name: str, country: Optional[str] = None, top_k: int = 5) -> List[Dict]:
    """制裁筛查：名称字面命中优先，再补向量召回。结果只是“疑似命中”，必须人工核对。
    country：ISO2 小写，如 "ru"。
    """
    where = {f"c_{country.lower()}": True} if country else None
    seen, out = set(), []
    for variant in dict.fromkeys([name, name.upper(), name.title()]):
        for r in search(name, top_k, "sanctions", where=where, where_document={"$contains": variant}):
            if r["metadata"].get("entity_id") not in seen:
                seen.add(r["metadata"].get("entity_id"))
                out.append({**r, "match": "名称字面命中"})
    for r in search(name, top_k * 2, "sanctions", where=where):
        if r["metadata"].get("entity_id") not in seen:
            seen.add(r["metadata"].get("entity_id"))
            out.append({**r, "match": "语义相似"})
    return out[: max(top_k, len([o for o in out if o["match"] == "名称字面命中"]))]

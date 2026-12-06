"""嵌入 + 向量库。

嵌入模型 BAAI/bge-m3 不在本机运行，而是调用 OpenAI 兼容的 /embeddings 在线接口
（默认硅基流动 SiliconFlow，它免费提供 BAAI/bge-m3；换成别的兼容服务只要改环境变量）：
  export EMBED_API_KEY="你的密钥"
  export EMBED_BASE_URL="https://api.siliconflow.cn/v1"   # 可省略，默认就是这个
  export EMBED_MODEL="BAAI/bge-m3"                        # 可省略，默认就是这个
向量会缓存在 rag/.embed_cache.json，同样的文本不会重复请求、重复计费。
"""
import hashlib
import json
import os
import urllib.request
from typing import Dict, List, Optional

import chromadb

EMBED_API_KEY = os.getenv("EMBED_API_KEY", "")
EMBED_BASE_URL = os.getenv("EMBED_BASE_URL", "https://api.siliconflow.cn/v1").rstrip("/")
EMBED_MODEL = os.getenv("EMBED_MODEL", "BAAI/bge-m3")
BATCH_SIZE = 32

_HERE = os.path.dirname(os.path.abspath(__file__))
_CACHE_FILE = os.path.join(_HERE, ".embed_cache.json")
DB_PATH = os.path.join(_HERE, "chroma_db")

try:
    with open(_CACHE_FILE, encoding="utf-8") as f:
        _cache: Dict[str, List[float]] = json.load(f)
except (OSError, ValueError):
    _cache = {}


def _key(text: str) -> str:
    return hashlib.sha1((EMBED_MODEL + "\n" + text).encode("utf-8")).hexdigest()


def _request(batch: List[str]) -> List[List[float]]:
    if not EMBED_API_KEY:
        raise RuntimeError("没有设置 EMBED_API_KEY，无法调用 bge-m3 在线接口")
    body = json.dumps({"model": EMBED_MODEL, "input": batch}).encode("utf-8")
    req = urllib.request.Request(
        EMBED_BASE_URL + "/embeddings", data=body,
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + EMBED_API_KEY})
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read().decode("utf-8"))["data"]
    return [row["embedding"] for row in sorted(data, key=lambda r: r["index"])]


def embed_texts(texts: List[str]) -> List[List[float]]:
    """批量转向量（推荐入库时用这个，比一条条请求快很多）。"""
    missing = list(dict.fromkeys(t for t in texts if _key(t) not in _cache))
    for i in range(0, len(missing), BATCH_SIZE):
        batch = missing[i:i + BATCH_SIZE]
        for text, vec in zip(batch, _request(batch)):
            _cache[_key(text)] = vec
        print(f"[embed] {min(i + BATCH_SIZE, len(missing))}/{len(missing)}")
    if missing:
        with open(_CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(_cache, f)
    return [_cache[_key(t)] for t in texts]


def embed_chunk(chunk: str) -> List[float]:  # transfer to vector（保留原接口）
    return embed_texts([chunk])[0]


#chromadb_client = chromadb.PersistentClient(path=DB_PATH)  # 存入磁盘：rag/chroma_db
chromadb_client = chromadb.EphemeralClient()  # 存入RAM


def get_collection(name: str = "default"):
    # embedding_function=None：向量都由上面的 bge-m3 接口提供，Chroma 不再下载自带模型
    return chromadb_client.get_or_create_collection(
        name=name, embedding_function=None, metadata={"hnsw:space": "cosine"})


chromadb_collection = get_collection("default")


def _clean_metadata(meta: Dict) -> Dict:
    """Chroma 的 metadata 只接受 str/int/float/bool，去掉 None，列表转成逗号分隔字符串。"""
    out = {}
    for k, v in meta.items():
        if v is None or v == "":
            continue
        if isinstance(v, (list, tuple)):
            v = ",".join(str(x) for x in v)
        elif not isinstance(v, (str, int, float, bool)):
            v = str(v)
        out[k] = v
    return out


def save_embeddings(chunks: List[Dict], embeddings: List[List[float]],
                    collection_name: str = "default", ids: Optional[List[str]] = None) -> None:
    collection = get_collection(collection_name)
    if ids is None:
        ids = [c.get("id") or f"{collection_name}:{i}" for i, c in enumerate(chunks)]
    for i in range(0, len(chunks), 1000):  # Chroma 单次写入有上限，分批 upsert
        sl = slice(i, i + 1000)
        collection.upsert(  # upsert：重复入库会覆盖旧记录，不会出现重复
            ids=ids[sl],
            embeddings=embeddings[sl],
            documents=[c["text"] for c in chunks[sl]],
            metadatas=[_clean_metadata(c["metadata"]) for c in chunks[sl]],
        )
    print(f"[saved] {collection_name}: {len(chunks)} 条（集合共 {collection.count()} 条）")

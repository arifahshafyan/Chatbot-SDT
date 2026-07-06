"""
Embedding teks lewat OpenAI API, lalu simpan ke Qdrant Cloud (vector database).
Juga menyediakan fungsi search() untuk retrieval saat serving.
"""

import uuid
from typing import List
from openai import OpenAI
from qdrant_client import QdrantClient
from qdrant_client.http import models as qmodels

from .config import (
    OPENAI_API_KEY, EMBEDDING_MODEL, EMBEDDING_DIM,
    QDRANT_URL, QDRANT_API_KEY, COLLECTION_NAME, TOP_K,
)

client_openai = OpenAI(api_key=OPENAI_API_KEY)
client_qdrant = QdrantClient(url=QDRANT_URL, api_key=QDRANT_API_KEY)


def embed_texts(texts: List[str]) -> List[List[float]]:
    """Embed banyak teks sekaligus (batch), OpenAI API mendukung list input."""
    resp = client_openai.embeddings.create(model=EMBEDDING_MODEL, input=texts)
    return [item.embedding for item in resp.data]


def _with_context(chunk: dict) -> str:
    """Tambahkan info folder & nama file ke teks sebelum di-embed,
    supaya query seperti 'semester 5' atau nama mata kuliah lebih match
    dengan sumber yang benar-benar relevan."""
    header = f"Dokumen: {chunk['source_folder']} / {chunk['source_file']}"
    return f"{header}\n\n{chunk['text']}"


def ensure_collection():
    existing = [c.name for c in client_qdrant.get_collections().collections]
    if COLLECTION_NAME not in existing:
        client_qdrant.create_collection(
            collection_name=COLLECTION_NAME,
            vectors_config=qmodels.VectorParams(size=EMBEDDING_DIM, distance=qmodels.Distance.COSINE),
        )
        print(f"Collection '{COLLECTION_NAME}' dibuat.")
    else:
        print(f"Collection '{COLLECTION_NAME}' sudah ada, akan menambah/menimpa data.")


def upsert_chunks(chunks: List[dict], batch_size: int = 64):
    """Embed lalu upload chunk ke Qdrant, per-batch biar hemat request API."""
    ensure_collection()

    for i in range(0, len(chunks), batch_size):
        batch = chunks[i:i + batch_size]
        texts_with_context = [_with_context(c) for c in batch]
        vectors = embed_texts(texts_with_context)

        points = [
            qmodels.PointStruct(
                id=str(uuid.uuid4()),
                vector=vec,
                payload={
                    "text": c["text"],
                    "source_file": c["source_file"],
                    "source_folder": c["source_folder"],
                    "location": c["location"],
                },
            )
            for c, vec in zip(batch, vectors)
        ]
        client_qdrant.upsert(collection_name=COLLECTION_NAME, points=points)
        print(f"  upsert batch {i // batch_size + 1}: {len(points)} chunk")


def search(query: str, top_k: int = TOP_K) -> List[dict]:
    """Embed query, cari chunk paling relevan di Qdrant.
    Ambil kandidat lebih banyak dulu, lalu batasi maksimal 2 chunk per file
    supaya hasil akhir lebih beragam antar dokumen (tidak numpuk di 1 file)."""
    query_vec = embed_texts([query])[0]
    candidates = client_qdrant.query_points(
        collection_name=COLLECTION_NAME,
        query=query_vec,
        limit=top_k * 4,  # ambil lebih banyak kandidat untuk difilter
    ).points

    results = []
    per_file_count = {}
    max_per_file = 2

    for r in candidates:
        fname = r.payload["source_file"]
        if per_file_count.get(fname, 0) >= max_per_file:
            continue
        per_file_count[fname] = per_file_count.get(fname, 0) + 1
        results.append({
            "text": r.payload["text"],
            "source_file": r.payload["source_file"],
            "source_folder": r.payload["source_folder"],
            "location": r.payload["location"],
            "score": r.score,
        })
        if len(results) >= top_k:
            break

    return results

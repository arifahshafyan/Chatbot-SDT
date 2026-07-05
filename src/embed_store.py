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
        vectors = embed_texts([c["text"] for c in batch])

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
    """Embed query, cari chunk paling relevan di Qdrant."""
    query_vec = embed_texts([query])[0]
    results = client_qdrant.query_points(
        collection_name=COLLECTION_NAME,
        query=query_vec,
        limit=top_k,
    ).points

    return [
        {
            "text": r.payload["text"],
            "source_file": r.payload["source_file"],
            "source_folder": r.payload["source_folder"],
            "location": r.payload["location"],
            "score": r.score,
        }
        for r in results
    ]

"""
Embedding teks lewat OpenAI API, lalu simpan ke Qdrant Cloud (vector database).
Juga menyediakan fungsi search() untuk retrieval saat serving.
"""

import uuid
from typing import List
from openai import OpenAI
from supabase import create_client, Client

from .config import (
    OPENAI_API_KEY, EMBEDDING_MODEL, EMBEDDING_DIM,
    SUPABASE_URL, SUPABASE_SERVICE_KEY, TOP_K,
)

client_openai = OpenAI(api_key=OPENAI_API_KEY)
supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY)


def embed_texts(texts: List[str]) -> List[List[float]]:
    """Embed banyak teks sekaligus (batch), OpenAI API mendukung list input."""
    resp = client_openai.embeddings.create(model=EMBEDDING_MODEL, input=texts)
    return [item.embedding for item in resp.data]


def _with_context(chunk: dict) -> str:
    """Tambahkan info folder & nama file ke teks sebelum di-embed,
    supaya query seperti 'semester 5' atau nama mata kuliah lebih match
    dengan sumber yang benar-benar relevan."""
    header = f"Dokumen: {chunk.get('source_folder', '')} / {chunk.get('source_file', '')}"
    return f"{header}\n\n{chunk['text']}"


def ensure_collection():
    # Table creation is handled manually in Supabase via SQL Editor
    pass


def upsert_chunks(chunks: List[dict], batch_size: int = 64):
    """Embed lalu upload chunk ke Supabase, per-batch biar hemat request API."""
    ensure_collection()

    for i in range(0, len(chunks), batch_size):
        batch = chunks[i:i + batch_size]
        texts_with_context = [_with_context(c) for c in batch]
        vectors = embed_texts(texts_with_context)

        records = [
            {
                "id": str(uuid.uuid4()),
                "content": c["text"],
                "embedding": vec,
                "metadata": {
                    "source_file": c.get("source_file", ""),
                    "source_folder": c.get("source_folder", ""),
                    "location": c.get("chunk_type", c.get("location", "")),
                    "semester": c.get("semester", ""),
                },
            }
            for c, vec in zip(batch, vectors)
        ]
        
        # Upsert into supabase
        data, count = supabase.table("documents").upsert(records).execute()
        print(f"  upsert batch {i // batch_size + 1}: {len(records)} chunk")


def search(query: str, fetch_k: int = 100) -> List[dict]:
    """Embed query, cari chunk paling relevan di Supabase via RPC match_documents.
    Mengembalikan banyak kandidat (oversampling) agar rag.py bisa melakukan
    reranking dan pemotongan top_k."""
    query_vec = embed_texts([query])[0]
    
    response = supabase.rpc(
        "match_documents",
        {
            "query_embedding": query_vec,
            "match_count": fetch_k,
            "filter": {}
        }
    ).execute()
    
    candidates = response.data
    results = []
    
    # max_per_file bisa dilonggarkan karena kita butuh oversampling besar
    per_file_count = {}
    max_per_file = 15

    for r in candidates:
        meta = r.get("metadata", {})
        fname = meta.get("source_file", "")
        if per_file_count.get(fname, 0) >= max_per_file:
            continue
        per_file_count[fname] = per_file_count.get(fname, 0) + 1
        
        results.append({
            "text": r.get("content", ""),
            "source_file": fname,
            "source_folder": meta.get("source_folder", ""),
            "location": meta.get("location", meta.get("chunk_type", "")),
            "score": r.get("similarity", 0),
            "metadata": meta, # Seluruh metadata diberikan agar bisa dibaca reranker
        })

    return results

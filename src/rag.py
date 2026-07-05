"""
Inti RAG: ambil chunk relevan dari Qdrant, susun prompt dengan konteks,
lalu minta LLM (OpenAI chat model) menjawab berdasarkan konteks itu saja.
"""

from openai import OpenAI
from .config import OPENAI_API_KEY, LLM_MODEL
from .embed_store import search

client_openai = OpenAI(api_key=OPENAI_API_KEY)

SYSTEM_PROMPT = """Kamu adalah asisten informasi kurikulum Program Studi Sains Data Terapan, PENS.
Jawab pertanyaan HANYA berdasarkan konteks yang diberikan di bawah.
Jika informasi tidak ada di konteks, katakan dengan jujur bahwa kamu tidak menemukan informasinya
di dokumen, jangan mengarang jawaban.
Jawab dalam Bahasa Indonesia, singkat, jelas, dan sebutkan sumber dokumennya di akhir jawaban."""


def build_context(chunks: list[dict]) -> str:
    parts = []
    for c in chunks:
        header = f"[Sumber: {c['source_folder']} / {c['source_file']} ({c['location']})]"
        parts.append(f"{header}\n{c['text']}")
    return "\n\n---\n\n".join(parts)


def answer_question(query: str, top_k: int = 5) -> dict:
    retrieved = search(query, top_k=top_k)

    if not retrieved:
        return {
            "answer": "Maaf, aku tidak menemukan informasi terkait pertanyaan itu di dokumen kurikulum.",
            "sources": [],
        }

    context = build_context(retrieved)
    user_prompt = f"Konteks dokumen:\n{context}\n\nPertanyaan: {query}"

    resp = client_openai.chat.completions.create(
        model=LLM_MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.2,
    )

    answer = resp.choices[0].message.content

    sources = [
        {"file": c["source_file"], "folder": c["source_folder"], "location": c["location"], "score": round(c["score"], 3)}
        for c in retrieved
    ]

    return {"answer": answer, "sources": sources}

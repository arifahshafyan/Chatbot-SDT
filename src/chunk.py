"""
Chunking sederhana berbasis karakter dengan overlap, tapi tetap
mencoba memotong di batas kalimat/baris supaya chunk tidak putus
di tengah kata.
"""

from typing import List
from .extract import RawDoc
from .config import CHUNK_SIZE, CHUNK_OVERLAP


def split_text(text: str, chunk_size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> List[str]:
    text = text.strip()
    if len(text) <= chunk_size:
        return [text]

    chunks = []
    start = 0
    while start < len(text):
        end = start + chunk_size
        window = text[start:end]

        if end < len(text):
            # coba potong di newline atau titik terakhir dalam window, biar rapi
            cut = max(window.rfind("\n"), window.rfind(". "))
            if cut > chunk_size * 0.5:  # jangan potong terlalu awal
                end = start + cut + 1

        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)

        start = end - overlap if end - overlap > start else end

    return chunks


def chunk_documents(raw_docs: List[RawDoc]) -> List[dict]:
    """Ubah RawDoc jadi list of dict siap embed, tiap dict = 1 chunk + metadata."""
    chunked = []
    for doc in raw_docs:
        for idx, piece in enumerate(split_text(doc.text)):
            chunked.append({
                "text": piece,
                "source_file": doc.source_file,
                "source_folder": doc.source_folder,
                "location": doc.location,
                "chunk_index": idx,
            })
    return chunked

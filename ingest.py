"""
Jalankan script ini SEKALI (atau setiap kali dokumen berubah) DI LAPTOP KAMU,
karena dia butuh akses ke folder data lokal:
    C:\\Users\\ARIFAH SHAFYA\\Downloads\\bismillah\\data

Script ini TIDAK perlu dijalankan di Render. Server (app.py) hanya query
ke Qdrant Cloud yang datanya sudah diisi lewat script ini.

Cara pakai:
    python ingest.py
"""

from src.config import DATA_DIR
from src.extract import walk_and_extract
from src.chunk import chunk_documents
from src.embed_store import upsert_chunks


def main():
    print(f"Membaca dokumen dari: {DATA_DIR}\n")
    raw_docs = walk_and_extract(DATA_DIR)
    print(f"\nTotal bagian teks mentah terekstrak: {len(raw_docs)}")

    chunks = chunk_documents(raw_docs)
    print(f"Total chunk setelah splitting: {len(chunks)}")

    print("\nMengirim ke embedding + Qdrant...")
    upsert_chunks(chunks)

    print("\nSelesai! Index sudah siap dipakai lewat app.py / API.")


if __name__ == "__main__":
    main()

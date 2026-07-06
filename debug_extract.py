"""
Script debug: cek isi teks yang BENAR-BENAR ter-ekstrak dari satu file tertentu.
Berguna untuk memastikan apakah info seperti SKS / dosen pengampu memang
tertangkap oleh proses ekstraksi kita, atau memang tidak ada di teks yang terbaca
(misalnya karena ada di tabel dalam bentuk gambar/text box yang tidak terbaca).

Cara pakai:
    python debug_extract.py "SEMESTER 1\\RPS\\SD041102_RPS Statistika Dasar.pdf"

(path relatif dari DATA_DIR di .env, atau bisa path lengkap langsung)
"""

import sys
import os
from src.config import DATA_DIR
from src.extract import extract_file


def main():
    if len(sys.argv) < 2:
        print("Cara pakai: python debug_extract.py \"nama_folder\\nama_file.pdf\"")
        return

    rel_path = sys.argv[1]
    full_path = rel_path if os.path.isabs(rel_path) else os.path.join(DATA_DIR, rel_path)

    if not os.path.exists(full_path):
        print(f"File tidak ditemukan: {full_path}")
        return

    folder_name = os.path.basename(os.path.dirname(full_path))
    docs = extract_file(full_path, folder_name)

    print(f"\n=== Total bagian teks ter-ekstrak: {len(docs)} ===\n")
    for i, d in enumerate(docs):
        print(f"--- Bagian {i+1} | lokasi: {d.location} ---")
        print(d.text[:1500])  # tampilkan 1500 karakter pertama tiap bagian
        print()


if __name__ == "__main__":
    main()

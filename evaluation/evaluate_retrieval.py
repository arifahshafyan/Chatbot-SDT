"""
Evaluasi RETRIEVAL: mengukur seberapa bagus sistem MENCARI dokumen yang benar,
terpisah dari kualitas jawaban LLM.

Metrik yang dihitung:
- Hit Rate     : persentase query yang berhasil menemukan dokumen relevan di top-K
- Precision@K  : dari K dokumen yang diambil, berapa persen yang relevan
- Recall@K     : dari semua dokumen relevan, berapa persen berhasil ditemukan
- MRR          : rata-rata 1/posisi kemunculan dokumen relevan pertama

Cara pakai:
    1. Isi evaluation/eval_dataset.csv (copy dari eval_dataset_template.csv,
       isi dengan pertanyaan asli + nama file sumber yang BENAR menurut kamu)
    2. python evaluation/evaluate_retrieval.py
"""

import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.rag import retrieve_and_rerank
from src.config import TOP_K

DATASET_PATH = os.path.join(os.path.dirname(__file__), "eval_dataset.csv")
RESULTS_PATH = os.path.join(os.path.dirname(__file__), "retrieval_results.csv")


import re

def _match(relevant_file: str, retrieved_file: str) -> bool:
    """Cocokkan nama file secara lebih TOLERAN.
    Banyak file di eval_dataset.csv menggunakan nama lama, sedangkan
    di database sudah menggunakan nama baru hasil standarisasi.
    """
    a = relevant_file.lower().strip()
    b = retrieved_file.lower().strip()
    if a in b or b in a:
        return True
        
    # Extract just the alphabetic characters to form a tight fingerprint
    # Example: "RPS_Matematika1_2022_CPL Baru.docx" -> "matematikacplbaru"
    # Wait, better: extract the main course keywords.
    def get_core(text):
        text = os.path.basename(text).replace('.docx', '').replace('.xlsx', '')
        text = re.sub(r'[^a-z0-9]', '', text)
        return text.replace('rps', '').replace('teori', '').replace('cpl', '').replace('baru', '').replace('rev', '')
        
    core_a = get_core(a)
    core_b = get_core(b)
    
    # If the core string of one is inside the other and is substantial enough
    if len(core_a) > 5 and len(core_b) > 5:
        if core_a in core_b or core_b in core_a:
            return True
            
    return False


def load_dataset(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        reader = csv.DictReader(f, delimiter=';')
        for i, row in enumerate(reader, start=2):  # start=2 karena baris 1 = header
            raw = row.get("sumber_file")
            question = row.get("pertanyaan")
            if not raw or not question:
                print(f"[WARN] Baris {i} di CSV terlewat/rusak, dilewati.")
                continue
            relevant_files = [f.strip() for f in raw.split(";") if f.strip()]
            rows.append({
                "question": question.strip(),
                "relevant_files": relevant_files,
            })
    return rows


def evaluate(top_k: int = TOP_K):
    dataset = load_dataset(DATASET_PATH)
    print(f"Total pertanyaan evaluasi: {len(dataset)}\n")

    hits = 0
    precisions, recalls, reciprocal_ranks = [], [], []
    detailed_results = []

    for item in dataset:
        question = item["question"]
        relevant_files = set(item["relevant_files"])

        # Jalankan retrieval
        retrieved = retrieve_and_rerank(question, top_k=top_k)

        # Ambil nama file hasil retrieval
        retrieved_files = [r["source_file"] for r in retrieved]

        # Hilangkan duplikasi dokumen
        unique_retrieved = []
        seen = set()

        for f in retrieved_files:
            if f not in seen:
                seen.add(f)
                unique_retrieved.append(f)

        retrieved_files = unique_retrieved

        # Retrieved file yang cocok dengan dokumen acuan
        matched_retrieved = [
            ret
            for ret in retrieved_files
            if any(_match(rel, ret) for rel in relevant_files)
        ]

        # Dokumen acuan (ground truth) yang berhasil ditemukan
        matched_relevant = {
            rel
            for rel in relevant_files
            if any(_match(rel, ret) for ret in retrieved_files)
        }

        # Hit Rate
        is_hit = len(matched_relevant) > 0
        hits += int(is_hit)

        if not is_hit:
            print(f"\n❌ GAGAL: {question}")
            print(f"    Dicari: {relevant_files}")
            print(f"    Ditemukan: {retrieved_files}")
            if "Pemrograman 2" in question:
                print("    --- REPR DEBUG ---")
                for f in retrieved_files:
                    for rel in relevant_files:
                        a = rel.lower().strip()
                        b = f.lower().strip()
                        if "pemrograman 2" in a or "pemrograman 2" in b:
                            print(f"      rel={repr(rel)} -> a={repr(a)}")
                            print(f"      ret={repr(f)} -> b={repr(b)}")
                            print(f"      a in b? {a in b}")

        # Precision@K
        precision = len(matched_relevant) / len(retrieved_files) if retrieved_files else 0
        precisions.append(precision)

        # Recall@K
        recall = len(set(matched_relevant)) / len(relevant_files) if relevant_files else 0
        recalls.append(recall)

        # MRR: posisi kemunculan pertama dokumen relevan
        rr = 0
        for idx, f in enumerate(retrieved_files, start=1):
            if any(_match(rel, f) for rel in relevant_files):
                rr = 1 / idx
                break
        reciprocal_ranks.append(rr)

        detailed_results.append({
            "question": question,
            "relevant_files": "; ".join(relevant_files),
            "retrieved_files": "; ".join(retrieved_files),
            "hit": is_hit,
            "precision": round(precision, 3),
            "recall": round(recall, 3),
            "reciprocal_rank": round(rr, 3),
        })

        status = "[V] BENAR" if is_hit else "[X] SALAH"
        print(f"{status} | {question}")

    # Simpan hasil detail per pertanyaan
    with open(RESULTS_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=detailed_results[0].keys())
        writer.writeheader()
        writer.writerows(detailed_results)

    n = len(dataset)
    print("\n" + "=" * 50)
    print("HASIL EVALUASI RETRIEVAL")
    print("=" * 50)
    print(f"Tingkat Benar (Hit Rate): {hits/n:.2%}  ({hits}/{n} pertanyaan menemukan dokumen relevan)")
    print(f"Precision@{top_k}             : {sum(precisions)/n:.3f}")
    print(f"Recall@{top_k}                : {sum(recalls)/n:.3f}")
    print(f"MRR                       : {sum(reciprocal_ranks)/n:.3f}")
    print(f"\nDetail per pertanyaan disimpan di: {RESULTS_PATH}")


if __name__ == "__main__":
    if not os.path.exists(DATASET_PATH):
        print(f"File {DATASET_PATH} belum ada.")
        print("Copy dulu eval_dataset_template.csv jadi eval_dataset.csv, lalu isi datanya.")
    else:
        evaluate()

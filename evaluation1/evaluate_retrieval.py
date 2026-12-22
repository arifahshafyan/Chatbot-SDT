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
from src.embed_store import search
from src.config import TOP_K

DATASET_PATH = os.path.join(os.path.dirname(__file__), "eval_dataset.csv")
RESULTS_PATH = os.path.join(os.path.dirname(__file__), "retrieval_results.csv")


def _match(relevant_file: str, retrieved_file: str) -> bool:
    """Cocokkan nama file secara lebih TOLERAN: tidak peduli huruf besar/kecil,
    dan cukup salah satu jadi bagian dari yang lain. Ini supaya evaluasi tidak
    gagal cuma gara-gara beda spasi/underscore/kata tambahan (mis. '- Rev 2',
    'RPS' vs tanpa 'RPS'), yang sering terjadi karena penamaan file asli tidak
    selalu persis sama dengan yang ditulis manual di eval_dataset.csv."""
    a = relevant_file.lower().strip()
    b = retrieved_file.lower().strip()
    return a in b or b in a


def load_dataset(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for i, row in enumerate(reader, start=2):  # start=2 karena baris 1 = header
            raw = row.get("relevant_files")
            question = row.get("question")
            if not raw or not question:
                print(f"[WARN] Baris {i} di CSV terlewat/rusak (cek koma yang tidak diapit tanda kutip), dilewati.")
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

        retrieved = search(question, top_k=top_k)
        retrieved_files = [r["source_file"] for r in retrieved]

        # Hit Rate: apakah minimal 1 dokumen relevan muncul di hasil?
        found_relevant = [f for f in retrieved_files if any(_match(rel, f) for rel in relevant_files)]
        is_hit = len(found_relevant) > 0
        hits += int(is_hit)

        # Precision@K
        precision = len(found_relevant) / len(retrieved_files) if retrieved_files else 0
        precisions.append(precision)

        # Recall@K
        recall = len(set(found_relevant)) / len(relevant_files) if relevant_files else 0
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

        status = "✅ BENAR" if is_hit else "❌ SALAH"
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

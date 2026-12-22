"""
Evaluasi GENERATION pakai library RAGAS asli (bukan custom LLM-judge).
Skor yang dihasilkan dalam skala 0-1 (bukan 1-5 seperti script custom kita).

Install dulu:
    pip install ragas datasets

Cara pakai:
    python evaluation/evaluate_ragas.py
"""

import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.rag import answer_question, build_context, retrieve_and_rerank
from src.embed_store import search

from datasets import Dataset
from ragas import evaluate
from ragas.metrics import faithfulness, context_precision, context_recall

DATASET_PATH = os.path.join(os.path.dirname(__file__), "eval_dataset.csv")
RESULTS_PATH = os.path.join(os.path.dirname(__file__), "ragas_results.csv")


def build_ragas_dataset():
    with open(DATASET_PATH, encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f, delimiter=';') if r.get("pertanyaan")]

    questions, answers, contexts_list, ground_truths, intents = [], [], [], [], []

    for row in rows:
        question = row["pertanyaan"].strip()
        ground_truth = (row.get("jawaban_benar") or "").strip()
        intent = (row.get("kategori") or "Lainnya").strip()
        if not ground_truth:
            continue  # RAGAS butuh ground_truth untuk context_recall & correctness

        result = answer_question(question)
        retrieved_chunks = retrieve_and_rerank(question, top_k=5)
        contexts = [c["text"] for c in retrieved_chunks]

        questions.append(question)
        answers.append(result["answer"])
        contexts_list.append(contexts)
        ground_truths.append(ground_truth)
        intents.append(intent)
        print(f"[V] [{intent}] {question}")

    dataset = Dataset.from_dict({
        "question": questions,
        "answer": answers,
        "contexts": contexts_list,
        "ground_truth": ground_truths,
    })
    return dataset, intents


def main():
    print("Menyiapkan dataset dari eval_dataset.csv...\n")
    dataset, intents = build_ragas_dataset()
    print(f"\nTotal data untuk RAGAS: {len(dataset)}")

    print("\nMenjalankan evaluasi RAGAS (faithfulness, answer_relevancy, context_precision, context_recall)...")
    result = evaluate(
        dataset,
        metrics=[faithfulness, context_precision, context_recall],
    )

    df = result.to_pandas()
    df["intent"] = intents
    df.to_csv(RESULTS_PATH, index=False)

    print("\n" + "=" * 50)
    print("HASIL EVALUASI RAGAS KESELURUHAN (skala 0-1)")
    print("=" * 50)
    print(result)

    print("\n" + "=" * 50)
    print("BREAKDOWN SKOR PER INTENT")
    print("=" * 50)
    metric_cols = [c for c in ["faithfulness", "context_precision", "context_recall"] if c in df.columns]
    summary = df.groupby("intent")[metric_cols].mean().round(3)
    print(summary)
    summary.to_csv(RESULTS_PATH.replace(".csv", "_per_intent.csv"))

    print(f"\nDetail per pertanyaan disimpan di : {RESULTS_PATH}")
    print(f"Ringkasan per intent disimpan di  : {RESULTS_PATH.replace('.csv', '_per_intent.csv')}")


if __name__ == "__main__":
    main()

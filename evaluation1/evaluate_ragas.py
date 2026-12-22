"""
Evaluasi menggunakan library RAGAS v0.4.x (https://docs.ragas.io/)
Output skor 0-1 standar riset untuk: Faithfulness, Answer Relevancy, Answer Correctness.

Cara pakai:
    python evaluation/evaluate_ragas.py

Kompatibel dengan ragas 0.4.x — menggunakan llm_factory & embedding_factory baru.
"""

import os
import sys
import csv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ── Cek dependensi ────────────────────────────────────────────────────────────
try:
    import ragas
    from datasets import Dataset
    print(f"[INFO] ragas versi: {ragas.__version__}")
except ImportError:
    print("[ERROR] Library belum terinstall. Jalankan: pip install ragas datasets")
    sys.exit(1)

# ── Import API ragas 0.4.x ────────────────────────────────────────────────────
import warnings
warnings.filterwarnings('ignore', category=DeprecationWarning)

try:
    from ragas import evaluate
    from ragas.llms import llm_factory
    from ragas.embeddings import embedding_factory
    from ragas.metrics import (
        Faithfulness,
        AnswerRelevancy,
        AnswerCorrectness,
    )
    import openai as _openai
except ImportError as e:
    print(f"[ERROR] Import gagal: {e}")
    print("Pastikan: pip install ragas>=0.4 openai langchain-openai")
    sys.exit(1)

from src.rag import answer_question
from src.embed_store import search
from src.config import OPENAI_API_KEY

DATASET_PATH = os.path.join(os.path.dirname(__file__), "eval_dataset.csv")
RESULTS_PATH = os.path.join(os.path.dirname(__file__), "ragas_results.csv")


def load_dataset(path: str) -> list:
    rows = []
    with open(path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            question = (row.get("question") or "").strip()
            expected = (row.get("expected_answer") or "").strip()
            if question:
                rows.append({"question": question, "ground_truth": expected})
    return rows


def build_ragas_dataset(rows: list) -> dict:
    """
    Jalankan RAG pipeline untuk setiap pertanyaan dan kumpulkan:
    - question     : pertanyaan asli
    - answer       : jawaban dari RAG system
    - contexts     : list of string (teks chunk yang diambil)
    - ground_truth : expected answer dari dataset
    """
    questions, answers, contexts_list, ground_truths = [], [], [], []

    total = len(rows)
    for i, row in enumerate(rows, start=1):
        question = row["question"]
        ground_truth = row["ground_truth"]

        print(f"[{i:02d}/{total}] {question}")

        # Jalankan RAG
        result = answer_question(question)
        answer = result["answer"]

        # Ambil teks chunk (RAGAS butuh list of str per question)
        retrieved = search(question, top_k=8)
        ctx_texts = [c["text"] for c in retrieved] if retrieved else ["tidak ada konteks"]

        questions.append(question)
        answers.append(answer)
        contexts_list.append(ctx_texts)
        ground_truths.append(ground_truth if ground_truth else "tidak ada jawaban referensi")

        print(f"   ↳ {answer[:90]}{'...' if len(answer) > 90 else ''}")

    return {
        "question":     questions,
        "answer":       answers,
        "contexts":     contexts_list,
        "ground_truth": ground_truths,
    }


def _safe_mean(result_obj, key: str) -> float:
    """Ambil skor rata-rata dari EvaluationResult RAGAS — robust untuk list/float/None."""
    try:
        val = result_obj[key]
        if isinstance(val, (list, tuple)):
            nums = [float(v) for v in val if v is not None]
            return sum(nums) / len(nums) if nums else float("nan")
        if val is None:
            return float("nan")
        return float(val)
    except Exception:
        return float("nan")


def run_ragas_evaluation():
    print(f"\nMemuat dataset dari: {DATASET_PATH}")
    rows = load_dataset(DATASET_PATH)
    print(f"Total pertanyaan: {len(rows)}\n")

    # ── Bangun dataset RAG ────────────────────────────────────────────────────
    print("Menjalankan RAG pipeline untuk semua pertanyaan...")
    print("-" * 60)
    data = build_ragas_dataset(rows)
    dataset = Dataset.from_dict(data)

    # ── Setup LLM & Embeddings via factory (ragas 0.4.x) ─────────────────────
    print("\n" + "-" * 60)
    print("Inisialisasi LLM dan Embeddings untuk RAGAS...")
    openai_client = _openai.OpenAI(api_key=OPENAI_API_KEY)
    llm = llm_factory("gpt-4o-mini", client=openai_client)
    emb = embedding_factory("openai", client=openai_client)

    metrics = [
        Faithfulness(llm=llm),
        AnswerRelevancy(llm=llm, embeddings=emb),
        AnswerCorrectness(llm=llm, embeddings=emb),
    ]

    # ── Jalankan evaluasi RAGAS ───────────────────────────────────────────────
    print("Menjalankan evaluasi RAGAS...")
    print("-" * 60)
    result = evaluate(
        dataset=dataset,
        metrics=metrics,
        raise_exceptions=False,  # jangan crash karena 1 soal error
        show_progress=True,
    )

    # ── Tampilkan ringkasan ───────────────────────────────────────────────────
    # Cari nama kolom yang mungkin berbeda antar versi
    KEY_CANDIDATES = {
        "faithfulness":       ["faithfulness", "Faithfulness"],
        "answer_relevancy":   ["answer_relevancy", "AnswerRelevancy", "answer_relevance"],
        "answer_correctness": ["answer_correctness", "AnswerCorrectness"],
    }

    def get_score(label: str) -> float:
        for k in KEY_CANDIDATES.get(label, [label]):
            try:
                v = _safe_mean(result, k)
                if v == v:   # bukan NaN
                    return v
            except Exception:
                continue
        return float("nan")

    f_score = get_score("faithfulness")
    r_score = get_score("answer_relevancy")
    c_score = get_score("answer_correctness")

    def fmt(v: float) -> str:
        return f"{v:.4f}" if v == v else "N/A (error saat hitung, lihat log di atas)"

    print("\n" + "=" * 60)
    print("HASIL EVALUASI RAGAS (skala 0.0 – 1.0)")
    print("=" * 60)
    print(f"Faithfulness       : {fmt(f_score)}")
    print(f"Answer Relevancy   : {fmt(r_score)}")
    print(f"Answer Correctness : {fmt(c_score)}")
    print("=" * 60)
    print("\nKeterangan skor:")
    print("  Faithfulness      = seberapa setia jawaban pada konteks (tidak halusinasi)")
    print("  Answer Relevancy  = seberapa relevan jawaban dengan pertanyaan")
    print("  Answer Correctness= seberapa cocok jawaban dengan ground_truth")

    # ── Simpan detail ke CSV ──────────────────────────────────────────────────
    try:
        df = result.to_pandas()
        df.to_csv(RESULTS_PATH, index=False, encoding="utf-8")
        print(f"\nDetail per pertanyaan disimpan ke: {RESULTS_PATH}")
    except Exception as e:
        print(f"\n[WARN] Gagal simpan CSV detail: {e}")

    return result


if __name__ == "__main__":
    if not os.path.exists(DATASET_PATH):
        print(f"[ERROR] File tidak ditemukan: {DATASET_PATH}")
        print("Pastikan evaluation/eval_dataset.csv sudah ada.")
        sys.exit(1)

    run_ragas_evaluation()

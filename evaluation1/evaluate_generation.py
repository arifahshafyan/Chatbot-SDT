"""
Evaluasi GENERATION: mengukur kualitas jawaban akhir LLM, pakai pendekatan
"LLM-as-judge" (LLM menilai LLM lain) - umum dipakai di riset RAG (mis. RAGAS).

Metrik yang dihitung (skala 1-5, dinilai oleh GPT-4o-mini sebagai juri):
- Faithfulness      : apakah jawaban sesuai konteks yang diambil (bukan mengarang)
- Answer Relevancy   : apakah jawaban benar-benar menjawab pertanyaan
- Answer Correctness : apakah jawaban cocok dengan expected_answer (kalau diisi)

Cara pakai:
    python evaluation/evaluate_generation.py

Catatan: script ini memanggil API OpenAI 2x per pertanyaan (1x untuk jawab,
1x untuk menilai) - siapkan sedikit budget API kalau dataset besar.
"""

import csv
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.rag import answer_question
from src.config import OPENAI_API_KEY, LLM_MODEL
from openai import OpenAI

client = OpenAI(api_key=OPENAI_API_KEY)

DATASET_PATH = os.path.join(os.path.dirname(__file__), "eval_dataset.csv")
RESULTS_PATH = os.path.join(os.path.dirname(__file__), "generation_results.csv")

JUDGE_PROMPT = """Kamu adalah evaluator yang menilai kualitas jawaban chatbot RAG.
Berikan skor 1-5 (5 = terbaik) untuk 3 aspek berikut, dan balas HANYA dalam format JSON,
tanpa teks lain:

{{
  "faithfulness": <1-5>,
  "faithfulness_reason": "<alasan singkat>",
  "answer_relevancy": <1-5>,
  "answer_relevancy_reason": "<alasan singkat>",
  "answer_correctness": <1-5 atau null jika tidak ada expected_answer>,
  "answer_correctness_reason": "<alasan singkat>"
}}

Definisi:
- faithfulness: apakah jawaban HANYA berisi klaim yang didukung oleh konteks (tidak mengarang)
- answer_relevancy: apakah jawaban relevan dan langsung menjawab pertanyaan
- answer_correctness: apakah jawaban cocok secara makna dengan expected_answer

Pertanyaan: {question}

Konteks yang diambil sistem:
{context}

Jawaban chatbot:
{answer}

Expected answer (kunci jawaban, mungkin kosong): {expected_answer}
"""
with open(DATASET_PATH, encoding="utf-8") as f:
    dataset = list(csv.DictReader(f))

print("Jumlah data :", len(dataset))

for i, row in enumerate(dataset, start=2):   # +2 karena header
    if row.get("expected_answer") is None:
        print(f"\n===== BARIS {i} =====")
        print(row)
        
for i, row in enumerate(dataset):
    if row.get("question") is None:
        print("Question kosong pada baris", i+2)

    if row.get("relevant_files") is None:
        print("Relevant file kosong pada baris", i+2)

    if row.get("expected_answer") is None:
        print("Expected answer kosong pada baris", i+2)

def judge_answer(question, context, answer, expected_answer):
    prompt = JUDGE_PROMPT.format(
        question=question, context=context, answer=answer,
        expected_answer=expected_answer or "(tidak ada)"
    )
    resp = client.chat.completions.create(
        model=LLM_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
    )
    raw = resp.choices[0].message.content.strip()
    raw = raw.replace("```json", "").replace("```", "").strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        print(f"[WARN] Gagal parse hasil juri: {raw[:200]}")
        return {"faithfulness": None, "answer_relevancy": None, "answer_correctness": None}


def evaluate():
    with open(DATASET_PATH, encoding="utf-8") as f:
        dataset = list(csv.DictReader(f))

    print(f"Total pertanyaan evaluasi: {len(dataset)}\n")
    results = []

    for item in dataset:
        question = item["question"].strip()
        expected_answer = item.get("expected_answer", "").strip()

        rag_result = answer_question(question)
        answer = rag_result["answer"]
        context = "\n---\n".join(
            f"[{s['folder']}/{s['file']}]" for s in rag_result["sources"]
        )

        judged = judge_answer(question, context, answer, expected_answer)

        results.append({
            "question": question,
            "answer": answer,
            "expected_answer": expected_answer,
            "faithfulness": judged.get("faithfulness"),
            "answer_relevancy": judged.get("answer_relevancy"),
            "answer_correctness": judged.get("answer_correctness"),
        })
        print(f"✔ {question}")
        print(f"   faithfulness={judged.get('faithfulness')} "
              f"relevancy={judged.get('answer_relevancy')} "
              f"correctness={judged.get('answer_correctness')}")

    with open(RESULTS_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=results[0].keys())
        writer.writeheader()
        writer.writerows(results)

    def avg(key):
        vals = [r[key] for r in results if r[key] is not None]
        return sum(vals) / len(vals) if vals else None

    print("\n" + "=" * 50)
    print("HASIL EVALUASI GENERATION (skala 1-5)")
    print("=" * 50)
    f_avg = avg("faithfulness")
    r_avg = avg("answer_relevancy")
    c_avg = avg("answer_correctness")
    print(f"Faithfulness      : {f_avg:.2f}" if f_avg is not None else "Faithfulness      : -")
    print(f"Answer Relevancy  : {r_avg:.2f}" if r_avg is not None else "Answer Relevancy  : -")
    print(f"Answer Correctness: {c_avg:.2f}" if c_avg is not None else "Answer Correctness: -")
    print(f"\nDetail per pertanyaan disimpan di: {RESULTS_PATH}")


if __name__ == "__main__":
    if not os.path.exists(DATASET_PATH):
        print(f"File {DATASET_PATH} belum ada. Copy dulu dari eval_dataset_template.csv")
    else:
        evaluate()

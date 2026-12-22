"""
Tes otomatis chatbot RAG tanpa copy-paste pertanyaan satu per satu.

Cara pakai:
    python tes_otomatis.py                     # pakai tes_data_mining.csv
    python tes_otomatis.py file_lain.csv       # pakai file CSV lain
    python tes_otomatis.py --judge             # + nilai otomatis pakai LLM
    python tes_otomatis.py --judge --no-save   # tampilkan saja, tidak simpan CSV

Format CSV (baris pertama = header, pakai koma):
    pertanyaan,jawaban_benar,sesi

- kolom "jawaban_benar" boleh dikosongkan (tidak dinilai).
- kolom "sesi" dipakai untuk mengelompokkan pertanyaan dalam SATU percakapan.
  Pertanyaan dengan "sesi" sama akan saling mewarisi konteks (history),
  sehingga pertanyaan lanjutan seperti "materi minggu ke-1?" tetap nyambung
  ke mata kuliah yang sedang dibahas.
"""

import argparse
import csv
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from src.rag import answer_question

DEFAULT_INPUT = "tes_data_mining.csv"
DEFAULT_OUTPUT = os.path.join("output", "tes_hasil.csv")


def _judge(question, expected, answer, client_openai, model):
    """Nilai jawaban bot vs jawaban benar pakai LLM. Return (COCOK/TIDAK, alasan)."""
    prompt = (
        "Nilai apakah JAWABAN BOT secara makna cocok dengan JAWABAN BENAR untuk PERTANYAAN berikut.\n"
        "Balas HANYA JSON: {\"cocok\": \"COCOK\" atau \"TIDAK\", \"alasan\": \"<singkat>\"}\n\n"
        f"PERTANYAAN: {question}\n"
        f"JAWABAN BENAR: {expected}\n"
        f"JAWABAN BOT: {answer}\n"
    )
    try:
        resp = client_openai.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0,
            max_tokens=120,
        )
        raw = resp.choices[0].message.content.strip()
        raw = raw.replace("```json", "").replace("```", "").strip()
        data = json.loads(raw)
        return data.get("cocok", "?"), data.get("alasan", "")
    except Exception as e:
        return "?", f"(gagal menilai: {e})"


def main():
    parser = argparse.ArgumentParser(description="Tes otomatis chatbot RAG")
    parser.add_argument("input", nargs="?", default=DEFAULT_INPUT, help="file CSV pertanyaan")
    parser.add_argument("--judge", action="store_true", help="nilai otomatis pakai LLM")
    parser.add_argument("--no-save", action="store_true", help="jangan simpan hasil ke CSV")
    parser.add_argument("--top-k", type=int, default=15, help="jumlah chunk konteks (default 15)")
    args = parser.parse_args()

    if not os.path.exists(args.input):
        print(f"[ERROR] File tidak ditemukan: {args.input}")
        sys.exit(1)

    with open(args.input, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    if not rows:
        print("[ERROR] CSV kosong.")
        sys.exit(1)

    client_openai = None
    judge_model = os.getenv("LLM_MODEL", "gpt-4o-mini")
    if args.judge:
        from openai import OpenAI
        from src.config import OPENAI_API_KEY
        client_openai = OpenAI(api_key=OPENAI_API_KEY)

    # history per sesi
    sessions: dict[str, list] = {}
    results = []

    print(f"Menjalankan {len(rows)} pertanyaan dari '{args.input}'...\n")

    for i, row in enumerate(rows, 1):
        question = (row.get("pertanyaan") or "").strip()
        expected = (row.get("jawaban_benar") or "").strip()
        sesi = (row.get("sesi") or "default").strip() or "default"
        if not question:
            continue

        history = sessions.setdefault(sesi, [])

        t0 = time.time()
        try:
            res = answer_question(question, top_k=args.top_k, history=history)
            answer = res.get("answer", "")
            sources = [s.get("file", "") for s in res.get("sources", [])]
        except Exception as e:
            answer = f"[ERROR] {e}"
            sources = []
        elapsed = round(time.time() - t0, 2)

        # simpan turn ke history sesi
        history.append({"role": "user", "content": question})
        history.append({"role": "assistant", "content": answer})

        verdict, reason = "", ""
        if args.judge and expected and client_openai:
            verdict, reason = _judge(question, expected, answer, client_openai, judge_model)

        results.append({
            "no": i,
            "sesi": sesi,
            "pertanyaan": question,
            "jawaban_benar": expected,
            "jawaban_bot": answer,
            "sumber": "; ".join(sources),
            "waktu_detik": elapsed,
            "verdict": verdict,
            "alasan_penilaian": reason,
        })

        print("=" * 90)
        print(f"[{i}] ({sesi}) {question}")
        print(f"    Sumber : {', '.join(sources) if sources else '-'}")
        print(f"    Jawab  : {answer}")
        if verdict:
            print(f"    Nilai  : {verdict} — {reason}")
        print(f"    Waktu  : {elapsed}s")

    # ringkasan
    print("\n" + "=" * 90)
    if args.judge:
        cocok = sum(1 for r in results if r["verdict"] == "COCOK")
        dinilai = sum(1 for r in results if r["verdict"] in ("COCOK", "TIDAK"))
        print(f"RINGKASAN: {cocok}/{dinilai} dinilai COCOK.")
    else:
        print(f"RINGKASAN: {len(results)} pertanyaan selesai. (pakai --judge untuk penilaian otomatis)")

    if not args.no_save:
        os.makedirs(os.path.dirname(DEFAULT_OUTPUT), exist_ok=True)
        fieldnames = ["no", "sesi", "pertanyaan", "jawaban_benar", "jawaban_bot",
                      "sumber", "waktu_detik", "verdict", "alasan_penilaian"]
        with open(DEFAULT_OUTPUT, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(results)
        print(f"Hasil lengkap disimpan di: {DEFAULT_OUTPUT}")


if __name__ == "__main__":
    main()

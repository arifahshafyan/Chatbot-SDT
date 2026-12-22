# RAG Kurikulum Sains Data Terapan — PENS

Pipeline: **Ekstraksi dokumen → Chunking → Embedding (OpenAI) → Vector DB (Qdrant Cloud) → RAG → API (FastAPI) → Deploy (Render)**

## 1. Struktur folder

```
rag-kurikulum/
├── src/
│   ├── config.py        # semua konfigurasi & env var
│   ├── extract.py        # ekstrak teks dari PDF/DOCX/PPTX/XLSX
│   ├── chunk.py           # potong teks jadi chunk + overlap
│   ├── embed_store.py    # embedding + upsert/search ke Qdrant
│   └── rag.py              # retrieval + prompt + panggil LLM
├── ingest.py              # script build index (jalan sekali di laptop)
├── app.py                  # FastAPI server untuk serving
├── requirements.txt
├── render.yaml            # config deploy Render
└── .env.example
```

## 2. Setup awal (di laptop)

```bash
python -m venv venv
venv\Scripts\activate        # Windows
pip install -r requirements.txt
copy .env.example .env
```

Isi `.env`:
- `OPENAI_API_KEY` → dari https://platform.openai.com/api-keys (perlu isi saldo/billing karena berbayar)
- `QDRANT_URL` & `QDRANT_API_KEY` → daftar gratis di https://cloud.qdrant.io, buat cluster baru, copy dari dashboard
- `DATA_DIR` → sudah default ke `C:\Users\ARIFAH SHAFYA\Downloads\bismillah\data`, sesuaikan kalau pindah folder

## 3. Build vector index (ingest)

Ini yang membaca semua dokumen kamu (RPS, mata kuliah per semester, dst), lalu mengubahnya jadi vector dan menyimpannya ke Qdrant Cloud:

```bash
python ingest.py
```

Output akan menunjukkan berapa file terbaca, berapa chunk dihasilkan, dan progres upload. Jalankan ulang script ini setiap kali dokumen kurikulum di folder tersebut berubah/ditambah — data lama akan tertimpa kalau ID sama, tapi karena ID di-generate baru (`uuid4`) tiap run, chunk lama bisa terduplikasi. Untuk re-ingest bersih, hapus dulu collection di dashboard Qdrant sebelum run ulang.

## 4. Coba lokal dulu sebelum deploy

```bash
uvicorn app:app --reload
```

Buka http://127.0.0.1:8000/docs untuk test endpoint `/ask` langsung dari Swagger UI, atau lewat curl:

```bash
curl -X POST http://127.0.0.1:8000/ask ^
  -H "Content-Type: application/json" ^
  -d "{\"query\": \"Apa saja mata kuliah pilihan yang tersedia?\"}"
```

## 5. Push ke GitHub

```bash
git init
git add .
git commit -m "Initial commit: RAG pipeline kurikulum Sains Data Terapan"
git branch -M main
git remote add origin https://github.com/<username>/<repo-name>.git
git push -u origin main
```

**Penting:** file `.env` dan folder `data/` sudah di-ignore lewat `.gitignore` — jangan sampai ter-push, karena berisi API key dan dokumen internal kampus.

## 6. Deploy ke Render

1. Buka https://dashboard.render.com → **New** → **Web Service**
2. Connect ke repo GitHub yang baru kamu push
3. Render akan otomatis mendeteksi `render.yaml`. Kalau tidak, isi manual:
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `uvicorn app:app --host 0.0.0.0 --port $PORT`
4. Di tab **Environment**, isi secret yang di `render.yaml` ditandai `sync: false`:
   - `OPENAI_API_KEY`
   - `QDRANT_URL`
   - `QDRANT_API_KEY`
5. Deploy. Setelah selesai, kamu akan dapat URL publik seperti `https://rag-kurikulum-sains-data-pens.onrender.com`
6. Test: `POST https://<url-render>/ask` dengan body `{"query": "..."}`

## 7. Alur data secara keseluruhan

```
Laptop kamu (folder data lokal)
   │  (ingest.py — dijalankan manual)
   ▼
Ekstraksi teks (PDF/DOCX/PPTX/XLSX) ──▶ Chunking ──▶ Embedding (OpenAI API)
                                                             │
                                                             ▼
                                                     Qdrant Cloud (vector DB)
                                                             ▲
                                                             │  (search saat ada query)
Render (app.py, FastAPI)  ◀── request /ask ── User / Frontend
   │
   └──▶ retrieve top-k chunk dari Qdrant ──▶ susun prompt ──▶ OpenAI Chat API ──▶ jawaban + sumber
```

## 8. Tips lanjutan untuk skripsi/proyek

- **Evaluasi retrieval:** siapkan ~20 pertanyaan uji manual (misal "berapa SKS mata kuliah X di semester 3?") dan cek apakah chunk yang diambil relevan — ini bisa jadi bagian evaluasi di laporan.
- **Reranking (opsional, kualitas lebih baik):** setelah top-k dari Qdrant, bisa tambah reranker (misal Cohere Rerank) sebelum masuk ke LLM.
- **Biaya:** `text-embedding-3-small` dan `gpt-4o-mini` termasuk paling murah di OpenAI — cocok untuk skripsi dengan budget terbatas. Pantau usage di https://platform.openai.com/usage.
- **Kalau mau full-gratis tanpa API berbayar:** bisa ganti `embed_store.py` dan `rag.py` pakai model open-source lewat Hugging Face (misal `sentence-transformers` untuk embedding + model lokal untuk LLM), tapi kualitas jawaban biasanya lebih rendah dibanding GPT.

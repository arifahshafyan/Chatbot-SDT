import os
import re
import json
import glob
from pathlib import Path
from dataclasses import dataclass, field, asdict
from typing import List, Dict, Optional

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

INPUT_GLOB_PATTERNS = [
    "data/**/*.docx",
]

OUTPUT_DIR = "output"
OUTPUT_JSONL = os.path.join(OUTPUT_DIR, "rps_chunks.jsonl")
OUTPUT_JSON = os.path.join(OUTPUT_DIR, "rps_chunks.json")

# Target ukuran chunk (karakter) untuk fallback generic splitter
FALLBACK_CHUNK_SIZE = 1200
FALLBACK_CHUNK_OVERLAP = 150

os.makedirs(OUTPUT_DIR, exist_ok=True)


@dataclass
class Chunk:
    chunk_id: str
    source_file: str
    chunk_type: str          # metadata | cpl | cpmk | sub_cpmk | deskripsi | bahan_kajian |
                              # pustaka | rencana_mingguan | generic
    kode_mk: Optional[str] = None
    nama_mk: Optional[str] = None
    minggu_ke: Optional[str] = None
    text: str = ""
    extra: Dict = field(default_factory=dict)

    def to_dict(self):
        return asdict(self)

def read_tables_as_rows(docx_path: str) -> List[List[List[str]]]:
    """Kembalikan list-of-tables, tiap table = list-of-rows,
    tiap row = list teks tiap sel LOGIS (bukan tiap grid-column).

    python-docx merepresentasikan sel yang di-merge (colspan) dengan
    mengulang objek Cell yang SAMA (elemen XML <w:tc> yang sama) di beberapa
    posisi grid. Kalau tidak di-dedupe, teks sel yang sama akan terbaca
    berkali-kali (mis. "CI/CD | CI/CD | CI/CD | ..."). Dedupe dilakukan
    dengan membandingkan identitas elemen XML tiap sel (cell._tc), bukan
    sekadar teksnya, supaya sel kosong yang memang berbeda tetap tidak hilang.
    """
    doc = Document(docx_path)
    all_tables = []
    for table in doc.tables:
        rows = []
        for row in table.rows:
            cells_text = []
            last_tc_id = None
            for cell in row.cells:
                tc_id = id(cell._tc)
                if tc_id == last_tc_id:
                    continue  # sel merge (colspan) berulang, skip
                cells_text.append(cell.text.strip())
                last_tc_id = tc_id
            rows.append(cells_text)
        all_tables.append(rows)
    return all_tables


def clean(text: str) -> str:
    text = re.sub(r"\s+\n", "\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()

LABEL_KEYWORDS = {
    "mata kuliah": "header",
    "capaian pembelajaran": "capaian_section",
    "deskripsi singkat mk": "deskripsi",
    "bahan kajian": "bahan_kajian",
    "pustaka": "pustaka",
    "dosen pengampu": "dosen",
    "mk syarat": "mk_syarat",
    "minggu ke": "rencana_mingguan_header",
}

CPL_RE = re.compile(r"^CPL[\s\-]?\d+", re.IGNORECASE)
CPMK_RE = re.compile(r"^CPMK[\s\-]?\d+", re.IGNORECASE)
SUBCPMK_RE = re.compile(r"^Sub[\s\-]?CPMK", re.IGNORECASE)
WEEK_ROW_RE = re.compile(r"^\(?(\d+(?:[,\-]\s?\d+)*)\)?$")


def first_nonempty(row: List[str]) -> str:
    for c in row:
        if c:
            return c
    return ""


def parse_form_info(rows: List[List[str]]) -> Dict[str, str]:
    """Baris 0-3 pada template: No. Identifikasi, No. Revisi, Tanggal Terbit, Halaman."""
    info = {}
    label_map = {
        "no. identifikasi": "no_identifikasi",
        "no. revisi": "no_revisi",
        "tanggal terbit": "tanggal_terbit",
        "halaman": "halaman",
    }
    for row in rows:
        for i, cell in enumerate(row):
            key = label_map.get(cell.strip().lower())
            if key and i + 1 < len(row) and row[i + 1]:
                info[key] = row[i + 1]
    return info


def parse_pengesahan(rows: List[List[str]]) -> Dict[str, str]:
    """Cari baris label 'OTORISASI / PENGESAHAN' (berisi nama-nama jabatan
    penandatangan di kolom 2..N) lalu baris SETELAHNYA berisi nama orangnya
    (gambar tanda tangan sendiri tidak terbaca sebagai teks oleh python-docx,
    yang terekstrak hanya nama di bawah tanda tangan)."""
    for i, row in enumerate(rows):
        label = first_nonempty(row).lower()
        if "otorisasi" in label or "pengesahan" in label:
            jabatan_row = row
            if i + 1 < len(rows):
                nama_row = rows[i + 1]
                jabatan = [c for c in jabatan_row[1:] if c]
                nama = [c for c in nama_row[1:] if c]
                pairs = {}
                for j, n in zip(jabatan, nama):
                    pairs[j] = n
                return pairs
    return {}


def parse_header_metadata(rows: List[List[str]]) -> Dict[str, str]:
    """Ambil baris 'MATA KULIAH (MK) / KODE / Rumpun MK / BOBOT / SEMESTER / Tgl Penyusunan'
    yaitu baris judul + baris isinya tepat di bawahnya."""
    meta = {}
    for i, row in enumerate(rows):
        joined = " ".join(row).upper()
        if "MATA KULIAH" in joined and "KODE" in joined and i + 1 < len(rows):
            value_row = rows[i + 1]
            # Heuristik posisi kolom berdasarkan template resmi POLINEMA/PENS
            fields = ["nama_mk", "kode_mk", "rumpun_mk", "bobot_t", "bobot_p", "semester", "tgl_penyusunan"]
            non_empty_vals = [v for v in value_row if v]
            for f, v in zip(fields, non_empty_vals):
                meta[f] = v
            break
    return meta


def parse_labeled_block(rows: List[List[str]], start_idx: int, stop_labels: List[str]) -> str:
    """Kumpulkan teks dari start_idx sampai ketemu row yang labelnya ada di stop_labels."""
    collected = []
    for row in rows[start_idx:]:
        label = first_nonempty(row).lower()
        if any(stop in label for stop in stop_labels):
            break
        collected.append(" | ".join([c for c in row if c]))
    return clean("\n".join(collected))


def parse_rps_document(docx_path: str) -> List[Chunk]:
    tables = read_tables_as_rows(docx_path)
    if not tables:
        return []

    # Gabungkan semua baris dari semua tabel
    # (Karena beberapa file memisahkan rencana mingguan ke tabel kedua/ketiga)
    main_rows = []
    for t in tables:
        main_rows.extend(t)

    meta = parse_header_metadata(main_rows)
    kode_mk = meta.get("kode_mk")
    nama_mk = meta.get("nama_mk")

    chunks: List[Chunk] = []

    def new_chunk(chunk_type, text, minggu_ke=None, extra=None):
        cid = f"{Path(docx_path).stem}::{chunk_type}::{len(chunks)}"
        chunks.append(Chunk(
            chunk_id=cid,
            source_file=docx_path,
            chunk_type=chunk_type,
            kode_mk=kode_mk,
            nama_mk=nama_mk,
            minggu_ke=minggu_ke,
            text=clean(text),
            extra=extra or {},
        ))

    # --- 1. Chunk metadata umum (info form + mata kuliah) ---
    form_info = parse_form_info(main_rows)
    if meta or form_info:
        meta_text = "\n".join(f"{k}: {v}" for k, v in {**form_info, **meta}.items() if v)
        new_chunk("metadata", f"Informasi Mata Kuliah:\n{meta_text}")

    # --- 1b. Chunk Otorisasi / Pengesahan (dosen pengembang, koordinator KBK, ketua prodi) ---
    pengesahan = parse_pengesahan(main_rows)
    if pengesahan:
        pengesahan_text = "\n".join(f"{jabatan}: {nama}" for jabatan, nama in pengesahan.items())
        new_chunk("pengesahan", f"Otorisasi / Pengesahan RPS:\n{pengesahan_text}")

    # --- 2. CPL / CPMK / Sub-CPMK (baris dengan label CPL-x / CPMK-x / Sub CPMK-x) ---
    cpl_lines, cpmk_lines, subcpmk_lines = [], [], []
    current_section = None
    
    for row in main_rows:
        text_joined = " ".join([c for c in row if c]).strip()
        text_lower = text_joined.lower()
        
        # 1. Update State (Deteksi apakah baris ini memicu perpindahan section)
        if "capaian pembelajaran lulusan" in text_lower or "cpl prodi" in text_lower or ("cpl" in text_lower and "cpmk" not in text_lower):
            current_section = "cpl"
        elif "capaian pembelajaran mata kuliah" in text_lower or ("cpmk" in text_lower and "sub" not in text_lower):
            current_section = "cpmk"
        elif "kemampuan akhir" in text_lower or "sub-cpmk" in text_lower or "sub cpmk" in text_lower:
            current_section = "sub_cpmk"
        elif "deskripsi singkat" in text_lower or "bahan kajian" in text_lower or "pustaka" in text_lower or "dosen pengampu" in text_lower:
            current_section = None
            
        # 2. Cek Explicit Regex (Misal: CPL-1, CPMK-1)
        label, label_idx = None, None
        for idx, cell in enumerate(row):
            if cell and (CPL_RE.match(cell) or CPMK_RE.match(cell) or SUBCPMK_RE.match(cell)):
                label, label_idx = cell, idx
                break
                
        if label:
            # Mode Explicit
            rest = " ".join([c for c in row[label_idx + 1:] if c]).strip()
            if not rest: continue
            
            if CPL_RE.match(label):
                cpl_lines.append(f"{label}: {rest}")
                current_section = "cpl"
            elif SUBCPMK_RE.match(label):
                subcpmk_lines.append(f"{label}: {rest}")
                current_section = "sub_cpmk"
            elif CPMK_RE.match(label):
                cpmk_lines.append(f"{label}: {rest}")
                current_section = "cpmk"
        else:
            # Mode State-Machine (Tidak ada prefix eksplisit, misal cuma angka "1", "2" atau "P11")
            if current_section:
                valid_cells = []
                for c in row:
                    c_clean = c.strip()
                    if not c_clean: continue
                    cl = c_clean.lower()
                    
                    # Abaikan cell jika isinya HANYA teks header
                    if cl in ["capaian pembelajaran lulusan (cpl) prodi yang dibebankan pada mk",
                              "capaian pembelajaran lulusan (cpl)", "capaian pembelajaran lulusan", "cpl",
                              "capaian pembelajaran mata kuliah (cpmk)", "cpmk", "capaian pembelajaran (cp)",
                              "kemampuan akhir tiap tahapan belajar (sub-cpmk)", "sub-cpmk", "sub cpmk"]:
                        continue
                    if ("dibebankan pada mk" in cl or "capaian pembelajaran" in cl) and len(c_clean) < 80:
                        continue
                        
                    valid_cells.append(c_clean)
                
                if not valid_cells:
                    continue
                
                content = " | ".join(valid_cells)
                
                if current_section == "cpl":
                    cpl_lines.append(f"CPL: {content}")
                elif current_section == "cpmk":
                    cpmk_lines.append(f"CPMK: {content}")
                elif current_section == "sub_cpmk":
                    subcpmk_lines.append(f"Sub-CPMK: {content}")

    if cpl_lines:
        for i, line in enumerate(cpl_lines):
            new_chunk("cpl", line)
    if cpmk_lines:
        for i, line in enumerate(cpmk_lines):
            new_chunk("cpmk", line)
    if subcpmk_lines:
        for i, line in enumerate(subcpmk_lines):
            new_chunk("sub_cpmk", line)

    # --- 3. Deskripsi singkat MK / Bahan Kajian / Pustaka / Dosen / MK Syarat ---
    simple_labels = {
        "deskripsi singkat": "deskripsi", # Lebih longgar (bisa "Deskripsi Singkat" atau "Deskripsi Singkat MK")
        "bahan kajian": "bahan_kajian",
        "pustaka": "pustaka",
        "dosen pengampu": "dosen_pengampu",
        "mk syarat": "mk_syarat",
    }
    for i, row in enumerate(main_rows):
        label = first_nonempty(row).lower()
        for key, ctype in simple_labels.items():
            if key in label:
                # Ambil sel setelah label di baris yang sama
                rest = " | ".join([c for c in row if c and c != first_nonempty(row)])
                
                # Jika sel di sebelahnya kosong, kemungkinan isinya ada di BARIS BAWAHNYA
                if not rest.strip() and i + 1 < len(main_rows):
                    next_row = main_rows[i+1]
                    next_label = first_nonempty(next_row).lower()
                    # Pastikan baris bawah bukan header label lain
                    if not any(k in next_label for k in simple_labels.keys()) and "minggu ke" not in next_label:
                        rest = " | ".join([c for c in next_row if c])
                
                if rest.strip():
                    new_chunk(ctype, f"{first_nonempty(row)}:\n{rest.strip()}")

    # --- 4. Rencana pembelajaran mingguan: 1 chunk per baris minggu ---
    for row in main_rows:
        label = first_nonempty(row)
        if not WEEK_ROW_RE.match(label.strip()):
            continue
        cols = [c for c in row[1:] if c]
        if not cols:
            continue
        
        # Cek header kolom angka (abaikan baris "(1) | (2)...")
        content_test = " | ".join(cols)
        if re.fullmatch(r"(\(\d+\)\s*\|\s*)*(\(\d+\)|Luring\s*\(\d+\)|Daring\s*\(\d+\))(\s*\|\s*(\(\d+\)|Luring\s*\(\d+\)|Daring\s*\(\d+\)))*", content_test):
            continue

        # Memisahkan berdasarkan jumlah kolom (heuristik)
        kemampuan_akhir = cols[0] if len(cols) > 0 else ""
        indikator = cols[1] if len(cols) > 1 else ""
        kriteria = cols[2] if len(cols) > 2 else ""
        
        # Cari bobot di item terakhir yang mengandung % (jika ada)
        bobot = ""
        if len(cols) > 0 and "%" in cols[-1]:
            bobot = cols[-1]
            cols = cols[:-1] # Hapus bobot dari kolom umum
            
        metode_dll = cols[3:] if len(cols) > 3 else []
        
        # Chunk A: Target & Penilaian
        teks_a = f"MINGGU KE {label}:\n"
        teks_a += f"KEMAMPUAN AKHIR (Sub-CPMK): {kemampuan_akhir}\n"
        if indikator: teks_a += f"INDIKATOR PENILAIAN: {indikator}\n"
        if kriteria: teks_a += f"KRITERIA PENILAIAN: {kriteria}\n"
        if bobot: teks_a += f"BOBOT: {bobot}"
        
        new_chunk("rencana_mingguan", teks_a.strip(), minggu_ke=label)
        
        # Chunk B: Metode & Pembelajaran
        if metode_dll:
            teks_b = f"MINGGU KE {label}:\n"
            teks_b += "Bentuk Pembelajaran; Metode Pembelajaran; Penugasan Mahasiswa; [Estimasi Waktu]:\n"
            teks_b += "\n---\n".join(metode_dll)
            new_chunk("rencana_mingguan_pelaksanaan", teks_b.strip(), minggu_ke=label)

    return chunks

# %% [markdown]
# ## 5. Fallback: generic text chunking
#
# Dipakai kalau parser khusus di atas tidak menemukan struktur yang cocok
# (misalnya dokumen RPS mata kuliah lain formatnya berbeda), supaya semua
# file tetap menghasilkan chunk dan tidak ada yang terlewat.

# %%
def extract_full_text(docx_path: str) -> str:
    doc = Document(docx_path)
    parts = []
    for element in doc.element.body:
        if element.tag.endswith("}p"):
            p = Paragraph(element, doc)
            if p.text.strip():
                parts.append(p.text.strip())
        elif element.tag.endswith("}tbl"):
            table = Table(element, doc)
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    parts.append(" | ".join(cells))
    return "\n".join(parts)


def generic_chunk_text(text: str, chunk_size: int, overlap: int) -> List[str]:
    """Character-based recursive-ish splitter: coba pecah di batas paragraf dulu,
    baru potong paksa kalau paragraf tunggal masih kepanjangan."""
    paragraphs = [p for p in text.split("\n") if p.strip()]
    chunks, current = [], ""
    for p in paragraphs:
        if len(current) + len(p) + 1 <= chunk_size:
            current = f"{current}\n{p}".strip()
        else:
            if current:
                chunks.append(current)
            if len(p) > chunk_size:
                for i in range(0, len(p), chunk_size - overlap):
                    chunks.append(p[i:i + chunk_size])
                current = ""
            else:
                current = p
    if current:
        chunks.append(current)

    # tambahkan overlap antar chunk
    overlapped = []
    for i, c in enumerate(chunks):
        if i == 0:
            overlapped.append(c)
        else:
            prev_tail = chunks[i - 1][-overlap:]
            overlapped.append((prev_tail + "\n" + c).strip())
    return overlapped


def fallback_chunk_document(docx_path: str) -> List[Chunk]:
    text = extract_full_text(docx_path)
    pieces = generic_chunk_text(text, FALLBACK_CHUNK_SIZE, FALLBACK_CHUNK_OVERLAP)
    chunks = []
    for idx, piece in enumerate(pieces):
        chunks.append(Chunk(
            chunk_id=f"{Path(docx_path).stem}::generic::{idx}",
            source_file=docx_path,
            chunk_type="generic",
            text=clean(piece),
        ))
    return chunks

# %% [markdown]
# ## 6. Pipeline utama: proses 1 file

# %%
def process_docx_file(docx_path: str) -> List[Chunk]:
    print(f"[INFO] Memproses: {docx_path}")
    try:
        chunks = parse_rps_document(docx_path)
    except Exception as e:
        print(f"[WARN] Parser khusus RPS gagal ({e}), pakai fallback generic chunking.")
        chunks = []

    if not chunks:
        print("[INFO] Struktur RPS tidak terdeteksi / kosong -> fallback generic chunking.")
        chunks = fallback_chunk_document(docx_path)

    print(f"[INFO] -> {len(chunks)} chunk dihasilkan.")
    return chunks

# %% [markdown]
# ## 7. Jalankan untuk semua file sesuai INPUT_GLOB_PATTERNS

# %%
def collect_input_files(patterns: List[str]) -> List[str]:
    files = []
    for pattern in patterns:
        matched = glob.glob(pattern, recursive=True)
        if not matched and os.path.isfile(pattern):
            matched = [pattern]
        files.extend(matched)
    # dedup, hanya .docx
    files = sorted(set(f for f in files if f.lower().endswith(".docx")))
    return files


if __name__ == "__main__":
    input_files = collect_input_files(INPUT_GLOB_PATTERNS)
    print(f"Ditemukan {len(input_files)} file .docx untuk diproses.")

    all_chunks: List[Chunk] = []
    for f in input_files:
        all_chunks.extend(process_docx_file(f))

    # --- Simpan hasil ---
    with open(OUTPUT_JSONL, "w", encoding="utf-8") as f:
        for c in all_chunks:
            f.write(json.dumps(c.to_dict(), ensure_ascii=False) + "\n")

    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump([c.to_dict() for c in all_chunks], f, ensure_ascii=False, indent=2)

    print(f"\nTotal chunk: {len(all_chunks)}")
    print(f"Tersimpan di:\n- {OUTPUT_JSONL}\n- {OUTPUT_JSON}")

    import csv
    
    # Generate Validation Report
    print("\n[INFO] Membuat Laporan Validasi...")
    validation_results = []
    
    # Group chunks by source_file
    files_chunks = {}
    for c in all_chunks:
        files_chunks.setdefault(c.source_file, []).append(c)
        
    for file_path in input_files:
        f_chunks = files_chunks.get(file_path, [])
        types = [c.chunk_type for c in f_chunks]
        
        # Cek Rumpun MK di chunk metadata
        rumpun = "Kosong"
        meta_chunks = [c for c in f_chunks if c.chunk_type == "metadata"]
        if meta_chunks:
            # Mencari "rumpun_mk: ..." tapi mengabaikan jika nilainya cuma "-" atau "\n-"
            text_lower = meta_chunks[0].text.lower()
            if "rumpun_mk:" in text_lower:
                # Cek jika nilainya kosong atau strip
                if re.search(r'rumpun_mk:\s*(-\s*)*$', text_lower, re.MULTILINE):
                    rumpun = "Kosong (Hanya Strip)"
                else:
                    rumpun = "Ada"
                    
        # Cek Dosen Pengampu
        dosen_chunks = [c for c in f_chunks if c.chunk_type == "dosen_pengampu"]
        dosen = "Kosong"
        if dosen_chunks:
            # Cek jika cuma strip
            if re.search(r'^dosen pengampu:\s*(-\s*)*$', dosen_chunks[0].text.lower(), re.MULTILINE):
                dosen = "Kosong (Hanya Strip)"
            else:
                dosen = "Ada"

        minggu_chunks = [c for c in f_chunks if c.chunk_type == "rencana_mingguan"]
        
        validation_results.append({
            "File": os.path.basename(file_path),
            "Folder": os.path.basename(os.path.dirname(os.path.dirname(file_path))), # Ambil nama folder SEMESTER
            "CPL": "Ada" if "cpl" in types else "KOSONG",
            "CPMK": "Ada" if "cpmk" in types else "KOSONG",
            "Sub-CPMK": "Ada" if "sub_cpmk" in types else "KOSONG",
            "Deskripsi Singkat": "Ada" if "deskripsi" in types else "KOSONG",
            "Dosen Pengampu": dosen,
            "Rumpun MK": rumpun,
            "Total Rencana Mingguan (Baris)": len(minggu_chunks)
        })
        
    validation_file = os.path.join(OUTPUT_DIR, "validasi_chunking.csv")
    with open(validation_file, "w", newline="", encoding="utf-8") as csvfile:
        fieldnames = ["Folder", "File", "CPL", "CPMK", "Sub-CPMK", "Deskripsi Singkat", "Dosen Pengampu", "Rumpun MK", "Total Rencana Mingguan (Baris)"]
        writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(validation_results)
        
    print(f"Laporan Validasi tersimpan di: {validation_file}")

    # %% [markdown]
    # ## 8. (Opsional) Kirim chunk ke embedding API & Vector DB (Supabase)
    
    VECTOR_DB_CHOICE = "supabase"
    
    if VECTOR_DB_CHOICE == "supabase":
        import uuid
        from dotenv import load_dotenv
        from openai import OpenAI
        from supabase import create_client, Client

        print("\n[INFO] Memuat .env dan inisialisasi client OpenAI...")
        load_dotenv()
        
        client_openai = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
        EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "text-embedding-3-small")
        
        def embed_texts(texts):
            resp = client_openai.embeddings.create(model=EMBEDDING_MODEL, input=texts)
            return [item.embedding for item in resp.data]

        # Inisialisasi Supabase client
        supabase: Client = create_client(
            os.getenv("SUPABASE_URL"),
            os.getenv("SUPABASE_SERVICE_KEY")
        )

        # Hapus semua data lama sebelum upload baru (batch kecil agar tidak timeout)
        print("[INFO] Menghapus semua data lama di Supabase (per 100 baris)...")
        deleted_total = 0
        while True:
            result = supabase.table("documents").select("id").limit(100).execute()
            if not result.data:
                break
            ids_to_delete = [row["id"] for row in result.data]
            supabase.table("documents").delete().in_("id", ids_to_delete).execute()
            deleted_total += len(ids_to_delete)
            print(f"  Terhapus: {deleted_total} baris...")
        print(f"[INFO] Total {deleted_total} baris lama berhasil dihapus.")

        print(f"[INFO] Memulai proses upload ke {VECTOR_DB_CHOICE.upper()}...")
        batch_size = 64
        
        for i in range(0, len(all_chunks), batch_size):
            batch = all_chunks[i:i + batch_size]
            
            # Format teks yang akan di-embed
            texts_to_embed = [
                f"Dokumen: {os.path.basename(c.source_file)}\nMinggu ke: {c.minggu_ke or '-'}\n\n{c.text}" 
                for c in batch
            ]
            
            print(f"  Memproses batch {i // batch_size + 1} ({len(batch)} chunk)...")
            vectors = embed_texts(texts_to_embed)

            records = [
                {
                    # Gunakan uuid5 (deterministic) berdasarkan chunk_id agar tidak terjadi duplikasi.
                    # Jika script dijalankan ulang, data lama akan tertimpa (overwrite).
                    "id": str(uuid.uuid5(uuid.NAMESPACE_DNS, c.chunk_id)),
                    "content": c.text,
                    "embedding": vec,
                    "metadata": c.to_dict()
                }
                for c, vec in zip(batch, vectors)
            ]
            
            # Upsert ke table "documents" (sesuaikan nama table jika berbeda)
            supabase.table("documents").upsert(records).execute()
                
        print("\n[INFO] Selesai upload ke Vector DB!")

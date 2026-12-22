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
import openpyxl

INPUT_GLOB_PATTERNS = [
    "data/**/*.docx",
]

# BARU: file struktur kurikulum (.xlsx) diproses terpisah dari RPS (.docx),
# tapi hasil chunk-nya digabung ke output yang sama.
INPUT_XLSX_GLOB_PATTERNS = [
    "data/**/*.xlsx",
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
                              # pustaka | rencana_mingguan | generic |
                              # (BARU dari kurikulum) info_umum | semester_summary |
                              # mata_kuliah | mk_pilihan_summary | mk_pilihan | rekap_jenis_mk
    kode_mk: Optional[str] = None
    source_folder: str = ""  # BARU: Folder asli RPS (misal: "SEMESTER 1")
    nama_mk: Optional[str] = None
    minggu_ke: Optional[str] = None
    semester: Optional[int] = None   # BARU: dipakai chunk asal file kurikulum xlsx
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
WEEK_ROW_RE = re.compile(r"^\(?(\d+(?:\s*[,\-–—]\s*\d+)*)\)?$")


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
    yaitu baris judul + baris isinya tepat di bawahnya.
    
    Mendukung dua format template:
    - Format A (lama): nama | kode | rumpun | T=x | P=x | semester | tgl
    - Format B (baru): nama | kode | rumpun | bobot_gabung | semester | tgl
    """
    meta = {}
    for i, row in enumerate(rows):
        joined = " ".join(row).upper()
        if "MATA KULIAH" in joined and "KODE" in joined and i + 1 < len(rows):
            header_row = row
            value_row = rows[i + 1]
            non_empty_vals = [v for v in value_row if v]
            
            # Deteksi header kolom untuk mapping yang lebih akurat
            header_joined = " ".join(header_row).lower()
            has_bobot = "bobot" in header_joined
            has_semester = "semester" in header_joined
            has_tgl = "tgl" in header_joined or "tanggal" in header_joined
            
            # Deteksi nilai T=x dan P=x secara eksplisit di value_row
            bobot_t_val = None
            bobot_p_val = None
            tgl_val = None
            semester_val = None
            
            for v in non_empty_vals:
                v_strip = v.strip()
                # Nilai bobot teori: "T = 2" atau "T=2"
                if re.match(r'^T\s*=\s*\d+', v_strip, re.IGNORECASE):
                    bobot_t_val = re.sub(r'^T\s*=\s*', '', v_strip, flags=re.IGNORECASE).strip()
                # Nilai bobot praktik: "P = 1" atau "P=1"
                elif re.match(r'^P\s*=\s*\d+', v_strip, re.IGNORECASE):
                    bobot_p_val = re.sub(r'^P\s*=\s*', '', v_strip, flags=re.IGNORECASE).strip()
                # Tanggal: mengandung bulan / tahun 4 digit
                elif re.search(r'\b(januari|februari|maret|april|mei|juni|juli|agustus|september|oktober|november|desember|\d{4})\b', v_strip, re.IGNORECASE):
                    if re.search(r'\d{4}', v_strip):  # pastikan ada tahun
                        tgl_val = v_strip
                # Semester: angka 1-8 tunggal
                elif re.match(r'^\d$', v_strip) and int(v_strip) in range(1, 9):
                    semester_val = v_strip
            
            # Ambil nama_mk, kode_mk, rumpun_mk dari posisi 0, 1, 2
            clean_vals = [v for v in non_empty_vals
                          if not re.match(r'^[TP]\s*=', v.strip(), re.IGNORECASE)
                          and not (re.search(r'\d{4}', v) and re.search(r'(januari|februari|maret|april|mei|juni|juli|agustus|september|oktober|november|desember)', v, re.IGNORECASE))
                          and not (re.match(r'^\d$', v.strip()) and int(v.strip()) in range(1, 9))]
            
            if len(clean_vals) >= 1:
                meta["nama_mk"] = clean_vals[0]
            if len(clean_vals) >= 2:
                meta["kode_mk"] = clean_vals[1]
            if len(clean_vals) >= 3:
                # rumpun_mk: pastikan tidak berisi "T = x" atau "P = x"
                rumpun_candidate = clean_vals[2]
                if not re.match(r'^[TP]\s*=', rumpun_candidate.strip(), re.IGNORECASE):
                    meta["rumpun_mk"] = rumpun_candidate
            
            if bobot_t_val:
                meta["bobot_t"] = bobot_t_val
            if bobot_p_val:
                meta["bobot_p"] = bobot_p_val
            if semester_val:
                meta["semester"] = semester_val
            if tgl_val:
                meta["tgl_penyusunan"] = tgl_val
                
            # Fallback: jika masih kosong, pakai mapping posisi lama
            if not meta.get("bobot_t") and not meta.get("bobot_p") and not meta.get("tgl_penyusunan"):
                fields = ["nama_mk", "kode_mk", "rumpun_mk", "bobot_t", "bobot_p", "semester", "tgl_penyusunan"]
                for f, v in zip(fields, non_empty_vals):
                    if f not in meta:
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
            source_folder=os.path.basename(os.path.dirname(docx_path)) if "SEMESTER" in docx_path else "",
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
    in_week_table = False  # sudah masuk tabel "Rencana Pembelajaran Mingguan"?
    
    for row in main_rows:
        text_joined = " ".join([c for c in row if c]).strip()
        text_lower = text_joined.lower()
        first_cell_here = first_nonempty(row).strip()

        # --- Guard: deteksi masuk tabel "Rencana Pembelajaran Mingguan" ---
        # Tanpa guard ini, setiap baris minggu (kolom pertama = nomor) ikut
        # tercatat sebagai "Sub-CPMK: <nomor>" sehingga daftar Sub-CPMK asli
        # (1..N) bercampur dengan 16 baris rencana mingguan.
        is_week_header = any(k in text_lower for k in [
            "minggu ke", "bentuk pembelajaran", "kriteria & teknik", "kriteria dan teknik",
        ])
        if is_week_header:
            in_week_table = True
            current_section = None
            continue
        if in_week_table:
            # Semua baris setelah header mingguan = rencana mingguan (diproses
            # terpisah di bagian 4), bukan CPL/CPMK/Sub-CPMK.
            continue
        # Baris pemisah "Korelasi Sub-CPMK terhadap CPMK" bukan isi Sub-CPMK.
        if "korelasi sub-cpmk" in text_lower or "korelasi sub cpmk" in text_lower:
            continue
        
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
                    # Artefak kolom label yang terpotong ("Capaian" -> "apaian")
                    if cl in ("apaian pembelajaran", "apaian pembelajaran lulusan"):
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
    # Layout standar 8 kolom:
    #   (1) Minggu | (2) Kemampuan Akhir | (3) Indikator | (4) Kriteria & Teknik
    #   | (5) Luring | (6) Daring | (7) Materi Pembelajaran | (8) Bobot (%)
    # CATATAN: nilai bobot di dokumen tidak selalu memakai tanda '%' (mis. "4",
    # "2,5", "7,5"), jadi dulu tidak terdeteksi. Sekarang dipetakan per posisi
    # kolom dan dinormalisasi agar selalu terbaca sebagai persentase.
    BOBOT_RE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*%?\s*$")
    for row in main_rows:
        raw_label = first_nonempty(row).strip()
        if not WEEK_ROW_RE.match(raw_label):
            continue

        joined_lower = " ".join([c for c in row if c]).lower()
        # Abaikan baris header kolom, mis.:
        #   "(1) | (2) | (3) | (4) | Luring (5) | Daring (6) | (7) | (8)"
        #   "(1) | (2) | (3) | (4) | Tatap Muka (5) | Daring (6) | (7) | (8)"
        cells = [c.strip() for c in row]
        placeholder_re = re.compile(
            r"^(?:\(?\d+\)?|(?:luring|daring|tatap\s+muka|daring)\s*\(\d+\))$",
            re.IGNORECASE,
        )
        placeholder_count = sum(
            1 for c in cells[1:] if c and placeholder_re.match(c)
        )
        if placeholder_count >= 3:
            continue

        # Normalisasi label minggu: "(1)" -> "1", "(4,5,6)" -> "4,5,6",
        # "3 – 4" -> "3-4", "2, 3" -> "2,3"
        m_lbl = re.fullmatch(r"\((\d+(?:\s*[,\-–—]\s*\d+)*)\)", raw_label)
        label = m_lbl.group(1) if m_lbl else raw_label
        label = re.sub(r"\s*[–—]\s*", "-", label)
        label = re.sub(r"\s*-\s*", "-", label)
        label = re.sub(r"\s*,\s*", ",", label)
        n = len(cells)

        if n >= 8:
            # Baris normal 8 kolom (posisi dipertahankan, sel kosong tidak digeser)
            kemampuan_akhir = cells[1]
            indikator = cells[2]
            kriteria = cells[3]
            luring = cells[4]
            daring = cells[5]
            materi = cells[6]
            bobot_raw = cells[7]
            keterangan = ""
        else:
            # Baris tergabung (mis. ETS/UAS/Topik Pengembangan): 2 sel
            isi = " | ".join([c for c in cells[1:] if c])
            kemampuan_akhir = indikator = kriteria = ""
            luring = daring = materi = ""
            keterangan = isi
            # Ambil bobot dari pola "(20)" atau "20%" di akhir teks
            m = (re.search(r"\((\d+(?:[.,]\d+)?)\s*%?\)\s*$", isi)
                 or re.search(r"(\d+(?:[.,]\d+)?)\s*%\s*$", isi))
            bobot_raw = m.group(1) if m else ""

        # Normalisasi bobot: "5" -> "5%", "2,5" -> "2.5%", "5%" -> "5%"
        bobot = ""
        if bobot_raw:
            mb = BOBOT_RE.match(bobot_raw)
            if mb:
                bobot = mb.group(1).replace(",", ".") + "%"
            else:
                bobot = bobot_raw.strip()

        mk_info = (nama_mk or "").strip()
        if kode_mk:
            mk_info = f"{mk_info} ({kode_mk})" if mk_info else kode_mk

        # Chunk A: Target & Penilaian
        teks_a = f"MINGGU KE {label} — MATA KULIAH: {mk_info}\n"
        if keterangan:
            teks_a += f"KEGIATAN: {keterangan}\n"
        if kemampuan_akhir:
            teks_a += f"KEMAMPUAN AKHIR (Sub-CPMK): {kemampuan_akhir}\n"
        if indikator:
            teks_a += f"INDIKATOR PENILAIAN: {indikator}\n"
        if kriteria:
            teks_a += f"KRITERIA & TEKNIK: {kriteria}\n"
        if bobot:
            teks_a += f"BOBOT PENILAIAN: {bobot}\n"

        new_chunk("rencana_mingguan", teks_a.strip(), minggu_ke=label)

        # Chunk B: Bentuk Pembelajaran & Materi
        # Selalu dibuat untuk baris minggu (termasuk bila kolom kosong) agar
        # jawaban jujur "tidak tercantum di dokumen", bukan mengarang.
        teks_b = f"MINGGU KE {label} — MATA KULIAH: {mk_info}\n"
        teks_b += f"BENTUK PEMBELAJARAN LURING: {luring or '(tidak tercantum di dokumen)'}\n"
        teks_b += f"BENTUK PEMBELAJARAN DARING: {daring or '(tidak tercantum di dokumen)'}\n"
        teks_b += f"MATERI PEMBELAJARAN: {materi or '(tidak tercantum di dokumen)'}\n"
        if bobot:
            teks_b += f"BOBOT PENILAIAN: {bobot}\n"
        new_chunk("rencana_mingguan_pelaksanaan", teks_b.strip(), minggu_ke=label)

    return chunks

# %% [markdown]
# ## 4b. BARU — Parser file kurikulum (.xlsx): "Struktur Kurikulum SDT 2026"
#
# Beda total dari RPS (.docx): ini tabel Excel dengan layout 4 baris blok
# semester berpasangan (ganjil kolom kiri B..H, genap kolom kanan I..O),
# lalu bagian "MK Pilihan Keahlian Prodi" dan tabel rekap "Jenis Mata Kuliah"
# yang posisinya bersebelahan tapi merupakan 2 tabel independen.
#
# Chunk yang dihasilkan:
#   - info_umum          : judul & departemen program studi
#   - semester_summary   : 1 chunk per semester (1..8), daftar matkul + total
#   - mata_kuliah        : 1 chunk per matkul individual (kode, nama, sks, jam, semester)
#   - mk_pilihan / mk_pilihan_summary : matkul pilihan keahlian prodi (semester 7)
#   - rekap_jenis_mk     : rekap total SKS/Jam per jenis MK

def cv(ws, row: int, col: int):
    """Ambil value cell excel, None jika kosong, string di-strip."""
    v = ws.cell(row=row, column=col).value
    if isinstance(v, str):
        v = v.strip()
    return v if v not in ("", None) else None


def is_label(v, keyword: str) -> bool:
    return isinstance(v, str) and keyword.lower() in v.lower()


SEMESTER_RE = re.compile(r"semester\s*(\d+)", re.IGNORECASE)

# Kolom (index openpyxl, 1-based) blok KIRI (semester ganjil) & KANAN (genap)
LEFT_COLS = dict(no=2, kode=3, nama=4, sks_t=5, sks_p=6, jam_t=7, jam_p=8)          # B..H
RIGHT_COLS = dict(no=9, kode=10, nama=11, sks_t=12, sks_p=13, jam_t=14, jam_p=15)   # I..O


def _get_jenis_mk(kode: Optional[str]) -> str:
    """Tentukan jenis MK berdasarkan prefix kode:
    WN = MK Wajib Nasional
    WI = MK Wajib Institusi/Jurusan
    DS = MK Program Studi
    Lainnya = MK Program Studi
    """
    if not kode or not isinstance(kode, str):
        return "MK Program Studi"
    prefix = kode.strip().upper()[:2]
    if prefix == "WN":
        return "MK Wajib Nasional"
    elif prefix == "WI":
        return "MK Wajib Institusi/Jurusan"
    else:
        return "MK Program Studi"


def parse_semester_block(ws, header_row: int, cols: Dict[str, int], semester_no: int,
                          source_file: str, chunk_counter: List[int]) -> List["Chunk"]:
    """header_row = baris berisi label 'Semester N'. Baris +1 = header kolom,
    +2 = sub-header Teori/Praktik, +3 dst = baris mata kuliah, sampai ketemu
    baris 'Sub Total'."""
    chunks: List[Chunk] = []
    row = header_row + 3
    courses = []

    while True:
        no_val = cv(ws, row, cols["no"])
        if is_label(no_val, "sub total") or is_label(no_val, "total"):
            break
        kode = cv(ws, row, cols["kode"])
        nama = cv(ws, row, cols["nama"])
        if no_val is None and kode is None and nama is None:
            row += 1
            if row - header_row > 40:
                break
            continue
        sks_t = cv(ws, row, cols["sks_t"])
        sks_p = cv(ws, row, cols["sks_p"])
        jam_t = cv(ws, row, cols["jam_t"])
        jam_p = cv(ws, row, cols["jam_p"])
        jenis_mk = _get_jenis_mk(kode)
        courses.append(dict(no=no_val, kode=kode, nama=nama, sks_t=sks_t, sks_p=sks_p,
                             jam_t=jam_t, jam_p=jam_p, jenis_mk=jenis_mk))
        row += 1
        if row - header_row > 40:
            break

    sub_total, total = {}, {}
    if is_label(cv(ws, row, cols["no"]), "sub total"):
        sub_total = dict(sks_t=cv(ws, row, cols["sks_t"]), sks_p=cv(ws, row, cols["sks_p"]),
                          jam_t=cv(ws, row, cols["jam_t"]), jam_p=cv(ws, row, cols["jam_p"]))
        row += 1
    if is_label(cv(ws, row, cols["no"]), "total"):
        total = dict(sks_t=cv(ws, row, cols["sks_t"]), sks_p=cv(ws, row, cols["sks_p"]),
                      jam_t=cv(ws, row, cols["jam_t"]), jam_p=cv(ws, row, cols["jam_p"]))

    for c in courses:
        chunk_counter[0] += 1
        jenis_mk = c.get("jenis_mk", "MK Program Studi")
        line = (f"Mata Kuliah: {c['nama']} | Kode: {c['kode']} | Jenis: {jenis_mk} | Semester: {semester_no} | "
                f"SKS Teori: {c['sks_t'] or 0} | SKS Praktik: {c['sks_p'] or 0} | "
                f"Jam Teori: {c['jam_t'] or 0} | Jam Praktik: {c['jam_p'] or 0}")
        chunks.append(Chunk(
            chunk_id=f"kurikulum::mata_kuliah::{chunk_counter[0]}",
            source_file=source_file,
            chunk_type="mata_kuliah",
            kode_mk=c["kode"],
            nama_mk=c["nama"],
            semester=semester_no,
            text=line,
            extra={**c, "jenis_mk": jenis_mk},
        ))

    # --- Hitung total jam dan SKS dari courses & sub_total ---
    # Helper to safely convert values to numbers
    def _to_num(v):
        if v is None:
            return 0
        if isinstance(v, (int, float)):
            return v
            
        s = str(v).replace(',', '').replace('*', '').strip()
        if '/' in s:
            s = s.split('/')[0] # Ambil angka pertama sebagai default kalkulasi total
            
        try:
            return float(s)
        except Exception:
            import re
            m = re.search(r'\d+', str(v))
            return float(m.group()) if m else 0

    # Selalu gunakan hasil penjumlahan individual matkul untuk pembagian Teori/Praktik,
    # karena pembuat Excel sering menggabungkan (merge) atau mengosongkan kolom di baris Sub Total/Total.
    total_jam_t = sum(_to_num(c["jam_t"]) for c in courses)
    total_jam_p = sum(_to_num(c["jam_p"]) for c in courses)
    total_sks_t = sum(_to_num(c["sks_t"]) for c in courses)
    total_sks_p = sum(_to_num(c["sks_p"]) for c in courses)
    
    total_jam = total_jam_t + total_jam_p
    total_sks = total_sks_t + total_sks_p

    # Jika baris TOTAL atau SUB TOTAL punya angka yang lebih besar 
    # (misal karena ada pembulatan), kita pakai angka terbesarnya
    excel_total_jam = 0
    excel_total_sks = 0
    if total and total.get("sks_t") is not None:
        excel_total_jam = _to_num(total.get("jam_t"))
        excel_total_sks = _to_num(total.get("sks_t"))
    elif sub_total:
        excel_total_jam = _to_num(sub_total.get("jam_t"))
        excel_total_sks = _to_num(sub_total.get("sks_t"))
        
    if excel_total_jam > total_jam:
        total_jam_t += (excel_total_jam - total_jam)
        total_jam = excel_total_jam
        
    if excel_total_sks > total_sks:
        total_sks_t += (excel_total_sks - total_sks)
        total_sks = excel_total_sks

    # Pastikan angka bilangan bulat jika memang bulat
    def _fmt(v):
        return int(v) if isinstance(v, float) and v.is_integer() else v
    total_jam = _fmt(total_jam)
    total_jam_t = _fmt(total_jam_t)
    total_jam_p = _fmt(total_jam_p)
    total_sks = _fmt(total_sks)
    total_sks_t = _fmt(total_sks_t)
    total_sks_p = _fmt(total_sks_p)

    nama_mk_list = [c["nama"] for c in courses if c["nama"]]

    # --- Kelompokkan MK berdasarkan jenis untuk summary ---
    wn_mks = [c for c in courses if c.get("jenis_mk") == "MK Wajib Nasional"]
    wi_mks = [c for c in courses if c.get("jenis_mk") == "MK Wajib Institusi/Jurusan"]
    ds_mks = [c for c in courses if c.get("jenis_mk") == "MK Program Studi"]

    # Nama + kode singkat untuk retrieval
    nama_singkat = ", ".join(nama_mk_list)
    # Daftar kode terurut (sudah urut dari no Excel)
    kode_list = [c["kode"] for c in courses if c.get("kode")]
    kode_singkat = ", ".join(kode_list)

    lines = [
        # --- Kalimat pembuka: beragam formulasi untuk retrieval ---
        f"Mata kuliah pada Semester {semester_no} (Kurikulum 2026):",
        f"Semester {semester_no} memiliki {len(courses)} mata kuliah.",
        f"Daftar mata kuliah Semester {semester_no}:",
        f"Matkul yang diambil mahasiswa di Semester {semester_no}:",
        "",
    ]

    # Tabel daftar MK dengan nomor urut, kode, jenis
    for idx, c in enumerate(courses, 1):
        jenis_mk = c.get("jenis_mk", "MK Program Studi")
        
        # Ambil nilai asli (raw) untuk ditampilkan di daftar matkul agar LLM bisa melihat format 15/12*
        raw_sks_t = c['sks_t'] if c['sks_t'] is not None else 0
        raw_sks_p = c['sks_p'] if c['sks_p'] is not None else 0
        raw_jam_t = c['jam_t'] if c['jam_t'] is not None else 0
        raw_jam_p = c['jam_p'] if c['jam_p'] is not None else 0
        
        # Jika nilai punya dua opsi (format x/y), buat keterangan lebih jelas
        def _explain_alt(val, label_a="Magang", label_b="MK Pilihan"):
            s = str(val).replace('*', '').strip() if val not in (None, 0, '') else None
            if s and '/' in s:
                parts = s.split('/')
                try:
                    return f"{parts[0].strip()} (jika {label_a}) atau {parts[1].strip()} (jika {label_b})"
                except:
                    return s
            return str(val) if val is not None else '0'
        
        if '/' in str(raw_jam_t) or '/' in str(raw_sks_t):
            lines.append(
                f"  {idx}. {c['nama']} | Kode: {c['kode'] or '-'} | Jenis: {jenis_mk} | "
                f"Jam Teori: {_explain_alt(raw_jam_t)} | Jam Praktik: {raw_jam_p} | "
                f"SKS Teori: {_explain_alt(raw_sks_t)} | SKS Praktik: {raw_sks_p}"
            )
        else:
            lines.append(
                f"  {idx}. {c['nama']} | Kode: {c['kode'] or '-'} | Jenis: {jenis_mk} | "
                f"SKS: Teori={raw_sks_t}, Praktik={raw_sks_p} | "
                f"Jam: Teori={raw_jam_t}, Praktik={raw_jam_p}"
            )


    lines.append("")
    lines.append(f"Total pada Semester {semester_no}:")
    lines.append(f"  SKS Teori: {total_sks_t} | SKS Praktik: {total_sks_p} | Total SKS: {total_sks}")
    lines.append(f"  Jam Teori: {total_jam_t} | Jam Praktik: {total_jam_p} | Total Jam: {total_jam}")
    lines.append("")

    # Kalimat ringkas untuk retrieval — berbagai formulasi
    lines.append(f"Mahasiswa Semester {semester_no} mengambil: {nama_singkat}.")
     # Cek apakah ada mata kuliah dengan format alternatif (seperti Magang/MK Pilihan 30/12)
    alt_courses = [c for c in courses if '/' in str(c.get('jam_t', '')) or '/' in str(c.get('jam_p', ''))]
    
    if alt_courses:
        # Hitung dua skenario secara eksplisit
        # Skenario A: opsi pertama (angka sebelum /)
        jam_t_a = sum(_to_num(c["jam_t"]) for c in courses)
        jam_p_a = sum(_to_num(c["jam_p"]) for c in courses)
        total_jam_a = jam_t_a + jam_p_a
        
        # Skenario B: opsi kedua (angka setelah /)
        def _alt_num(v):
            s = str(v).replace('*', '').strip() if v is not None else '0'
            if '/' in s:
                after = s.split('/')[1].strip()
                try:
                    return float(after) if after else 0
                except:
                    return 0
            try:
                return float(s)
            except:
                return 0
        
        jam_t_b = sum(_alt_num(c["jam_t"]) for c in courses)
        jam_p_b = sum(_alt_num(c["jam_p"]) for c in courses)
        total_jam_b = jam_t_b + jam_p_b
        
        alt_nama = ", ".join(c["nama"] for c in alt_courses)
        
        lines.append(f"Semester {semester_no} memiliki mata kuliah dengan dua opsi: {alt_nama}.")
        lines.append(
            f"SKENARIO A (Jika memilih MAGANG): "
            f"Total jam Semester {semester_no} = {int(total_jam_a)} jam "
            f"({int(jam_t_a)} jam teori dari Magang + {int(jam_p_a)} jam praktik dari Proyek Akhir 1). "
            f"Jadi 30 jam itu HANYA dari Magang saja."
        )
        lines.append(
            f"SKENARIO B (Jika memilih MK PILIHAN): "
            f"Total jam Semester {semester_no} = {int(total_jam_b)} jam "
            f"({int(jam_t_b)} jam teori dari MK Pilihan + {int(jam_p_b)} jam praktik dari Proyek Akhir 1). "
            f"Jadi 12 jam itu HANYA dari MK Pilihan saja."
        )
        lines.append(
            f"Ringkasan: Jika MAGANG, total jam semester {semester_no} = {int(total_jam_a)} jam. "
            f"Jika MK PILIHAN, total jam semester {semester_no} = {int(total_jam_b)} jam."
        )
    else:
        lines.append(
            f"Total jam keseluruhan Semester {semester_no} adalah {total_jam} jam "
            f"({total_jam_t} jam teori + {total_jam_p} jam praktik) "
            f"dengan total {total_sks} SKS."
        )
        
    lines.append(f"Kode mata kuliah Semester {semester_no}: {kode_singkat}.")

    # Info jenis MK
    if wn_mks:
        nama_wn = ", ".join(c["nama"] for c in wn_mks)
        kode_wn = ", ".join(c["kode"] for c in wn_mks if c["kode"])
        lines.append(f"\nMK Wajib Nasional (WN) pada Semester {semester_no}: {nama_wn} (Kode: {kode_wn}).")
    if wi_mks:
        nama_wi = ", ".join(c["nama"] for c in wi_mks)
        kode_wi = ", ".join(c["kode"] for c in wi_mks if c["kode"])
        lines.append(f"MK Wajib Institusi/Jurusan (WI) pada Semester {semester_no}: {nama_wi} (Kode: {kode_wi}).")
    if ds_mks:
        nama_ds = ", ".join(c["nama"] for c in ds_mks)
        kode_ds = ", ".join(c["kode"] for c in ds_mks if c.get("kode"))
        lines.append(f"MK Program Studi pada Semester {semester_no}: {nama_ds} (Kode: {kode_ds}).")

    chunk_counter[0] += 1
    chunks.insert(0, Chunk(
        chunk_id=f"kurikulum::semester_summary::{semester_no}",
        source_file=source_file,
        chunk_type="semester_summary",
        semester=semester_no,
        text="\n".join(lines),
        extra={
            "jumlah_mk": len(courses),
            "nama_mk_list": nama_mk_list,
            "kode_mk_list": kode_list,
            "wn_mk_list": [c["nama"] for c in wn_mks],
            "wi_mk_list": [c["nama"] for c in wi_mks],
            "ds_mk_list": [c["nama"] for c in ds_mks],
            "sub_total": sub_total,
            "total": total,
            "total_jam": total_jam,
            "total_sks": total_sks,
        },
    ))
    return chunks




def parse_mk_pilihan_dan_rekap(ws, start_row: int, source_file: str,
                                chunk_counter: List[int]) -> List["Chunk"]:
    chunks = []

    row = start_row
    courses = []
    while True:
        no_val = cv(ws, row, 2)
        kode = cv(ws, row, 3)
        nama = cv(ws, row, 4)
        if no_val is None and kode is None and nama is None:
            row += 1
            if row - start_row > 30:
                break
            if cv(ws, row, 2) is None and cv(ws, row, 3) is None:
                break
            continue
        if isinstance(no_val, str) and SEMESTER_RE.match(no_val):
            row += 1
            continue
        sks_t, sks_p = cv(ws, row, 5), cv(ws, row, 6)
        jam_t, jam_p = cv(ws, row, 7), cv(ws, row, 8)
        courses.append(dict(no=no_val, kode=kode, nama=nama, sks_t=sks_t, sks_p=sks_p,
                             jam_t=jam_t, jam_p=jam_p))
        row += 1
        if row - start_row > 30:
            break

    for c in courses:
        chunk_counter[0] += 1
        line = (f"Mata Kuliah Pilihan Keahlian Prodi: {c['nama']} | Kode: {c['kode']} | "
                f"SKS Teori: {c['sks_t'] or 0} | SKS Praktik: {c['sks_p'] or 0} | "
                f"Jam Teori: {c['jam_t'] or 0} | Jam Praktik: {c['jam_p'] or 0}")
        chunks.append(Chunk(
            chunk_id=f"kurikulum::mk_pilihan::{chunk_counter[0]}",
            source_file=source_file,
            chunk_type="mk_pilihan",
            kode_mk=c["kode"],
            nama_mk=c["nama"],
            semester=7,
            text=line,
            extra=c,
        ))

    if courses:
        lines = ["Mata Kuliah Pilihan Keahlian Prodi (ditawarkan Semester 7):"]
        for c in courses:
            lines.append(f"  {c['no']}. {c['kode']} - {c['nama']} "
                          f"(SKS Teori={c['sks_t'] or 0}, SKS Praktik={c['sks_p'] or 0}, "
                          f"Jam Teori={c['jam_t'] or 0}, Jam Praktik={c['jam_p'] or 0})")
        chunk_counter[0] += 1
        chunks.insert(0, Chunk(
            chunk_id="kurikulum::mk_pilihan_summary::1",
            source_file=source_file,
            chunk_type="mk_pilihan_summary",
            semester=7,
            text="\n".join(lines),
            extra={"jumlah_mk": len(courses)},
        ))

    rekap_rows = []
    r = start_row - 2
    for rr in range(r, r + 15):
        jenis = cv(ws, rr, 11)  # kolom K
        if jenis is None or jenis.lower() in ("jenis mata kuliah",):
            continue
        rekap_rows.append(dict(
            jenis=jenis, sks_total=cv(ws, rr, 12), sks_teori=cv(ws, rr, 13),
            sks_praktik=cv(ws, rr, 14), jam_teori=cv(ws, rr, 15), jam_praktik=cv(ws, rr, 16),
        ))

    if rekap_rows:
        lines = ["Rekapitulasi Total SKS & Jam per Jenis Mata Kuliah (seluruh 8 semester):"]
        for rrow in rekap_rows:
            def fmt(v, is_pct=False):
                if v is None:
                    return "-"
                if is_pct and isinstance(v, float):
                    return f"{v * 100:.1f}%"
                return v
            is_pct_row = isinstance(rrow["jenis"], str) and "prosentase" in rrow["jenis"].lower()
            lines.append(f"  {rrow['jenis']}: SKS Total={fmt(rrow['sks_total'], is_pct_row)}, "
                          f"SKS Teori={fmt(rrow['sks_teori'], is_pct_row)}, SKS Praktik={fmt(rrow['sks_praktik'], is_pct_row)}, "
                          f"Jam Teori={fmt(rrow['jam_teori'], is_pct_row)}, Jam Praktik={fmt(rrow['jam_praktik'], is_pct_row)}")
        chunk_counter[0] += 1
        chunks.append(Chunk(
            chunk_id="kurikulum::rekap_jenis_mk::1",
            source_file=source_file,
            chunk_type="rekap_jenis_mk",
            text="\n".join(lines),
            extra={"rows": rekap_rows},
        ))

    return chunks


def process_kurikulum_file(path: str) -> List["Chunk"]:
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb[wb.sheetnames[0]]

    chunks: List[Chunk] = []
    chunk_counter = [0]

    judul = cv(ws, 2, 2)
    departemen = cv(ws, 3, 2)
    if judul or departemen:
        chunk_counter[0] += 1
        chunks.append(Chunk(
            chunk_id="kurikulum::info_umum::1",
            source_file=path,
            chunk_type="info_umum",
            text=f"{judul or ''}\n{departemen or ''}".strip(),
        ))

    max_row = ws.max_row
    semester_header_rows = []
    for r in range(1, max_row + 1):
        left_val = cv(ws, r, 2)
        right_val = cv(ws, r, 9)
        m_left = SEMESTER_RE.match(left_val) if isinstance(left_val, str) else None
        m_right = SEMESTER_RE.match(right_val) if isinstance(right_val, str) else None
        if m_left or m_right:
            semester_header_rows.append((r, int(m_left.group(1)) if m_left else None,
                                          int(m_right.group(1)) if m_right else None))

    mk_pilihan_header_row = None
    for r in range(1, max_row + 1):
        if is_label(cv(ws, r, 2), "MK Pilihan Keahlian Prodi"):
            mk_pilihan_header_row = r
            break

    for (r, sem_l, sem_r) in semester_header_rows:
        if mk_pilihan_header_row and r > mk_pilihan_header_row:
            continue  # baris "Semester 7" di DALAM section MK Pilihan, bukan blok utama
        if sem_l:
            chunks.extend(parse_semester_block(ws, r, LEFT_COLS, sem_l, path, chunk_counter))
        if sem_r:
            chunks.extend(parse_semester_block(ws, r, RIGHT_COLS, sem_r, path, chunk_counter))

    if mk_pilihan_header_row:
        start_row = mk_pilihan_header_row + 3
        chunks.extend(parse_mk_pilihan_dan_rekap(ws, start_row, path, chunk_counter))

    # --- Tambahkan chunk global rekap MK Wajib Nasional & MK Wajib Institusi ---
    all_wn = []
    all_wi = []
    for c in chunks:
        if c.chunk_type == "mata_kuliah":
            jenis = c.extra.get("jenis_mk", _get_jenis_mk(c.kode_mk))
            if jenis == "MK Wajib Nasional":
                all_wn.append(c)
            elif jenis == "MK Wajib Institusi/Jurusan":
                all_wi.append(c)

    if all_wn or all_wi:
        recap_lines = ["Rekapitulasi Mata Kuliah Berdasarkan Jenis (seluruh semester):"]
        recap_lines.append("")

        if all_wn:
            recap_lines.append(f"MK Wajib Nasional (WN) — total {len(all_wn)} mata kuliah:")
            for c in sorted(all_wn, key=lambda x: (x.semester or 0, x.kode_mk or "")):
                recap_lines.append(
                    f"  - Semester {c.semester}: {c.nama_mk} (Kode: {c.kode_mk})"
                )
            recap_lines.append("")

        if all_wi:
            recap_lines.append(f"MK Wajib Institusi/Jurusan (WI) — total {len(all_wi)} mata kuliah:")
            for c in sorted(all_wi, key=lambda x: (x.semester or 0, x.kode_mk or "")):
                recap_lines.append(
                    f"  - Semester {c.semester}: {c.nama_mk} (Kode: {c.kode_mk})"
                )
            recap_lines.append("")

        # Kalimat ringkas untuk retrieval chatbot
        wn_names = ", ".join(c.nama_mk for c in sorted(all_wn, key=lambda x: x.semester or 0))
        wi_names = ", ".join(c.nama_mk for c in sorted(all_wi, key=lambda x: x.semester or 0))
        if wn_names:
            recap_lines.append(f"Daftar MK Wajib Nasional: {wn_names}.")
        if wi_names:
            recap_lines.append(f"Daftar MK Wajib Institusi/Jurusan: {wi_names}.")

        chunk_counter[0] += 1
        chunks.insert(0, Chunk(
            chunk_id="kurikulum::rekap_jenis_wajib::1",
            source_file=path,
            chunk_type="rekap_jenis_wajib",
            text="\n".join(recap_lines),
            extra={
                "wn_count": len(all_wn),
                "wi_count": len(all_wi),
                "wn_list": [{"kode": c.kode_mk, "nama": c.nama_mk, "semester": c.semester} for c in all_wn],
                "wi_list": [{"kode": c.kode_mk, "nama": c.nama_mk, "semester": c.semester} for c in all_wi],
            },
        ))

    return chunks


def build_kurikulum_lookup(kurikulum_chunks: List["Chunk"]) -> Dict[str, dict]:
    """Bangun dict nama_mk (lowercase, normalized) -> data kurikulum dari chunk Excel.
    Dipakai untuk override kode_mk dan enriching metadata RPS DOCX."""
    lookup: Dict[str, dict] = {}
    for c in kurikulum_chunks:
        if c.chunk_type in ("mata_kuliah", "mk_pilihan") and c.nama_mk:
            key = re.sub(r"\s+", " ", c.nama_mk.strip().lower())
            lookup[key] = {
                "kode_mk": c.kode_mk,
                "nama_mk": c.nama_mk,
                "semester": c.semester,
                "sks_t": c.extra.get("sks_t"),
                "sks_p": c.extra.get("sks_p"),
                "jam_t": c.extra.get("jam_t"),
                "jam_p": c.extra.get("jam_p"),
            }
    return lookup


def collect_input_xlsx_files(patterns: List[str]) -> List[str]:
    files = []
    for pattern in patterns:
        matched = glob.glob(pattern, recursive=True)
        if not matched and os.path.isfile(pattern):
            matched = [pattern]
        files.extend(matched)
    return sorted(set(f for f in files if f.lower().endswith(".xlsx") and not os.path.basename(f).startswith("~$")))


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
def process_docx_file(docx_path: str, xlsx_lookup: Optional[Dict[str, dict]] = None,
                      xlsx_source_file: str = "") -> List[Chunk]:
    """Proses 1 file RPS DOCX. Jika xlsx_lookup diberikan, kode MK dan info semester/jam
    akan di-override menggunakan data kurikulum Excel (sumber kebenaran).
    xlsx_source_file: nama file Excel untuk dipakai sebagai source_file pada chunk metadata."""
    print(f"[INFO] Memproses: {docx_path}")
    try:
        chunks = parse_rps_document(docx_path)
    except Exception as e:
        print(f"[WARN] Parser khusus RPS gagal ({e}), pakai fallback generic chunking.")
        chunks = []

    if not chunks:
        print("[INFO] Struktur RPS tidak terdeteksi / kosong -> fallback generic chunking.")
        chunks = fallback_chunk_document(docx_path)

    # --- Override kode_mk dan enriching dengan data Excel ---
    if xlsx_lookup and chunks:
        # Cari nama MK dari chunk metadata
        nama_from_rps = None
        kode_from_rps = None
        for c in chunks:
            if c.chunk_type == "metadata":
                if c.nama_mk:
                    nama_from_rps = re.sub(r"\s+", " ", c.nama_mk.strip().lower())
                if c.kode_mk:
                    kode_from_rps = c.kode_mk.strip()
                break

        if not nama_from_rps:
            # Coba ambil dari nama file (fallback) — hapus kode prefix numerik di depan
            stem = re.sub(r"^[A-Z]{2}\d+\s*_\s*", "", Path(docx_path).stem, flags=re.IGNORECASE)
            nama_from_rps = re.sub(r"[_\-]+", " ", stem.lower()).strip()

        # --- Normalisasi nama MK: handle variasi ejaan umum ---
        def _normalize_mk_name(s: str) -> str:
            """Normalisasi nama MK untuk mempermudah matching."""
            s = s.lower().strip()
            s = re.sub(r'basisdata', 'basis data', s)
            s = re.sub(r'praktikun\b', 'praktikum', s)
            s = re.sub(r'prak\.\s*', 'praktikum ', s)
            s = re.sub(r'^prak\s+', 'praktikum ', s)
            s = re.sub(r'\bstatistika\b', 'statistik', s)
            s = re.sub(r'pemodelaan', 'pemodelan', s)
            s = re.sub(r'\banalisa\b', 'analisis', s)
            s = re.sub(r'\banalitika\b', 'analisis', s)
            s = re.sub(r'\s+', ' ', s).strip()
            return s

        # Buat lookup ternormalisasi
        normalized_lookup = {_normalize_mk_name(k): v for k, v in xlsx_lookup.items()}

        # Nama dari metadata RPS (sudah diambil di atas)
        nama_norm_rps = _normalize_mk_name(nama_from_rps) if nama_from_rps else ""

        # Nama dari FILENAME (lebih spesifik: mencantumkan "Praktikum" kalau memang praktikum)
        stem = Path(docx_path).stem
        stem_clean = re.sub(r'^[A-Za-z]{2}\d+[\s_]*', '', stem)  # hapus kode prefix
        nama_from_file = re.sub(r'[_\-]+', ' ', stem_clean).strip()
        nama_norm_file = _normalize_mk_name(nama_from_file)

        # --- Fungsi matching: token overlap score (Jaccard) ---
        def _match_score(a: str, b: str) -> float:
            ta = set(a.lower().split())
            tb = set(b.lower().split())
            if not ta or not tb:
                return 0.0
            return len(ta & tb) / len(ta | tb)

        def _find_best(candidate_name: str):
            """Cari match terbaik di normalized_lookup untuk candidate_name."""
            # Exact match dulu
            if candidate_name in normalized_lookup:
                return normalized_lookup[candidate_name], 1.0, "exact"
            # Fuzzy
            best_score, best_val = 0.0, None
            for key_norm, val in normalized_lookup.items():
                s = _match_score(candidate_name, key_norm)
                if s > best_score:
                    best_score, best_val = s, val
            return best_val, best_score, "fuzzy"

        # Cari match untuk KEDUA kandidat nama
        match_rps, score_rps, how_rps = _find_best(nama_norm_rps) if nama_norm_rps else (None, 0.0, "")
        match_file, score_file, how_file = _find_best(nama_norm_file) if nama_norm_file else (None, 0.0, "")

        # Strategi pemilihan match terbaik:
        # - Jika nama file mengandung "praktikum" tapi metadata RPS tidak → prefer file match
        #   (contoh: file "Praktikum Statistika Dasar" tapi metadata RPS bilang "Statistika Dasar")
        # - Selain itu, ambil skor tertinggi asal >= 0.65
        file_has_praktikum = 'praktikum' in nama_norm_file
        rps_has_praktikum = 'praktikum' in nama_norm_rps
        match_from_file_is_praktikum = match_file and 'praktikum' in _normalize_mk_name(match_file.get('nama_mk', ''))
        match_from_rps_is_praktikum = match_rps and 'praktikum' in _normalize_mk_name(match_rps.get('nama_mk', ''))

        data_excel = None
        chosen_source = None

        if file_has_praktikum and not rps_has_praktikum and match_from_file_is_praktikum and score_file >= 0.5:
            # Filename menunjukkan ini praktikum, metadata RPS tidak → percaya filename
            data_excel = match_file
            chosen_source = f"file-praktikum (score={score_file:.2f}): '{nama_from_file}'"
        elif score_rps >= 0.65 and score_file >= 0.65:
            # Keduanya punya skor bagus → ambil yang lebih tinggi
            if score_file >= score_rps and match_from_file_is_praktikum == file_has_praktikum:
                data_excel = match_file
                chosen_source = f"file-score ({how_file}, score={score_file:.2f}): '{nama_from_file}'"
            else:
                data_excel = match_rps
                chosen_source = f"rps-score ({how_rps}, score={score_rps:.2f}): '{nama_from_rps}'"
        elif score_rps >= 0.65:
            data_excel = match_rps
            chosen_source = f"rps ({how_rps}, score={score_rps:.2f}): '{nama_from_rps}'"
        elif score_file >= 0.65:
            data_excel = match_file
            chosen_source = f"file ({how_file}, score={score_file:.2f}): '{nama_from_file}'"
        elif score_rps == 1.0:
            data_excel = match_rps
            chosen_source = f"rps-exact: '{nama_from_rps}'"
        elif score_file == 1.0:
            data_excel = match_file
            chosen_source = f"file-exact: '{nama_from_file}'"

        if data_excel:
            print(f"[INFO]    -> Match ({chosen_source}) -> Excel: '{data_excel.get('nama_mk')}' Kode={data_excel.get('kode_mk')}")

        if data_excel:
            kode_baru = data_excel.get("kode_mk")
            semester_baru = data_excel.get("semester")
            nama_baru = data_excel.get("nama_mk")
            sks_t = data_excel.get("sks_t") or 0
            sks_p = data_excel.get("sks_p") or 0
            jam_t = data_excel.get("jam_t") or 0
            jam_p = data_excel.get("jam_p") or 0
            
            # Cari companion praktikum dari xlsx_lookup
            companion_info = ""
            if xlsx_lookup and nama_baru:
                nm_lower = nama_baru.lower().replace("praktikun", "").replace("praktikum", "").strip()
                for entry in xlsx_lookup.values():
                    en_lower = (entry.get("nama_mk") or "").lower()
                    is_companion_prak = (
                        en_lower != (nama_baru or "").lower()
                        and nm_lower and nm_lower in en_lower
                        and ("praktikun" in en_lower or "praktikum" in en_lower)
                        and entry.get("semester") == semester_baru
                    )
                    is_companion_teori = (
                        en_lower != (nama_baru or "").lower()
                        and ("praktikun" in (nama_baru or "").lower() or "praktikum" in (nama_baru or "").lower())
                        and nm_lower and nm_lower in en_lower
                        and entry.get("semester") == semester_baru
                        and "praktikun" not in en_lower and "praktikum" not in en_lower
                    )
                    if is_companion_prak:
                        companion_info = (
                            f"\nMata kuliah ini memiliki PRAKTIKUM: {entry.get('nama_mk')} "
                            f"(Kode: {entry.get('kode_mk')}, SKS Praktik: {entry.get('sks_p') or 0}, "
                            f"Jam Praktik: {entry.get('jam_p') or 0})"
                        )
                        break
                    elif is_companion_teori:
                        companion_info = (
                            f"\nMata kuliah ini adalah praktikum dari: {entry.get('nama_mk')} "
                            f"(Kode: {entry.get('kode_mk')}, SKS Teori: {entry.get('sks_t') or 0}, "
                            f"Jam Teori: {entry.get('jam_t') or 0})"
                        )
                        break
            
            info_extra = (
                f"\n[DATA KURIKULUM 2026 — PRIORITAS UTAMA: "
                f"Kode MK: {kode_baru or '-'} | "
                f"Nama MK: {nama_baru or '-'} | "
                f"Semester: {semester_baru or '-'} | "
                f"SKS Teori: {sks_t} | SKS Praktik: {sks_p} | "
                f"Jam Teori: {jam_t} | Jam Praktik: {jam_p}]"
                f"{companion_info}"
            )
            for c in chunks:
                # Update kode_mk dan semester di semua chunk dari file ini
                if kode_baru:
                    c.kode_mk = kode_baru
                if semester_baru:
                    c.semester = semester_baru
                
                # Ubah nama file sumber untuk semua chunk agar LLM tidak halusinasi
                # dari folder "SEMESTER 5" atau kode lama "SD045..."
                new_filename = f"RPS_{kode_baru}_{data_excel.get('nama_mk', 'MK')}.docx"
                
                # Update teks metadata chunk
                if c.chunk_type == "metadata":
                    new_text = c.text
                    # Ganti baris "kode_mk: <kode_lama>" dengan kode baru dari Excel
                    if kode_baru and kode_from_rps and kode_from_rps != kode_baru:
                        new_text = re.sub(
                            rf"(?i)(kode_mk\s*:\s*){re.escape(kode_from_rps)}",
                            rf"\g<1>{kode_baru}",
                            new_text
                        )
                    # Override semester di teks chunk dengan data Excel (sumber kebenaran terbaru)
                    if semester_baru:
                        new_text = re.sub(
                            r"(?i)(semester\s*:\s*)\S+",
                            rf"\g<1>{semester_baru}",
                            new_text
                        )
                    # Tambahkan info kurikulum 2026 sebagai sumber utama
                    c.text = new_text + info_extra
                    # Ubah source_file metadata chunk ke Excel agar sumber yang ditampilkan akurat
                    if xlsx_source_file:
                        c.source_file = os.path.basename(xlsx_source_file)
                    else:
                        c.source_file = new_filename
                else:
                    c.source_file = new_filename
                    
                c.extra["kurikulum_2026"] = data_excel
            print(f"[INFO]    -> Match Excel: '{data_excel.get('nama_mk')}' "
                  f"Kode={kode_baru}, Sem={semester_baru}")
        else:
            print(f"[WARN]    -> Tidak ditemukan data Excel untuk MK: '{nama_from_rps}'")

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
    files = sorted(set(
        f for f in files
        if f.lower().endswith(".docx")
        and not os.path.basename(f).startswith("~$")  # skip temporary Word lock files
    ))
    return files


if __name__ == "__main__":
    all_chunks: List[Chunk] = []

    # ============================================================
    # LANGKAH 1: Proses XLSX (Kurikulum) dulu — jadi sumber kebenaran
    # ============================================================
    XLSX_TARGET = "data/Struktur Kurikulum SDT 2026 Final .xlsx"
    input_xlsx_files = []
    if os.path.isfile(XLSX_TARGET):
        input_xlsx_files = [XLSX_TARGET]
        print(f"[INFO] File kurikulum utama ditemukan: {XLSX_TARGET}")
    else:
        input_xlsx_files = collect_input_xlsx_files(INPUT_XLSX_GLOB_PATTERNS)
        print(f"[WARN] File kurikulum utama tidak ditemukan di '{XLSX_TARGET}', "
              f"scan semua .xlsx: {len(input_xlsx_files)} file.")

    kurikulum_chunks_all: List[Chunk] = []
    for f in input_xlsx_files:
        print(f"[INFO] Memproses kurikulum: {f}")
        kchunks = process_kurikulum_file(f)
        print(f"[INFO] -> {len(kchunks)} chunk kurikulum dihasilkan.")
        kurikulum_chunks_all.extend(kchunks)

    # Bangun lookup nama_mk -> data excel untuk dipakai saat proses DOCX
    xlsx_lookup = build_kurikulum_lookup(kurikulum_chunks_all)
    print(f"[INFO] Lookup kurikulum Excel: {len(xlsx_lookup)} mata kuliah terindeks.")

    # Tambahkan chunk kurikulum ke all_chunks (diletakkan PALING DEPAN)
    all_chunks.extend(kurikulum_chunks_all)

    # ============================================================
    # LANGKAH 2: Proses DOCX (RPS per mata kuliah) — enriched dengan data Excel
    # ============================================================
    input_files = collect_input_files(INPUT_GLOB_PATTERNS)
    print(f"\nDitemukan {len(input_files)} file .docx (RPS) untuk diproses.")
    for f in input_files:
        all_chunks.extend(process_docx_file(f, xlsx_lookup=xlsx_lookup,
                                             xlsx_source_file=input_xlsx_files[0] if input_xlsx_files else ""))

    # Buang chunk duplikat dari file DOCX di luar folder "SEMESTER N" bila
    # mata kuliah yang sama sudah punya file resmi di folder SEMESTER (mis.
    # salinan lama "SD043110_Sistem Rekomendasi.docx" yang isinya sama dengan
    # RPS Eksplorasi dan Visualisasi Data). Chunk kurikulum Excel tidak disentuh.
    official_mks = {
        (c.nama_mk or "").strip().lower()
        for c in all_chunks
        if c.source_file.lower().endswith(".docx")
        and str(c.source_folder or "").upper().startswith("SEMESTER ")
        and c.nama_mk
    }
    if official_mks:
        before_dedupe = len(all_chunks)
        all_chunks = [
            c for c in all_chunks
            if not (
                c.source_file.lower().endswith(".docx")
                and not str(c.source_folder or "").upper().startswith("SEMESTER ")
                and (c.nama_mk or "").strip().lower() in official_mks
            )
        ]
        removed_dup = before_dedupe - len(all_chunks)
        if removed_dup:
            print(f"[INFO] Menghapus {removed_dup} chunk duplikat dari file non-folder SEMESTER.")

    # --- BARU: cross-check — tandai mata kuliah di kurikulum yang BELUM ADA
    # dokumen RPS-nya. Dicek dua arah karena skema KODE MK bisa berbeda
    # antara RPS lama dan kurikulum baru (mis. RPS lama "SD043104" vs
    # kurikulum baru "DS26043103" untuk mata kuliah yang SAMA, "Pemrograman
    # 3") — kalau hanya dicocokkan lewat kode, kasus ini salah ditandai
    # "belum ada RPS" padahal RPS-nya ada tapi kodenya belum diupdate:
    #   1) cocok KODE   -> pasti ada RPS-nya (paling dipercaya)
    #   2) cocok NAMA saja (kode beda/tidak match) -> kemungkinan RPS ada
    #      tapi kode di RPS belum disamakan dengan kurikulum baru -> ditandai
    #      khusus supaya orangnya sadar ada isu penomoran, bukan RPS hilang
    #   3) tidak cocok keduanya -> benar-benar belum ada RPS
    def norm_nama(s):
        return re.sub(r"\s+", " ", (s or "").strip().lower())

    kode_mk_di_rps = {
        c.kode_mk.strip().upper()
        for c in all_chunks
        if c.chunk_type == "metadata" and c.kode_mk
    }
    nama_mk_di_rps = {
        norm_nama(c.nama_mk)
        for c in all_chunks
        if c.chunk_type == "metadata" and c.nama_mk
    }
    for c in all_chunks:
        if c.chunk_type in ("mata_kuliah", "mk_pilihan") and c.kode_mk:
            cocok_kode = c.kode_mk.strip().upper() in kode_mk_di_rps
            cocok_nama = norm_nama(c.nama_mk) in nama_mk_di_rps
            if cocok_kode:
                c.extra["status_rps"] = "ada"
            elif cocok_nama:
                c.extra["status_rps"] = "ada_tapi_kode_beda"
                c.text += ("\n[CATATAN: Ditemukan RPS dengan NAMA mata kuliah yang sama, "
                           "tapi KODE MK di RPS berbeda dengan kode di kurikulum ini — "
                           "kemungkinan kode RPS belum diperbarui]")
            else:
                c.extra["status_rps"] = "belum_ada"
                c.text += "\n[CATATAN: Belum ditemukan dokumen RPS untuk mata kuliah ini]"
            c.extra["ada_rps"] = c.extra["status_rps"] != "belum_ada"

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

    # --- BARU: laporan mata kuliah di kurikulum yang belum punya RPS ---
    status_label = {
        "ada": "Ada",
        "ada_tapi_kode_beda": "Ada (KODE BEDA - cek manual)",
        "belum_ada": "TIDAK ADA RPS",
    }
    kurikulum_validation = []
    seen_kode = set()
    for c in all_chunks:
        if c.chunk_type in ("mata_kuliah", "mk_pilihan") and c.kode_mk and c.kode_mk not in seen_kode:
            seen_kode.add(c.kode_mk)
            kurikulum_validation.append({
                "Semester": c.semester if c.semester is not None else "Pilihan",
                "Kode": c.kode_mk,
                "Mata Kuliah": c.nama_mk,
                "Status RPS": status_label.get(c.extra.get("status_rps"), "?"),
            })
    kurikulum_validation.sort(key=lambda r: (str(r["Semester"]), r["Kode"] or ""))

    kurikulum_validation_file = os.path.join(OUTPUT_DIR, "validasi_kurikulum_vs_rps.csv")
    with open(kurikulum_validation_file, "w", newline="", encoding="utf-8") as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=["Semester", "Kode", "Mata Kuliah", "Status RPS"])
        writer.writeheader()
        writer.writerows(kurikulum_validation)

    n_tanpa_rps = sum(1 for r in kurikulum_validation if r["Status RPS"] == "TIDAK ADA RPS")
    n_kode_beda = sum(1 for r in kurikulum_validation if "KODE BEDA" in r["Status RPS"])
    print(f"Laporan Kurikulum vs RPS tersimpan di: {kurikulum_validation_file}")
    print(f"  -> {len(kurikulum_validation)} mata kuliah di kurikulum: "
          f"{n_tanpa_rps} TIDAK ADA RPS, {n_kode_beda} ada RPS tapi kode beda.")

    # ## 8. Upload ke Supabase (Vector DB)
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

            # Format teks yang akan di-embed (sertakan konteks semester & minggu)
            texts_to_embed = [
                f"Dokumen: {os.path.basename(c.source_file)}\n"
                f"Minggu ke: {c.minggu_ke or '-'} | Semester: {c.semester if c.semester is not None else '-'}\n\n{c.text}"
                for c in batch
            ]

            print(f"  Memproses batch {i // batch_size + 1} ({len(batch)} chunk)...")
            vectors = embed_texts(texts_to_embed)

            records = [
                {
                    # Gunakan uuid5 (deterministic) berdasarkan chunk_id agar upsert tidak duplikasi
                    "id": str(uuid.uuid5(uuid.NAMESPACE_DNS, c.chunk_id)),
                    "content": c.text,
                    "embedding": vec,
                    "metadata": c.to_dict()
                }
                for c, vec in zip(batch, vectors)
            ]

            # Upsert ke table "documents"
            supabase.table("documents").upsert(records).execute()

        print("\n[INFO] Selesai upload ke Vector DB!")

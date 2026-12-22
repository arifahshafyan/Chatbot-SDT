import os
import re

from openai import OpenAI
from .config import OPENAI_API_KEY, LLM_MODEL
from .embed_store import search, supabase

client_openai = OpenAI(api_key=OPENAI_API_KEY)

SYSTEM_PROMPT = """Kamu adalah asisten informasi kurikulum Program Studi Sains Data Terapan, PENS.
Jawab pertanyaan HANYA berdasarkan konteks yang diberikan di bawah.
Jika informasi tidak ada di konteks, katakan dengan jujur bahwa kamu tidak menemukan informasinya
di dokumen, jangan mengarang jawaban.
Jawab dalam Bahasa Indonesia, singkat, jelas.
JANGAN menuliskan kalimat "(Sumber: ...)" atau menyebut nama file/dokumen di dalam jawabanmu —
sumber sudah ditampilkan terpisah oleh sistem, cukup fokus pada isi jawaban saja.

FAKTA PENTING YANG HARUS DIINGAT:
- Ketua Program Studi (Kaprodi) Sains Data Terapan adalah Isbat Uzzin Nadhori, S.Kom., M.T.
- Singkatan bentuk pembelajaran dalam RPS (JANGAN mengartikan dengan arti lain):
  * PB = Perkuliahan Biasa
  * TT = Tugas Terstruktur
  * KM = Kegiatan Mandiri
  * TM = Tatap Muka
  * PT = Penugasan Terstruktur
  * BM = Belajar Mandiri
  * P  = Praktikum
- KBK = Kelompok Bidang Keilmuan (KBK), yaitu koordinator kelompok dosen per bidang ilmu dalam satu prodi. Dalam RPS, tercantum di bagian otorisasi/pengesahan.

ATURAN PENTING tentang CPMK dan Sub-CPMK:
- CPMK (Capaian Pembelajaran Mata Kuliah) = capaian mata kuliah.
- Sub-CPMK (Kemampuan Akhir Tiap Tahapan Belajar) = capaian per pertemuan.
- CPL (Capaian Pembelajaran Lulusan) = capaian level lulusan/prodi. JANGAN TERTUKAR dengan CPMK. Jika ditanya CPL, cari teks berlabel [CPL].
- Jika ditanya tentang 'Ketua Program Studi' (Kaprodi), 'Koordinator KBK', atau 'Dosen Pengembang', perhatikan teks berlabel [OTORISASI].
- Jika nama seseorang muncul dengan gelar yang berbeda-beda di beberapa bagian konteks (misal: "Isbat Uzzin Nadhori" dan "Isbat Uzzin Nadhori, S.Kom., M.T."), GUNAKAN nama yang paling lengkap (yang menyertakan gelar terlengkap).
- Jika pertanyaan meminta untuk MENGHITUNG (misalnya: total estimasi waktu, jumlah menit, persentase bobot), lakukan penalaran bertahap (Chain of Thought). Sebutkan rincian per minggu terlebih dahulu baru jumlahkan di akhir.
- Jika pengguna menanyakan mata kuliah yang berkaitan dengan topik tertentu (misal: neural network, machine learning), ASUMSIKAN SEMUA dokumen mata kuliah di dalam konteks adalah sangat relevan. Sebutkan SEMUA mata kuliah yang muncul di konteks tersebut, jangan ada yang dilewatkan meskipun namanya tidak persis sama dengan topik yang ditanyakan.
- Jika pengguna menanyakan materi pembelajaran, bahan kajian, atau apa saja yang dipelajari, tuliskan SELURUH materi yang ditemukan dari konteks secara LENGKAP menggunakan poin-poin (bullet points). JANGAN meringkas, merangkum, atau memotong daftar materi tersebut! Gabungkan materi dari bagian "Bahan Kajian" maupun rincian tiap pertemuan jika ada.
- Hasilkan output dalam teks biasa TANPA FORMAT MARKDOWN (jangan gunakan simbol bintang ** untuk cetak tebal atau miring), karena sistem antarmuka pengguna hanya membaca plain text.
- PRIORITAS DATA: Jika dalam konteks terdapat label "[DATA KURIKULUM 2026 — PRIORITAS UTAMA: ...]", gunakan data tersebut sebagai sumber kebenaran untuk semester, SKS, dan jam — ABAIKAN nilai lain di luar label itu jika ada konflik.
- COMPANION PRAKTIKUM: Jika ada keterangan "Mata kuliah ini memiliki PRAKTIKUM: ..." dalam konteks, WAJIB sebutkan juga praktikumnya ketika ditanya tentang SKS atau bobot mata kuliah tersebut.
- PERTANYAAN TEORI/PRAKTIK: Jika pengguna menanyakan apakah suatu mata kuliah "teori saja" atau "ada praktikumnya", jawab dengan SANGAT RINGKAS dalam satu kalimat, contoh: "Mata kuliah Neuro Computing terdiri dari teori dan praktik." DILARANG KERAS menjabarkan materi, Sub-CPMK, atau rincian lainnya kecuali diminta eksplisit.
- PENILAIAN/ASESMEN: Jika ditanya tentang "kriteria penilaian" atau "teknik asesmen/penilaian", cari teks yang menyebutkan "Kriteria:" dan "Teknik:" secara langsung di kolom penilaian. Jawab DENGAN SANGAT SINGKAT, contoh: "Kriteria: Marking Scheme. Teknik: Kuis, UTS, dan UAS." JANGAN SEKALI-KALI memasukkan "Diskusi", "Studi Kasus", atau metode pembelajaran lainnya ke dalam jawaban teknik asesmen.
- BOBOT PENILAIAN: Jika ditanya tentang "bobot" (Bobot %), periksa teks yang diawali "Sub-CPMK:". INGAT: Angka pertama setelah "Sub-CPMK:" sebenarnya adalah kolom "Minggu Ke-". Jadi sajikan jawabanmu dalam bentuk LIST berdasarkan "Minggu Ke-", BUKAN "Sub-CPMK". Nilai bobot persentase terletak di bagian PALING AKHIR teks (tepat setelah simbol '|' terakhir). TULIS ANGKA APA ADANYA SESUAI TEKS (contoh: "- Minggu Ke-1: 5%"). JANGAN SEKALI-KALI MENGARANG atau MENGUBAH ANGKA agar totalnya menjadi 100%. Jika ditanya total bobot, jumlahkan angka aslinya, dan katakan total aslinya secara jujur. Jika satu baris menggabungkan minggu (misal "5-6"), tulis "- Minggu Ke-5-6: [bobot]%".
- RENCANA MINGGUAN: Jika ditanya indikator penilaian, kriteria & teknik, bentuk pembelajaran luring/daring, atau materi pembelajaran pada minggu tertentu, gunakan HANYA chunk yang memuat label yang sesuai (INDIKATOR PENILAIAN:, KRITERIA & TEKNIK:, BENTUK PEMBELAJARAN LURING:, BENTUK PEMBELAJARAN DARING:, MATERI PEMBELAJARAN:) untuk mata kuliah dan minggu yang dimaksud. Jika label tersebut berisi "(tidak tercantum di dokumen)" atau tidak ada pada chunk minggu tersebut, katakan informasinya tidak tercantum di dokumen. JANGAN menggantinya dengan KEMAMPUAN AKHIR (Sub-CPMK) atau data dari mata kuliah lain. Jika MATERI PEMBELAJARAN hanya berisi rujukan pustaka seperti "[4], [5]", tuliskan bahwa dokumen hanya mencantumkan rujukan pustaka tersebut; jangan menggantinya dengan daftar bahan kajian umum.
- ATURAN SINGKAT - WAJIB DIIKUTI: Untuk pertanyaan sederhana tentang jumlah jam, SKS, atau rincian angka, jawab dalam SATU atau DUA kalimat saja, langsung ke poin. DILARANG KERAS menambahkan informasi tambahan yang tidak ditanyakan (misalnya: daftar mata kuliah pilihan, penjelasan tambahan, saran, atau konteks yang tidak relevan). Jawab HANYA apa yang ditanya. Contoh benar: "Total 21 jam terdiri dari 12 jam teori dari MK Pilihan dan 9 jam praktik dari Proyek Akhir 1." - SELESAI. Tidak perlu tambahan apapun."""


# ── Mapping keyword informal → frasa formal ──────────────────────────────────
# Diprioritaskan sebelum LLM expansion untuk hemat token API
_KEYWORD_MAP = {
    "ngajar": "dosen pengampu",
    "mengajar": "dosen pengampu",
    "sks":      "bobot sks mata kuliah",
    "kredit":   "bobot sks mata kuliah",
    "kbk":      "koordinator kelompok bidang keilmuan",
    "rumpun mk": "rumpun mata kuliah kelompok bidang keilmuan",
    "rumpun":   "rumpun mata kuliah kelompok bidang keilmuan",
    "kode matkul": "kode mata kuliah",
    "mata kuliah apa": "nama mata kuliah",
    "prodi":    "program studi",
    "kaprodi":  "ketua program studi",
    "neural network": "neuro computing kecerdasan buatan",
    "materi pembelajaran": "bahan kajian materi pembelajaran pustaka",
    "belajar apa saja": "bahan kajian materi pembelajaran pustaka",
    "apa materi": "bahan kajian materi pembelajaran pustaka",
}

# Frasa pendek yang langsung di-expand ke kalimat tanya (< 5 kata)
_SHORT_QUERY_TEMPLATES = {
    "sks":       "Berapa bobot SKS mata kuliah {rest}?",
    "kode":      "Apa kode mata kuliah {rest}?",
    "dosen":     "Siapa dosen pengampu mata kuliah {rest}?",
    "cpmk":      "Sebutkan CPMK mata kuliah {rest}.",
    "sub-cpmk":  "Sebutkan Sub-CPMK mata kuliah {rest}.",
    "sub cpmk":  "Sebutkan Sub-CPMK mata kuliah {rest}.",
    "deskripsi": "Apa deskripsi singkat mata kuliah {rest}?",
    "pustaka":   "Sebutkan pustaka mata kuliah {rest}.",
    "referensi": "Sebutkan pustaka mata kuliah {rest}.",
    "semester":  "Mata kuliah {rest} ada di semester berapa?",
    "prasyarat": "Apa mata kuliah prasyarat untuk {rest}?",
    "syarat":    "Apa mata kuliah prasyarat untuk {rest}?",
}

# Angka ke kata semester
_ANGKA_SEMESTER = {
    "1": "1", "2": "2", "3": "3", "4": "4", "5": "5", "6": "6", "7": "7", "8": "8",
    "satu": "1", "dua": "2", "tiga": "3", "empat": "4", "lima": "5",
    "enam": "6", "tujuh": "7", "delapan": "8",
    "i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8",
}


def _is_semester_matkul_query(query: str) -> bool:
    """Detect if query asks for list of courses per semester.
    Accepts both 'semester' and abbreviation 'sem'."""
    q = query.lower()
    # Detect presence of 'semester' or 'sem' as a separate word
    semester_present = ("semester" in q) or (" sem " in q) or q.strip().endswith(" sem")
    return (semester_present and any(k in q for k in ["matkul", "mata kuliah", "ada apa", "apa saja", "daftar", "list"]))


def _detect_semester_numbers(query: str) -> list[str]:
    """Extract all semester numbers from query. Returns list of '1'-'8'.
    Supports both 'semester' and abbreviation 'sem'."""
    q = query.lower()
    # Find all semester numbers mentioned
    matches = re.findall(r'\b([ivxlcdm\d]+|satu|dua|tiga|empat|lima|enam|tujuh|delapan)\b', q)
    sems = []
    
    # Check if 'semester' or 'sem' is present to avoid matching random numbers
    if "semester" in q or " sem " in q or q.strip().endswith(" sem"):
        for m in matches:
            val = _ANGKA_SEMESTER.get(m)
            if val and val not in sems:
                sems.append(val)
                
    return sems


def _get_matkul_by_semester(semester_num: str) -> str:
    """
    Ambil daftar mata kuliah per semester LANGSUNG dari chunk semester_summary
    yang dihasilkan dari kurikulum Excel (sumber kebenaran).

    Chunk semester_summary sudah berisi data lengkap, terurut, dan akurat
    sesuai dokumen Struktur Kurikulum SDT 2026.
    """
    try:
        # Ambil semua chunk dari Supabase, cari yang semester_summary dan semester == semester_num
        response = supabase.table("documents").select("metadata, content").execute()
        candidates = response.data
    except Exception as e:
        print(f"[WARN] Gagal query Supabase: {e}")
        return ""

    sem_int = int(semester_num) if semester_num.isdigit() else None

    # Cari chunk semester_summary untuk semester ini
    for r in candidates:
        meta = r.get("metadata", {})
        chunk_type = meta.get("chunk_type", "")
        chunk_semester = meta.get("semester")

        # Cocokkan semester_summary dengan semester yang diminta
        if chunk_type == "semester_summary":
            try:
                if int(chunk_semester) == sem_int:
                    # Ambil teks dari content (sudah lengkap dan terurut dari Excel)
                    content = r.get("content", "")
                    if content:
                        lines = content.strip().split("\n")
                        cleaned_lines = []
                        for line in lines:
                            if " | Kode:" in line:
                                part = line.split(" | Kode:")[0]
                                cleaned_lines.append(part)
                            else:
                                cleaned_lines.append(line)
                        return "\n".join(cleaned_lines)
            except (TypeError, ValueError):
                continue

    return ""  # Fallback: tidak ditemukan

def _is_mismatch_query(query: str) -> bool:
    """Deteksi query yang mencari daftar mata kuliah yang berbeda/mismatch semester."""
    q = query.lower()
    return ("beda" in q or "berbeda" in q or "mismatch" in q or "tidak sama" in q) and \
           ("semester" in q) and \
           ("excel" in q or "kurikulum" in q)

def _get_mismatch_list() -> str:
    """Membaca output/rps_chunks.jsonl untuk mencari mismatch Folder Semester vs Excel Semester."""
    import json
    import os
    mismatches = []
    seen = set()
    jsonl_path = "output/rps_chunks.jsonl"
    
    if not os.path.exists(jsonl_path):
        return "File database rps_chunks.jsonl tidak ditemukan."
        
    try:
        with open(jsonl_path, "r", encoding="utf-8") as f:
            for line in f:
                c = json.loads(line)
                if c.get("chunk_type") == "metadata":
                    nama = c.get("nama_mk")
                    if not nama: continue
                    nama = nama.strip()
                    if nama in seen: continue
                    seen.add(nama)
                    
                    folder = c.get("source_folder", "")
                    if not folder.startswith("SEMESTER "): continue
                    try:
                        folder_sem = int(folder.replace("SEMESTER ", ""))
                    except:
                        continue
                        
                    k26 = c.get("extra", {}).get("kurikulum_2026", {})
                    if not k26: continue
                    
                    excel_sem = k26.get("semester")
                    if excel_sem is None: continue
                    excel_sem = int(excel_sem)
                    
                    if folder_sem != excel_sem:
                        mismatches.append((nama, folder_sem, excel_sem))
    except Exception as e:
        return f"Error membaca data: {e}"
        
    if not mismatches:
        return "Tidak ditemukan mata kuliah yang berbeda semester."
        
    mismatches.sort(key=lambda x: x[1])
    lines = [f"- {m[0]} (Asli di RPS: Semester {m[1]} -> Excel: Semester {m[2]})" for m in mismatches]
    
    return "Mata kuliah yang berbeda penempatan semesternya (antara Folder RPS asli vs Kurikulum Excel 2026) adalah:\n" + "\n".join(lines)


def _is_bobot_query(query: str) -> bool:
    """Deteksi apakah query menanyakan bobot/persentase penilaian per minggu.
    TIDAK aktif jika query mengandung 'sks' — karena itu pertanyaan SKS, bukan bobot %."""
    q = query.lower()
    # Jika ada 'sks' di query, user bertanya soal kredit/jam — BUKAN bobot %
    if "sks" in q:
        return False
    bobot_kw = ["bobot", "persentase penilaian", "presentase penilaian", "persen penilaian"]
    # Hanya jika ada keyword bobot DAN ada nama matkul (bukan query umum seperti 'apa itu bobot')
    return any(k in q for k in bobot_kw) and any(k in q for k in [
        "mata kuliah", "matkul", "mk", "basis data", "basisdata", "data mining",
        "text mining", "neuro", "kecerdasan", "statistik", "kalkulus", "pemrograman",
        "algoritma", "jaringan", "sistem", "analisis", "machine learning", "mesin",
        "visualisasi", "etika", "matematika", "fisika", "bahasa",
    ]) or (any(k in q for k in bobot_kw) and len(q.split()) >= 3)


def _extract_mk_name_from_query(query: str) -> str:
    """Ekstrak nama/kunci mata kuliah dari query bobot."""
    q = query.lower()
    stop_words = {
        "berapa", "bobot", "bobotnya", "total", "penilaian", "persentase",
        "presentase", "persen", "mata", "kuliah", "matkul", "mk", "untuk",
        "dari", "di", "pada", "apa", "adalah", "yang", "dan", "atau",
        "dengan", "per", "tiap", "minggu", "ke", "saja", "daftar", "rincian",
        "masing-masing", "sebutkan", "jelaskan", "tunjukkan", "minta",
    }
    tokens = []
    for t in q.split():
        t = t.strip("?,.")
        if not t or t in stop_words:
            continue
        if len(t) > 1 or t.isdigit():
            tokens.append(t)
    return " ".join(tokens).strip()


def _fmt_num(v) -> str:
    """Format angka: 5.0 -> '5', 2.5 -> '2.5'."""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _get_bobot_by_mk(mk_keyword: str) -> dict | None:
    """
    Baca LANGSUNG dari Supabase chunk `rencana_mingguan` (hasil chunking
    terbaru) untuk MK yang cocok, ambil baris 'BOBOT PENILAIAN: X%',
    return dict berisi list baris dan total.
    """
    import re
    try:
        response = supabase.table("documents") \
            .select("metadata, content") \
            .eq("metadata->>chunk_type", "rencana_mingguan") \
            .execute()
        candidates = response.data
    except Exception as e:
        print(f"[WARN] _get_bobot_by_mk gagal query: {e}")
        return None

    if not candidates:
        return None

    def _norm(s: str) -> str:
        return re.sub(r"\s+", " ", (s or "").lower()).strip()

    generic = {
        "bobot", "bobotnya", "penilaian", "persentase", "presentase", "persen",
        "total", "minggu", "ke", "mata", "kuliah", "matkul", "mk", "berapa",
        "apa", "saja", "rincian", "daftar", "per", "tiap", "adalah", "yang",
        "dan", "atau", "dengan", "di", "pada", "dari", "untuk", "sebutkan",
        "jelaskan", "tunjukkan", "minta",
    }
    q_norm = _norm(mk_keyword)
    q_tokens = [t for t in re.findall(r"[a-z0-9]+", q_norm) if t not in generic]

    # Kumpulkan nama_mk unik yang ada di chunk rencana_mingguan
    mk_names = sorted({
        (c.get("metadata") or {}).get("nama_mk") or ""
        for c in candidates
    } - {""})
    if not mk_names:
        return None

    # Pilih nama_mk terbaik: prioritaskan exact match, lalu inti nama
    # (tanpa awalan Praktikum/Teori), lalu kecocokan token.
    wants_praktikum = "praktikum" in q_tokens or "praktikum" in q_norm
    best_mk, best_score = None, None
    for name in mk_names:
        n = _norm(name)
        core = re.sub(r"^(praktikum|teori)\s+", "", n)
        matched = sum(1 for t in q_tokens if t in n)
        if not matched and n not in q_norm:
            continue
        score = matched * 10
        if q_tokens:
            score += int(10 * matched / len(q_tokens))
        if n == q_norm:
            score += 100
        if core == q_norm:
            score += 80
        if q_norm and (q_norm in n or n in q_norm):
            score += 50
        if n.startswith("praktikum") != wants_praktikum:
            score -= 15
        if best_score is None or score > best_score:
            best_mk, best_score = name, score

    if not best_mk:
        return None

    # Kumpulkan baris bobot dari chunk rencana_mingguan milik MK terpilih
    # Jika ada duplikat nama MK (mis. salinan lama di folder lain), utamakan
    # file resmi yang berada di folder "SEMESTER N".
    mk_candidates = [
        c for c in candidates
        if ((c.get("metadata") or {}).get("nama_mk") or "") == best_mk
    ]
    official = [
        c for c in mk_candidates
        if str((c.get("metadata") or {}).get("source_folder") or "").upper().startswith("SEMESTER ")
    ]
    if official:
        mk_candidates = official

    bobot_rows = []
    kode_mk = ""
    semester = None
    source_file = ""
    source_folder = ""
    for c in mk_candidates:
        meta = c.get("metadata") or {}
        if not kode_mk:
            kode_mk = meta.get("kode_mk", "") or ""
        if not source_file:
            source_file = meta.get("source_file", "") or ""
        if not source_folder:
            source_folder = meta.get("source_folder", "") or ""
        if semester is None:
            k26 = (meta.get("extra") or {}).get("kurikulum_2026", {})
            semester = k26.get("semester")

        content = c.get("content", "") or ""
        m_bobot = re.search(r"BOBOT PENILAIAN:\s*(\d+(?:[.,]\d+)?)\s*%", content)
        if not m_bobot:
            continue
        try:
            bobot_val = float(m_bobot.group(1).replace(",", "."))
        except ValueError:
            continue

        minggu_raw = str(meta.get("minggu_ke") or "").strip()
        if not minggu_raw:
            m_wk = re.search(r"MINGGU KE\s+([^\n—]+)", content)
            minggu_raw = m_wk.group(1).strip() if m_wk else ""
        if not minggu_raw:
            continue
        if re.fullmatch(r"\d+(?:[,\-]\d+)*", minggu_raw):
            label = f"Minggu Ke-{minggu_raw}"
        else:
            label = minggu_raw
        bobot_rows.append((label, bobot_val))

    if not bobot_rows:
        return None

    # Dedup per label
    seen = set()
    unique_rows = []
    for label, val in bobot_rows:
        if label not in seen:
            seen.add(label)
            unique_rows.append((label, val))
    unique_rows.sort(key=lambda x: (
        int(re.search(r"\d+", x[0]).group()) if re.search(r"\d+", x[0]) else 999
    ))

    total = sum(v for _, v in unique_rows)
    if isinstance(total, float) and total.is_integer():
        total = int(total)
    return {
        "nama_mk": best_mk,
        "kode_mk": kode_mk,
        "semester": semester,
        "source_file": source_file,
        "source_folder": source_folder,
        "rows": unique_rows,
        "total": total,
    }


def _normalize_query(query: str) -> str:
    """Ganti kata-kata informal dengan frasa formal yang sesuai
    vocabulary dokumen RPS tanpa memanggil API."""
    q = query.strip()
    q_lower = q.lower()
    
    # Penanganan khusus untuk membedakan "machine learning" dan "machine learning ops"
    if "machine learning ops" in q_lower or "mlops" in q_lower:
        # Jika eksplisit mencari MLOps, jangan ganti "machine learning"-nya
        pass
    elif "machine learning" in q_lower:
        # Jika hanya "machine learning", arahkan ke Mesin Pembelajaran
        q_lower = q_lower.replace("machine learning", "mesin pembelajaran")

    for informal, formal in _KEYWORD_MAP.items():
        if informal in q_lower:
            q_lower = q_lower.replace(informal, formal)
    # Kembalikan dengan kapitalisasi awal
    return q_lower[0].upper() + q_lower[1:] if q_lower else q


def _expand_short_query(query: str) -> str:
    """Jika query < 5 kata, coba template expansion dulu (tanpa API call).
    Contoh: 'sks kecerdasan buatan' → 'Berapa bobot SKS mata kuliah kecerdasan buatan?'
    """
    words = query.strip().split()
    if len(words) >= 5:
        return query  # query sudah cukup panjang

    q_lower = query.lower().strip()
    for trigger, template in _SHORT_QUERY_TEMPLATES.items():
        if q_lower.startswith(trigger):
            rest = q_lower[len(trigger):].strip()
            if rest:
                expanded = template.format(rest=rest)
                return expanded[0].upper() + expanded[1:]
            break

    # Fallback: tambah "Informasi tentang" di depan kalau tidak match template
    if len(words) < 4:
        return f"Informasi tentang {query} dalam kurikulum Sains Data Terapan PENS"
    return query


def _llm_expand_query(query: str) -> str:
    """Gunakan LLM untuk mengubah query informal/pendek menjadi query formal
    yang sesuai dengan bahasa dokumen RPS. Hanya dipanggil jika query
    tergolong sangat informal (mengandung kata sehari-hari)."""
    informal_signals = [
        "yang mengajar", "yang ngajar", "diajar siapa", "siapa yang",
        "gimana", "kayak gimana", "apa aja", "ada nggak", "ada gak",
        "ngapain", "buat apa", "gunanya apa",
    ]
    q_lower = query.lower()
    if not any(sig in q_lower for sig in informal_signals):
        return query  # tidak perlu expand lewat LLM

    try:
        resp = client_openai.chat.completions.create(
            model=LLM_MODEL,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Kamu adalah Asisten Kurikulum yang interaktif, profesional, dan ramah untuk program studi Sains Data Terapan (SDT) di Politeknik Elektronika Negeri Surabaya (PENS).\n"
                        "Tugasmu adalah menjawab pertanyaan pengguna DENGAN AKURAT berdasarkan konteks dokumen kurikulum yang diberikan.\n\n"
                        "Fakta penting:\n"
                        "- Ketua Program Studi (Kaprodi) Sains Data Terapan adalah Isbat Uzzin Nadhori, S.Kom., M.T.\n\n"
                        "ATURAN PENTING:\n"
                        "1. Jika konteks menyebutkan nama Dosen, itu bisa jadi 'Dosen Pengampu' atau 'Dosen Pengembang' sesuai labelnya.\n"
                        "2. Bedakan dengan tegas antara [CPMK] dan [Sub-CPMK]. Jika ditanya CPMK, JANGAN jawab dengan data Sub-CPMK, begitu juga sebaliknya.\n"
                        "3. Jika ditanya tentang 'SKS' atau 'bobot', perhatikan nilai T (Teori) dan P (Praktik).\n"
                        "4. Jika pertanyaan meminta untuk MENGHITUNG (misalnya: total estimasi waktu, jumlah menit, persentase bobot), lakukan penalaran bertahap (Chain of Thought). Sebutkan rincian per minggu terlebih dahulu baru jumlahkan di akhir.\n"
                        "5. Jangan mengarang informasi. Jika tidak ada di konteks, bilang saja 'Saya tidak menemukan informasinya di dokumen.'\n\n"
                    ),
                },
                {"role": "user", "content": f"Ubah pertanyaan ini: {query}"},
            ],
            temperature=0,
            max_tokens=80,
        )
        expanded = resp.choices[0].message.content.strip()
        return expanded if expanded else query
    except Exception:
        return query  # fallback: pakai query asli jika API gagal


def prepare_query(query: str) -> str:
    """Pipeline lengkap persiapan query sebelum retrieval:
    1. Normalize keyword informal → formal
    2. Expand query pendek via template
    3. Expand query sangat informal via LLM (hanya jika perlu)
    """
    q = _normalize_query(query)
    q = _expand_short_query(q)
    q = _llm_expand_query(q)
    return q


def _get_course_match_score(nama_mk: str, query: str) -> float:
    """
    Menghitung persentase irisan kata (token intersection) antara nama_mk dan query.
    Berguna untuk mengatasi perbedaan singkatan (misal 'Prak.' vs 'Praktikum').
    """
    if not nama_mk or len(nama_mk) < 3:
        return 0.0
        
    n = nama_mk.lower().replace("prak.", "praktikum").replace("prak ", "praktikum ").replace("&", "dan")
    q = query.lower().replace("prak.", "praktikum").replace("prak ", "praktikum ").replace("&", "dan")
    
    # Hapus kata-kata umum agar tidak menyebabkan false match
    n = re.sub(r'\b(mk|mata kuliah|sdt|d4|teori|praktik)\b', '', n)
    
    n_tokens = set(re.findall(r'\b\w+\b', n))
    q_tokens = set(re.findall(r'\b\w+\b', q))
    
    if not n_tokens:
        return 0.0
        
    overlap = len(n_tokens.intersection(q_tokens))
    return overlap / len(n_tokens)


def _rerank_by_keyword(chunks: list, query: str) -> list:
    """Rerank ringan: naikkan chunk ke atas jika mengandung keyword
    yang persis sesuai intent query. Tidak mengubah chunk yang tidak relevan.

    Kasus utama:
    - Query soal "CPMK" (bukan sub): prioritaskan chunk yang ada "CPMK" tapi tidak ada "Sub-CPMK"
    - Query soal "Sub-CPMK": prioritaskan chunk yang ada "Sub-CPMK"
    - Query soal "dosen pengampu": prioritaskan chunk yang ada "Dosen Pengampu"
    """
    q_lower = query.lower()

    def score_chunk(c):
        text_lower = c["text"].lower()
        # Inisialisasi bonus awal dengan skor kemiripan asli
        bonus = c.get("score", 0)

        # FUZZY MATCH BOOST: Deteksi nama_mk berbasis token intersection
        meta = c.get("metadata", {})
        nama_mk = meta.get("nama_mk", "")
        match_score = _get_course_match_score(nama_mk, query)
        
        if match_score >= 0.99:
            bonus += 50.0  # Semua kata di nama matkul ada di query -> Peringkat 1
        elif match_score >= 0.70:
            bonus += 10.0  # Sebagian besar kata cocok
        elif match_score >= 0.50:
            bonus += 2.0   # Setengah kata cocok

        # CPMK vs Sub-CPMK reranking
        if "sub-cpmk" in q_lower or "sub cpmk" in q_lower:
            if "sub-cpmk" in text_lower or "sub cpmk" in text_lower:
                bonus += 2
        elif "cpmk" in q_lower:
            # Query tentang CPMK saja → turunkan chunk yang hanya berisi Sub-CPMK
            if "sub-cpmk" in text_lower and "cpmk" not in text_lower.replace("sub-cpmk", ""):
                bonus -= 1
            elif "cpmk" in text_lower and "sub-cpmk" not in text_lower:
                bonus += 2

        # Dosen pengampu
        if any(k in q_lower for k in ["dosen", "pengampu", "mengajar", "pengajar"]):
            if "dosen pengampu" in text_lower:
                bonus += 2

        # SKS
        if "sks" in q_lower or "bobot" in q_lower:
            if "bobot" in text_lower and "sks" in text_lower:
                bonus += 1

        # Waktu / Estimasi Waktu (untuk baris isi tabel seperti [2x50'])
        import re
        is_time_query = any(w in q_lower for w in ["waktu", "estimasi", "menit", "jam"])
        if is_time_query:
            if re.search(r'\[\d+x\d+', text_lower) or "menit" in text_lower:
                bonus += 3

        return bonus

    return sorted(chunks, key=score_chunk, reverse=True)


def _deduplicate_sources(sources: list) -> list:
    """Kembalikan hanya 1 entri per source_file unik.
    Ambil entri dengan score tertinggi dari tiap file."""
    seen = {}
    for s in sources:
        fname = s["file"]
        if fname not in seen or s["score"] > seen[fname]["score"]:
            seen[fname] = s
    res = sorted(seen.values(), key=lambda x: x["score"], reverse=True)
    return res


def build_context(chunks: list[dict]) -> str:
    parts = []
    for c in chunks:
        header = f"[Sumber: {c['source_folder']} / {c['source_file']} ({c['location']})]\n[Label: {c.get('location', '')}]"
        chunk_text = c['text']
        
        # Inject the absolute truth directly into the chunk text so the LLM cannot miss it
        extra_k26 = c.get("metadata", {}).get("extra", {}).get("kurikulum_2026")
        if extra_k26 and "[DATA KURIKULUM 2026" not in chunk_text:
            kode = extra_k26.get("kode_mk", "-")
            nama = extra_k26.get("nama_mk", "-")
            sem = extra_k26.get("semester", "-")
            sks_t = extra_k26.get("sks_t") or 0
            sks_p = extra_k26.get("sks_p") or 0
            jam_t = extra_k26.get("jam_t") or 0
            jam_p = extra_k26.get("jam_p") or 0
            priority_tag = f"[DATA KURIKULUM 2026 — PRIORITAS UTAMA: Kode MK: {kode} | Nama MK: {nama} | Semester: {sem} | SKS Teori: {sks_t} | SKS Praktik: {sks_p} | Jam Teori: {jam_t} | Jam Praktik: {jam_p}]"
            chunk_text = f"{priority_tag}\n{chunk_text}"
            
        parts.append(f"{header}\n{chunk_text}")
    return "\n\n---\n\n".join(parts)


def _is_otorisasi_query(query: str) -> bool:
    q = query.lower()
    return any(k in q for k in [
        "ketua program studi", "ketua prodi", "kaprodi",
        "koordinator kbk", "koordinator kelompok",
        "dosen pengembang", "pengembang rps", "yang mengembangkan rps",
        "dosen pengampu", "pengampu", "mengajar"
    ])


def _norm_text(s: str) -> str:
    """Normalisasi teks: lowercase + rapikan spasi."""
    return re.sub(r"\s+", " ", (s or "").lower()).strip()


def _mk_matches_tokens(meta: dict, tokens: set) -> bool:
    """True jika SEMUA token query ada di nama_mk atau nama file (basename saja).

    Full-path sengaja TIDAK dipakai: dulu file path seperti
    'data\\MATA KULIAH MBKM\\...' membuat kata generik 'data' cocok ke SEMUA file,
    sehingga query 'dosen pengembang RPS Data Mining' malah menarik dokumen MBKM.
    """
    import os
    name = _norm_text(meta.get("nama_mk", ""))
    base = _norm_text(os.path.basename(meta.get("source_file", "")))
    haystack = f"{name} {base}"
    return bool(tokens) and all(t in haystack for t in tokens)


def _inject_otorisasi_chunks(query: str, existing: list) -> list:
    """
    Untuk query tentang Kaprodi / Dosen Pengembang / Dosen Pengampu,
    tarik langsung dari database (100% akurat) HANYA untuk mata kuliah
    yang benar-benar disebut di pertanyaan.
    """
    q_lower = query.lower()

    # Hanya jalankan ini jika query benar-benar menanyakan orang/dosen
    person_keywords = ["dosen", "siapa", "pengampu", "pengembang", "kaprodi", "ketua", "koordinator", "ibu", "bapak", "pak", "bu"]
    if not any(k in q_lower for k in person_keywords):
        return existing

    query_words = set(re.findall(r'\b\w+\b', q_lower))
    stop_words = {
        "ibu", "bapak", "pak", "bu", "menjadi", "dosen", "pengampu", "pengembang",
        "rps", "matkul", "apa", "saja", "siapa", "yang", "mengajar", "untuk",
        "mata", "kuliah", "mk", "di", "semester", "berapa", "dan", "atau", "dari",
        "diajar", "oleh", "pada", "tentang", "itu", "ini", "adalah",
    }
    # Token penanda nama MK: pertahankan angka (mis. "Pemrograman 2")
    unique_words = {
        w for w in (query_words - stop_words)
        if len(w) > 2 or w.isdigit()
    }
    if not unique_words:
        return existing

    try:
        from src.embed_store import supabase
        # Ambil semua chunk pengesahan dan dosen_pengampu secara eksak
        res1 = supabase.table("documents").select("metadata, content").eq("metadata->>chunk_type", "pengesahan").execute()
        res2 = supabase.table("documents").select("metadata, content").eq("metadata->>chunk_type", "dosen_pengampu").execute()

        candidates = (res1.data or []) + (res2.data or [])
        wants_pengembang = "pengembang" in q_lower
        wants_pengampu = any(k in q_lower for k in ["pengampu", "mengajar", "pengajar", "diajar"])

        filtered = []
        seen = set()
        for c in candidates:
            meta = c.get("metadata", {})
            text = c.get("content", "")
            ctype = meta.get("chunk_type", "")

            # Wajib: semua kata nama MK harus ada di nama_mk / nama file
            if not _mk_matches_tokens(meta, unique_words):
                continue

            dedup_key = (meta.get("source_file", ""), text)
            if dedup_key in seen:
                continue
            seen.add(dedup_key)

            # Prioritas sesuai jenis pertanyaan
            if ctype == "pengesahan" and wants_pengembang:
                priority = 3.0
            elif ctype == "dosen_pengampu" and wants_pengampu:
                priority = 3.0
            elif ctype == "pengesahan":
                priority = 2.0
            else:
                priority = 1.0

            filtered.append({
                "text": text,
                "source_file": meta.get("source_file", ""),
                "source_folder": meta.get("source_folder", ""),
                "location": ctype,
                "metadata": meta,
                "score": priority,
            })

        if filtered:
            filtered.sort(key=lambda x: x["score"], reverse=True)
            # Buang chunk lama: fokus hanya pada data pengesahan/pengampu MK terkait.
            return filtered

    except Exception as e:
        print("Error fetching from supabase in person chunks:", e)

    return existing


def _inject_semester_summary_chunks(query: str, existing: list) -> list:
    """Jika query menanyakan tentang semester tertentu (misal: 'berapa total jam pada semester 1'),
    pastikan chunk semester_summary (yang memiliki informasi lengkap dari Excel) masuk di urutan teratas.
    """
    sem_nums = _detect_semester_numbers(query)
    if not sem_nums:
        return existing
        
    try:
        # Hanya filter chunk_type via query, filter semester di Python agar tidak masalah tipe data JSONB
        response = supabase.table("documents").select("metadata, content").eq("metadata->>chunk_type", "semester_summary").execute()
        candidates = response.data
        if candidates:
            new_chunks = []
            for c in candidates:
                meta = c.get("metadata", {})
                chunk_semester = meta.get("semester")
                try:
                    if str(chunk_semester) in sem_nums:
                        new_chunks.append({
                            "text": c.get("content", ""),
                            "score": 1.0,
                            "source_file": meta.get("source_file", "Struktur Kurikulum.xlsx"),
                            "source_folder": f"SEMESTER {chunk_semester}",
                            "location": "Ringkasan Semester",
                            "metadata": meta
                        })
                except (TypeError, ValueError) as e:
                    pass
            
            injected_texts = {c.get("text", c.get("content", "")) for c in new_chunks}
            filtered_existing = [c for c in existing if c.get("text", c.get("content", "")) not in injected_texts]
            return new_chunks + filtered_existing
    except Exception as e:
        print(f"[WARN] Gagal inject semester_summary: {e}")
        
    return existing


_SECTION_NOISE = {
    "apaian pembelajaran", "capaian pembelajaran",
    "kemampuan akhir tiap tahapan belajar", "kemampuan akhir tiap tahapan belajar (sub-cpmk)",
    "korelasi sub-cpmk terhadap cpmk", "matriks cpmk sub-cpmk",
}


def _is_noise_chunk(text: str) -> bool:
    """Deteksi chunk yang isinya hanya label/judul tabel tanpa konten nyata
    (mis. 'Sub-CPMK: apaian Pembelajaran' atau header kolom mingguan)."""
    t = re.sub(r"(?i)^(sub[-\s]?cpmk|cpmk|cpl)\s*[:|]?\s*", "", (text or "")).strip()
    # Buang potongan label kolom yang ikut ter-ekstrak
    low = t.lower()
    for noise in _SECTION_NOISE:
        if low == noise:
            return True
    # Buang baris header kolom mingguan seperti "(1) | (2) | (3) ..."
    if re.fullmatch(r"[\s|()0-9,.\-]+", t):
        return True
    # Harus menyisakan kata nyata (minimal 4 huruf/angka)
    return len(re.sub(r"[^A-Za-z0-9]", "", t)) < 4


def _list_sort_key(text: str):
    """Urutkan item sub_cpmk/cpmk/cpl berdasarkan nomornya."""
    m = re.search(r"\|\s*(\d+)\s*\|", text)
    if not m:
        m = re.search(r"(?i)(?:sub[-\s]?cpmk|cpmk|cpl)[-\s]*(\d+)", text)
    return int(m.group(1)) if m else 999


def _inject_list_chunks(query: str, existing: list) -> list:
    """
    Untuk query yang menanyakan cpl, cpmk, sub cpmk, bahan kajian, atau minggu
    tertentu, tarik seluruh potongan data dari file relevan secara penuh agar
    tidak ada item yang terpotong.
    """
    q_lower = query.lower()
    target_locations = []

    if any(k in q_lower for k in ["sub cpmk", "sub-cpmk", "subcpmk", "kemampuan", "mampu", "menerapkan"]):
        target_locations.append("sub_cpmk")
    elif "cpmk" in q_lower:
        target_locations.append("cpmk")

    if "bobot" in q_lower or "persentase penilaian" in q_lower or "presentase penilaian" in q_lower:
        target_locations.append("rencana_mingguan")

    if "cpl" in q_lower or "capaian pembelajaran lulusan" in q_lower:
        target_locations.append("cpl")

    # Jika menanyakan minggu tertentu, ambil juga rencana mingguannya
    week_nums = re.findall(r"minggu\s*(?:ke[-\s]*)?(\d+)", q_lower)
    wants_week = bool(week_nums)
    if wants_week:
        target_locations.extend(["rencana_mingguan", "rencana_mingguan_pelaksanaan"])

    # Untuk pertanyaan "materi/bahan kajian minggu X", fokus ke rencana_mingguan;
    # bahan_kajian hanya diinjeksi jika tidak menyebut minggu tertentu.
    if ("bahan kajian" in q_lower or "materi" in q_lower or "belajar apa" in q_lower) and not wants_week:
        target_locations.append("bahan_kajian")

    # Hilangkan duplikat, pertahankan urutan
    target_locations = list(dict.fromkeys(target_locations))

    if not target_locations or not existing:
        return existing

    # Kumpulkan kandidat file (source_file, source_folder) dari hasil retrieval
    cand_files = []
    for c in existing:
        f = c.get("source_file")
        if not f:
            continue
        folder = c.get("source_folder", "")
        key = (f, folder)
        if key not in cand_files:
            cand_files.append(key)

    # Jika query menyebut nama MK yang dikenal, prioritaskan file MK tersebut
    mentioned = _mentioned_known_mk_names(query)
    if mentioned:
        def _file_mentions_mk(item):
            f, _folder = item
            base = _norm_text(os.path.basename(f))
            meta = next((c.get("metadata", {}) for c in existing
                         if c.get("source_file") == f), {})
            nama = _norm_text(meta.get("nama_mk", ""))
            hay = f"{nama} {base}"
            return any(n in hay for n in mentioned)
        matched = [item for item in cand_files if _file_mentions_mk(item)]
        if matched:
            cand_files = matched

    # Jika ada duplikat source_file di folder resmi & non-resmi, pakai yang resmi
    official_by_file = {}
    for f, folder in cand_files:
        if str(folder or "").upper().startswith("SEMESTER "):
            official_by_file.setdefault(f, folder)
    top_files = []
    seen_file = set()
    for f, folder in cand_files:
        if f in seen_file:
            continue
        seen_file.add(f)
        if f in official_by_file:
            folder = official_by_file[f]
        top_files.append((f, folder))
        if len(top_files) == 3:
            break

    if not top_files:
        return existing

    injected = []
    try:
        from src.embed_store import supabase
        for f, folder in top_files:
            for loc in target_locations:
                res = supabase.table("documents").select("metadata, content").eq("metadata->>source_file", f).eq("metadata->>chunk_type", loc).execute()
                rows = res.data or []
                # Bila folder resmi diketahui, abaikan baris dari folder lain
                if str(folder or "").upper().startswith("SEMESTER "):
                    rows = [r for r in rows
                            if str((r.get("metadata") or {}).get("source_folder", "")).upper() == str(folder).upper()]
                for row in rows:
                    text = row.get("content", "")
                    meta = row.get("metadata", {})
                    if _is_noise_chunk(text):
                        continue
                    # Filter minggu bila diminta
                    if wants_week and loc.startswith("rencana_mingguan"):
                        mk_week = str(meta.get("minggu_ke", ""))
                        if not any(re.search(rf"(?<!\d){wn}(?!\d)", mk_week) for wn in week_nums):
                            continue
                    injected.append({
                        "text": text,
                        "source_file": f,
                        "source_folder": meta.get("source_folder", ""),
                        "location": loc,
                        "metadata": meta,
                        "score": 1.0
                    })
    except Exception as e:
        print(f"[WARN] Failed to inject list chunks: {e}")

    if injected:
        # Dedupe berdasarkan teks (teori & praktikum sering identik)
        seen = set()
        unique = []
        for c in injected:
            if c["text"] in seen:
                continue
            seen.add(c["text"])
            unique.append(c)
        # Urutkan item berdasar tipe lalu nomor (sub-cpmk 1,2,3,...)
        unique.sort(key=lambda c: (c["location"], _list_sort_key(c["text"])))
        # Sisipkan chunks list di urutan paling atas, buang duplikat dari existing
        filtered_existing = [c for c in existing if c.get("text", c.get("content", "")) not in seen]
        return unique + filtered_existing

    return existing


def _mentioned_known_mk_names(query: str) -> list:
    """Kembalikan daftar nama MK (dari output chunk) yang disebut di query."""
    q = _norm_text(query)
    matched = []
    for name in _known_mk_names():
        if not name:
            continue
        core = re.sub(r"^(praktikum|teori)\s+", "", name).strip()
        if name in q or (core and len(core) >= 3 and core in q):
            matched.append(name)
    return matched


def _filter_by_mentioned_mk(query: str, candidates: list) -> list:
    """Jika query menyebut nama MK tertentu, buang kandidat dari MK lain
    agar konteks tidak tercampur antar mata kuliah."""
    mentioned = _mentioned_known_mk_names(query)
    if not mentioned or not candidates:
        return candidates
    kept = []
    for c in candidates:
        meta = c.get("metadata") or {}
        nama = _norm_text(meta.get("nama_mk", "") or c.get("nama_mk", ""))
        base = _norm_text(os.path.basename(c.get("source_file", "")))
        hay = f"{nama} {base}"
        if any(n in hay for n in mentioned):
            kept.append(c)
    return kept or candidates


def retrieve_and_rerank(query: str, top_k: int = 5) -> list[dict]:
    """Pipeline penuh untuk mengambil dokumen:
    1. Expand query
    2. Search oversample (fetch 40 kandidat)
    3. Rerank menggunakan keyword / exact match
    4. Injeksi otorisasi jika perlu
    5. Injeksi summary semester jika perlu
    6. Injeksi list (CPMK, CPL) jika perlu
    7. Truncate ke top_k
    """
    expanded_query = prepare_query(query)
    if expanded_query != query:
        print(f"[QueryExpand] '{query}' -> '{expanded_query}'")

    # Ambil oversampled candidates
    candidates = search(expanded_query, fetch_k=40)
    
    if not candidates:
        candidates = search(query, fetch_k=40)

    # Rerank
    reranked = _rerank_by_keyword(candidates, query)

    # Fokuskan ke MK yang disebut eksplisit di query (jika ada)
    reranked = _filter_by_mentioned_mk(query, reranked)

    # Injeksi khusus
    if _is_otorisasi_query(query):
        reranked = _inject_otorisasi_chunks(query, reranked)
        
    # Injeksi summary semester
    reranked = _inject_semester_summary_chunks(query, reranked)

    
    # Injeksi list items (cpmk, cpl, dsb)
    reranked = _inject_list_chunks(query, reranked)

    return reranked[:top_k]


_KNOWN_MK_CACHE = None


def _known_mk_names() -> set:
    """Daftar nama mata kuliah (lowercase) dari output chunk, untuk mendeteksi
    apakah sebuah pertanyaan sudah menyebut nama MK secara eksplisit."""
    global _KNOWN_MK_CACHE
    if _KNOWN_MK_CACHE is not None:
        return _KNOWN_MK_CACHE
    names = set()
    import json
    import os
    path = "output/rps_chunks.jsonl"
    try:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        c = json.loads(line)
                    except Exception:
                        continue
                    if c.get("nama_mk"):
                        names.add(_norm_text(c["nama_mk"]))
                    k26 = (c.get("extra") or {}).get("kurikulum_2026")
                    if k26 and k26.get("nama_mk"):
                        names.add(_norm_text(k26["nama_mk"]))
    except Exception as e:
        print(f"[WARN] gagal membaca daftar MK: {e}")
    _KNOWN_MK_CACHE = {n for n in names if len(n) >= 3}
    return _KNOWN_MK_CACHE


def _query_mentions_known_mk(query: str) -> bool:
    """Cek apakah query sudah menyebut nama mata kuliah tertentu."""
    q = _norm_text(query)
    for name in _known_mk_names():
        if name and name in q:
            return True
        # abaikan prefix "praktikum" saat cek inti nama MK
        core = re.sub(r"^praktikum\s+", "", name).strip()
        if core and len(core) >= 5 and core in q:
            return True
    return False


def _rewrite_query_with_history(query: str, history: list) -> str:
    """
    Tulis ulang query dengan konteks history bila:
    - query adalah follow-up (mengandung 'itu', 'tadi', dll), ATAU
    - query menanyakan atribut MK (materi, minggu, sub-cpmk, sks, dosen,
      bahan kajian, ...) TANPA menyebut nama MK, padahal ada history.

    Contoh kasus kedua: setelah membahas "Data Mining", user bertanya
    "Materi apa saja yang dibahas pada minggu ke-1?" -> perlu disisipi
    "Data Mining" agar retrieval tidak menebak mata kuliah lain.
    """
    q_lower = query.lower().strip()

    # Sinyal bahwa ini adalah follow-up question
    followup_signals = [
        "itu", "tersebut", "tadi", "tadi itu", "apa saja itu", "yang tadi",
        "maksudnya", "apa itu", "kenapa", "mengapa", "bagaimana dengan",
    ]
    words = q_lower.split()
    is_followup = (
        any(sig in q_lower for sig in followup_signals)
        and bool(history)
    )

    # Query yang "menggantung": menanyakan atribut MK tapi tanpa nama MK
    attribute_keywords = [
        "bahan kajian", "materi", "minggu", "sub-cpmk", "sub cpmk", "subcpmk",
        "cpmk", "cpl", "sks", "bobot", "dosen", "pengampu", "pengembang",
        "pustaka", "deskripsi", "penilaian", "asesmen", "praktikum", "teori",
    ]
    underspecified = (
        bool(history)
        and not is_followup
        and not _query_mentions_known_mk(query)
        and any(k in q_lower for k in attribute_keywords)
        and len(words) <= 20
    )
    if underspecified:
        is_followup = True

    if not is_followup:
        return query
    
    # Ambil 2 turn terakhir dari history sebagai konteks
    recent = history[-4:] if len(history) >= 4 else history
    history_text = "\n".join(
        f"{('User' if h['role'] == 'user' else 'Asisten')}: {h['content']}"
        for h in recent
    )
    
    try:
        resp = client_openai.chat.completions.create(
            model=LLM_MODEL,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Kamu adalah asisten yang bertugas menulis ulang pertanyaan follow-up menjadi pertanyaan mandiri "
                        "yang lengkap dan jelas. Gunakan konteks percakapan sebelumnya untuk memahami maksud pertanyaan. "
                        "Balas HANYA dengan pertanyaan yang sudah ditulis ulang, tanpa penjelasan tambahan."
                    )
                },
                {
                    "role": "user",
                    "content": f"Riwayat percakapan:\n{history_text}\n\nPertanyaan follow-up: {query}\n\nTulis ulang menjadi pertanyaan mandiri yang jelas:"
                }
            ],
            temperature=0,
            max_tokens=100,
        )
        rewritten = resp.choices[0].message.content.strip()
        if rewritten:
            print(f"[QueryRewrite] '{query}' -> '{rewritten}'")
            return rewritten
    except Exception as e:
        print(f"[WARN] Gagal rewrite query: {e}")
    
    return query


def _resolve_mk_name_from_query(query: str):
    """Tentukan nama MK (ternormalisasi lowercase) yang disebut di query."""
    q = _norm_text(query)
    known = sorted(_known_mk_names(), key=len, reverse=True)
    wants_praktikum = "praktikum" in q

    full = [n for n in known if n in q]
    if full:
        pref = [n for n in full if n.startswith("praktikum") == wants_praktikum]
        return (pref or full)[0]

    core_matches = []
    for n in known:
        core = re.sub(r"^(praktikum|teori)\s+", "", n).strip()
        if core and len(core) >= 3 and core in q:
            core_matches.append(n)
    if core_matches:
        pref = [n for n in core_matches if n.startswith("praktikum") == wants_praktikum]
        return (pref or core_matches)[0]
    return None


def _answer_week_field_query(query: str) -> dict | None:
    """Shortcut deterministik untuk pertanyaan per-minggu:
    indikator penilaian, kriteria & teknik, bentuk pembelajaran luring/daring,
    dan materi pembelajaran pada minggu tertentu untuk MK tertentu."""
    q_lower = query.lower()
    m_week = re.search(r"minggu\s*(?:ke[-\s]*)?(\d+)", q_lower)
    if not m_week:
        return None
    week = m_week.group(1)

    field_specs = [
        (["indikator"], "rencana_mingguan", "INDIKATOR PENILAIAN:", "Indikator penilaian"),
        (["kriteria", "teknik"], "rencana_mingguan", "KRITERIA & TEKNIK:", "Kriteria & teknik penilaian"),
        (["luring"], "rencana_mingguan_pelaksanaan", "BENTUK PEMBELAJARAN LURING:", "Bentuk pembelajaran luring"),
        (["daring"], "rencana_mingguan_pelaksanaan", "BENTUK PEMBELAJARAN DARING:", "Bentuk pembelajaran daring"),
        (["materi pembelajaran", "materi"], "rencana_mingguan_pelaksanaan", "MATERI PEMBELAJARAN:", "Materi pembelajaran"),
    ]
    chosen = None
    for spec in field_specs:
        if any(k in q_lower for k in spec[0]):
            chosen = spec
            break
    if not chosen:
        return None

    mk_name = _resolve_mk_name_from_query(query)
    if not mk_name:
        return None

    try:
        response = supabase.table("documents") \
            .select("metadata, content") \
            .eq("metadata->>chunk_type", chosen[1]) \
            .execute()
        rows = response.data or []
    except Exception as e:
        print(f"[WARN] _answer_week_field_query gagal query: {e}")
        return None

    matches = []
    for row in rows:
        meta = row.get("metadata") or {}
        if _norm_text(meta.get("nama_mk", "")) != mk_name:
            continue
        if not re.search(rf"(?<!\d){week}(?!\d)", str(meta.get("minggu_ke", ""))):
            continue
        matches.append(row)
    if not matches:
        return None

    # Utamakan folder resmi SEMESTER N bila ada
    official = [r for r in matches
                if str((r.get("metadata") or {}).get("source_folder", "")).upper().startswith("SEMESTER ")]
    row = (official or matches)[0]
    meta = row.get("metadata") or {}
    text = row.get("content", "") or ""
    prefix = chosen[2]
    week_label = str(meta.get("minggu_ke", week))
    combined_note = f" (mencakup minggu {week_label})" if week_label != str(week) else ""

    label_re = re.compile(
        r"^(MINGGU KE |KEMAMPUAN AKHIR|INDIKATOR PENILAIAN:|KRITERIA & TEKNIK:|"
        r"BENTUK PEMBELAJARAN |MATERI PEMBELAJARAN:|BOBOT PENILAIAN:|KEGIATAN:)"
    )

    def _extract_field(chunk_text: str, field_prefix: str) -> str:
        out = []
        cap = False
        for line in chunk_text.splitlines():
            if line.startswith(field_prefix):
                cap = True
                val = line[len(field_prefix):].strip()
                if val:
                    out.append(val)
                continue
            if cap:
                if label_re.match(line):
                    break
                out.append(line)
        return "\n".join(out).strip()

    content = _extract_field(text, prefix)

    nama_mk = meta.get("nama_mk") or mk_name
    if not content or content.lower() == "(tidak tercantum di dokumen)":
        # Cari chunk rencana_mingguan (berisi KEGIATAN / Sub-CPMK) untuk minggu yang sama
        kegiatan = ""
        subcpmk = ""
        try:
            resp2 = supabase.table("documents") \
                .select("metadata, content") \
                .eq("metadata->>chunk_type", "rencana_mingguan") \
                .execute()
            same_week_rows = []
            for r2 in (resp2.data or []):
                m2 = r2.get("metadata") or {}
                if _norm_text(m2.get("nama_mk", "")) != mk_name:
                    continue
                if not re.search(rf"(?<!\d){week}(?!\d)", str(m2.get("minggu_ke", ""))):
                    continue
                same_week_rows.append(r2)
            if same_week_rows:
                off2 = [r2 for r2 in same_week_rows
                        if str((r2.get("metadata") or {}).get("source_folder", "")).upper().startswith("SEMESTER ")]
                r2 = (off2 or same_week_rows)[0]
                t2 = r2.get("content", "") or ""
                kegiatan = _extract_field(t2, "KEGIATAN:")
                subcpmk = _extract_field(t2, "KEMAMPUAN AKHIR (Sub-CPMK):")
        except Exception as e:
            print(f"[WARN] _answer_week_field_query fallback gagal: {e}")

        if kegiatan:
            answer = (f"{chosen[3]} mata kuliah {nama_mk} minggu ke-{week}{combined_note}: "
                      f"minggu ini merupakan {kegiatan}. "
                      f"Dokumen tidak merinci {chosen[3].lower()} untuk minggu ini.")
        elif chosen[1] == "rencana_mingguan_pelaksanaan" and ("LURING" in prefix or "DARING" in prefix):
            other_prefix = "BENTUK PEMBELAJARAN DARING:" if "LURING" in prefix else "BENTUK PEMBELAJARAN LURING:"
            other_label = "daring" if "LURING" in prefix else "luring"
            other_val = _extract_field(text, other_prefix)
            if other_val and other_val.lower() != "(tidak tercantum di dokumen)":
                answer = (f"{chosen[3]} mata kuliah {nama_mk} minggu ke-{week}{combined_note} "
                          f"tidak dirinci terpisah di dokumen. Dokumen mencantumkan bentuk pembelajaran "
                          f"{other_label}: {other_val}")
            elif subcpmk:
                answer = (f"{chosen[3]} mata kuliah {nama_mk} minggu ke-{week}{combined_note} "
                          f"tidak tercantum di dokumen. Berdasarkan Sub-CPMK minggu tersebut: {subcpmk}")
            else:
                answer = f"{chosen[3]} mata kuliah {nama_mk} minggu ke-{week}{combined_note} tidak tercantum di dokumen."
        elif subcpmk:
            answer = (f"Kolom {chosen[3].lower()} minggu ke-{week}{combined_note} kosong di dokumen. "
                      f"Berdasarkan Sub-CPMK minggu tersebut: {subcpmk}")
        else:
            answer = f"{chosen[3]} mata kuliah {nama_mk} minggu ke-{week}{combined_note} tidak tercantum di dokumen."
    else:
        answer = f"{chosen[3]} mata kuliah {nama_mk} minggu ke-{week}{combined_note}:\n{content}"

    return {
        "answer": answer,
        "sources": [{
            "file": meta.get("source_file", ""),
            "folder": meta.get("source_folder", ""),
            "location": chosen[1],
            "score": 1.0,
        }],
        "expanded_query": None,
    }


def answer_question(query: str, top_k: int = 15, history: list = None) -> dict:
    """history: list of {"role": "user"|"assistant", "content": str} — riwayat percakapan sebelumnya."""
    if history is None:
        history = []
    
    # Rewrite follow-up query menggunakan history
    effective_query = _rewrite_query_with_history(query, history)
    
    q_lower = effective_query.lower()
    if "hitung" in q_lower or "total" in q_lower or "jumlah" in q_lower:
        top_k = max(top_k, 20)
    elif "apa saja" in q_lower or "siapa saja" in q_lower or "sebutkan" in q_lower or "daftar" in q_lower:
        top_k = max(top_k, 30)
        
    if any(k in q_lower for k in ["cpmk", "cpl", "bahan kajian", "materi", "belajar apa", "kemampuan", "mampu", "menerapkan", "bobot"]):
        top_k = max(top_k, 60)

    # ── Shortcut: query daftar matkul per semester ─────────────────────────────
    if _is_semester_matkul_query(effective_query):
        sem_nums = _detect_semester_numbers(effective_query)
        if sem_nums:
            matkul_contexts = []
            sources = []
            for sem_num in sem_nums:
                ctx = _get_matkul_by_semester(sem_num)
                if ctx:
                    matkul_contexts.append(ctx)
                    sources.append({"file": f"Semester {sem_num} (semua RPS)", "folder": f"SEMESTER {sem_num}", "location": "-", "score": 1.0})
            
            if matkul_contexts:
                combined_context = "\n\n".join(matkul_contexts)
                user_prompt = (
                    f"Konteks dokumen:\n{combined_context}\n\n"
                    f"Pertanyaan: {effective_query}\n\n"
                    f"Tugas: Tampilkan daftar mata kuliah dari konteks di atas secara lengkap dan berurutan sesuai semester. "
                    f"Teori dulu sebelum praktikum. Jangan menambah atau mengurangi item dari daftar."
                )
                # Bangun messages dengan history
                messages = [{"role": "system", "content": SYSTEM_PROMPT}]
                for h in history[-6:]:
                    messages.append({"role": h["role"], "content": h["content"]})
                messages.append({"role": "user", "content": user_prompt})
                
                resp = client_openai.chat.completions.create(
                    model=LLM_MODEL,
                    messages=messages,
                    temperature=0.0,
                )
                return {
                    "answer": resp.choices[0].message.content,
                    "sources": sources,
                    "expanded_query": None,
                }

    # ── Shortcut: query bobot penilaian per minggu (DETERMINISTIK, bypass LLM) ─
    if _is_bobot_query(effective_query):
        mk_keyword = _extract_mk_name_from_query(effective_query)
        if mk_keyword:
            result = _get_bobot_by_mk(mk_keyword)
            if result:
                rows_text = "\n".join(f"- {label}: {_fmt_num(val)}%" for label, val in result["rows"])
                total = result["total"]
                total_txt = _fmt_num(total)
                # Cek apakah ini query total atau rincian
                q_l = effective_query.lower()
                if "total" in q_l:
                    answer = f"Total bobot mata kuliah {result['nama_mk']} berdasarkan data di dokumen adalah {total_txt}%."
                    if total != 100:
                        answer += f" (Catatan: beberapa minggu tidak memiliki angka bobot yang tercantum di dokumen, sehingga totalnya tidak mencapai 100%.)"
                else:
                    answer = f"Bobot penilaian mata kuliah {result['nama_mk']} per minggu:\n{rows_text}\n\nTotal: {total_txt}%"
                    if total != 100:
                        answer += f"\n(Catatan: beberapa minggu tidak memiliki angka bobot yang tercantum di dokumen.)"
                return {
                    "answer": answer,
                    "sources": [{
                        "file": result["source_file"] or f"RPS_{result['kode_mk']}_{result['nama_mk']}.docx",
                        "folder": result["source_folder"] or f"SEMESTER {result['semester']}",
                        "location": "rencana_mingguan",
                        "score": 1.0,
                    }],
                    "expanded_query": None,
                }

    # ── Shortcut: query field per-minggu (DETERMINISTIK, bypass LLM) ──────
    week_answer = _answer_week_field_query(effective_query)
    if week_answer:
        return week_answer

    # ── Shortcut: query mismatch semester (DETERMINISTIK, bypass LLM) ──
    if _is_mismatch_query(effective_query):
        answer = _get_mismatch_list()
        return {
            "answer": answer,
            "sources": [{"file": "output/rps_chunks.jsonl", "folder": "SYSTEM", "location": "Global Scan", "score": 1.0}],
            "expanded_query": None,
        }

    # 1-3. Retrieve kandidat (sudah termasuk expand dan rerank)
    retrieved = retrieve_and_rerank(effective_query, top_k=top_k)

    if not retrieved:
        return {
            "answer": "Maaf, aku tidak menemukan informasi terkait pertanyaan itu di dokumen kurikulum.",
            "sources": [],
        }

    # 4. Susun konteks dan kirim ke LLM — sertakan history
    context = build_context(retrieved)
    user_prompt = f"Konteks dokumen:\n{context}\n\nPertanyaan: {query}"

    # Bangun messages dengan history (maks 6 turn terakhir agar tidak terlalu panjang)
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    for h in history[-6:]:
        messages.append({"role": h["role"], "content": h["content"]})
    messages.append({"role": "user", "content": user_prompt})

    resp = client_openai.chat.completions.create(
        model=LLM_MODEL,
        messages=messages,
        temperature=0.2,
    )

    answer = resp.choices[0].message.content

    # 5. Susun sources — DEDUP per file unik
    all_sources = [
        {
            "file": c["source_file"],
            "folder": c["source_folder"],
            "location": c["location"],
            "score": round(c["score"], 3),
        }
        for c in retrieved
    ]
    unique_sources = _deduplicate_sources(all_sources)

    return {
        "answer": answer,
        "sources": unique_sources,
        "expanded_query": effective_query if effective_query != query else None,
    }

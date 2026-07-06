"""
Ekstraksi teks dari berbagai tipe file (PDF, DOCX, PPTX, XLSX) di dalam
struktur folder kurikulum. Setiap potongan teks dikembalikan bersama
metadata (folder, nama file, halaman/slide/sheet) supaya nanti bisa
dipakai untuk sitasi jawaban LLM.
"""

import os
from dataclasses import dataclass, field
from typing import List

import pdfplumber
from docx import Document as DocxDocument
from pptx import Presentation
import openpyxl


@dataclass
class RawDoc:
    text: str
    source_file: str      # nama file, contoh: "Silabus_ML.docx"
    source_folder: str    # nama folder kategori, contoh: "SEMESTER 3"
    location: str          # contoh: "hal. 2", "slide 4", "sheet 'Nilai'"
    full_path: str = field(default="")


SUPPORTED_EXT = {".pdf", ".docx", ".pptx", ".xlsx", ".xls"}


def extract_pdf(path: str, folder: str) -> List[RawDoc]:
    docs = []
    fname = os.path.basename(path)

    with pdfplumber.open(path) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            parts = []

            text = (page.extract_text() or "").strip()
            if text:
                parts.append(text)

            # Tabel sering berisi info penting (SKS, kode MK, dosen pengampu, dst)
            # yang kadang tidak ikut terbaca oleh extract_text() biasa.
            tables = page.extract_tables()
            for table in tables:
                for row in table:
                    cells = [str(c).strip() for c in row if c and str(c).strip()]
                    if cells:
                        parts.append(" | ".join(cells))

            page_text = "\n".join(parts).strip()
            if page_text:
                docs.append(RawDoc(text=page_text, source_file=fname, source_folder=folder,
                                    location=f"hal. {i}", full_path=path))
    return docs


def _iter_all_tables(doc):
    """Ambil semua tabel, termasuk yang bersarang di dalam sel tabel lain
    (kadang tabel header RPS dibuat bersarang)."""
    def walk(tables):
        for t in tables:
            yield t
            for row in t.rows:
                for cell in row.cells:
                    yield from walk(cell.tables)
    yield from walk(doc.tables)


def extract_docx(path: str, folder: str) -> List[RawDoc]:
    fname = os.path.basename(path)
    doc = DocxDocument(path)

    parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    for table in _iter_all_tables(doc):
        for row in table.rows:
            row_text = " | ".join(c.text.strip() for c in row.cells if c.text.strip())
            if row_text:
                parts.append(row_text)

    full_text = "\n".join(parts).strip()
    if not full_text:
        return []
    return [RawDoc(text=full_text, source_file=fname, source_folder=folder,
                    location="seluruh dokumen", full_path=path)]


def extract_pptx(path: str, folder: str) -> List[RawDoc]:
    docs = []
    fname = os.path.basename(path)
    prs = Presentation(path)
    for i, slide in enumerate(prs.slides, start=1):
        texts = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                for p in shape.text_frame.paragraphs:
                    line = "".join(run.text for run in p.runs).strip()
                    if line:
                        texts.append(line)
        slide_text = "\n".join(texts).strip()
        if slide_text:
            docs.append(RawDoc(text=slide_text, source_file=fname, source_folder=folder,
                                location=f"slide {i}", full_path=path))
    return docs


def extract_xlsx(path: str, folder: str) -> List[RawDoc]:
    docs = []
    fname = os.path.basename(path)
    wb = openpyxl.load_workbook(path, data_only=True)
    for sheet in wb.worksheets:
        rows_text = []
        for row in sheet.iter_rows(values_only=True):
            cells = [str(c).strip() for c in row if c is not None and str(c).strip()]
            if cells:
                rows_text.append(" | ".join(cells))
        sheet_text = "\n".join(rows_text).strip()
        if sheet_text:
            docs.append(RawDoc(text=sheet_text, source_file=fname, source_folder=folder,
                                location=f"sheet '{sheet.title}'", full_path=path))
    return docs


def extract_file(path: str, folder: str) -> List[RawDoc]:
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".pdf":
            return extract_pdf(path, folder)
        elif ext == ".docx":
            return extract_docx(path, folder)
        elif ext == ".pptx":
            return extract_pptx(path, folder)
        elif ext in (".xlsx", ".xls"):
            return extract_xlsx(path, folder)
    except Exception as e:
        print(f"[WARN] Gagal ekstrak {path}: {e}")
    return []


def walk_and_extract(data_dir: str) -> List[RawDoc]:
    """Jalan ke semua subfolder di data_dir, ekstrak semua file yang didukung."""
    all_docs: List[RawDoc] = []
    for root, _, files in os.walk(data_dir):
        folder_name = os.path.relpath(root, data_dir)
        if folder_name == ".":
            folder_name = "root"
        for fname in files:
            ext = os.path.splitext(fname)[1].lower()
            if ext in SUPPORTED_EXT and not fname.startswith("~$"):  # skip temp lock file Office
                full_path = os.path.join(root, fname)
                docs = extract_file(full_path, folder_name)
                all_docs.extend(docs)
                print(f"  - {fname}: {len(docs)} bagian teks")
    return all_docs

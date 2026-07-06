import os
from pathlib import Path
from dotenv import load_dotenv

# Tunjuk eksplisit ke .env di root project (parent dari folder src/),
# supaya tidak ambigu file .env mana yang terbaca, dan override=True
# supaya .env ini selalu menang walau ada env var lama di level OS.
ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(dotenv_path=ENV_PATH, override=True)

# --- OpenAI ---
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "text-embedding-3-small")
EMBEDDING_DIM = int(os.getenv("EMBEDDING_DIM", "1536"))  # sesuai text-embedding-3-small
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")

# --- Qdrant (vector database, cloud-hosted) ---
QDRANT_URL = os.getenv("QDRANT_URL")          # contoh: https://xxxx.cloud.qdrant.io
QDRANT_API_KEY = os.getenv("QDRANT_API_KEY")
COLLECTION_NAME = os.getenv("COLLECTION_NAME", "kurikulum_sains_data_pens")

# --- Ingest ---
# Path folder dokumen lokal kamu (dipakai HANYA saat ingest.py dijalankan di laptop)
DATA_DIR = os.getenv("DATA_DIR", r"C:\Users\ARIFAH SHAFYA\Downloads\bismillah\data")

CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", "800"))       # karakter per chunk
CHUNK_OVERLAP = int(os.getenv("CHUNK_OVERLAP", "150")) # overlap antar chunk
TOP_K = int(os.getenv("TOP_K", "8"))                   # jumlah chunk yang diambil saat retrieval

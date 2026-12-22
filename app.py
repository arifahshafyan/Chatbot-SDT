from fastapi import FastAPI, Depends, HTTPException, status, Request, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import func
from collections import defaultdict
import time
import datetime
from openai import OpenAI
import os

from src.rag import answer_question
from src.database import get_db, User, QuestionLog, engine, Base
from src.auth import verify_password, get_password_hash, create_access_token, decode_access_token

app = FastAPI(title="RAG Kurikulum Sains Data Terapan - PENS")

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory="static"), name="static")

# In-memory IP tracking for guests
guest_usage = defaultdict(int)

# --- Session history store (in-memory, per sesi) ---
# Key: session_id (str), Value: list of {role, content}
from collections import deque
conversation_store: dict = {}
MAX_HISTORY_PER_SESSION = 10  # Simpan maks 10 turn (5 Q&A)

# --- Pydantic Models ---
class AskRequest(BaseModel):
    query: str
    top_k: int = 15
    session_id: str = ""   # ID unik sesi chat dari frontend

class AuthRequest(BaseModel):
    username: str
    password: str

# --- Intent Classification Logic ---
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

def classify_and_log_question(query: str, user_id: str):
    """
    Menggunakan LLM untuk mengkategorikan pertanyaan, lalu menyimpannya ke database.
    Ini dijalankan sebagai Background Task agar tidak memperlambat response.
    """
    system_prompt = '''Kamu adalah AI pengkategori intent. 
Kelompokkan pertanyaan user ke dalam salah satu dari 4 kategori ini SAJA (balas dengan nama kategorinya persis):
1. Administrasi & Identitas Mata kuliah
2. Capaian & Metode Evaluasi
3. Deskripsi & Materi Pembelajaran
4. Pertanyaan Umum
Jika tidak masuk 1,2,3, balas: Pertanyaan Umum
'''
    try:
        response = client.chat.completions.create(
            model=os.getenv("LLM_MODEL", "gpt-4o-mini"),
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": query}
            ],
            temperature=0.0,
            max_tokens=30
        )
        category = response.choices[0].message.content.strip()
        
        valid_categories = [
            "Administrasi & Identitas Mata kuliah",
            "Capaian & Metode Evaluasi",
            "Deskripsi & Materi Pembelajaran",
            "Pertanyaan Umum"
        ]
        
        # Validasi output LLM
        final_category = "Pertanyaan Umum"
        for c in valid_categories:
            if c.lower() in category.lower():
                final_category = c
                break
                
        # Simpan ke DB
        from src.database import SessionLocal
        db = SessionLocal()
        try:
            log = QuestionLog(user_id=user_id, question=query, category=final_category)
            db.add(log)
            db.commit()
        finally:
            db.close()
            
    except Exception as e:
        print(f"Gagal mengkategorikan pertanyaan: {e}")

# --- Endpoints ---
@app.get("/")
def chat_ui():
    return FileResponse("static/index.html")
    
@app.get("/admin")
def admin_ui():
    return FileResponse("static/admin.html")

@app.get("/health")
def health():
    return {"status": "ok", "message": "RAG Kurikulum aktif"}

@app.post("/register")
def register(req: AuthRequest, db: Session = Depends(get_db)):
    if db.query(User).filter(User.username == req.username).first():
        raise HTTPException(status_code=400, detail="Username sudah digunakan")
    
    role = "admin" if db.query(User).count() == 0 else "user"
    
    new_user = User(
        username=req.username,
        password_hash=get_password_hash(req.password),
        role=role
    )
    db.add(new_user)
    db.commit()
    return {"message": "Registrasi berhasil", "role": role}

@app.post("/login")
def login(req: AuthRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == req.username).first()
    if not user or not verify_password(req.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Username atau password salah")
    
    token = create_access_token({"sub": user.username, "role": user.role})
    return {"access_token": token, "role": user.role}

@app.get("/admin/stats")
def admin_stats(request: Request, db: Session = Depends(get_db)):
    auth_header = request.headers.get("Authorization")
    if not auth_header or not auth_header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Akses ditolak")
        
    token = auth_header.split(" ")[1]
    payload = decode_access_token(token)
    if not payload or payload.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Hanya admin yang dapat mengakses")
        
    total_users = db.query(User).count()
    
    # Konversi waktu ke WIB (UTC+7) untuk keperluan grouping tanggal
    today = (datetime.datetime.utcnow() + datetime.timedelta(hours=7)).date()
    all_logs = db.query(QuestionLog).order_by(QuestionLog.timestamp.desc()).all()
    questions_today = sum(1 for log in all_logs if (log.timestamp + datetime.timedelta(hours=7)).date() == today)
    
    categories = {
        "Administrasi & Identitas Mata kuliah": 0,
        "Capaian & Metode Evaluasi": 0,
        "Deskripsi & Materi Pembelajaran": 0,
        "Pertanyaan Umum": 0
    }
    
    recent_questions = []
    daily_stats = {}
    for log in all_logs:
        if log.category in categories:
            categories[log.category] += 1
            
        local_time = log.timestamp + datetime.timedelta(hours=7)
        date_str = local_time.strftime("%Y-%m-%d")
        daily_stats[date_str] = daily_stats.get(date_str, 0) + 1
        
        recent_questions.append({
            "user": log.user_id,
            "question": log.question,
            "category": log.category,
            "time": local_time.strftime("%Y-%m-%d %H:%M:%S"),
            "date": date_str
        })
            
    # File data yang digunakan: ambil dari metadata tabel `documents` di Supabase
    # (bukan dari folder lokal `data/`, karena folder `data/` tidak ikut ter-deploy
    # ke Hugging Face Space — di-ignore oleh .gitignore).
    used_files = []
    try:
        from src.embed_store import supabase
        seen = set()
        page_size = 1000
        start = 0
        while True:
            res = (
                supabase.table("documents")
                .select("metadata->>source_file,metadata->>source_folder")
                .order("id")
                .range(start, start + page_size - 1)
                .execute()
            )
            rows = res.data or []
            for row in rows:
                fname = (row.get("source_file") or "").strip().replace("\\", "/")
                folder = (row.get("source_folder") or "").strip().replace("\\", "/")
                if not fname:
                    continue
                if folder and not fname.startswith(folder + "/"):
                    seen.add(f"{folder}/{fname}")
                else:
                    seen.add(fname)
            if len(rows) < page_size:
                break
            start += page_size
        used_files = sorted(seen)
    except Exception as e:
        print(f"[WARN] Gagal mengambil daftar dokumen dari Supabase: {e}")

    # Fallback: scan folder data lokal bila Supabase kosong/gagal
    if not used_files:
        import os
        from src.config import DATA_DIR
        if os.path.exists(DATA_DIR):
            for root, dirs, files in os.walk(DATA_DIR):
                for file in files:
                    if file.lower() != 'desktop.ini' and not file.startswith('.'):
                        rel_dir = os.path.relpath(root, DATA_DIR)
                        if rel_dir == '.':
                            used_files.append(file)
                        else:
                            used_files.append(f"{rel_dir}/{file}")
        used_files = sorted(used_files)
        
    return {
        "total_users": total_users,
        "questions_today": questions_today,
        "categories": categories,
        "daily_stats": daily_stats,
        "recent_questions": recent_questions,
        "used_files": sorted(used_files)
    }

@app.post("/ask")
def ask(req: AskRequest, request: Request, background_tasks: BackgroundTasks):
    auth_header = request.headers.get("Authorization")
    
    # Cek apakah user login
    is_authenticated = False
    user_id = request.client.host # Default IP
    
    if auth_header and auth_header.startswith("Bearer "):
        token = auth_header.split(" ")[1]
        payload = decode_access_token(token)
        if payload:
            is_authenticated = True
            user_id = payload.get("sub", user_id)
            
    # Jika guest, cek limit
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        client_ip = forwarded.split(",")[0].strip()
    else:
        client_ip = request.client.host if request.client else "unknown"
        
    if not is_authenticated:
        if guest_usage[client_ip] >= 3:
            raise HTTPException(
                status_code=403, 
                detail="Batas pertanyaan gratis habis. Silakan login untuk melanjutkan."
            )
        guest_usage[client_ip] += 1

    # Jalankan klasifikasi secara asinkron (background task)
    background_tasks.add_task(classify_and_log_question, req.query, user_id)

    # Ambil history percakapan untuk sesi ini
    session_key = req.session_id if req.session_id else client_ip
    if session_key not in conversation_store:
        conversation_store[session_key] = deque(maxlen=MAX_HISTORY_PER_SESSION)
    
    history = list(conversation_store[session_key])

    start_t = time.time()
    result = answer_question(req.query, top_k=req.top_k, history=history)
    end_t = time.time()
    
    # Simpan turn ini ke history
    conversation_store[session_key].append({"role": "user", "content": req.query})
    conversation_store[session_key].append({"role": "assistant", "content": result.get("answer", "")})
    
    result["processing_time_s"] = round(end_t - start_t, 2)
    if not is_authenticated:
        result["guest_quota_remaining"] = 3 - guest_usage[client_ip]
        
    return result


@app.post("/clear-history")
def clear_history(request: Request):
    """Endpoint untuk mereset history percakapan sesi tertentu."""
    forwarded = request.headers.get("X-Forwarded-For")
    client_ip = forwarded.split(",")[0].strip() if forwarded else (request.client.host if request.client else "unknown")
    if client_ip in conversation_store:
        conversation_store[client_ip].clear()
    return {"message": "History percakapan berhasil direset."}

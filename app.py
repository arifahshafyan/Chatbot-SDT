from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from src.rag import answer_question

app = FastAPI(title="RAG Kurikulum Sains Data Terapan - PENS")

# Izinkan diakses dari frontend manapun (bisa dipersempit nanti sesuai domain kamu)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class AskRequest(BaseModel):
    query: str
    top_k: int = 5


@app.get("/")
def health():
    return {"status": "ok", "message": "RAG Kurikulum Sains Data Terapan PENS aktif"}


@app.post("/ask")
def ask(req: AskRequest):
    result = answer_question(req.query, top_k=req.top_k)
    return result

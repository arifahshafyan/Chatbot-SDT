from sqlalchemy import create_engine, Column, Integer, String
from sqlalchemy.orm import sessionmaker, declarative_base
import os
from src.config import ENV_PATH # Supaya pasti meload .env
from dotenv import load_dotenv
load_dotenv(ENV_PATH)

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./users.db")
if "host" in DATABASE_URL and "username" in DATABASE_URL:
    # Terdeteksi sebagai placeholder dummy, gunakan SQLite
    DATABASE_URL = "sqlite:///./users.db"
    
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

if "sqlite" in DATABASE_URL:
    engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
else:
    engine = create_engine(DATABASE_URL)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True)
    password_hash = Column(String)
    role = Column(String, default="user") # 'user' or 'admin'

from sqlalchemy import DateTime
import datetime

class QuestionLog(Base):
    __tablename__ = "question_logs"
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(String, index=True) # username or IP address
    question = Column(String)
    category = Column(String, index=True)
    timestamp = Column(DateTime, default=datetime.datetime.utcnow)

# Buat tabel
Base.metadata.create_all(bind=engine)

# Dependency untuk FastAPI
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

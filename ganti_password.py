import sys
from src.database import SessionLocal, User
from src.auth import get_password_hash

def ganti_password(username, password_baru):
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        if not user:
            print(f"User '{username}' tidak ditemukan.")
            print("User yang ada:", [u.username for u in db.query(User).all()])
            return
        user.password_hash = get_password_hash(password_baru)
        db.commit()
        print(f"Password untuk '{username}' berhasil diganti.")
    finally:
        db.close()

if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Cara pakai: python ganti_password.py <username> <password_baru>")
        print("Contoh   : python ganti_password.py admin rahasia123")
        sys.exit(1)
    ganti_password(sys.argv[1], sys.argv[2])

from sqlalchemy.orm import Session

from database import SessionLocal
from models import User

SAMPLE_USERS = [
    {"name": "김요청", "department": "영업1팀", "email": "kim@woongjin.com", "password": "1234", "role": "requester"},
    {"name": "이요청", "department": "영업2팀", "email": "lee@woongjin.com", "password": "1234", "role": "requester"},
    {"name": "박개발", "department": "IT개발팀", "email": "park@woongjin.com", "password": "1234", "role": "developer"},
    {"name": "최개발", "department": "IT개발팀", "email": "choi@woongjin.com", "password": "1234", "role": "developer"},
    {"name": "관리자", "department": "IT운영팀", "email": "admin@woongjin.com", "password": "1234", "role": "admin"},
]


def _upsert_user(db: Session, data: dict) -> None:
    user = db.query(User).filter(User.email == data["email"]).first()
    if not user:
        user = db.query(User).filter(User.name == data["name"]).first()
    if user:
        user.name = data["name"]
        user.department = data["department"]
        user.email = data["email"]
        user.password = data["password"]
        user.role = data["role"]
    else:
        db.add(User(**data))


def seed_users() -> None:
    db = SessionLocal()
    try:
        for data in SAMPLE_USERS:
            _upsert_user(db, data)
        db.commit()
    finally:
        db.close()

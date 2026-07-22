from fastapi import Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from models import User


def authenticate(db: Session, email: str, password: str) -> User | None:
    return (
        db.query(User)
        .filter(User.email == email.strip(), User.password == password)
        .first()
    )


def get_current_user(request: Request, db: Session) -> User | None:
    user_id = request.cookies.get("user_id")
    if not user_id or not user_id.isdigit():
        return None
    return db.query(User).filter(User.id == int(user_id)).first()


def login_required(request: Request, db: Session) -> User | RedirectResponse:
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    return user

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

DATABASE_URL = "sqlite:///./itsm.db"

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
    echo=True,
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_tables():
    from models import RequestLog, ServiceRequest, User  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _migrate_add_password_column()
    _migrate_add_resolution_columns()
    _migrate_add_processing_effort_column()


def _migrate_add_password_column():
    with engine.connect() as conn:
        columns = conn.execute(text("PRAGMA table_info(users)")).fetchall()
        if not columns:
            return
        if not any(col[1] == "password" for col in columns):
            conn.execute(text("ALTER TABLE users ADD COLUMN password VARCHAR(100) NOT NULL DEFAULT ''"))
            conn.commit()
        conn.execute(text("UPDATE users SET password = '1234' WHERE password = '' OR password IS NULL"))
        conn.commit()


def _migrate_add_resolution_columns():
    with engine.connect() as conn:
        columns = conn.execute(text("PRAGMA table_info(service_requests)")).fetchall()
        if not columns:
            return
        existing = {col[1] for col in columns}
        if "resolution_content" not in existing:
            conn.execute(text("ALTER TABLE service_requests ADD COLUMN resolution_content TEXT"))
        if "resolved_date" not in existing:
            conn.execute(text("ALTER TABLE service_requests ADD COLUMN resolved_date DATE"))
        conn.commit()


def _migrate_add_processing_effort_column():
    with engine.connect() as conn:
        columns = conn.execute(text("PRAGMA table_info(service_requests)")).fetchall()
        if not columns:
            return
        if not any(col[1] == "processing_effort" for col in columns):
            conn.execute(text("ALTER TABLE service_requests ADD COLUMN processing_effort FLOAT"))
            conn.commit()

"""SQLite service_requests -> 로컬 Qdrant 동기화."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy.orm import joinedload

from database import SessionLocal, init_tables
from models import ServiceRequest
from vector_store import (
    collection_info,
    ensure_collection,
    service_request_to_row,
    upsert_service_requests,
)


def sync_all(recreate: bool = False) -> None:
    init_tables()
    ensure_collection(recreate=recreate)
    db = SessionLocal()
    try:
        srs = (
            db.query(ServiceRequest)
            .options(
                joinedload(ServiceRequest.requester),
                joinedload(ServiceRequest.assignee),
            )
            .order_by(ServiceRequest.id)
            .all()
        )
        rows = [service_request_to_row(sr) for sr in srs]
        count = upsert_service_requests(rows)
        info = collection_info()
        print(f"synced={count}")
        print(f"collection={info['collection']}")
        print(f"points={info['points_count']}")
        print(f"url={info.get('url') or info.get('path')}")
        print(f"dashboard={info.get('dashboard', '')}")
        print(f"model={info['model']}")
        print(f"fields={info['fields']}")
    finally:
        db.close()


if __name__ == "__main__":
    recreate = "--recreate" in sys.argv
    sync_all(recreate=recreate)

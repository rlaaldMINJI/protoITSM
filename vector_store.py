"""Qdrant 벡터 스토어 (서버 모드: http://localhost:6333).

SR의 주요 필드를 하나의 문서로 합쳐 임베딩·검색한다.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from fastembed import TextEmbedding
from qdrant_client import QdrantClient
from qdrant_client.http import models as qmodels

BASE_DIR = Path(__file__).resolve().parent
# 모델마다 벡터 크기와 점수 범위가 다르므로 모델을 바꾸면 컬렉션 이름도 바꾼다.
COLLECTION_NAME = "service_requests_e5_large"
EMBEDDING_MODEL = "intfloat/multilingual-e5-large"
# 기본 위치인 임시 폴더는 정리되면 약 2.2GB를 다시 내려받아야 한다.
MODEL_CACHE_DIR = os.getenv("FASTEMBED_CACHE_PATH") or str(Path.home() / ".cache" / "fastembed")
EMBED_BATCH_SIZE = 4  # 메모리 사용량을 줄이기 위한 값
QDRANT_URL = os.getenv("QDRANT_URL", "http://127.0.0.1:6333")
DOCUMENT_VECTOR = "document"

STATUS_LABELS = {
    "registered": "등록",
    "assigned": "담당자지정",
    "in_progress": "처리중",
    "completed": "완료",
}


@lru_cache(maxsize=1)
def get_embedder() -> TextEmbedding:
    return TextEmbedding(model_name=EMBEDDING_MODEL, cache_dir=MODEL_CACHE_DIR)


@lru_cache(maxsize=1)
def get_qdrant() -> QdrantClient:
    return QdrantClient(url=QDRANT_URL)


def embedding_dim() -> int:
    vectors = list(get_embedder().embed(["dimension probe"]))
    return len(vectors[0])


def _has_document_vector() -> bool:
    info = get_qdrant().get_collection(COLLECTION_NAME)
    vectors = info.config.params.vectors
    return isinstance(vectors, dict) and DOCUMENT_VECTOR in vectors


def ensure_collection(recreate: bool = False) -> None:
    """컬렉션이 없으면 만든다. 기존 컬렉션은 recreate=True일 때만 지운다."""
    client = get_qdrant()
    exists = client.collection_exists(COLLECTION_NAME)
    if exists and recreate:
        client.delete_collection(COLLECTION_NAME)
        exists = False
    if exists and not _has_document_vector():
        raise RuntimeError(
            "벡터 컬렉션이 예전 구조입니다. "
            "python scripts/sync_vectors.py --recreate 로 다시 만들어 주세요."
        )
    if not exists:
        dim = embedding_dim()
        client.create_collection(
            collection_name=COLLECTION_NAME,
            vectors_config={
                DOCUMENT_VECTOR: qmodels.VectorParams(
                    size=dim, distance=qmodels.Distance.COSINE
                ),
            },
        )


def embed_texts(texts: list[str], prefix: str) -> list[list[float]]:
    """e5 모델은 문서에 "passage: ", 검색어에 "query: "를 붙여야 한다."""
    # 빈 문자열은 임베딩 품질이 떨어지므로 placeholder 사용
    normalized = [t.strip() if t and t.strip() else "(내용 없음)" for t in texts]
    prefixed = [prefix + t for t in normalized]
    return [vec.tolist() for vec in get_embedder().embed(prefixed, batch_size=EMBED_BATCH_SIZE)]


def _fmt_date(value) -> str:
    if value is None:
        return ""
    if hasattr(value, "strftime"):
        if hasattr(value, "hour"):
            return value.strftime("%Y-%m-%d %H:%M")
        return value.strftime("%Y-%m-%d")
    return str(value)


def build_document_text(row: dict) -> str:
    """검색용 문서 텍스트 — 목록에 보이는 주요 필드를 라벨과 함께 합친다."""
    status = row.get("status") or ""
    status_label = STATUS_LABELS.get(status, status)
    effort = row.get("processing_effort")
    effort_text = f"{effort}일" if effort is not None and effort != "" else ""

    lines = [
        f"ID: {row.get('id', '')}",
        f"제목: {row.get('title') or ''}",
        f"요청자: {row.get('requester_name') or ''}",
        f"요청부서: {row.get('department') or ''}",
        f"요청유형: {row.get('request_type') or ''}",
        f"우선순위: {row.get('priority') or ''}",
        f"희망완료일: {_fmt_date(row.get('hoped_completion_date'))}",
        f"상세내용: {row.get('description') or ''}",
        f"상태: {status_label}",
        f"처리공수: {effort_text}",
        f"담당자: {row.get('assignee_name') or ''}",
        f"등록일: {_fmt_date(row.get('created_at'))}",
        f"수정일: {_fmt_date(row.get('updated_at'))}",
        f"처리내용: {row.get('resolution_content') or ''}",
    ]
    return "\n".join(lines)


def service_request_to_row(sr) -> dict:
    """SQLAlchemy ServiceRequest -> upsert용 dict."""
    return {
        "id": sr.id,
        "title": sr.title or "",
        "description": sr.description or "",
        "department": sr.department,
        "request_type": sr.request_type,
        "priority": sr.priority,
        "hoped_completion_date": sr.hoped_completion_date,
        "status": sr.status,
        "resolution_content": sr.resolution_content,
        "processing_effort": sr.processing_effort,
        "created_at": sr.created_at,
        "updated_at": sr.updated_at,
        "requester_name": sr.requester.name if getattr(sr, "requester", None) else None,
        "assignee_name": sr.assignee.name if getattr(sr, "assignee", None) else None,
    }


def upsert_service_requests(rows: list[dict]) -> int:
    """rows: service_request_to_row() 형태 또는 동일 키 dict."""
    if not rows:
        return 0
    ensure_collection()
    documents = [build_document_text(r) for r in rows]
    document_vectors = embed_texts(documents, "passage: ")
    points = [
        qmodels.PointStruct(
            id=int(row["id"]),
            vector={DOCUMENT_VECTOR: doc_vec},
            payload={
                "sr_id": int(row["id"]),
                "title": row.get("title"),
                "description": row.get("description"),
                "department": row.get("department"),
                "request_type": row.get("request_type"),
                "priority": row.get("priority"),
                "hoped_completion_date": _fmt_date(row.get("hoped_completion_date")),
                "status": row.get("status"),
                "resolution_content": row.get("resolution_content"),
                "processing_effort": row.get("processing_effort"),
                "created_at": _fmt_date(row.get("created_at")),
                "updated_at": _fmt_date(row.get("updated_at")),
                "requester_name": row.get("requester_name"),
                "assignee_name": row.get("assignee_name"),
                "document": document,
            },
        )
        for row, document, doc_vec in zip(rows, documents, document_vectors)
    ]
    get_qdrant().upsert(collection_name=COLLECTION_NAME, points=points)
    return len(points)


def _build_filter(
    *,
    request_type: str | None,
    status: str | None,
    exclude_id: int | None,
) -> qmodels.Filter | None:
    must: list[qmodels.FieldCondition] = []
    if request_type:
        must.append(
            qmodels.FieldCondition(
                key="request_type",
                match=qmodels.MatchValue(value=request_type),
            )
        )
    if status:
        must.append(
            qmodels.FieldCondition(
                key="status",
                match=qmodels.MatchValue(value=status),
            )
        )
    must_not: list[qmodels.FieldCondition] = []
    if exclude_id is not None:
        must_not.append(
            qmodels.FieldCondition(
                key="sr_id",
                match=qmodels.MatchValue(value=exclude_id),
            )
        )
    if not must and not must_not:
        return None
    return qmodels.Filter(must=must or None, must_not=must_not or None)


def search_similar_srs(
    query_text: str,
    *,
    request_type: str | None = None,
    status: str | None = "completed",
    exclude_id: int | None = None,
    limit: int = 3,
) -> list[dict]:
    """전체 필드 문서 벡터와 질의 유사도로 정렬한다."""
    ensure_collection()
    query = (query_text or "").strip()
    if not query:
        return []

    query_vector = embed_texts([query], "query: ")[0]
    query_filter = _build_filter(
        request_type=request_type,
        status=status,
        exclude_id=exclude_id,
    )
    hits = get_qdrant().query_points(
        collection_name=COLLECTION_NAME,
        query=query_vector,
        using=DOCUMENT_VECTOR,
        query_filter=query_filter,
        limit=limit,
        with_payload=True,
    ).points

    results: list[dict] = []
    for hit in hits:
        payload = hit.payload or {}
        results.append(
            {
                "sr_id": payload.get("sr_id", hit.id),
                "score": float(hit.score or 0.0),
                "title": payload.get("title"),
                "description": payload.get("description"),
                "department": payload.get("department"),
                "request_type": payload.get("request_type"),
                "priority": payload.get("priority"),
                "status": payload.get("status"),
                "resolution_content": payload.get("resolution_content"),
                "processing_effort": payload.get("processing_effort"),
                "assignee_name": payload.get("assignee_name"),
            }
        )
    return results


def collection_info() -> dict:
    ensure_collection()
    info = get_qdrant().get_collection(COLLECTION_NAME)
    return {
        "collection": COLLECTION_NAME,
        "points_count": info.points_count,
        "status": str(info.status),
        "url": QDRANT_URL,
        "dashboard": f"{QDRANT_URL}/dashboard",
        "model": EMBEDDING_MODEL,
        "fields": [
            "id",
            "title",
            "requester",
            "department",
            "request_type",
            "priority",
            "hoped_completion_date",
            "description",
            "status",
            "processing_effort",
            "assignee",
            "created_at",
            "updated_at",
            "resolution_content",
        ],
    }

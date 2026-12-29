import logging
import math
from datetime import date, timedelta
from difflib import SequenceMatcher

from sqlalchemy.orm import Session, joinedload

from models import RequestLog, ServiceRequest, User

logger = logging.getLogger(__name__)

FIELD_LABELS = {
    "title": "제목",
    "requester_id": "요청자",
    "department": "요청 부서",
    "request_type": "요청 유형",
    "priority": "우선순위",
    "hoped_date": "희망 완료일",
    "description": "상세 내용",
}


def validate_sr_form(form: dict[str, str]) -> dict[str, str]:
    errors: dict[str, str] = {}
    for field in FIELD_LABELS:
        if not form.get(field, "").strip():
            errors[field] = "필수입니다"
    return errors


def find_requester(db: Session, name: str) -> User | None:
    return db.query(User).filter(User.name == name.strip()).first()


def find_requester_by_id(db: Session, user_id: int) -> User | None:
    return db.query(User).filter(User.id == user_id).first()


def _sync_sr_vector(sr: ServiceRequest) -> None:
    try:
        from vector_store import service_request_to_row, upsert_service_requests

        upsert_service_requests([service_request_to_row(sr)])
    except Exception as exc:
        logger.warning("SR %s 벡터 동기화 실패: %s", sr.id, exc)


def create_service_request(db: Session, form: dict[str, str], requester: User) -> ServiceRequest:
    sr = ServiceRequest(
        title=form["title"].strip(),
        requester_id=requester.id,
        department=form["department"].strip(),
        request_type=form["request_type"].strip(),
        priority=form["priority"].strip(),
        hoped_completion_date=date.fromisoformat(form["hoped_date"].strip()),
        description=form["description"].strip(),
        status="registered",
    )
    db.add(sr)
    db.flush()

    log = RequestLog(
        service_request_id=sr.id,
        actor_id=requester.id,
        action="created",
        to_status="registered",
        memo="SR 등록",
    )
    db.add(log)
    db.commit()
    db.refresh(sr)
    _sync_sr_vector(sr)
    return sr


def list_service_requests(db: Session) -> list[ServiceRequest]:
    return (
        db.query(ServiceRequest)
        .options(joinedload(ServiceRequest.requester), joinedload(ServiceRequest.assignee))
        .order_by(ServiceRequest.created_at.desc())
        .all()
    )


def _matches_structured_filters(sr: ServiceRequest, filters: dict) -> bool:
    sr_id = filters.get("sr_id")
    if sr_id is not None and sr.id != int(sr_id):
        return False

    priority = filters.get("priority")
    if priority and sr.priority != priority:
        return False

    request_type = filters.get("request_type")
    if request_type and sr.request_type != request_type:
        return False

    status = filters.get("status")
    if status and sr.status != status:
        return False

    status_not = filters.get("status_not")
    if status_not and sr.status == status_not:
        return False

    department = filters.get("department")
    if department and department not in (sr.department or ""):
        return False

    requester_name = filters.get("requester_name")
    if requester_name:
        name = sr.requester.name if sr.requester else ""
        if requester_name not in name:
            return False

    assignee_name = filters.get("assignee_name")
    if assignee_name:
        name = sr.assignee.name if sr.assignee else ""
        if assignee_name not in name:
            return False

    date_from = filters.get("date_from")
    date_to = filters.get("date_to")
    if date_from or date_to:
        created = sr.created_at.date() if sr.created_at else None
        if not created:
            return False
        if date_from and created < date.fromisoformat(date_from):
            return False
        if date_to and created > date.fromisoformat(date_to):
            return False

    hoped_from = filters.get("hoped_date_from")
    hoped_to = filters.get("hoped_date_to")
    if hoped_from or hoped_to:
        hoped = sr.hoped_completion_date
        if not hoped:
            return False
        if hoped_from and hoped < date.fromisoformat(hoped_from):
            return False
        if hoped_to and hoped > date.fromisoformat(hoped_to):
            return False

    effort_min = filters.get("processing_effort_min")
    effort_max = filters.get("processing_effort_max")
    if effort_min is not None or effort_max is not None:
        if sr.processing_effort is None:
            return False
        if effort_min is not None and sr.processing_effort < float(effort_min):
            return False
        if effort_max is not None and sr.processing_effort > float(effort_max):
            return False

    return True


def _filter_only_results(
    db: Session, filters: dict, limit: int
) -> list[tuple[float, ServiceRequest, dict]]:
    """구조화 조건만으로 DB에서 조회 (유사도 점수 1.0)."""
    q = db.query(ServiceRequest).options(
        joinedload(ServiceRequest.requester),
        joinedload(ServiceRequest.assignee),
    )
    if filters.get("sr_id") is not None:
        q = q.filter(ServiceRequest.id == int(filters["sr_id"]))
    if filters.get("priority"):
        q = q.filter(ServiceRequest.priority == filters["priority"])
    if filters.get("request_type"):
        q = q.filter(ServiceRequest.request_type == filters["request_type"])
    if filters.get("status"):
        q = q.filter(ServiceRequest.status == filters["status"])
    if filters.get("status_not"):
        q = q.filter(ServiceRequest.status != filters["status_not"])
    if filters.get("department"):
        q = q.filter(ServiceRequest.department.contains(filters["department"]))
    if filters.get("date_from"):
        q = q.filter(ServiceRequest.created_at >= date.fromisoformat(filters["date_from"]))
    if filters.get("date_to"):
        # 해당 일자 포함
        end = date.fromisoformat(filters["date_to"])
        q = q.filter(ServiceRequest.created_at < end + timedelta(days=1))
    if filters.get("hoped_date_from"):
        q = q.filter(
            ServiceRequest.hoped_completion_date >= date.fromisoformat(filters["hoped_date_from"])
        )
    if filters.get("hoped_date_to"):
        q = q.filter(
            ServiceRequest.hoped_completion_date <= date.fromisoformat(filters["hoped_date_to"])
        )
    if filters.get("processing_effort_min") is not None:
        q = q.filter(ServiceRequest.processing_effort >= float(filters["processing_effort_min"]))
    if filters.get("processing_effort_max") is not None:
        q = q.filter(ServiceRequest.processing_effort <= float(filters["processing_effort_max"]))

    rows = q.order_by(ServiceRequest.created_at.desc()).all()
    scored: list[tuple[float, ServiceRequest, dict]] = []
    for sr in rows:
        # requester/assignee 이름은 SQL에서 간단히 처리하기 어려워 후필터
        if not _matches_structured_filters(sr, filters):
            continue
        scored.append((1.0, sr, {}))
        if len(scored) >= limit:
            break
    return scored


def _vector_scores(semantic_query: str, limit: int) -> dict[int, float] | None:
    """SR id별 벡터 유사도. 벡터 검색을 쓸 수 없으면 None.

    필드 조건은 DB 값으로 거르므로 여기서는 걸지 않는다. 벡터 저장소의 사본이
    오래됐을 때 조건에 맞는 SR이 빠지는 것을 막기 위해서다.
    """
    try:
        from vector_store import search_similar_srs

        hits = search_similar_srs(semantic_query, status=None, limit=limit)
    except Exception as exc:
        logger.warning("벡터 검색을 쓸 수 없어 제목·상세 유사도만 사용: %s", exc)
        return None
    if not hits:
        logger.warning("벡터 컬렉션이 비어 있음. scripts/sync_vectors.py 실행 필요")
        return None
    from search_rank import normalize_vector_score

    return {int(hit["sr_id"]): normalize_vector_score(hit["score"]) for hit in hits}


def _rank_by_hybrid(
    requests: list[ServiceRequest],
    semantic_query: str,
    filters: dict,
    vector_scores: dict[int, float],
    limit: int,
    min_score: float,
) -> list[tuple[float, ServiceRequest, dict]]:
    """필드 조건을 통과한 SR을 하이브리드 유사도로 정렬한다."""
    from search_rank import VECTOR_ONLY_LIMIT, hybrid_similarity, token_weights

    weights = token_weights(
        semantic_query, (f"{sr.title or ''} {sr.description or ''}" for sr in requests)
    )

    scored: list[tuple[float, ServiceRequest, dict]] = []
    for sr in requests:
        if not _matches_structured_filters(sr, filters):
            continue
        detail = hybrid_similarity(
            semantic_query,
            title=sr.title or "",
            description=sr.description or "",
            vector_score=vector_scores.get(sr.id),
            weights=weights,
        )
        if not detail["relevant"] or detail["score"] < min_score:
            continue
        scored.append((detail["score"], sr, detail))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    vector_only = [item for item in scored if not item[2]["lexical_match"]]
    dropped = {sr.id for _, sr, _ in vector_only[VECTOR_ONLY_LIMIT:]}
    return [item for item in scored if item[1].id not in dropped][:limit]


def search_service_requests_by_text(
    db: Session, query: str, limit: int = 20, min_score: float = 0.01
) -> tuple[list[tuple[float, ServiceRequest, dict]], dict, dict]:
    """조회 화면용 검색.

    자연어 → 필드 조건 + 잔여 키워드로 분석한 뒤,
    - 조건만 있으면 DB 필터 조회
    - 키워드가 있으면 제목 50% · 상세 20% · 벡터 30%로 재정렬

    (결과, 감지된 조건, 검색 정보)를 돌려준다. 검색 정보:
    - mode: "similarity" 유사도순 | "filter" 조건만 조회
            | "filter_fallback" 비슷한 SR이 없어 조건만으로 조회
    - vector_used: 벡터 점수를 반영했는지 여부
    """
    query = (query or "").strip()
    if not query:
        return [], {}, {"mode": "filter", "vector_used": False}

    from query_understanding import _empty_result, has_structured_filters, parse_search_query

    try:
        filters = parse_search_query(query)
    except Exception as exc:
        logger.warning("검색어 해석 실패, 원문으로 검색: %s", exc)
        filters = _empty_result(query)

    keywords = (filters.get("keywords") or "").strip()
    structured = has_structured_filters(filters)

    # ID 지정 또는 필드 조건만 있는 질의 → DB 정확 필터
    if structured and not keywords:
        info = {"mode": "filter", "vector_used": False}
        return _filter_only_results(db, filters, limit), filters, info

    semantic_query = keywords or query
    requests = list_service_requests(db)
    vector_scores = _vector_scores(semantic_query, limit=max(1, len(requests)))
    info = {"mode": "similarity", "vector_used": vector_scores is not None}
    scored = _rank_by_hybrid(
        requests, semantic_query, filters, vector_scores or {}, limit, min_score
    )
    if not scored and structured:
        info["mode"] = "filter_fallback"
        return _filter_only_results(db, filters, limit), filters, info
    return scored, filters, info


def get_service_request(db: Session, sr_id: int) -> ServiceRequest | None:
    return (
        db.query(ServiceRequest)
        .options(joinedload(ServiceRequest.requester), joinedload(ServiceRequest.assignee))
        .filter(ServiceRequest.id == sr_id)
        .first()
    )


def list_assignable_users(db: Session) -> list[User]:
    return (
        db.query(User)
        .filter(User.role.in_(["developer", "admin"]))
        .order_by(User.name)
        .all()
    )


def assign_service_request(
    db: Session, sr: ServiceRequest, assignee_id: int | None, actor: User
) -> ServiceRequest:
    from_assignee_id = sr.assignee_id
    sr.assignee_id = assignee_id
    db.flush()

    log = RequestLog(
        service_request_id=sr.id,
        actor_id=actor.id,
        action="assign",
        from_assignee_id=from_assignee_id,
        to_assignee_id=assignee_id,
        memo="담당자 지정",
    )
    db.add(log)
    db.commit()
    db.refresh(sr)
    # 담당자 관계 로드 후 문서 벡터 갱신
    _ = sr.requester
    _ = sr.assignee
    _sync_sr_vector(sr)
    return sr


def list_my_service_requests(db: Session, assignee_id: int) -> list[ServiceRequest]:
    return (
        db.query(ServiceRequest)
        .options(joinedload(ServiceRequest.requester), joinedload(ServiceRequest.assignee))
        .filter(ServiceRequest.assignee_id == assignee_id)
        .order_by(ServiceRequest.created_at.desc())
        .all()
    )


PRIORITY_ORDER = {"긴급": 0, "높음": 1, "보통": 2, "낮음": 3}


def get_my_schedule(db: Session, assignee_id: int) -> dict:
    """담당자의 일정 관리용 데이터: 미완료건은 우선순위 1순위, 희망완료일 2순위로 정렬."""
    requests = list_my_service_requests(db, assignee_id)
    open_requests = [r for r in requests if r.status != "completed"]
    completed_requests = [r for r in requests if r.status == "completed"]

    open_requests.sort(
        key=lambda r: (
            PRIORITY_ORDER.get(r.priority, 99),
            r.hoped_completion_date or date.max,
        )
    )
    completed_requests.sort(key=lambda r: r.resolved_date or date.min, reverse=True)

    return {"open": open_requests, "completed": completed_requests}


PROCESS_FIELD_LABELS = {
    "resolution_content": "처리 내용",
    "resolved_date": "처리완료일자",
}


def validate_process_form(form: dict[str, str]) -> dict[str, str]:
    errors: dict[str, str] = {}
    for field in PROCESS_FIELD_LABELS:
        if not form.get(field, "").strip():
            errors[field] = "필수입니다"

    effort = form.get("processing_effort", "").strip()
    if effort:
        try:
            if float(effort) < 0:
                errors["processing_effort"] = "0 이상의 숫자를 입력해주세요"
        except ValueError:
            errors["processing_effort"] = "숫자로 입력해주세요"

    return errors


def complete_service_request(
    db: Session,
    sr: ServiceRequest,
    resolution_content: str,
    resolved_date: str,
    actor: User,
    processing_effort: float | None = None,
) -> ServiceRequest:
    from_status = sr.status
    sr.resolution_content = resolution_content.strip()
    sr.resolved_date = date.fromisoformat(resolved_date.strip())
    sr.processing_effort = processing_effort
    sr.status = "completed"
    db.flush()

    log = RequestLog(
        service_request_id=sr.id,
        actor_id=actor.id,
        action="status_change",
        from_status=from_status,
        to_status="completed",
        memo="처리 완료 등록",
    )
    db.add(log)
    db.commit()
    db.refresh(sr)
    _sync_sr_vector(sr)
    return sr


def find_similar_resolved_requests(
    db: Session, sr: ServiceRequest, limit: int = 3
) -> list[tuple[float, ServiceRequest]]:
    """완료된 유사 SR 검색. Qdrant 벡터 검색을 우선 사용하고, 실패 시 문자열 유사도로 폴백."""
    from vector_store import build_document_text, service_request_to_row

    target_text = build_document_text(service_request_to_row(sr))

    try:
        from vector_store import search_similar_srs

        hits = search_similar_srs(
            target_text,
            request_type=sr.request_type,
            status="completed",
            exclude_id=sr.id,
            limit=limit,
        )
        if hits:
            scored: list[tuple[float, ServiceRequest]] = []
            for hit in hits:
                cand = (
                    db.query(ServiceRequest)
                    .options(
                        joinedload(ServiceRequest.requester),
                        joinedload(ServiceRequest.assignee),
                    )
                    .filter(ServiceRequest.id == hit["sr_id"])
                    .first()
                )
                if cand and cand.resolution_content:
                    scored.append((hit["score"], cand))
            if scored:
                return scored
    except Exception:
        pass

    candidates = (
        db.query(ServiceRequest)
        .options(joinedload(ServiceRequest.requester), joinedload(ServiceRequest.assignee))
        .filter(
            ServiceRequest.request_type == sr.request_type,
            ServiceRequest.status == "completed",
            ServiceRequest.id != sr.id,
            ServiceRequest.resolution_content.isnot(None),
        )
        .all()
    )
    scored = [
        (
            SequenceMatcher(
                None, target_text, build_document_text(service_request_to_row(c))
            ).ratio(),
            c,
        )
        for c in candidates
    ]
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return scored[:limit]


def estimate_processing_effort(similar_requests: list[tuple[float, ServiceRequest]]) -> float | None:
    """유사 완료건들의 처리공수 평균을 예상 처리공수로 사용한다."""
    efforts = [c.processing_effort for _, c in similar_requests if c.processing_effort is not None]
    return (sum(efforts) / len(efforts)) if efforts else None


def get_assignee_stats(db: Session) -> dict:
    """담당자별 처리율/지연율 통계.

    지연 판단은 완료 여부와 무관하게 오늘(진행중 건) 또는 처리일(완료건) 기준으로
    희망완료일을 넘겼는지로 계산한다 (전체 배정건 기준).
    """
    today = date.today()
    assignees = list_assignable_users(db)

    rows = []
    totals = {"total": 0, "completed": 0, "delayed": 0}
    all_processing_days: list[int] = []

    for user in assignees:
        srs = db.query(ServiceRequest).filter(ServiceRequest.assignee_id == user.id).all()
        total = len(srs)
        completed = 0
        delayed = 0
        processing_days: list[int] = []

        for sr in srs:
            is_completed = sr.status == "completed"
            if is_completed:
                completed += 1
                if sr.resolved_date and sr.created_at:
                    processing_days.append((sr.resolved_date - sr.created_at.date()).days)
                if sr.hoped_completion_date and sr.resolved_date and sr.resolved_date > sr.hoped_completion_date:
                    delayed += 1
            elif sr.hoped_completion_date and sr.hoped_completion_date < today:
                delayed += 1

        rows.append({
            "user": user,
            "total": total,
            "completed": completed,
            "in_progress": total - completed,
            "delayed": delayed,
            "completion_rate": (completed / total * 100) if total else 0.0,
            "delay_rate": (delayed / total * 100) if total else 0.0,
            "avg_days": (sum(processing_days) / len(processing_days)) if processing_days else None,
        })

        totals["total"] += total
        totals["completed"] += completed
        totals["delayed"] += delayed
        all_processing_days.extend(processing_days)

    rows.sort(key=lambda r: r["total"], reverse=True)

    overall = {
        "total": totals["total"],
        "completed": totals["completed"],
        "delayed": totals["delayed"],
        "completion_rate": (totals["completed"] / totals["total"] * 100) if totals["total"] else 0.0,
        "delay_rate": (totals["delayed"] / totals["total"] * 100) if totals["total"] else 0.0,
        "avg_days": (sum(all_processing_days) / len(all_processing_days)) if all_processing_days else None,
    }

    return {"rows": rows, "overall": overall}


def estimate_effort_for_request(db: Session, sr: ServiceRequest) -> float | None:
    similar = find_similar_resolved_requests(db, sr)
    return estimate_processing_effort(similar)


def build_calendar_day_map(db: Session, open_requests: list[ServiceRequest]) -> dict:
    """달력에 표시할 날짜별 항목 맵을 만든다.

    시스템개발 건은 예상 처리공수를 조회해 희망완료일에서 역산한 권장 시작일부터
    희망완료일까지 같은 색상의 연속된 바(span)로 표시하고, 예상치가 없거나 다른
    유형인 건은 기존처럼 희망완료일 하루에만 점(point)으로 표시한다.
    """
    by_date: dict[date, list[dict]] = {}

    for sr in open_requests:
        if not sr.hoped_completion_date:
            continue

        if sr.request_type == "시스템개발":
            effort = estimate_effort_for_request(db, sr)
            if effort:
                span_days = max(1, math.ceil(effort))
                start_date = sr.hoped_completion_date - timedelta(days=span_days - 1)
                for i in range(span_days):
                    d = start_date + timedelta(days=i)
                    if span_days == 1:
                        position = "single"
                    elif i == 0:
                        position = "start"
                    elif i == span_days - 1:
                        position = "end"
                    else:
                        position = "middle"
                    by_date.setdefault(d, []).append(
                        {"sr": sr, "kind": "span", "position": position, "effort": effort}
                    )
                continue

        by_date.setdefault(sr.hoped_completion_date, []).append({"sr": sr, "kind": "point"})

    return by_date

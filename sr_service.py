import math
from datetime import date, timedelta
from difflib import SequenceMatcher

from sqlalchemy.orm import Session, joinedload

from models import RequestLog, ServiceRequest, User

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
    return sr


def list_service_requests(db: Session) -> list[ServiceRequest]:
    return (
        db.query(ServiceRequest)
        .options(joinedload(ServiceRequest.requester), joinedload(ServiceRequest.assignee))
        .order_by(ServiceRequest.created_at.desc())
        .all()
    )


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
    return sr


def find_similar_resolved_requests(
    db: Session, sr: ServiceRequest, limit: int = 3
) -> list[tuple[float, ServiceRequest]]:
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

    target_text = f"{sr.title}\n{sr.description}"
    scored = [
        (SequenceMatcher(None, target_text, f"{c.title}\n{c.description}").ratio(), c)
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

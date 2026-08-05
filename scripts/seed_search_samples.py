"""유사도/자연어 검색 테스트용 샘플 SR 10건 생성 후 Qdrant 동기화.

실행:
  python scripts/seed_search_samples.py
  python scripts/seed_search_samples.py --replace-from 117   # 해당 ID부터 덮어쓰기
"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy.orm import joinedload

from database import SessionLocal, engine, init_tables
from models import RequestLog, ServiceRequest, User
from seed import seed_users
from vector_store import collection_info, service_request_to_row, upsert_service_requests

engine.echo = False

# 자연어 질문으로 골라내기 쉬운 샘플
SEARCH_SAMPLES = [
    {
        "title": "운영서버 로그인 장애 긴급 복구",
        "department": "IT운영팀",
        "request_type": "시스템개발",
        "priority": "긴급",
        "description": "운영 서버 로그인 화면에서 간헐적으로 500 오류가 발생합니다. 즉시 조치가 필요합니다.",
        "status": "assigned",
        "requester": "관리자",
        "assignee": "박개발",
        "processing_effort": None,
        "hoped_offset_days": 2,
        "query_hint": "우선순위 긴급 / 로그인 장애",
    },
    {
        "title": "영업실적 KPI 대시보드 신규 개발",
        "department": "영업1팀",
        "request_type": "시스템개발",
        "priority": "높음",
        "description": "월별·담당자별 영업실적 KPI를 한눈에 볼 수 있는 대시보드 화면 개발이 필요합니다.",
        "status": "in_progress",
        "requester": "김요청",
        "assignee": "최개발",
        "processing_effort": 4.0,
        "hoped_offset_days": 14,
        "query_hint": "영업1팀 대시보드 / 담당자 최개발",
    },
    {
        "title": "고객 마스터 주소·우편번호 일괄 보정",
        "department": "영업2팀",
        "request_type": "데이터보정",
        "priority": "보통",
        "description": "일부 고객의 주소와 우편번호가 누락되어 일괄 보정 요청드립니다.",
        "status": "completed",
        "requester": "이요청",
        "assignee": "박개발",
        "processing_effort": 1.5,
        "hoped_offset_days": -3,
        "resolution_content": "기준 우편번호 테이블과 매핑해 주소/우편번호 누락 건을 일괄 UPDATE했습니다.",
        "query_hint": "주소 데이터 보정 / 담당자 박개발",
    },
    {
        "title": "거래처별 월별 매출 데이터 추출",
        "department": "재무팀",
        "request_type": "데이터추출",
        "priority": "낮음",
        "description": "경영회의용으로 거래처별 월별 매출 건수·금액을 Excel로 추출해 주세요.",
        "status": "completed",
        "requester": "김요청",
        "assignee": "관리자",
        "processing_effort": 0.5,
        "hoped_offset_days": -7,
        "resolution_content": "거래처·월 기준으로 매출을 집계해 Excel 파일을 제공했습니다.",
        "query_hint": "데이터추출 / 처리공수 0.5일 / 매출 추출",
    },
    {
        "title": "휴가 신청 시스템 결재선 개선",
        "department": "IT개발팀",
        "request_type": "시스템개발",
        "priority": "보통",
        "description": "휴가 신청 시 부서장 결재선이 자동 지정되도록 개선이 필요합니다.",
        "status": "registered",
        "requester": "이요청",
        "assignee": None,
        "processing_effort": None,
        "hoped_offset_days": 21,
        "query_hint": "상태 등록 / 결재선 휴가",
    },
    {
        "title": "상품 단가 오류값 긴급 수정",
        "department": "고객지원팀",
        "request_type": "데이터보정",
        "priority": "긴급",
        "description": "일부 상품 단가가 잘못 입력되어 견적 금액이 틀어지고 있습니다. 긴급 보정 부탁드립니다.",
        "status": "assigned",
        "requester": "김요청",
        "assignee": "최개발",
        "processing_effort": None,
        "hoped_offset_days": 1,
        "query_hint": "우선순위 긴급 데이터보정 / 상품 단가",
    },
    {
        "title": "SSO 연동 로그인 화면 개선",
        "department": "IT운영팀",
        "request_type": "시스템개발",
        "priority": "높음",
        "description": "사내 SSO와 연동된 로그인 화면 UX를 개선하고 오류 메시지를 명확히 해주세요.",
        "status": "in_progress",
        "requester": "관리자",
        "assignee": "박개발",
        "processing_effort": 3.0,
        "hoped_offset_days": 10,
        "query_hint": "SSO 로그인 / 담당자 박개발",
    },
    {
        "title": "영업2팀 고객 방문 이력 데이터 추출",
        "department": "영업2팀",
        "request_type": "데이터추출",
        "priority": "보통",
        "description": "최근 3개월 고객 방문 이력과 상담 메모를 Excel로 추출 요청합니다.",
        "status": "completed",
        "requester": "이요청",
        "assignee": "최개발",
        "processing_effort": 2.0,
        "hoped_offset_days": -2,
        "resolution_content": "최근 3개월 방문 이력 조회 쿼리를 작성해 Excel로 제공했습니다.",
        "query_hint": "영업2팀 / 처리공수 2일 / 방문 이력",
    },
    {
        "title": "조직코드 개편 반영 일괄 보정",
        "department": "재무팀",
        "request_type": "데이터보정",
        "priority": "높음",
        "description": "조직개편으로 변경된 조직코드를 기존 전표·마스터 데이터에 일괄 반영해 주세요.",
        "status": "assigned",
        "requester": "김요청",
        "assignee": "관리자",
        "processing_effort": None,
        "hoped_offset_days": 5,
        "query_hint": "조직코드 보정 / 요청자 김요청",
    },
    {
        "title": "모바일 푸시 알림 기능 신규",
        "department": "영업1팀",
        "request_type": "시스템개발",
        "priority": "낮음",
        "description": "SR 상태 변경 시 요청자에게 모바일 푸시 알림이 가도록 기능을 추가해 주세요.",
        "status": "registered",
        "requester": "김요청",
        "assignee": None,
        "processing_effort": None,
        "hoped_offset_days": 30,
        "query_hint": "영업1팀 푸시 알림 / 우선순위 낮음",
    },
]


def _user_by_name(db, name: str | None) -> User | None:
    if not name:
        return None
    return db.query(User).filter(User.name == name).first()


def seed_search_samples(replace_from: int | None = None) -> list[ServiceRequest]:
    init_tables()
    seed_users()
    db = SessionLocal()
    created: list[ServiceRequest] = []
    today = date.today()
    try:
        if replace_from is not None:
            old = (
                db.query(ServiceRequest)
                .filter(ServiceRequest.id >= replace_from)
                .order_by(ServiceRequest.id)
                .limit(len(SEARCH_SAMPLES))
                .all()
            )
            for sr in old:
                db.query(RequestLog).filter(RequestLog.service_request_id == sr.id).delete()
                db.delete(sr)
            db.flush()

        for i, sample in enumerate(SEARCH_SAMPLES):
            requester = _user_by_name(db, sample["requester"])
            assignee = _user_by_name(db, sample.get("assignee"))
            if not requester:
                raise RuntimeError(f"요청자 없음: {sample['requester']}")

            hoped = today + timedelta(days=sample["hoped_offset_days"])
            status = sample["status"]
            resolved = None
            if status == "completed":
                resolved = min(today, hoped + timedelta(days=1))

            sr = ServiceRequest(
                title=sample["title"],
                requester_id=requester.id,
                department=sample["department"],
                request_type=sample["request_type"],
                priority=sample["priority"],
                hoped_completion_date=hoped,
                description=sample["description"],
                status=status,
                assignee_id=assignee.id if assignee else None,
                resolution_content=sample.get("resolution_content"),
                resolved_date=resolved,
                processing_effort=sample.get("processing_effort"),
            )
            db.add(sr)
            db.flush()
            db.add(
                RequestLog(
                    service_request_id=sr.id,
                    actor_id=requester.id,
                    action="created",
                    to_status="registered",
                    memo="검색 테스트 샘플",
                )
            )
            created.append(sr)

        db.commit()

        ids = [sr.id for sr in created]
        rows = (
            db.query(ServiceRequest)
            .options(
                joinedload(ServiceRequest.requester),
                joinedload(ServiceRequest.assignee),
            )
            .filter(ServiceRequest.id.in_(ids))
            .order_by(ServiceRequest.id)
            .all()
        )
        return list(rows)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def sync_to_qdrant(srs: list[ServiceRequest]) -> int:
    return upsert_service_requests([service_request_to_row(sr) for sr in srs])


if __name__ == "__main__":
    replace_from = None
    if "--replace-from" in sys.argv:
        idx = sys.argv.index("--replace-from")
        replace_from = int(sys.argv[idx + 1])

    # 직전에 생성된 미동기화 샘플(117~)이 있으면 기본으로 교체
    if replace_from is None:
        db = SessionLocal()
        try:
            if db.query(ServiceRequest).filter(ServiceRequest.id == 117).first():
                replace_from = 117
        finally:
            db.close()

    print("creating 10 search-sample SRs...")
    created = seed_search_samples(replace_from=replace_from)
    print(f"created={len(created)} ids={created[0].id}..{created[-1].id}")

    print("vectorizing to Qdrant...")
    synced = sync_to_qdrant(created)
    info = collection_info()
    print(f"synced={synced} qdrant_points={info['points_count']}")
    print()
    print("=== 검색 테스트용 샘플 / 추천 질의 ===")
    for sr, sample in zip(created, SEARCH_SAMPLES):
        print(f"- ID {sr.id} | {sr.priority} | {sr.department} | {sr.title}")
        print(f"  질의 예: {sample['query_hint']}")

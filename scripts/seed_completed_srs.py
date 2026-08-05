"""완료(completed) 상태 샘플 SR 대량 생성 후 Qdrant 동기화."""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from database import SessionLocal, engine, init_tables
from models import RequestLog, ServiceRequest, User
from seed import seed_users
from vector_store import collection_info, upsert_service_requests

# 대량 적재 시 SQL 로그 억제
engine.echo = False

# 기존 유형과 비슷한 템플릿 (시스템개발 / 데이터보정 / 데이터추출)
TEMPLATES = {
    "시스템개발": [
        (
            "영업{topic} 대시보드 {action}",
            "영업{topic} 현황을 한눈에 볼 수 있는 대시보드 {action}이 필요합니다. 필터와 집계 기능을 포함해주세요.",
            "대시보드 화면과 집계 API를 구현하고 {topic} 기준 필터를 적용했습니다.",
            3.0,
            6.0,
        ),
        (
            "{topic} 승인 화면 {action}",
            "{topic} 결재/승인 프로세스를 처리할 수 있는 화면 {action}을 요청합니다. 모바일 대응도 필요합니다.",
            "{topic} 승인 화면을 개발하고 알림/권한 처리를 반영했습니다.",
            2.5,
            5.5,
        ),
        (
            "{topic} 알림 기능 {action}",
            "상태 변경 시 요청자와 담당자에게 {topic} 알림이 가도록 기능을 {action}해주세요.",
            "메일/시스템 알림 발송 기능을 추가하고 {topic} 템플릿을 적용했습니다.",
            1.5,
            4.0,
        ),
        (
            "휴가/{topic} 신청 시스템 {action}",
            "휴가 및 {topic} 신청 시 잔여일수 자동 계산과 알림이 되도록 시스템을 {action}합니다.",
            "신청 화면과 잔여일 계산 로직을 개선하고 알림을 연동했습니다.",
            2.0,
            5.0,
        ),
        (
            "{topic} 관리 화면 {action}",
            "{topic} 등록/수정/조회가 가능한 관리 화면 {action}이 필요합니다.",
            "{topic} CRUD 화면과 권한 검증을 구현했습니다.",
            2.0,
            4.5,
        ),
    ],
    "데이터보정": [
        (
            "고객 {topic} 데이터 보정",
            "고객 마스터의 {topic} 누락/오류 데이터를 일괄 보정 요청드립니다.",
            "기준 데이터와 대조해 {topic} 오류 건을 일괄 UPDATE 처리했습니다.",
            0.5,
            2.0,
        ),
        (
            "상품 {topic} 오류값 수정",
            "상품 코드의 {topic} 값이 잘못 입력되어 관련 계산이 틀어지고 있습니다. 보정 부탁드립니다.",
            "기준 {topic} 테이블과 매핑해 오류값을 일괄 수정했습니다.",
            0.5,
            1.5,
        ),
        (
            "{topic} 코드 변경 반영 보정",
            "조직/기준정보 개편으로 변경된 {topic} 코드를 기존 데이터에 반영해 주세요.",
            "변경 매핑표를 기준으로 {topic} 코드를 일괄 치환했습니다.",
            1.0,
            2.5,
        ),
        (
            "{topic} 중복 데이터 정리",
            "{topic} 중복 등록 건을 병합/삭제하는 데이터 정리가 필요합니다.",
            "중복 키를 식별해 {topic} 데이터를 병합하고 참조를 정리했습니다.",
            1.0,
            3.0,
        ),
        (
            "{topic} 누락값 일괄 보정",
            "{topic} 필수값이 비어 있는 건을 규칙에 따라 일괄 보정합니다.",
            "보정 규칙을 적용해 {topic} 누락값을 채웠습니다.",
            0.5,
            2.0,
        ),
    ],
    "데이터추출": [
        (
            "{topic} 매출 데이터 추출",
            "경영회의용으로 {topic} 매출 건수/금액 데이터를 Excel로 추출해 주세요.",
            "{topic} 기준으로 매출을 집계해 Excel 파일을 제공했습니다.",
            0.5,
            1.5,
        ),
        (
            "거래처별 {topic} 현황 추출",
            "거래처별 {topic} 잔액과 최종 처리일을 추출해 주세요.",
            "거래처별 {topic} 현황 리포트를 추출해 전달했습니다.",
            0.5,
            2.0,
        ),
        (
            "{topic} 주문 데이터 추출",
            "기간별 {topic} 주문 건을 상세 항목과 함께 추출 요청드립니다.",
            "{topic} 주문 데이터를 조건에 맞게 추출했습니다.",
            0.5,
            1.5,
        ),
        (
            "분기 {topic} 리포트 추출",
            "분기별 {topic} 실적을 제품군/담당자별로 집계한 리포트가 필요합니다.",
            "분기 {topic} 리포트를 집계해 Excel로 제공했습니다.",
            1.0,
            2.5,
        ),
        (
            "{topic} 이력 데이터 추출",
            "특정 기간의 {topic} 변경 이력을 추출해 주세요.",
            "{topic} 이력 로그를 조회해 추출 파일을 작성했습니다.",
            0.5,
            2.0,
        ),
    ],
}

TOPICS = {
    "시스템개발": [
        "실적", "목표", "고객", "재고", "계약", "견적", "출고", "입고",
        "클레임", "정산", "프로젝트", "권한", "배치", "리포트", "포털",
        "모바일", "결재", "연차", "교육", "자산",
    ],
    "데이터보정": [
        "주소", "우편번호", "단가", "재고수량", "부서", "거래처코드", "사번",
        "이메일", "연락처", "세금계산서", "할인율", "환율", "품목코드", "창고코드",
        "계좌", "카드", "배송지", "등급", "상태코드", "계약번호",
    ],
    "데이터추출": [
        "월별", "주간", "채널별", "지역별", "미수금", "입금", "반품", "클레임",
        "프로모션", "쿠폰", "멤버십", "재고", "출하", "매입", "정산",
        "AS", "방문", "상담", "리드", "캠페인",
    ],
}

DEPARTMENTS = ["영업1팀", "영업2팀", "IT운영팀", "IT개발팀", "고객지원팀", "재무팀"]
PRIORITIES = ["긴급", "높음", "보통", "낮음"]


def _build_samples(count: int = 100) -> list[dict]:
    samples: list[dict] = []
    types = list(TEMPLATES.keys())
    idx = 0
    while len(samples) < count:
        request_type = types[idx % len(types)]
        templates = TEMPLATES[request_type]
        topics = TOPICS[request_type]
        template = templates[(idx // len(types)) % len(templates)]
        topic = topics[(idx // (len(types) * len(templates))) % len(topics)]
        action = "개발" if request_type == "시스템개발" else ("보정" if request_type == "데이터보정" else "추출")
        # 시스템개발 템플릿의 action 자리에는 신규/개선 등 변형
        if request_type == "시스템개발":
            action = ["신규 개발", "개선", "고도화", "추가 개발"][idx % 4]

        title_t, desc_t, reso_t, effort_min, effort_max = template
        title = title_t.format(topic=topic, action=action)
        description = desc_t.format(topic=topic, action=action)
        resolution = reso_t.format(topic=topic, action=action)
        # 동일 제목 방지
        title = f"{title} #{idx + 1:03d}"

        effort = round(effort_min + (effort_max - effort_min) * ((idx % 7) / 6), 1)
        samples.append(
            {
                "title": title,
                "department": DEPARTMENTS[idx % len(DEPARTMENTS)],
                "request_type": request_type,
                "priority": PRIORITIES[idx % len(PRIORITIES)],
                "description": description,
                "resolution_content": resolution,
                "processing_effort": effort,
            }
        )
        idx += 1
    return samples


def seed_completed(count: int = 100) -> list[ServiceRequest]:
    init_tables()
    seed_users()
    db = SessionLocal()
    created: list[ServiceRequest] = []
    try:
        requesters = db.query(User).filter(User.role == "requester").order_by(User.id).all()
        assignees = (
            db.query(User)
            .filter(User.role.in_(["developer", "admin"]))
            .order_by(User.id)
            .all()
        )
        if not requesters or not assignees:
            raise RuntimeError("요청자/담당자 사용자가 없습니다. seed_users를 먼저 실행하세요.")

        today = date.today()
        for i, sample in enumerate(_build_samples(count)):
            requester = requesters[i % len(requesters)]
            assignee = assignees[i % len(assignees)]
            hoped = today - timedelta(days=3 + (i % 20))
            resolved = hoped + timedelta(days=(i % 5))
            sr = ServiceRequest(
                title=sample["title"],
                requester_id=requester.id,
                department=sample["department"],
                request_type=sample["request_type"],
                priority=sample["priority"],
                hoped_completion_date=hoped,
                description=sample["description"],
                status="completed",
                assignee_id=assignee.id,
                resolution_content=sample["resolution_content"],
                resolved_date=resolved,
                processing_effort=sample["processing_effort"],
            )
            db.add(sr)
            db.flush()
            db.add(
                RequestLog(
                    service_request_id=sr.id,
                    actor_id=requester.id,
                    action="created",
                    to_status="registered",
                    memo="SR 등록(샘플)",
                )
            )
            db.add(
                RequestLog(
                    service_request_id=sr.id,
                    actor_id=assignee.id,
                    action="status_change",
                    from_status="registered",
                    to_status="completed",
                    memo="처리 완료 등록(샘플)",
                )
            )
            created.append(sr)

        db.commit()
        for sr in created:
            db.refresh(sr)
        return created
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def sync_to_qdrant(srs: list[ServiceRequest]) -> int:
    from sqlalchemy.orm import joinedload

    from vector_store import service_request_to_row

    ids = [sr.id for sr in srs]
    db = SessionLocal()
    try:
        rows = (
            db.query(ServiceRequest)
            .options(
                joinedload(ServiceRequest.requester),
                joinedload(ServiceRequest.assignee),
            )
            .filter(ServiceRequest.id.in_(ids))
            .all()
        )
        return upsert_service_requests([service_request_to_row(sr) for sr in rows])
    finally:
        db.close()


if __name__ == "__main__":
    count = 100
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        count = int(sys.argv[1])

    print(f"creating {count} completed SRs...")
    created = seed_completed(count)
    print(f"created={len(created)} ids={created[0].id}..{created[-1].id}")

    print("vectorizing to Qdrant...")
    synced = sync_to_qdrant(created)
    info = collection_info()
    print(f"synced_new={synced}")
    print(f"qdrant_points={info['points_count']}")
    print(f"dashboard={info.get('dashboard')}")

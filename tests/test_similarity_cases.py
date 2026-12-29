"""유사도 검색 시나리오. 표에 한 줄을 추가하면 테스트 케이스가 늘어난다.

실행: python -m unittest tests.test_similarity_cases -v
itsm.db, Qdrant, 임베딩 모델, Claude API 없이 단어 유사도와 규칙 해석만 검사한다.
"""

import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import sr_service
from database import Base
from models import ServiceRequest, User

# id, 제목, 상세, 상태, 부서, 우선순위 (샘플 DB에서 발췌)
SRS = [
    (1, "로그인화면 오류 수정", "test", "registered", "IT운영팀", "긴급"),
    (2, "영업실적 대시보드 신규 개발", "월별/담당자별 영업실적을 한눈에 볼 수 있는 대시보드 화면 개발이 필요합니다.", "registered", "영업1팀", "높음"),
    (3, "고객 마스터 주소 데이터 보정", "일부 고객의 주소 우편번호가 누락되어 일괄 보정 요청드립니다.", "registered", "영업2팀", "보통"),
    (15, "고객주소 우편번호 일괄 보정", "고객 마스터의 누락된 주소/우편번호 데이터를 일괄 보정합니다.", "completed", "영업1팀", "보통"),
    (32, "영업목표 대시보드 추가 개발", "영업목표 현황을 한눈에 볼 수 있는 대시보드 추가 개발이 필요합니다.", "completed", "IT개발팀", "낮음"),
    (57, "단가 중복 데이터 정리", "단가 중복 등록 건을 병합/삭제하는 데이터 정리가 필요합니다.", "completed", "고객지원팀", "긴급"),
    (91, "미수금 이력 데이터 추출", "특정 기간의 미수금 변경 이력을 추출해 주세요.", "completed", "IT운영팀", "보통"),
    (117, "운영서버 로그인 장애 긴급 복구", "운영 서버 로그인 화면에서 간헐적으로 500 오류가 발생합니다.", "assigned", "IT운영팀", "긴급"),
    (121, "휴가 신청 시스템 결재선 개선", "휴가 신청 시 부서장 결재선이 자동 지정되도록 개선이 필요합니다.", "registered", "IT개발팀", "보통"),
    (123, "SSO 연동 로그인 화면 개선", "사내 SSO와 연동된 로그인 화면 UX를 개선하고 오류 메시지를 명확히 해주세요.", "in_progress", "IT운영팀", "높음"),
    (126, "모바일 푸시 알림 기능 신규", "SR 상태 변경 시 요청자에게 모바일 푸시 알림이 가도록 기능을 추가해 주세요.", "registered", "영업1팀", "낮음"),
]

# 이름, 검색어, 1위로 나와야 하는 SR
TOP_CASES = [
    ("정확한 단어", "SSO 로그인", 123),
    ("제목 그대로", "휴가 신청 시스템 결재선 개선", 121),
    ("붙여 쓴 검색어", "고객주소", 15),
    ("띄어 쓴 검색어", "영업 실적 대시보드", 2),
    ("조사와 서술어", "푸시 알림이 필요해요", 126),
    ("오타(모음)", "영업실적 대쉬보드", 2),
    ("흔한 단어가 섞임", "미수금 데이터", 91),
    ("상태가 아닌 '등록'", "중복 등록 데이터 정리", 57),
    ("부서 조건과 키워드", "영업2팀 주소 보정", 3),
    ("상태 조건과 키워드", "완료된 대시보드", 32),
]

# 이름, 검색어, 나와야 하는 SR 전체(순서 무관)
SET_CASES = [
    ("관련 없는 검색어", "김치찌개", set()),
    ("미완료", "미완료 건", {1, 2, 3, 117, 121, 123, 126}),
    ("우선순위 조건", "우선순위 긴급인 데이터만 조회해줘", {1, 57, 117}),
    ("번호 지정", "ID 117", {117}),
]

# 이름, 검색어, 더 비슷한 SR, 덜 비슷한 SR
ORDER_CASES = [
    ("드문 단어 일치가 우선", "SSO 로그인", 123, 117),
    ("단어가 많이 겹칠수록 위", "고객 주소 보정", 3, 57),
    ("제목 일치가 상세 일치보다 위", "로그인 화면", 123, 117),
]


class SimilarityCases(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        self.db = sessionmaker(bind=engine)()
        self.addCleanup(self.db.close)
        self.db.add(User(id=1, name="김요청", email="k@x", password="p", role="requester"))
        for n, (sr_id, title, desc, status, dept, priority) in enumerate(SRS, 1):
            self.db.add(ServiceRequest(
                id=sr_id, title=title, description=desc, status=status, department=dept,
                priority=priority, requester_id=1, request_type="시스템개발",
                created_at=datetime(2026, 1, n),
            ))
        self.db.commit()
        for p in (
            mock.patch("query_understanding.Anthropic", side_effect=RuntimeError("no key")),
            mock.patch.object(sr_service, "_vector_scores", return_value=None),
        ):
            p.start()
            self.addCleanup(p.stop)

    def search(self, query):
        scored, _, _ = sr_service.search_service_requests_by_text(self.db, query)
        return [(sr.id, score) for score, sr, _ in scored]

    def test_top_result(self):
        for name, query, expected in TOP_CASES:
            with self.subTest(name, query=query):
                results = self.search(query)
                self.assertTrue(results, "결과 없음")
                self.assertEqual(results[0][0], expected, results)

    def test_result_set(self):
        for name, query, expected in SET_CASES:
            with self.subTest(name, query=query):
                self.assertEqual({i for i, _ in self.search(query)}, expected)

    def test_order(self):
        for name, query, higher, lower in ORDER_CASES:
            with self.subTest(name, query=query):
                scores = dict(self.search(query))
                self.assertGreater(scores[higher], scores.get(lower, 0.0), scores)


if __name__ == "__main__":
    unittest.main()

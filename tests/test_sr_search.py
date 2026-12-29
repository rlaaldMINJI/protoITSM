"""SR 조회 검색: 검색어 해석, 단어 유사도, 벡터 연동, 화면 표시."""

import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient
from qdrant_client import QdrantClient
from qdrant_client.http import models as qmodels
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import main
import sr_service
import vector_store
from database import Base, get_db
from models import ServiceRequest, User
from query_understanding import parse_search_query_rules
from search_rank import hybrid_similarity

SRS = [
    # id, 제목, 상세, 상태, 부서
    (1, "SSO 연동 로그인 화면 개선", "오류 메시지를 명확히", "in_progress", "IT운영팀"),
    (2, "운영서버 로그인 장애 복구", "500 오류 발생", "assigned", "IT운영팀"),
    (3, "고객 주소 데이터 보정", "우편번호 누락 건 보정", "completed", "영업2팀"),
    (4, "영업실적 대시보드 개발", "필터와 집계 기능", "completed", "영업1팀"),
    (5, "단가 중복 데이터 정리", "중복 등록 건 병합", "completed", "영업1팀"),
    (6, "휴가 신청 시스템 개선", "잔여 연차 계산", "registered", "영업2팀"),
]


def fake_embed(texts, prefix):
    """모델 없이 쓰는 3차원 임베딩: 로그인/주소/그 외."""
    def one(text):
        if "접속" in text or "로그인" in text:
            return [1.0, 0.0, 0.0]
        if "주소" in text:
            return [0.0, 1.0, 0.0]
        # 관련 없는 검색어는 어떤 문서와도 가깝지 않게 한다 (문서에는 "제목:" 라벨이 있다)
        return [0.0, 0.0, 1.0] if "제목:" in text else [-1.0, -1.0, -1.0]

    return [one(t) for t in texts]


class SearchTestCase(unittest.TestCase):
    def setUp(self):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        Base.metadata.create_all(engine)
        self.Session = sessionmaker(bind=engine)
        self.db = self.Session()
        self.db.add(User(id=1, name="김요청", email="k@x", password="p", role="requester"))
        for sr_id, title, desc, status, dept in SRS:
            self.db.add(ServiceRequest(
                id=sr_id, title=title, description=desc, status=status, department=dept,
                requester_id=1, request_type="시스템개발", priority="보통",
                created_at=datetime(2026, 1, sr_id),
            ))
        self.db.commit()
        self.qdrant = QdrantClient(":memory:")
        patches = [
            mock.patch("query_understanding.Anthropic", side_effect=RuntimeError("no key")),
            mock.patch.object(vector_store, "get_qdrant", lambda: self.qdrant),
            mock.patch.object(vector_store, "embed_texts", fake_embed),
            mock.patch.object(vector_store, "embedding_dim", lambda: 3),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.db.close)

    def sync(self):
        rows = [vector_store.service_request_to_row(s) for s in self.db.query(ServiceRequest)]
        vector_store.upsert_service_requests(rows)

    def search(self, query):
        scored, filters, info = sr_service.search_service_requests_by_text(self.db, query)
        return [sr.id for _, sr, _ in scored], filters, info


class QueryParsingTest(unittest.TestCase):
    def assertParsed(self, query, **expected):
        result = parse_search_query_rules(query)
        actual = {k: v for k, v in result.items() if v not in (None, "")}
        self.assertEqual(actual, expected, query)

    def test_words_are_not_cut(self):
        self.assertParsed("SSO 로그인", keywords="SSO 로그인")
        self.assertParsed("휴가 신청 이력", keywords="휴가 신청 이력")

    def test_not_completed(self):
        self.assertParsed("미완료 건", status_not="completed")
        self.assertParsed("완료되지 않은 대시보드", status_not="completed", keywords="대시보드")

    def test_status_word_inside_keywords(self):
        self.assertParsed("중복 등록 데이터 정리", keywords="중복 등록 데이터 정리")
        self.assertParsed("상태 등록인 건만", status="registered")
        self.assertParsed("완료된 대시보드", status="completed", keywords="대시보드")

    def test_conditions_only(self):
        self.assertParsed("우선순위 긴급인 데이터만 조회해줘", priority="긴급")
        self.assertParsed("ID 73", sr_id=73)


class WordSimilarityTest(unittest.TestCase):
    def title_score(self, query, title):
        return hybrid_similarity(query, title=title, description="", vector_score=None)["title_score"]

    def test_spacing_particle_typo(self):
        self.assertEqual(self.title_score("우편 번호를", "우편번호 보정"), 1.0)
        self.assertEqual(self.title_score("영업실적", "영업 실적 화면"), 1.0)
        self.assertGreater(self.title_score("대쉬보드", "영업실적대시보드 개발"), 0.7)
        self.assertGreater(self.title_score("고객주소", "고객 주소 보정"), self.title_score("고객주소", "고객 마스터 주소"))

    def test_unrelated(self):
        self.assertEqual(self.title_score("김치찌개", "영업실적 대시보드"), 0.0)
        self.assertEqual(self.title_score("미", "미수금 추출"), 0.0)


class SearchTest(SearchTestCase):
    def test_without_vector_store(self):
        self.qdrant = mock.Mock(**{"get_collection.side_effect": ConnectionError("down")})
        ids, _, info = self.search("SSO 로그인")
        self.assertEqual(ids, [1, 2])
        self.assertEqual(info, {"mode": "similarity", "vector_used": False})

    def test_vector_finds_sr_without_shared_words(self):
        self.sync()
        ids, _, info = self.search("접속 불가")
        self.assertCountEqual(ids, [1, 2])
        self.assertTrue(info["vector_used"])

    def test_stale_vector_payload_does_not_hide_sr(self):
        self.sync()
        self.db.get(ServiceRequest, 6).status = "completed"
        self.db.commit()
        ids, _, _ = self.search("완료된 휴가 신청")
        self.assertEqual(ids[0], 6)

    def test_search_never_deletes_old_collection(self):
        self.qdrant.create_collection(
            vector_store.COLLECTION_NAME,
            vectors_config={"title": qmodels.VectorParams(size=3, distance=qmodels.Distance.COSINE)},
        )
        self.qdrant.upsert(
            vector_store.COLLECTION_NAME,
            [qmodels.PointStruct(id=1, vector={"title": [1.0, 0.0, 0.0]}, payload={})],
        )
        ids, _, info = self.search("로그인")
        self.assertCountEqual(ids, [1, 2])
        self.assertFalse(info["vector_used"])
        with self.assertRaises(RuntimeError):
            self.sync()
        self.assertEqual(self.qdrant.count(vector_store.COLLECTION_NAME).count, 1)

    def test_not_completed_filter(self):
        ids, _, info = self.search("미완료 건")
        self.assertCountEqual(ids, [1, 2, 6])
        self.assertEqual(info["mode"], "filter")


    def test_vector_only_results_are_limited(self):
        with mock.patch.object(
            sr_service, "_vector_scores", return_value={i: 0.5 + i / 100 for i in range(1, 7)}
        ):
            ids, _, _ = self.search("김치찌개")
            self.assertEqual(ids, [6, 5, 4, 3, 2])
        with mock.patch.object(
            sr_service, "_vector_scores", return_value={i: 0.44 for i in range(1, 7)}
        ):
            self.assertEqual(self.search("김치찌개")[0], [])


class EmbeddingPrefixTest(unittest.TestCase):
    def test_e5_prefix(self):
        embedder = mock.Mock()
        embedder.embed.return_value = []
        with mock.patch.object(vector_store, "get_embedder", return_value=embedder):
            vector_store.embed_texts(["주소"], "query: ")
        self.assertEqual(embedder.embed.call_args.args[0], ["query: 주소"])


class ListPageTest(SearchTestCase):
    def setUp(self):
        super().setUp()
        main.app.dependency_overrides[get_db] = lambda: self.db
        self.addCleanup(main.app.dependency_overrides.clear)
        # lifespan을 실행하지 않으므로 실제 itsm.db는 건드리지 않는다
        self.client = TestClient(main.app, cookies={"user_id": "1"})

    def page(self, query=None):
        response = self.client.get("/list", params={"q": query} if query else None)
        self.assertEqual(response.status_code, 200)
        return response.text

    def test_modes(self):
        self.assertNotIn("score-bar", self.page())
        self.assertIn("의미(벡터) 검색에 연결되지 않아", self.page("SSO 로그인"))
        self.sync()
        with_vector = self.page("SSO 로그인")
        self.assertIn("의미 30%", with_vector)
        self.assertIn("score-bar", with_vector)
        self.assertNotIn("score-bar", self.page("미완료 건"))
        self.assertIn("비슷한 SR이 없어", self.page("영업1팀 김치찌개"))


if __name__ == "__main__":
    unittest.main()

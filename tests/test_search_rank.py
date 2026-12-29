import unittest

from search_rank import hybrid_similarity


class HybridSimilarityTest(unittest.TestCase):
    def test_title_match_outranks_description_only_when_vector_is_equal(self):
        title_hit = hybrid_similarity(
            "대시보드",
            title="영업실적 KPI 대시보드",
            description="기타 요청",
            vector_score=0.4,
        )
        desc_hit = hybrid_similarity(
            "대시보드",
            title="기타 화면",
            description="대시보드 집계가 필요합니다",
            vector_score=0.4,
        )
        self.assertGreater(title_hit["score"], desc_hit["score"])

    def test_full_query_inside_title_raises_title_score(self):
        result = hybrid_similarity(
            "로그인 장애",
            title="운영서버 로그인 장애 긴급 복구",
            description="기타",
            vector_score=0.2,
        )
        self.assertGreaterEqual(result["title_score"], 0.95)

    def test_title_only_coverage_uses_title_weight(self):
        result = hybrid_similarity(
            "대시보드",
            title="대시보드",
            description="",
            vector_score=0.0,
        )
        self.assertAlmostEqual(result["score"], 0.50)

    def test_unrelated_low_vector_is_not_relevant(self):
        result = hybrid_similarity(
            "대시보드",
            title="휴가 결재선",
            description="부서장 승인",
            vector_score=0.2,
        )
        self.assertFalse(result["relevant"])

    def test_high_vector_without_token_overlap_stays_relevant(self):
        result = hybrid_similarity(
            "실적 화면",
            title="KPI 모니터",
            description="집계 뷰",
            vector_score=0.72,
        )
        self.assertTrue(result["relevant"])
        self.assertGreater(result["score"], 0.2)


if __name__ == "__main__":
    unittest.main()

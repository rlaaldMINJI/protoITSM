"""SR 조회 유사도 정렬.

제목 토큰 일치, 상세내용 토큰 일치, 문서 벡터 코사인을 가중 평균한다.

    score = 0.50 * title + 0.20 * description + 0.30 * vector

벡터 점수가 없으면 제목 0.70, 상세 0.30으로 다시 정규화한다.
"""

from __future__ import annotations

import re

TITLE_WEIGHT = 0.50
DESCRIPTION_WEIGHT = 0.20
VECTOR_WEIGHT = 0.30
TITLE_SUBSTRING_FLOOR = 0.95
VECTOR_ONLY_MIN = 0.45

_TOKEN_RE = re.compile(r"[0-9A-Za-z가-힣]+")


def tokenize(text: str) -> list[str]:
    return [token.lower() for token in _TOKEN_RE.findall(text or "")]


def _coverage(query_tokens: list[str], field_text: str) -> float:
    if not query_tokens:
        return 0.0
    field = (field_text or "").lower()
    field_tokens = set(tokenize(field_text))
    hits = sum(1 for token in query_tokens if token in field_tokens or token in field)
    return hits / len(query_tokens)


def hybrid_similarity(
    query: str,
    *,
    title: str,
    description: str,
    vector_score: float | None,
) -> dict:
    """질의와 SR 한 건의 하이브리드 유사도."""
    tokens = tokenize(query)
    title_score = _coverage(tokens, title)
    description_score = _coverage(tokens, description)
    normalized_query = (query or "").strip().lower()
    if normalized_query and normalized_query in (title or "").lower():
        title_score = max(title_score, TITLE_SUBSTRING_FLOOR)

    has_vector = vector_score is not None
    vector = 0.0
    if has_vector:
        vector = max(0.0, min(1.0, float(vector_score)))
        score = (
            TITLE_WEIGHT * title_score
            + DESCRIPTION_WEIGHT * description_score
            + VECTOR_WEIGHT * vector
        )
    else:
        lexical_total = TITLE_WEIGHT + DESCRIPTION_WEIGHT
        score = (
            (TITLE_WEIGHT / lexical_total) * title_score
            + (DESCRIPTION_WEIGHT / lexical_total) * description_score
        )

    relevant = title_score > 0 or description_score > 0 or (has_vector and vector >= VECTOR_ONLY_MIN)
    return {
        "score": score,
        "title_score": title_score,
        "description_score": description_score,
        "vector_score": vector if has_vector else None,
        "relevant": relevant and score > 0,
    }

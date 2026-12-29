"""SR 조회 유사도 정렬.

제목 일치도, 상세내용 일치도, 문서 벡터 코사인을 가중 평균한다.

    score = 0.50 * title + 0.20 * description + 0.30 * vector

벡터 점수가 없으면 제목·상세 가중치만으로 다시 정규화한다(약 0.71 / 0.29).

제목·상세 일치도는 검색 단어별 일치 정도(0~1)의 가중 평균이다.
- 띄어쓰기를 무시하고 비교한다. ("고객 주소" = "고객주소")
- 조사가 붙은 단어는 조사를 뗀 형태로도 비교한다. ("주소를" → "주소")
- 오타는 자모 단위로 비교한다. ("대쉬보드" ≈ "대시보드")
- 흔한 단어("데이터")보다 드문 단어("SSO")에 큰 가중치를 준다. (IDF)
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterable
from difflib import SequenceMatcher
from functools import lru_cache

TITLE_WEIGHT = 0.50
DESCRIPTION_WEIGHT = 0.20
VECTOR_WEIGHT = 0.30
TITLE_SUBSTRING_FLOOR = 0.95
VECTOR_ONLY_MIN = 0.45
# 단어가 전혀 겹치지 않고 의미만 비슷한 SR은 상위 몇 건까지만 보여 준다.
VECTOR_ONLY_LIMIT = 5
# multilingual-e5-large의 코사인은 대부분 0.7~0.9에 몰려 있어 0~1로 펴서 쓴다.
# 이 범위에서 VECTOR_ONLY_MIN(0.45)은 코사인 약 0.80이다. 모델을 바꾸면 다시 정한다.
VECTOR_RAW_LOW = 0.72
VECTOR_RAW_HIGH = 0.90
# 제목·상세 일치도가 이 값보다 낮으면(흔한 단어 하나만 겹친 경우 등) 결과에서 뺀다.
LEXICAL_MIN = 0.15
TYPO_MIN_RATIO = 0.80
TYPO_PENALTY = 0.90
PARTIAL_MIN_RATIO = 0.50
PARTIAL_PENALTY = 0.80

_TOKEN_RE = re.compile(r"[0-9A-Za-z가-힣]+")
_PARTICLE_RE = re.compile(
    r"(?:에서|에게|으로|이랑|하고|까지|부터|들|을|를|이|가|은|는|의|에|로|와|과|만)$"
)
# 어떤 SR인지 구분해 주지 않는 서술 표현. 단어 비교에서만 뺀다.
_STOPWORD_RE = re.compile(r"(?:안|않|못)(?:돼|되|됨|됩|함|해).*|필요.*|부탁.*|하고|싶.*|있.*|없.*|해요|합니다")


def normalize_vector_score(raw: float) -> float:
    return max(0.0, min(1.0, (raw - VECTOR_RAW_LOW) / (VECTOR_RAW_HIGH - VECTOR_RAW_LOW)))


def tokenize(text: str) -> list[str]:
    return [token.lower() for token in _TOKEN_RE.findall(text or "")]


def query_tokens(query: str) -> list[str]:
    tokens = list(dict.fromkeys(tokenize(query)))
    # "들어갈 수 없어요"의 "수"처럼 한 글자 단어는 다른 단어가 있으면 뺀다
    return [t for t in tokens if len(t) > 1 and not _STOPWORD_RE.fullmatch(t)] or tokens


def _variants(token: str) -> list[str]:
    stem = _PARTICLE_RE.sub("", token)
    return [token, stem] if stem != token and len(stem) >= 2 else [token]


def _bigrams(text: str) -> set[str]:
    return {text[i : i + 2] for i in range(len(text) - 1)}


@lru_cache(maxsize=50_000)
def _typo_ratio(token: str, word: str) -> float:
    """word 안에서 token과 가장 비슷한 같은 길이 구간의 자모 유사도."""
    target = unicodedata.normalize("NFD", token)
    size = len(token)
    return max(
        SequenceMatcher(
            None, target, unicodedata.normalize("NFD", word[i : i + size]), autojunk=False
        ).ratio()
        for i in range(max(1, len(word) - size + 1))
    )


@lru_cache(maxsize=50_000)
def _token_match(token: str, field_text: str) -> float:
    """검색 단어 하나가 필드에 얼마나 들어 있는지 0~1로 돌려준다."""
    words = tokenize(field_text)
    if token in words:
        return 1.0
    if len(token) < 2:
        return 0.0  # 한 글자는 다른 단어의 일부와 우연히 겹치기 쉽다

    compact = "".join(words)
    variants = _variants(token)
    if any(v in compact for v in variants):
        return 1.0

    best = 0.0
    word_bigrams = set().union(*(_bigrams(w) for w in words)) if words else set()
    for variant in variants:
        if len(variant) < 3 or variant.isdigit():
            continue
        # 라틴 문자는 한 글자가 자모 하나라 짧으면 오판이 잦다
        if len(variant) >= 4 or not variant.isascii():
            typo = max((_typo_ratio(variant, w) for w in words), default=0.0)
            if typo >= TYPO_MIN_RATIO:
                best = max(best, typo * TYPO_PENALTY)
        if len(variant) >= 4:
            grams = _bigrams(variant)
            partial = len(grams & word_bigrams) / len(grams)
            if partial >= PARTIAL_MIN_RATIO:
                best = max(best, partial * PARTIAL_PENALTY)
    return best


def token_weights(query: str, documents: Iterable[str]) -> dict[str, float]:
    """검색 단어별 IDF 가중치. 드문 단어일수록 크다."""
    docs = list(documents)
    weights: dict[str, float] = {}
    unknown: list[str] = []
    for token in query_tokens(query):
        df = sum(1 for doc in docs if _token_match(token, doc) > 0)
        if df:
            weights[token] = 1.0 + math.log((len(docs) + 1) / (df + 1))
        else:
            unknown.append(token)
    # 어디에도 없는 단어는 SR을 구분해 주지 못하므로 평균 가중치만 준다
    average = sum(weights.values()) / len(weights) if weights else 1.0
    weights.update((token, average) for token in unknown)
    return weights


def _coverage(tokens: list[str], field_text: str, weights: dict[str, float]) -> float:
    total = sum(weights.get(t, 1.0) for t in tokens)
    if not total:
        return 0.0
    return sum(weights.get(t, 1.0) * _token_match(t, field_text or "") for t in tokens) / total


def hybrid_similarity(
    query: str,
    *,
    title: str,
    description: str,
    vector_score: float | None,
    weights: dict[str, float] | None = None,
) -> dict:
    """질의와 SR 한 건의 하이브리드 유사도.

    weights는 token_weights() 결과이며, 없으면 모든 단어를 같은 비중으로 본다.
    """
    tokens = query_tokens(query)
    weights = weights or {}
    title_score = _coverage(tokens, title, weights)
    description_score = _coverage(tokens, description, weights)
    normalized_query = (query or "").strip().lower()
    if len(normalized_query) >= 2 and normalized_query in (title or "").lower():
        title_score = max(title_score, TITLE_SUBSTRING_FLOOR)

    lexical = TITLE_WEIGHT * title_score + DESCRIPTION_WEIGHT * description_score
    lexical_only = lexical / (TITLE_WEIGHT + DESCRIPTION_WEIGHT)
    vector = None
    if vector_score is None:
        score = lexical_only
    else:
        vector = max(0.0, min(1.0, float(vector_score)))
        score = lexical + VECTOR_WEIGHT * vector

    # 벡터 검색이 켜져 있든 꺼져 있든 같은 기준으로 거른다
    relevant = lexical_only >= LEXICAL_MIN or (vector is not None and vector >= VECTOR_ONLY_MIN)
    return {
        "score": score,
        "title_score": title_score,
        "description_score": description_score,
        "vector_score": vector,
        "relevant": relevant,
        "lexical_match": lexical_only >= LEXICAL_MIN,
    }

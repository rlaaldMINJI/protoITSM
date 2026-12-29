"""자연어 검색어에서 SR 필드 조건을 추출한다.

1) Claude API로 구조화 파싱 (ANTHROPIC_API_KEY 필요)
2) 실패 시·보강용으로 규칙 기반 파싱을 병행한다.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from anthropic import Anthropic
from pydantic import BaseModel, Field

REQUEST_TYPES = ["시스템개발", "데이터보정", "데이터추출"]
PRIORITIES = ["긴급", "높음", "보통", "낮음"]
STATUSES = ["registered", "assigned", "in_progress", "completed"]

STATUS_LABELS = {
    "registered": "등록",
    "assigned": "담당자지정",
    "in_progress": "처리중",
    "completed": "완료",
}

STATUS_ALIASES = {
    "등록": "registered",
    "담당자지정": "assigned",
    "담당자 지정": "assigned",
    "배정": "assigned",
    "처리중": "in_progress",
    "진행중": "in_progress",
    "완료": "completed",
    "registered": "registered",
    "assigned": "assigned",
    "in_progress": "in_progress",
    "completed": "completed",
}

# 검색어 정리는 단어 단위로 한다. 글자 단위로 지우면 "로그인"의 "로"·"인"까지 사라진다.
_PARTICLES = r"(?:들|만|인|을|를|이|가|은|는|의|에서|으로|로)*"
# 항상 지우는 요청 표현
_COMMAND_RE = re.compile(
    r"(?:조회|검색|추천)?(?:해|하여)?(?:줘|주세요|줘요|주십시오)|"
    r"(?:보여|찾아|알려)(?:줘|주세요|줘요)?|"
    r"좀|요|관련|관련된|대한|있는|된|중인|"
    + _PARTICLES,
    re.IGNORECASE,
)
# 이 단어들만 남으면 검색어가 없는 것으로 보는 일반 명사
_GENERIC_RE = re.compile(
    r"(?:우선순위|우선|순위|요청유형|요청부서|희망완료일|처리공수|등록일|수정일|담당자|요청자|"
    r"상태|유형|부서|번호|아이디|데이터|건|건수|것|목록|결과|내용|전체|모두|요청|요청건|SR|조회|검색)"
    + _PARTICLES,
    re.IGNORECASE,
)

_NOT_COMPLETED_RE = re.compile(
    r"미\s?완료(?:된|인)?|완료\s*(?:되지|하지)\s*않은|완료\s*안\s*된|안\s*끝난"
)


class ParsedSearchQuery(BaseModel):
    sr_id: int | None = None
    request_type: str | None = None
    priority: str | None = None
    status: str | None = None
    status_not: str | None = None
    department: str | None = None
    requester_name: str | None = None
    assignee_name: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    hoped_date_from: str | None = None
    hoped_date_to: str | None = None
    processing_effort_min: float | None = None
    processing_effort_max: float | None = None
    keywords: str = Field(
        default="",
        description="필드 조건으로 표현되지 않은 제목·상세 검색어. 조건만 있으면 빈 문자열.",
    )


def _empty_result(query: str = "") -> dict:
    return {
        "sr_id": None,
        "request_type": None,
        "priority": None,
        "status": None,
        "status_not": None,
        "department": None,
        "requester_name": None,
        "assignee_name": None,
        "date_from": None,
        "date_to": None,
        "hoped_date_from": None,
        "hoped_date_to": None,
        "processing_effort_min": None,
        "processing_effort_max": None,
        "keywords": query,
    }


def has_structured_filters(filters: dict) -> bool:
    return any(
        filters.get(key) not in (None, "")
        for key in (
            "sr_id",
            "request_type",
            "priority",
            "status",
            "status_not",
            "department",
            "requester_name",
            "assignee_name",
            "date_from",
            "date_to",
            "hoped_date_from",
            "hoped_date_to",
            "processing_effort_min",
            "processing_effort_max",
        )
    )


def _normalize_keywords(text: str) -> str:
    words = [w.strip(",./:?!~-") for w in (text or "").split()]
    words = [w for w in words if w and not _COMMAND_RE.fullmatch(w)]
    if all(_GENERIC_RE.fullmatch(w) for w in words):
        return ""
    return " ".join(words)


def _status_pattern(label: str) -> str:
    """상태 이름이 조건으로 쓰인 경우만 찾는 패턴."""
    name = re.escape(label)
    if label != "등록":
        # "희망완료일"처럼 다른 단어의 일부인 경우는 제외
        return rf"(?<![가-힣]){name}(?!일)(?:된|인)?"
    # "중복 등록 데이터 정리", "등록 화면 개선"의 "등록"은 상태가 아니라 검색어다
    return (
        rf"상태\s*(?:[은는이가]|:)?\s*{name}(?:된|인)?"
        rf"|(?<![가-힣]){name}(?:된|인)(?![가-힣])"
        rf"|(?<![가-힣]){name}\s*(?:상태|건)(?:인|만|들)*(?![가-힣])"
        rf"|^\s*{name}\s*$"
    )


def parse_search_query_rules(query: str, today: date | None = None) -> dict:
    """API 없이 동작하는 규칙 기반 필드 추출."""
    today = today or date.today()
    result = _empty_result("")
    remaining = query.strip()

    # ID
    id_match = re.search(
        r"(?:^|[\s,])(?:ID|id|아이디|번호)\s*[:#]?\s*(\d+)\s*번?", remaining
    )
    if not id_match:
        id_match = re.fullmatch(r"\s*(\d+)\s*번?\s*", remaining)
    if id_match:
        result["sr_id"] = int(id_match.group(1))
        remaining = remaining[: id_match.start()] + remaining[id_match.end() :]

    # 우선순위
    for priority in PRIORITIES:
        patterns = [
            rf"우선\s*순위\s*(?:[은는이가]|:)?\s*{re.escape(priority)}",
            rf"{re.escape(priority)}\s*(?:인|인\s+)?(?:우선\s*순위)?",
        ]
        matched = False
        for pat in patterns:
            m = re.search(pat, remaining)
            if m:
                result["priority"] = priority
                remaining = remaining[: m.start()] + remaining[m.end() :]
                matched = True
                break
        if matched:
            break
        if priority in remaining and (
            "우선" in query or "긴급" == priority or priority in ("높음", "보통", "낮음")
        ):
            # "긴급인 데이터" 같은 짧은 표현
            if priority in remaining:
                result["priority"] = priority
                remaining = remaining.replace(priority, " ", 1)
                break

    # 요청 유형
    for req_type in REQUEST_TYPES:
        if req_type in remaining:
            result["request_type"] = req_type
            remaining = remaining.replace(req_type, " ", 1)
            break

    # 상태
    not_completed = _NOT_COMPLETED_RE.search(remaining)
    if not_completed:
        result["status_not"] = "completed"
        remaining = remaining[: not_completed.start()] + " " + remaining[not_completed.end() :]
    else:
        for label, code in sorted(STATUS_ALIASES.items(), key=lambda x: -len(x[0])):
            m = re.search(_status_pattern(label), remaining)
            if m:
                result["status"] = code
                remaining = remaining[: m.start()] + " " + remaining[m.end() :]
                break

    # 부서 (...팀)
    dept = re.search(r"([가-힣A-Za-z0-9]+팀)", remaining)
    if dept:
        result["department"] = dept.group(1)
        remaining = remaining[: dept.start()] + remaining[dept.end() :]

    # 담당자 / 요청자
    assignee = re.search(r"담당자(?!별|에게|한테|들|와)\s*(?:[은는이가]|:)?\s*([가-힣]{2,4})", remaining)
    if assignee:
        result["assignee_name"] = assignee.group(1)
        remaining = remaining[: assignee.start()] + remaining[assignee.end() :]
    requester = re.search(r"요청자(?!별|에게|한테|들|와)\s*(?:[은는이가]|:)?\s*([가-힣]{2,4})", remaining)
    if requester:
        result["requester_name"] = requester.group(1)
        remaining = remaining[: requester.start()] + remaining[requester.end() :]

    # 상대 기간 (등록일)
    if "지난달" in remaining:
        first = today.replace(day=1)
        last_month_end = first - timedelta(days=1)
        result["date_from"] = last_month_end.replace(day=1).isoformat()
        result["date_to"] = last_month_end.isoformat()
        remaining = remaining.replace("지난달", " ")
    elif "이번주" in remaining or "이번 주" in remaining:
        start = today - timedelta(days=today.weekday())
        result["date_from"] = start.isoformat()
        result["date_to"] = today.isoformat()
        remaining = remaining.replace("이번주", " ").replace("이번 주", " ")
    elif "이번달" in remaining or "이번 달" in remaining:
        result["date_from"] = today.replace(day=1).isoformat()
        result["date_to"] = today.isoformat()
        remaining = remaining.replace("이번달", " ").replace("이번 달", " ")

    # 처리공수 N일
    effort = re.search(r"처리\s*공수\s*(?:[은는이가]|:)?\s*(\d+(?:\.\d+)?)\s*일?", remaining)
    if effort:
        val = float(effort.group(1))
        result["processing_effort_min"] = val
        result["processing_effort_max"] = val
        remaining = remaining[: effort.start()] + remaining[effort.end() :]

    keywords = _normalize_keywords(remaining)
    # 구조 조건만 있으면 keywords 비움
    if has_structured_filters(result) and not keywords:
        result["keywords"] = ""
    else:
        result["keywords"] = keywords if keywords else ("" if has_structured_filters(result) else query)
    return result


def _sanitize_parsed(result: dict, original_query: str) -> dict:
    if result.get("request_type") not in REQUEST_TYPES:
        result["request_type"] = None
    if result.get("priority") not in PRIORITIES:
        result["priority"] = None
    if result.get("status") not in STATUSES:
        result["status"] = None
    if result.get("status_not") not in STATUSES:
        result["status_not"] = None
    if result["status_not"]:
        result["status"] = None
    if result.get("sr_id") is not None:
        try:
            result["sr_id"] = int(result["sr_id"])
        except (TypeError, ValueError):
            result["sr_id"] = None

    keywords = (result.get("keywords") or "").strip()
    # 조건만 있는데 keywords에 원문/잡음이 남는 경우 정리
    if has_structured_filters(result):
        cleaned = _normalize_keywords(keywords)
        # 원문과 거의 같으면(=필드만 추출하고 나머지가 filler) 비움
        if not cleaned or cleaned == _normalize_keywords(original_query):
            # 의미 토큰이 더 없으면 빈 키워드
            if not cleaned or len(cleaned) <= 1:
                keywords = ""
            else:
                # cleaned가 필드값(우선순위명 등)과 같으면 비움
                field_values = {
                    result.get("priority"),
                    result.get("request_type"),
                    result.get("department"),
                    result.get("assignee_name"),
                    result.get("requester_name"),
                    STATUS_LABELS.get(result.get("status") or "", ""),
                }
                if cleaned in field_values or str(result.get("sr_id") or "") == cleaned:
                    keywords = ""
                else:
                    keywords = cleaned
        else:
            keywords = cleaned
    result["keywords"] = keywords
    return result


def _merge_filters(primary: dict, fallback: dict, original_query: str) -> dict:
    """primary 우선, 비어 있으면 fallback으로 보강."""
    merged = dict(fallback)
    for key, value in primary.items():
        if key == "keywords":
            continue
        if value not in (None, ""):
            merged[key] = value
    if "keywords" in primary:
        merged["keywords"] = primary.get("keywords") or ""
    return _sanitize_parsed(merged, original_query)


def parse_search_query(query: str, today: date | None = None) -> dict:
    """자연어 질의를 SR 필드 조건(dict)으로 변환한다.

    반환 키: sr_id, request_type, priority, status, department,
    requester_name, assignee_name, date_from, date_to,
    hoped_date_from, hoped_date_to, processing_effort_min/max, keywords
    """
    today = today or date.today()
    query = (query or "").strip()
    rule_result = parse_search_query_rules(query, today=today)

    try:
        client = Anthropic()
        response = client.messages.parse(
            model="claude-opus-5",
            max_tokens=1024,
            output_config={"effort": "low"},
            system=(
                "사용자의 SR(서비스 요청) 검색 문장에서 구조화된 필드 조건을 추출한다. "
                f"오늘 날짜는 {today.isoformat()}이다.\n"
                "필드 의미:\n"
                "- sr_id: 'ID 73', '번호 73', '73번'처럼 특정 SR 번호. 없으면 null.\n"
                f"- request_type: {REQUEST_TYPES} 중 하나. 없으면 null.\n"
                f"- priority: {PRIORITIES} 중 하나. "
                "'우선순위 긴급인 데이터만' → priority=긴급. 없으면 null.\n"
                f"- status: {STATUSES} 중 하나 "
                "(등록=registered, 담당자지정=assigned, 처리중=in_progress, 완료=completed). 없으면 null.\n"
                "- status_not: 제외할 상태. '미완료'·'완료되지 않은' → status_not=completed, status=null. 없으면 null.\n"
                "- department: 부서명(예: 영업1팀). 부분 문자열 허용. 없으면 null.\n"
                "- requester_name / assignee_name: 사람 이름. 없으면 null.\n"
                "- date_from/date_to: 등록일(created_at) 기간 YYYY-MM-DD. "
                "'지난달','이번주' 등은 오늘 기준 계산. 없으면 null.\n"
                "- hoped_date_from/hoped_date_to: 희망완료일 기간. 없으면 null.\n"
                "- processing_effort_min/max: 처리공수(일) 범위. '처리공수 2일'이면 min=max=2. 없으면 null.\n"
                "- keywords: 위 필드로 표현되지 않은 제목·상세내용용 자유 검색어만 남긴다.\n"
                "  중요: 필드 조건만 있는 질의이면 keywords는 반드시 빈 문자열 \"\" 로 둔다.\n"
                "  예) '우선순위 긴급인 데이터만 조회해줘' → priority=긴급, keywords=\"\"\n"
                "  예) 'ID 73' → sr_id=73, keywords=\"\"\n"
                "  예) '영업1팀 대시보드' → department=영업1팀, keywords=\"대시보드\"\n"
                "  예) '박개발이 담당한 주소 보정' → assignee_name=박개발, keywords=\"주소 보정\""
            ),
            messages=[{"role": "user", "content": query}],
            output_format=ParsedSearchQuery,
        )
        parsed = response.parsed_output.model_dump()
        parsed = _sanitize_parsed(parsed, query)
        # 규칙 파서로 빠뜨린 ID/우선순위 등 보강
        merged = _merge_filters(parsed, rule_result, query)
        # keywords가 비어 있고 구조 조건도 없으면 원문 사용
        if not merged.get("keywords") and not has_structured_filters(merged):
            merged["keywords"] = query
        return merged
    except Exception:
        return rule_result

"""설정값 표와 참조 표 읽기 (build-checklist M0).

`docs/assets/`의 CSV 8개를 읽어 검사한 뒤 한 객체로 돌려준다. 위치는 AX_ASSETS_DIR로 바꿀 수 있다.

    ref = load_refdata()
    ref.th.ratio(K.LINK_RATE)        # 0.7
    ref.actions_by_id["A01"].lever    # "L3"

원칙
- 기준값은 코드에 직접 쓰지 않고 설정값 표에서 읽는다. 코드가 쓰는 항목은 K에 모아 두고,
  표에 빠진 항목이 있으면 읽을 때 바로 오류를 낸다 (이름이 바뀌어 조용히 기본값으로 도는 일 방지).
- 표끼리 맞물리는 값(액션의 레버, 원인 코드 등)도 읽을 때 검사한다.
- 내용이 빈 표는 경고만 내고 통과시킨다. 내용은 Cowork에서 채워 넣는다.

CSV 칸 규칙
- 한 칸에 값이 여러 개면 ; , / | 중 하나로 나눈다.
- 예/아니오 칸은 예, 아니오, Y, N, O, X, true, false, 1, 0을 받는다.
- 인코딩은 UTF-8(BOM 포함)과 CP949를 받는다. 엑셀에서 저장해도 읽힌다.
"""

from __future__ import annotations

import csv
import io
import os
import re
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

DEFAULT_ASSETS_DIR = Path(__file__).resolve().parents[2] / "docs" / "assets"

_SPLIT = re.compile(r"\s*[;,/|]\s*")
_TRUE = {"예", "y", "yes", "o", "true", "1", "있음"}
_FALSE = {"아니오", "아니요", "n", "no", "x", "false", "0", "없음"}


def load_customer_types(path: Path | str | None = None) -> list[dict[str, Any]]:
    """고객 유형 설정(docs/assets/customer_types.csv, AX_CUSTOMER_TYPES로 바꿈). 줄마다 유형 이름, 종류(개인|거래처),
    다른 이름(유형 열 값을 읽을 때 찾는 낱말, ;로 나눔), '유형 열이 없을 때' 쓸 유형(예). 11/21 4부: 세 유형이 코드에
    고정돼 있던 것을 이 파일에서 바꾸게 함. 유형을 바꾸면 처방 목록(actions.csv), 가정값(assumptions.csv),
    원인 코드북(cause_codebook.csv)의 유형 칸도 같은 이름으로 맞춰야 처방이 나온다."""
    p = Path(path or os.getenv("AX_CUSTOMER_TYPES") or DEFAULT_ASSETS_DIR / "customer_types.csv")
    rows = []
    if p.exists():
        with p.open(encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                name = (r.get("고객 유형") or "").strip()
                if name:
                    rows.append({"name": name, "kind": (r.get("종류") or "거래처").strip(),
                                 "aliases": [a.strip().lower() for a in (r.get("다른 이름") or "").split(";") if a.strip()],
                                 "fallback": (r.get("유형 열이 없을 때") or "").strip() in _TRUE})
    if not rows:                         # 설정 파일이 없을 때(시험 등) 예전 세 유형
        rows = [{"name": "개인 고객", "kind": "개인", "aliases": ["개인"], "fallback": False},
                {"name": "기업과 제휴처", "kind": "거래처", "aliases": ["제휴", "기업"], "fallback": True},
                {"name": "키오스크와 사진관", "kind": "거래처", "aliases": ["키오스크", "사진관"], "fallback": False}]
    return rows


CUSTOMER_TYPE_ROWS = load_customer_types()
CUSTOMER_TYPES = tuple(r["name"] for r in CUSTOMER_TYPE_ROWS)
ACCOUNT_TYPES = tuple(r["name"] for r in CUSTOMER_TYPE_ROWS if r["kind"] != "개인")
PERSONAL = next((r["name"] for r in CUSTOMER_TYPE_ROWS if r["kind"] == "개인"), "개인 고객")
FALLBACK_TYPE = next((r["name"] for r in CUSTOMER_TYPE_ROWS if r["fallback"]),
                     ACCOUNT_TYPES[0] if ACCOUNT_TYPES else CUSTOMER_TYPES[0])   # 유형 열이 없을 때 모두 이 유형으로
ALL_ACCOUNTS = "거래처 전체"  # 거래처 종류 유형 전체 (레버 L6 등)


class RefDataError(ValueError):
    """참조 표에 오류가 있어 실행할 수 없음."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("참조 표 오류:\n- " + "\n- ".join(errors))


# --------------------------------------------------------------------------- 칸 값 변환


def split_multi(v: Any) -> list[str]:
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    s = str(v).strip()
    return [p for p in _SPLIT.split(s) if p] if s else []


def parse_bool(v: Any) -> bool | None:
    if v is None or isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s == "":
        return None
    if s in _TRUE:
        return True
    if s in _FALSE:
        return False
    raise ValueError(f"예/아니오 값이 아닙니다: {v!r}")


def parse_number(v: Any) -> float | None:
    """'70', '0.3', '1/3', '1,000' 같은 값을 숫자로. 빈 값은 None."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "")
    if s == "":
        return None
    if "/" in s:
        return float(Fraction(s))
    return float(s)


def _blank_to_none(v: Any) -> Any:
    return None if isinstance(v, str) and v.strip() == "" else v


# --------------------------------------------------------------------------- 행 형식


class _Row(BaseModel):
    """CSV 한 행. 필드 alias가 CSV의 한글 칸 이름이다."""

    model_config = ConfigDict(populate_by_name=True, str_strip_whitespace=True, extra="ignore")
    file: ClassVar[str] = ""
    id_field: ClassVar[str | None] = None
    multi_fields: ClassVar[tuple[str, ...]] = ()
    bool_fields: ClassVar[tuple[str, ...]] = ()
    number_fields: ClassVar[tuple[str, ...]] = ()

    @field_validator("*", mode="before")
    @classmethod
    def _convert(cls, v: Any, info) -> Any:
        name = info.field_name
        if name in cls.multi_fields:
            return split_multi(v)
        if name in cls.bool_fields:
            return parse_bool(v)
        if name in cls.number_fields:
            return parse_number(v)
        return _blank_to_none(v)

    optional_headers: ClassVar[tuple[str, ...]] = ()       # 없어도 되는 칸 (나중에 더한 칸)

    @classmethod
    def headers(cls) -> list[str]:
        return [f.alias or n for n, f in cls.model_fields.items() if (f.alias or n) not in cls.optional_headers]


class CauseCode(_Row):
    file: ClassVar[str] = "cause_codebook.csv"
    id_field: ClassVar[str] = "code_id"
    multi_fields: ClassVar[tuple[str, ...]] = ("segments", "levers", "question_ids")
    number_fields: ClassVar[tuple[str, ...]] = ("severity",)
    optional_headers: ClassVar[tuple[str, ...]] = ("짧은 이름",)   # 11/21에 더함. 없으면 화면은 '이름'을 씀
    SEVERITIES: ClassVar[set[float]] = {1, 2, 3}

    code_id: str = Field(alias="코드 ID")
    name: str | None = Field(None, alias="이름")
    short_name: str | None = Field(None, alias="짧은 이름")         # 화면용 짧은 이름 (사업 효과 화면 등, 11/21)
    option_text: str | None = Field(None, alias="선택지 문구")      # 원인 문항 선택지 문구 (회차가 바뀌어도 같은 문구). C16, C99는 비움
    definition: str | None = Field(None, alias="정의")
    examples: str | None = Field(None, alias="포함 예시")
    distinguish: str | None = Field(None, alias="헷갈리는 코드와 구분하는 기준")
    segments: list[str] = Field(default_factory=list, alias="해당 고객 유형")
    levers: list[str] = Field(default_factory=list, alias="연결 레버")
    question_ids: list[str] = Field(default_factory=list, alias="관련 문항 ID")
    source: str | None = Field(None, alias="출처")
    severity: float | None = Field(None, alias="심각도")          # 3 높음, 2 중간, 1 낮음 (M10 우선순위)
    severity_basis: str | None = Field(None, alias="심각도 근거")


class Action(_Row):
    file: ClassVar[str] = "actions.csv"
    id_field: ClassVar[str] = "action_id"
    multi_fields: ClassVar[tuple[str, ...]] = ("levers", "segments", "cause_codes", "filled_fields", "target_sectors",
                                               "target_industries", "target_occasions", "target_stages")
    bool_fields: ClassVar[tuple[str, ...]] = ("has_cost", "is_discount", "is_default_template")
    number_fields: ClassVar[tuple[str, ...]] = ("unit_cost", "default_due_days")
    optional_headers: ClassVar[tuple[str, ...]] = ("대상 섹터", "대상 세부 업종", "대상 사용 상황", "대상 구매 단계", "출처")
    # 영업은 영업 시간 한도, 발송은 개인 발송 한도를 쓴다. 본사는 한도 컷 대상이 아니다.
    CHANNELS: ClassVar[set[str]] = {"영업", "발송", "본사"}

    action_id: str = Field(alias="액션 ID")
    name: str | None = Field(None, alias="이름")
    levers: list[str] = Field(default_factory=list, alias="레버")
    segments: list[str] = Field(default_factory=list, alias="대상 고객 유형")
    cause_codes: list[str] = Field(default_factory=list, alias="적용 원인 코드")
    filled_fields: list[str] = Field(default_factory=list, alias="코드가 채울 수치 칸")
    has_cost: bool | None = Field(None, alias="비용 발생 여부")
    is_discount: bool | None = Field(None, alias="할인 여부")
    channel: str | None = Field(None, alias="실행 방식")
    is_default_template: bool | None = Field(None, alias="기본 템플릿 여부")
    unit_cost: float | None = Field(None, alias="단위 비용")          # 원
    owner: str | None = Field(None, alias="담당")
    default_due_days: float | None = Field(None, alias="기본 기한")  # 일
    kpi: str | None = Field(None, alias="성과 지표")
    # 24부: 섹터에 맞춘 액션(비어 있으면 모두에 적용, 예전 결과 그대로). 섹터 정보가 없는 대상에는 칸이 찬 액션을 쓰지 않는다
    target_sectors: list[str] = Field(default_factory=list, alias="대상 섹터")
    target_industries: list[str] = Field(default_factory=list, alias="대상 세부 업종")
    target_occasions: list[str] = Field(default_factory=list, alias="대상 사용 상황")
    target_stages: list[str] = Field(default_factory=list, alias="대상 구매 단계")
    source: str | None = Field(None, alias="출처")

    @property
    def lever(self) -> str | None:
        """액션마다 레버는 하나 (검사 통과 후에는 항상 값이 있음)."""
        return self.levers[0] if len(self.levers) == 1 else None


class Assumption(_Row):
    file: ClassVar[str] = "assumptions.csv"
    id_field: ClassVar[str] = "item"
    number_fields: ClassVar[tuple[str, ...]] = ("value", "low", "high")

    item: str = Field(alias="항목")
    value: float | None = Field(None, alias="값")
    unit: str | None = Field(None, alias="단위")
    source: str | None = Field(None, alias="출처")
    low: float | None = Field(None, alias="하한")
    high: float | None = Field(None, alias="상한")
    target: str | None = Field(None, alias="적용 대상")


class BannedExpression(_Row):
    file: ClassVar[str] = "banned_expressions.csv"
    id_field: ClassVar[str] = None
    multi_fields: ClassVar[tuple[str, ...]] = ("applies_to",)
    KINDS: ClassVar[set[str]] = {"할인 약속", "과장", "유도", "개인정보 요구"}
    TARGETS: ClassVar[set[str]] = {"인터뷰어", "안내문", "전체 출력"}
    MATCHES: ClassVar[set[str]] = {"정확 일치", "정규식"}
    optional_headers: ClassVar[tuple[str, ...]] = ("피할 말 예시",)

    expression: str = Field(alias="표현")
    kind: str | None = Field(None, alias="유형")
    applies_to: list[str] = Field(default_factory=list, alias="적용 대상")
    match: str | None = Field(None, alias="검사 방식")
    alternative: str | None = Field(None, alias="대신 쓸 안내")
    example: str | None = Field(None, alias="피할 말 예시")      # 21부: 방문 브리핑 '피할 말' 칸(사람이 읽는 예시, 없어도 됨)

    @property
    def is_regex(self) -> bool:
        return self.match == "정규식"


class NoticeTemplate(_Row):
    file: ClassVar[str] = "notice_templates.csv"
    id_field: ClassVar[str] = "template_id"
    multi_fields: ClassVar[tuple[str, ...]] = ("variables",)

    template_id: str = Field(alias="템플릿 ID")
    action_id: str | None = Field(None, alias="액션 ID")
    channel: str | None = Field(None, alias="채널")
    title: str | None = Field(None, alias="제목")
    body: str | None = Field(None, alias="본문")
    variables: list[str] = Field(default_factory=list, alias="변수 목록")


class ShortSurveyQuestion(_Row):
    file: ClassVar[str] = "dormant_survey.csv"
    id_field: ClassVar[str] = "qid"
    multi_fields: ClassVar[tuple[str, ...]] = ("options", "cause_codes")
    number_fields: ClassVar[tuple[str, ...]] = ("est_seconds",)
    PURPOSES: ClassVar[set[str]] = {"휴면 확인", "세그먼트 확인"}
    QTYPES: ClassVar[set[str]] = {"객관식", "모두 고르기", "척도", "짧은 주관식"}

    qid: str = Field(alias="문항 ID")
    purpose: str | None = Field(None, alias="용도")
    text: str | None = Field(None, alias="문항")
    qtype: str | None = Field(None, alias="응답 유형")
    options: list[str] = Field(default_factory=list, alias="선택지")
    cause_codes: list[str] = Field(default_factory=list, alias="연결 원인 코드")
    # 선택지마다 연결 원인 코드. 선택지 순서대로 ';'로 나누고 한 선택지에 둘 이상이면 '+'. 빈 칸은 코드 없음(기타 등)
    option_codes: str | None = Field(None, alias="선택지 원인 코드")
    est_seconds: float | None = Field(None, alias="예상 응답 시간(초)")

    def option_code_lists(self) -> list[list[str]]:
        if not self.option_codes:
            return [[] for _ in self.options]
        parts = [p.strip() for p in self.option_codes.split(";")]
        parts += [""] * (len(self.options) - len(parts))
        return [[c.strip() for c in p.split("+") if c.strip()] for p in parts[:len(self.options)]]


class Lever(_Row):
    file: ClassVar[str] = "levers.csv"
    id_field: ClassVar[str] = "lever_id"

    lever_id: str = Field(alias="레버 ID")
    name: str | None = Field(None, alias="이름")
    segment: str | None = Field(None, alias="고객 유형")
    metric: str | None = Field(None, alias="측정 지표")


class Threshold(_Row):
    file: ClassVar[str] = "thresholds.csv"
    id_field: ClassVar[str] = "item"

    item: str = Field(alias="항목")
    value: str | None = Field(None, alias="값")
    unit: str | None = Field(None, alias="단위")
    basis: str | None = Field(None, alias="근거")
    adjust: str | None = Field(None, alias="조정 조건")


# 문체 기준 (M10). 결과물 유형 → 검사 패턴의 적용 대상
STYLE_CATEGORY = {"개인 고객 설문": "설문", "거래처 설문": "설문", "인터뷰 질문": "설문", "처방 카드": "보고서",
                  "진단 요약": "보고서", "영업 메모": "보고서", "안내문": "안내문", "화면 문구": "화면"}


class StyleExample(_Row):
    file: ClassVar[str] = "style_examples.csv"
    id_field: ClassVar[str] = "example_id"

    example_id: str = Field(alias="예시 ID")
    kind: str | None = Field(None, alias="결과물 유형")
    bad: str | None = Field(None, alias="나쁜 예")
    good: str | None = Field(None, alias="좋은 예")
    why: str | None = Field(None, alias="고친 이유")


class StylePattern(_Row):
    file: ClassVar[str] = "ai_style_patterns.csv"
    id_field: ClassVar[str] = None
    multi_fields: ClassVar[tuple[str, ...]] = ("targets",)
    TARGETS: ClassVar[set[str]] = {"전체", "설문", "보고서", "안내문", "화면"}
    SEVERITIES: ClassVar[set[str]] = {"다시 쓰기", "경고"}
    MATCHES: ClassVar[set[str]] = {"정확 일치", "정규식"}

    pattern: str = Field(alias="패턴")
    kind: str | None = Field(None, alias="종류")
    match: str | None = Field(None, alias="검사 방식")
    targets: list[str] = Field(default_factory=list, alias="적용 대상")
    severity: str | None = Field(None, alias="심각도")
    advice: str | None = Field(None, alias="대신 쓸 방향")

    @property
    def is_regex(self) -> bool:
        return self.match == "정규식"


ROW_TYPES: tuple[type[_Row], ...] = (
    CauseCode, Action, Assumption, BannedExpression, NoticeTemplate, ShortSurveyQuestion, Lever, Threshold,
    StyleExample, StylePattern,
)


# --------------------------------------------------------------------------- 설정값 표


class K:
    """코드가 읽는 설정값 표 항목 이름. 표에 하나라도 없으면 읽을 때 오류."""

    WATCH_TOP = "사각지대 주의 경계"
    BLIND_TOP = "사각지대 경계"
    CUT_TOP = "끊김 경계"
    PERCENTILE_MIN_GROUP = "사각지대 백분위 합산 기준"
    CUT_CONSECUTIVE = "끊김 연속 무응답"
    METRIC_DROP = "매출 지표 하락 기준"
    DISCOUNT_MAX_SHARE = "할인 액션 비율 상한"
    DISCOUNT_ONLY = "할인 단독 처방"
    MIN_EFFECT = "최소 효과"
    EFFECT_CONFIDENCE = "효과 판정 신뢰수준"
    SUCCESS_PRIOR = "성공 가능성 사전값"
    SUCCESS_SHRINK = "성공 가능성 축소 강도"
    SUCCESS_LOW_N = "성공 가능성 낮은 확신 기준"
    SEC_CHOICE = "객관식 응답 시간"
    SEC_SCALE = "척도 응답 시간"
    SEC_SHORT_TEXT = "짧은 주관식 응답 시간"
    SEC_MULTI = "모두 고르기 응답 시간"
    SURVEY_MAX_MIN_TEXT = "문자 설문 응답 시간 상한"
    SURVEY_MAX_MIN_FIELD = "현장 설문 응답 시간 상한"
    HYP_QUESTIONS_MAX_TEXT = "문자 설문 가설 문항 상한"
    HYP_QUESTIONS_MAX_FIELD = "현장 설문 가설 문항 상한"
    STRAIGHT_MIN = "같은 답 반복 최소 문항 수"
    SPEED_RATIO = "너무 빠른 응답 비율"
    DORMANT_DAYS = "휴면 기준 기간"
    LINK_RATE = "연결률 기준"
    DEEP_CAP = "심층 조사 상한"
    DEEP_CAP_RATIO = "심층 조사 상한 비율"
    DEEP_CAP_MIN_ACCOUNTS = "심층 조사 상한 적용 기준"
    CANDIDATE_MULTIPLE = "후보 배수"
    RANDOM_SHARE = "무작위 후보 비율"
    CONFIRM_QUOTES = "처방 확정 원문 수"
    CONFIRM_SOURCES = "처방 확정 출처 수"
    CONFIRM_ACCURACY = "처방 확정 정확도 기준"
    MAX_REVISIONS = "검토 후 최대 수정 횟수"
    HYPOTHESES_MIN = "새 문항 가설 수 하한"
    HYPOTHESES_MAX = "새 문항 가설 수 상한"
    HIT_TOP_N = "적중 판정 순위"
    HOLDOUT_SHARE = "단일 회차 평가용 사례 비율"
    HUMAN_LABELS = "사람 라벨 건수"
    CONFIDENCE_HIGH = "확신 높음 기준"
    CONFIDENCE_LOW = "확신 낮음 기준"
    NEAR_THRESHOLD = "판정 경계 근처 폭"
    CONTROL_SHARE = "대조군 비율"
    CONTROL_MIN = "대조군 최소 대상 수"
    INTERVIEW_MAX_Q = "인터뷰 질문 수 상한"
    RAMP_MONTHS = "처방 효과가 다 들어오는 개월 수"
    TREND_MONTHS = "조치하지 않으면 추세 개월 수"
    OUTLOOK_MONTHS = "사업 효과 전망 개월 수"
    DAMPING = "조치하지 않으면 감쇠 계수"
    DAMPING_DEFAULT = "조치하지 않으면 감쇠 계수 기본값"
    CONTROL_JUDGE_MIN = "대조군 효과 판단 최소 인원"
    CARD_TIME_CAP = "승인 카드 시간 상한"
    GAUGE_MAX = "홈 목표 달성률 게이지 상한"
    GAUGE_LOW = "홈 목표 달성률 나쁨 경계"
    GAUGE_HIGH = "홈 목표 달성률 좋음 경계"
    RISK_MIN_ACCOUNTS = "위험 점수 학습 최소 거래처"      # 11/21 6부
    RISK_MIN_POSITIVES = "위험 점수 학습 최소 하락 사례"
    RISK_L2 = "위험 점수 규제 강도"
    RISK_USE = "새 위험 점수 쓰기"
    BT_EVAL_MONTHS = "백테스트 평가 기간"
    BT_MIN_ORDERS = "백테스트 최소 주문 수"
    BT_BOOTSTRAP = "백테스트 부트스트랩 반복"
    DOC_MIN_CHARS = "문서 쪽당 최소 글자 수"            # 11/21 다
    CASE_MIN_GROUP = "사례 묶음 최소 거래처"            # 11/22 밤 8부
    CASE_MAX_GROUPS = "사례 조사 묶음 상한"
    CASE_GROUP_DROP = "사례 조사 묶음 하락 기준"
    CASE_MAX_QUERIES = "사례 검색어 수"
    CASE_OLD_YEARS = "오래된 사례 기준 연수"
    CASE_STALE_DAYS = "시장 사례 다시 찾기 일수"         # 9부 사례 갱신
    CASE_MAX_SEARCH_CALLS = "사례 조사 검색 호출 상한"    # 17부 후속
    DUP_TABLE_OVERLAP = "같은 내용 표 행 겹침 기준"       # 규모 시험
    DUP_DOC_SIMILARITY = "같은 내용 문서 글 겹침 기준"
    CASE_COST_CAP = "사례 조사 원인당 비용 상한"
    RECOVERY_QUARTERS = "회복 확인 분기 수"
    RECOVERY_RATIO = "회복 기준 비율"
    CHANGE_RECOVER_GAP = "회복 중 개선 폭"            # 11/22 밤 9부
    CHANGE_RANK_JUMP = "순위 크게 바뀜 기준"

    NON_NUMERIC: ClassVar[set[str]] = {DISCOUNT_ONLY, DAMPING, RISK_USE}
    RISK_MODES: ClassVar[tuple[str, ...]] = ("0", "1", "자동")   # 새 위험 점수 쓰기 (11/21 가: 자동 추가)

    @classmethod
    def all(cls) -> list[str]:
        return [v for k, v in vars(cls).items() if k.isupper() and isinstance(v, str)]


class A:
    """코드가 읽는 가정값 표 항목 이름. 비어 있으면 경고만 낸다 (값은 Cowork나 당일 데이터로 채움)."""

    PRINT_MARGIN = "출력 1매당 마진"
    FILM_MARGIN = "필름 1팩 마진"
    PHOTO_MARGIN = "인화 1건 마진"
    SALES_VISITS_PER_MONTH = "영업 담당 1인 월 방문 가능 횟수"
    SALES_HEADCOUNT = "영업 담당 인원"
    RX_VISIT_SHARE = "처방에 쓸 수 있는 방문 비율"
    MONTHLY_SEND_LIMIT = "월 개인 발송 한도"
    RECOVERY_RATE = "매출 회복률"
    FILM_PRICE = "필름 1팩 판매 단가"
    PHOTO_PRICE = "인화 1건 판매 단가"
    PRINT_PRICE = "출력 1매당 판매 단가"
    FX_KRW = "원 달러 환율"

    @classmethod
    def all(cls) -> list[str]:
        return [v for k, v in vars(cls).items() if k.isupper() and isinstance(v, str)]


class Thresholds:
    def __init__(self, rows: list[Threshold]):
        self._rows = {r.item: r for r in rows}

    def __contains__(self, item: str) -> bool:
        return item in self._rows

    def row(self, item: str) -> Threshold:
        try:
            return self._rows[item]
        except KeyError:
            raise KeyError(f"설정값 표에 '{item}' 항목이 없습니다") from None

    def text(self, item: str) -> str:
        return self.row(item).value or ""

    def num(self, item: str) -> float:
        """표에 적힌 숫자 그대로 (70%면 70)."""
        v = parse_number(self.row(item).value)
        if v is None:
            raise ValueError(f"설정값 표 '{item}'의 값이 비어 있습니다")
        return v

    def int(self, item: str) -> int:
        return int(round(self.num(item)))

    def ratio(self, item: str) -> float:
        """비율로 (단위에 %가 있으면 100으로 나눔). 70% 는 0.7, 1/3 은 0.333…"""
        v = self.num(item)
        return v / 100 if "%" in (self.row(item).unit or "") else v

    def risk_mode(self) -> str:
        """'새 위험 점수 쓰기': 0(규칙 점수), 1(학습 조건이 되면 새 위험 점수), 자동(학습 조건이 되면 학습 기간 안 비교로 고른 후보).
        표에 없거나 알 수 없는 값이면 자동."""
        v = (self.text(K.RISK_USE) if K.RISK_USE in self else "").strip()
        v = {"auto": "자동", "1.0": "1", "0.0": "0"}.get(v.lower(), v)
        return v if v in K.RISK_MODES else "자동"

    def is_forbidden(self, item: str) -> bool:
        return self.text(item).strip() in {"금지", "불가"}


# --------------------------------------------------------------------------- 읽기와 검사


@dataclass
class RefData:
    assets_dir: Path
    cause_codes: list[CauseCode]
    actions: list[Action]
    assumptions: list[Assumption]
    banned: list[BannedExpression]
    notices: list[NoticeTemplate]
    short_survey: list[ShortSurveyQuestion]
    levers: list[Lever]
    th: Thresholds
    warnings: list[str] = field(default_factory=list)
    style_examples: list[StyleExample] = field(default_factory=list)
    style_patterns: list[StylePattern] = field(default_factory=list)
    # 24부: 대상 섹터·세부 업종·사용 상황·구매 단계 칸이 찬 액션. actions(목록을 도는 곳: 지식 추출·오케스트레이터 프롬프트,
    # 규칙·무작위 비교 후보)에는 넣지 않아 섹터를 켜지 않은 실행의 프롬프트·캐시 키·무작위 선택이 예전과 같다.
    # 섹터를 켠 실행의 후보 고르기(prescribe.candidates)와 개인 묶음 추천만 all_actions로 본다. ID로 찾을 때는 모두 보인다.
    sector_actions: list[Action] = field(default_factory=list)

    @property
    def all_actions(self) -> list[Action]:
        return self.actions + self.sector_actions

    @property
    def cause_codes_by_id(self) -> dict[str, CauseCode]:
        return {c.code_id: c for c in self.cause_codes}

    @property
    def actions_by_id(self) -> dict[str, Action]:
        return {a.action_id: a for a in self.all_actions}

    @property
    def levers_by_id(self) -> dict[str, Lever]:
        return {lv.lever_id: lv for lv in self.levers}

    @property
    def assumptions_by_item(self) -> dict[str, Assumption]:
        return {a.item: a for a in self.assumptions}


def read_csv_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp949"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise RefDataError([f"{path.name}: UTF-8도 CP949도 아닌 인코딩입니다"])


def read_table(path: Path, row_type: type[_Row]) -> tuple[list[Any], list[str], list[str]]:
    """(행 목록, 오류, 경고)."""
    errors: list[str] = []
    warnings: list[str] = []
    if not path.exists():
        return [], [f"{path.name}: 파일이 없습니다"], []
    reader = csv.DictReader(io.StringIO(read_csv_text(path)))
    header = [h.strip() for h in (reader.fieldnames or [])]
    missing = [h for h in row_type.headers() if h not in header]
    if missing:
        errors.append(f"{path.name}: 칸이 없습니다 {missing}")
        return [], errors, warnings
    rows = []
    for i, raw_row in enumerate(reader, start=2):  # 1행은 칸 이름
        cleaned = {(k or "").strip(): v for k, v in raw_row.items()}
        if not any((v or "").strip() for v in cleaned.values() if isinstance(v, str)):
            continue  # 빈 줄
        try:
            rows.append(row_type.model_validate(cleaned))
        except ValidationError as e:
            msgs = "; ".join(f"{'.'.join(map(str, er['loc']))}: {er['msg']}" for er in e.errors())
            errors.append(f"{path.name} {i}행: {msgs}")
    if not rows:
        warnings.append(f"{path.name}: 내용이 비어 있습니다")
    if row_type.id_field:
        seen: set[str] = set()
        for r in rows:
            key = getattr(r, row_type.id_field)
            if key in seen:
                errors.append(f"{path.name}: ID가 중복됩니다 '{key}'")
            seen.add(key)
    return rows, errors, warnings


def validate(ref: RefData) -> list[str]:
    """표끼리 맞물리는 값 검사. 오류 목록을 돌려준다."""
    errors: list[str] = []
    lever_ids = set(ref.levers_by_id)
    code_ids = set(ref.cause_codes_by_id)
    action_ids = set(ref.actions_by_id)

    # 설정값 표: 코드가 쓰는 항목이 모두 있고 숫자로 읽혀야 함
    for item in K.all():
        if item not in ref.th:
            errors.append(f"thresholds.csv: '{item}' 항목이 없습니다")
            continue
        if item in K.NON_NUMERIC:
            continue
        try:
            ref.th.num(item)
        except (ValueError, ZeroDivisionError) as e:
            errors.append(f"thresholds.csv: '{item}' 값을 숫자로 읽을 수 없습니다 ({e})")

    def check_types(file: str, owner: str, values: list[str], allow_all_accounts: bool = False) -> None:
        allowed = set(CUSTOMER_TYPES) | ({ALL_ACCOUNTS} if allow_all_accounts else set())
        for v in values:
            if v not in allowed:
                errors.append(f"{file}: {owner}의 고객 유형 '{v}'는 {sorted(allowed)} 중 하나여야 합니다")

    for a in ref.all_actions:
        check_types("actions.csv", a.action_id, a.segments, allow_all_accounts=True)
        if a.channel and a.channel not in Action.CHANNELS:
            errors.append(f"actions.csv: {a.action_id}의 실행 방식 '{a.channel}'는 {sorted(Action.CHANNELS)} 중 하나여야 합니다")
        if len(a.levers) != 1:
            errors.append(f"actions.csv: {a.action_id}의 레버는 하나여야 합니다 (현재 {a.levers or '없음'})")
        elif a.levers[0] not in lever_ids:
            errors.append(f"actions.csv: {a.action_id}의 레버 '{a.levers[0]}'가 levers.csv에 없습니다")
        for c in a.cause_codes:
            if code_ids and c not in code_ids:
                errors.append(f"actions.csv: {a.action_id}의 원인 코드 '{c}'가 코드북에 없습니다")
        if a.has_cost is None:
            ref.warnings.append(f"actions.csv: {a.action_id}의 비용 발생 여부가 비어 있습니다")
        if a.is_discount is None:
            ref.warnings.append(f"actions.csv: {a.action_id}의 할인 여부가 비어 있습니다")

    for lv_row in ref.levers:
        if lv_row.segment:
            check_types("levers.csv", lv_row.lever_id, [lv_row.segment], allow_all_accounts=True)

    for c in ref.cause_codes:
        check_types("cause_codebook.csv", c.code_id, c.segments, allow_all_accounts=True)
        for lv in c.levers:
            if lv not in lever_ids:
                errors.append(f"cause_codebook.csv: {c.code_id}의 연결 레버 '{lv}'가 levers.csv에 없습니다")

    for n in ref.notices:
        if n.action_id and n.action_id not in action_ids:
            errors.append(f"notice_templates.csv: {n.template_id}의 액션 '{n.action_id}'가 actions.csv에 없습니다")

    for q in ref.short_survey:
        if q.purpose and q.purpose not in ShortSurveyQuestion.PURPOSES:
            errors.append(f"dormant_survey.csv: {q.qid}의 용도 '{q.purpose}'는 {sorted(ShortSurveyQuestion.PURPOSES)} 중 하나여야 합니다")
        if q.qtype and q.qtype not in ShortSurveyQuestion.QTYPES:
            errors.append(f"dormant_survey.csv: {q.qid}의 응답 유형 '{q.qtype}'는 {sorted(ShortSurveyQuestion.QTYPES)} 중 하나여야 합니다")
        for c in q.cause_codes:
            if code_ids and c not in code_ids:
                errors.append(f"dormant_survey.csv: {q.qid}의 원인 코드 '{c}'가 코드북에 없습니다")
        if q.option_codes and len(q.option_codes.split(";")) != len(q.options):
            errors.append(f"dormant_survey.csv: {q.qid}의 선택지 원인 코드 수가 선택지 수({len(q.options)})와 다릅니다")
        for c in {c for cs in q.option_code_lists() for c in cs}:
            if code_ids and c not in code_ids:
                errors.append(f"dormant_survey.csv: {q.qid}의 선택지 원인 코드 '{c}'가 코드북에 없습니다")

    for b in ref.banned:
        if b.kind and b.kind not in BannedExpression.KINDS:
            errors.append(f"banned_expressions.csv: '{b.expression}'의 유형 '{b.kind}'는 {sorted(BannedExpression.KINDS)} 중 하나여야 합니다")
        for t in b.applies_to:
            if t not in BannedExpression.TARGETS:
                errors.append(f"banned_expressions.csv: '{b.expression}'의 적용 대상 '{t}'는 {sorted(BannedExpression.TARGETS)} 중 하나여야 합니다")
        if b.match and b.match not in BannedExpression.MATCHES:
            errors.append(f"banned_expressions.csv: '{b.expression}'의 검사 방식 '{b.match}'는 {sorted(BannedExpression.MATCHES)} 중 하나여야 합니다")
        if b.is_regex:
            try:
                re.compile(b.expression)
            except re.error as e:
                errors.append(f"banned_expressions.csv: 정규식 '{b.expression}'이 잘못되었습니다 ({e})")

    for item in A.all():
        row = ref.assumptions_by_item.get(item)
        if row is None:
            ref.warnings.append(f"assumptions.csv: '{item}' 항목이 없습니다")
        elif row.value is None:
            ref.warnings.append(f"assumptions.csv: '{item}' 값이 비어 있습니다")

    for c in ref.cause_codes:
        if c.severity is None:
            ref.warnings.append(f"cause_codebook.csv: {c.code_id}의 심각도가 비어 있습니다 (우선순위 심각도×규모에서 1로 봄)")
        elif c.severity not in CauseCode.SEVERITIES:
            errors.append(f"cause_codebook.csv: {c.code_id}의 심각도 '{c.severity:g}'는 1, 2, 3 중 하나여야 합니다")
    for x in ref.style_examples:
        if x.kind not in STYLE_CATEGORY:
            errors.append(f"style_examples.csv: {x.example_id}의 결과물 유형 '{x.kind}'는 {sorted(STYLE_CATEGORY)} 중 하나여야 합니다")
    for sp in ref.style_patterns:
        for t in sp.targets or ["(비어 있음)"]:
            if t not in StylePattern.TARGETS:
                errors.append(f"ai_style_patterns.csv: '{sp.pattern}'의 적용 대상 '{t}'는 {sorted(StylePattern.TARGETS)} 중 하나여야 합니다")
        if sp.severity not in StylePattern.SEVERITIES:
            errors.append(f"ai_style_patterns.csv: '{sp.pattern}'의 심각도 '{sp.severity}'는 {sorted(StylePattern.SEVERITIES)} 중 하나여야 합니다")
        if sp.match not in StylePattern.MATCHES:
            errors.append(f"ai_style_patterns.csv: '{sp.pattern}'의 검사 방식 '{sp.match}'는 {sorted(StylePattern.MATCHES)} 중 하나여야 합니다")
        if sp.is_regex:
            try:
                re.compile(sp.pattern)
            except re.error as e:
                errors.append(f"ai_style_patterns.csv: 정규식 '{sp.pattern}'이 잘못되었습니다 ({e})")
    if not errors and ref.style_patterns:
        from axagent.boundary.style import check_text

        for x in ref.style_examples:
            r = check_text(x.good or "", x.kind, ref.style_patterns)
            if r.rewrite:
                errors.append(f"style_examples.csv: {x.example_id}의 좋은 예가 문체 검사에 걸립니다 ({r.summary()})")

    for a in ref.assumptions:
        if a.low is not None and a.high is not None and a.low > a.high:
            errors.append(f"assumptions.csv: '{a.item}'의 하한이 상한보다 큽니다")
        if a.value is not None and a.low is not None and a.high is not None and not (a.low <= a.value <= a.high):
            errors.append(f"assumptions.csv: '{a.item}'의 값이 하한과 상한 사이에 있지 않습니다")
    return errors


def _sector_targeted(a: Action) -> bool:
    return bool(a.target_sectors or a.target_industries or a.target_occasions or a.target_stages)


def load_refdata(assets_dir: Path | str | None = None) -> RefData:
    """참조 표를 모두 읽고 검사한다. 오류가 하나라도 있으면 RefDataError."""
    d = Path(assets_dir or os.getenv("AX_ASSETS_DIR") or DEFAULT_ASSETS_DIR)
    errors: list[str] = []
    warnings: list[str] = []
    tables: dict[type[_Row], list[Any]] = {}
    for row_type in ROW_TYPES:
        rows, errs, warns = read_table(d / row_type.file, row_type)
        tables[row_type] = rows
        errors += errs
        warnings += warns
    ref = RefData(
        assets_dir=d,
        cause_codes=tables[CauseCode],
        actions=[a for a in tables[Action] if not _sector_targeted(a)],
        assumptions=tables[Assumption],
        banned=tables[BannedExpression],
        notices=tables[NoticeTemplate],
        short_survey=tables[ShortSurveyQuestion],
        levers=tables[Lever],
        th=Thresholds(tables[Threshold]),
        warnings=warnings,
        style_examples=tables[StyleExample],
        style_patterns=tables[StylePattern],
        sector_actions=[a for a in tables[Action] if _sector_targeted(a)],
    )
    errors += validate(ref)
    if errors:
        raise RefDataError(errors)
    return ref

"""출력 형식(Pydantic).

두 종류로 나눈다.
- LLM이 채우는 형식 (…Draft, Review, Reply 등): OpenAI/Claude 구조화 출력에 바로 넣는다.
  두 공급자 모두에서 통하도록 dict 자유 필드, 숫자 범위 제약, 기본값을 쓰지 않는다.
- 코드가 완성하는 형식 (PrescriptionCard, DiagnosisRow 등): LLM 초안에 코드가 계산한 숫자와
  검증 결과를 붙인 최종본. "숫자는 코드가 계산" 원칙을 형식에서부터 강제한다.
"""

from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field

# --------------------------------------------------------------------------- 공통 분류


class Segment(str, Enum):
    """고객 유형. 값은 영문 코드, 표와 화면에는 label(문서와 assets에 쓰는 한글 이름)을 쓴다."""

    INDIVIDUAL = "individual"          # 개인 고객
    PARTNER = "partner"                # 기업과 제휴처
    KIOSK_STUDIO = "kiosk_studio"      # 키오스크와 사진관

    @property
    def label(self) -> str:
        return SEGMENT_LABELS[self]

    @classmethod
    def from_label(cls, label: str) -> "Segment":
        for seg, name in SEGMENT_LABELS.items():
            if name == label.strip():
                return seg
        raise ValueError(f"알 수 없는 고객 유형: {label!r} ({list(SEGMENT_LABELS.values())} 중 하나)")


SEGMENT_LABELS = {
    Segment.INDIVIDUAL: "개인 고객",
    Segment.PARTNER: "기업과 제휴처",
    Segment.KIOSK_STUDIO: "키오스크와 사진관",
}


class Channel(str, Enum):
    LINK = "link"
    QR_FILM_BOX = "qr_film_box"
    QR_KIOSK = "qr_kiosk"
    SALES_MEMO = "sales_memo"
    INTERVIEW = "interview"            # 대화형 설문
    OTHER = "other"


class StorageType(str, Enum):
    """개인 고객의 사진 보관 유형."""

    DIARY = "diary"
    ALBUM = "album"
    WALL = "wall"
    NONE = "none"
    UNKNOWN = "unknown"


class BlindSpotReason(str, Enum):
    """관리 사각지대 신호 네 가지 (3단계 3번)."""

    LATE_RESPONSE = "late_response"            # 응답 지연
    PERFUNCTORY = "perfunctory"                # 형식적 응답 (같은 답 반복, 너무 빠름, 회차마다 같은 응답)
    MISMATCH = "mismatch"                      # 내용 어긋남 (설문 만족인데 영업 메모, 자유응답, 매출 지표가 반대)
    STRUCTURAL_GAP = "structural_gap"          # 구조적 공백 (무응답, 인터뷰 무응답, 응답 기록 없음)

    @property
    def label(self) -> str:
        return {"late_response": "응답 지연", "perfunctory": "형식적 응답", "mismatch": "내용 어긋남",
                "structural_gap": "구조적 공백"}[self.value]


class BlindSpotStage(str, Enum):
    """사각지대 세 단계 판정. 기준은 설정값 표 (상위 20% 주의, 10% 사각지대, 5% 또는 두 회차 연속 무응답이면 끊김)."""

    NORMAL = "정상"
    WATCH = "주의"
    BLIND = "사각지대"
    CUT = "끊김"


class CauseCode(BaseModel):
    """원인 코드 사전의 한 항목. 당일 과제에 맞춰 사전 파일만 바꿔 끼운다."""

    code: str = Field(description="예: C01")
    name: str
    description: str
    segments: list[Segment]


class Evidence(BaseModel):
    """주장마다 붙는 근거. 검증기가 실제 데이터와 대조한다."""

    response_ids: list[str] = Field(description="근거가 된 설문 응답 ID 목록 (데이터에 실제로 있어야 함)")
    metric_refs: list[str] = Field(description="근거가 된 지표 키 목록 (예: 'nps_delta', 'reorder_rate')")
    quote: str = Field(description="응답에서 인용한 짧은 문장. 없으면 빈 문자열")


# --------------------------------------------------------------------------- 1단계: 설문 생성과 검수


QuestionType = Literal["likert5", "single_choice", "multi_choice", "open", "number"]
QuestionSource = Literal["core_fixed", "predictive", "new"]


class SurveyQuestion(BaseModel):
    qid: str
    text: str
    qtype: QuestionType
    options: list[str] = Field(description="선택형 보기. 척도/주관식이면 빈 목록")
    source: QuestionSource = Field(description="core_fixed=고정 핵심 지표, predictive=매출 예측력 높았던 문항, new=새 문항")
    target_segments: list[Segment]
    rationale: str = Field(description="이 문항을 넣은 이유")


class SurveyDraft(BaseModel):
    round_id: str
    title: str
    questions: list[SurveyQuestion]


class QuestionIssue(BaseModel):
    qid: str
    kind: Literal["double_barreled", "leading", "scale_mismatch", "duplicate", "other"]
    message: str
    suggested_text: str


class SurveyReview(BaseModel):
    passed: bool
    issues: list[QuestionIssue]


# --------------------------------------------------------------------------- 2단계: 진단


class DiagnosisDraft(BaseModel):
    """LLM이 고객 한 명(또는 거래처 하나)의 응답을 읽고 원인 코드를 고른 초안."""

    customer_id: str
    cause_codes: list[str] = Field(description="원인 코드 사전에 있는 코드만")
    summary: str
    evidence: Evidence


class DiagnosisDraftList(BaseModel):
    items: list[DiagnosisDraft]


class DiagnosisRow(BaseModel):
    """진단표의 한 줄 (코드가 완성)."""

    customer_id: str
    segment: Segment
    storage_type: StorageType | None = None
    dormant: bool | None = None
    blind_spot_score: float = 0.0
    blind_spot_stage: BlindSpotStage = BlindSpotStage.NORMAL
    blind_spot_reasons: list[BlindSpotReason] = []
    consistent_high: bool = False      # 높은 점수 일관 응답. 형식적 응답과 따로 구분한다
    cause_codes: list[str] = []
    summary: str = ""
    evidence: Evidence | None = None
    metrics: dict[str, float] = {}


class DiagnosisTable(BaseModel):
    round_id: str
    rows: list[DiagnosisRow]


# --------------------------------------------------------------------------- 3단계: 처방


class PrescriptionDraft(BaseModel):
    """LLM 처방 초안. 숫자(이익, 가능성, 비용)는 넣지 않는다."""

    target: str = Field(description="customer_id 또는 'segment:<세그먼트>'")
    cause_codes: list[str]
    action_id: str = Field(description="액션 카탈로그에 있는 ID만")
    title: str
    rationale: str
    evidence: Evidence


class PrescriptionDraftList(BaseModel):
    items: list[PrescriptionDraft]


class PrescriptionCard(BaseModel):
    """처방 카드 (코드가 완성). 우선순위 = 이익 × 가능성 ÷ 비용."""

    card_id: str
    draft: PrescriptionDraft
    expected_gain: float = Field(ge=0, description="성공 시 이익 (원)")
    success_prob: float = Field(ge=0, le=1)
    cost: float = Field(gt=0, description="실행 비용 (원)")
    priority_score: float
    selected: bool = False
    validation_errors: list[str] = []


class ReviewIssue(BaseModel):
    card_id: str
    kind: Literal["weak_evidence", "logic_gap", "wrong_cause", "not_actionable", "risk", "other"]
    message: str


class ReviewVerdict(BaseModel):
    """검토 에이전트의 판정. approved=False면 처방 단계로 돌아간다."""

    approved: bool
    issues: list[ReviewIssue]
    feedback_for_revision: str = Field(description="반려 시 처방 에이전트에게 줄 수정 지시. 승인이면 빈 문자열")


# --------------------------------------------------------------------------- 인터뷰 (대화형 설문)


class InterviewReply(BaseModel):
    """인터뷰어 에이전트의 한 턴."""

    message: str = Field(description="고객에게 보낼 다음 질문 또는 마무리 인사")
    probing_target: str = Field(description="이번 질문으로 확인하려는 것 (예: '재구매 중단 이유')")
    signals: list[str] = Field(description="지금까지 대화에서 확인된 신호 (예: '필름 가격 부담')")
    end_interview: bool


class InterviewTurn(BaseModel):
    role: Literal["interviewer", "customer"]
    text: str
    flagged: list[str] = []  # 금지 표현, 유도 질문 검사 결과


# --------------------------------------------------------------------------- 액션플랜


class ActionPlanItem(BaseModel):
    card_ids: list[str]
    action: str
    owner: str = Field(description="담당 부서 또는 역할")
    due_date: date
    kpi: str
    target_value: str


class ActionPlanDraft(BaseModel):
    items: list[ActionPlanItem]
    notes: str


class ActionPlan(BaseModel):
    round_id: str
    items: list[ActionPlanItem]
    notes: str = ""
    approved_by: str | None = None

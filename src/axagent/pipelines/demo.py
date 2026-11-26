"""골격 확인용 파이프라인. 단계 구성은 예선 기획안을 따르고, 각 handler는 자리표시 구현이다.

11/17 이후 데이터 받기·분석·에이전트 모듈이 생기면 handler만 갈아 끼운다.
흐름: ingest → map(승인) → diagnose → prescribe → review(반려 시 prescribe로) → plan(승인)
"""

from __future__ import annotations

from datetime import date, timedelta

from axagent.schemas import (
    ActionPlan,
    ActionPlanDraft,
    DiagnosisDraftList,
    PrescriptionCard,
    PrescriptionDraftList,
    ReviewVerdict,
)
from axagent.state import Context, Pipeline, Step, StepResult

# 액션 카탈로그: 처방은 반드시 이 안에서 고른다. 숫자는 코드가 가진다 (LLM에 보내지 않음).
DEMO_ACTIONS = {
    "A01": {"name": "앨범/다이어리 꾸미기 키트 동봉 캠페인", "gain": 3_000_000, "prob": 0.30, "cost": 800_000},
    "A02": {"name": "휴면 고객 필름 재구매 쿠폰", "gain": 2_000_000, "prob": 0.25, "cost": 300_000},
    "A03": {"name": "키오스크 출력 화면 QR 설문 + 인화 할인", "gain": 4_000_000, "prob": 0.20, "cost": 1_200_000},
}

DEMO_RESPONSES = [
    {"response_id": "R001", "customer_id": "P-001", "segment": "individual", "q": "사진 보관", "a": "보관처 없음"},
    {"response_id": "R002", "customer_id": "P-001", "segment": "individual", "q": "재구매 의향", "a": "2"},
    {"response_id": "R003", "customer_id": "K-010", "segment": "kiosk_studio", "q": "출력량 변화", "a": "감소"},
]


def ingest(ctx: Context) -> StepResult:
    # TODO(11/17): CSV/엑셀/PDF/DOCX 읽기 → 컬럼 자동 요약
    return StepResult.next(f"응답 {len(DEMO_RESPONSES)}건 적재", responses=DEMO_RESPONSES)


def map_columns(ctx: Context) -> StepResult:
    # TODO(11/17): LLM 매핑 제안 → 사람 확인 → 표준 테이블
    mapping = {"customer_id": "customer_id", "round": None, "question": "q", "answer": "a", "channel": None}
    return StepResult.next("컬럼 매핑 제안을 확인해 주세요", mapping=mapping)


def diagnose(ctx: Context) -> StepResult:
    responses = ctx.get("responses")
    drafts = ctx.structured(
        DiagnosisDraftList,
        system="설문 응답을 읽고 고객별 원인 코드를 고른다. 근거 응답 ID를 반드시 붙인다.",
        user=f"응답: {responses}",
    )
    return StepResult.next(f"진단 {len(drafts.items)}건", diagnosis_drafts=drafts)


def prescribe(ctx: Context) -> StepResult:
    diag = ctx.get("diagnosis_drafts", DiagnosisDraftList)
    feedback = ctx.feedback()
    actions = {k: v["name"] for k, v in DEMO_ACTIONS.items()}   # 이름만 보낸다
    user = f"진단: {diag.model_dump_json()}\n액션 카탈로그: {actions}"
    if feedback:
        user += f"\n검토 의견(반영할 것): {feedback}"
    drafts = ctx.structured(
        PrescriptionDraftList,
        system="진단된 원인에 맞는 처방을 액션 카탈로그 안에서만 고른다. 숫자는 쓰지 않는다.",
        user=user,
    )
    cards = []
    for i, d in enumerate(drafts.items, 1):
        a = DEMO_ACTIONS.get(d.action_id)
        errors = [] if a else [f"카탈로그에 없는 action_id: {d.action_id}"]
        a = a or {"gain": 0, "prob": 0, "cost": 1}
        cards.append(PrescriptionCard(
            card_id=f"CARD-{i:02d}", draft=d, expected_gain=a["gain"], success_prob=a["prob"], cost=a["cost"],
            priority_score=a["gain"] * a["prob"] / a["cost"], validation_errors=errors,
        ))
    cards.sort(key=lambda c: c.priority_score, reverse=True)
    return StepResult.next(f"처방 카드 {len(cards)}장", cards=[c.model_dump(mode="json") for c in cards])


def review(ctx: Context) -> StepResult:
    cards = ctx.get("cards")
    verdict = ctx.structured(
        ReviewVerdict,
        system="처방 카드의 근거와 논리를 검토한다. 근거가 약하면 반려하고 수정 지시를 쓴다.",
        user=f"카드: {cards}",
    )
    if not verdict.approved:
        ctx.put("feedback:prescribe", verdict.feedback_for_revision)
        return StepResult.go("prescribe", "검토 반려", review=verdict)
    return StepResult.next("검토 통과", review=verdict)


def plan(ctx: Context) -> StepResult:
    cards = ctx.get("cards")
    draft = ctx.structured(
        ActionPlanDraft,
        system="선택된 처방 카드로 담당, 기한, 성과 지표가 있는 액션플랜을 만든다.",
        user=f"카드: {cards}\n오늘: {date.today()}, 기한은 {date.today() + timedelta(days=28)} 이내",
    )
    ap = ActionPlan(round_id=ctx.config.get("round_id", "R1"), items=draft.items, notes=draft.notes)
    return StepResult.next(f"액션 {len(ap.items)}개, 실행 전 승인 필요", action_plan=ap)


def build() -> Pipeline:
    return Pipeline("demo", [
        Step("ingest", ingest, description="파일 읽기"),
        Step("map", map_columns, requires_approval=True, description="컬럼 매핑 확인"),
        Step("diagnose", diagnose, description="원인 코드 진단"),
        Step("prescribe", prescribe, description="처방 카드 생성"),
        Step("review", review, max_visits=3, llm_cache=False, description="검토 에이전트"),
        Step("plan", plan, requires_approval=True, on_reject="prescribe", description="액션플랜 승인"),
    ])

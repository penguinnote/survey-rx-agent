"""다음 회차 설문 생성 (M14, 옛 B4).

받는 것
- M8의 D1 가설('다음 설문에서 확인' 결정의 이유). M8이 이미 3~5개를 내므로 그대로 쓴다. 없을 때만 LLM이 고른다
- 반복된 원인 코드 (두 회차 이상, 또는 두 고객 이상에게서 나온 코드)
- M11에서 뽑은 회사 설문 문항 (문구 예시와 겹침 검사)
- dormant_survey.csv (휴면 확인, 세그먼트 확인 짧은 설문)
- 개인 고객용 사진 보관 위치 문항 (DS03). 개인 고객 설문에 늘 넣는다
- 지난 회차 설문지: 모든 학습 회차에 같은 ID로 있던 문항은 회사 핵심 문항으로 보고 바꾸지 않는다(시계열)

설문 구성 (11/20 둘째)
- 회사 핵심 문항(그대로) → 원인 문항 1개(코드) → 가설 확인 문항 0~2개(LLM) → DS03(개인 고객, 모두 고르기) → 자유 의견 1개
- 원인 문항: 고객 유형별 고정 문장, 선택지는 코드북 '선택지 문구'. 순서는 M8 가설 코드 → 지난 회차 그 유형의 빈도, 최대 5개
  (+ 기타, 해당 없음). 거래처 설문은 유형마다 하나(받는 사람은 자기 유형 것만 봄). C16, C99는 선택지로 묻지 않는다
- 반복된 원인은 따로 문항을 쓰지 않고 원인 문항의 빈도 순서로 쓴다

나누는 일 (D1)
- LLM: 원인 문항(짧은 설문은 템플릿의 횟수 문항)만으로 확인되지 않는 가설마다 문항 후보 2개(행동이나 횟수)
- 코드: 고정 문항, 원인 문항, 가설 처리, 후보 검사, 후보 고르기(첫 번째로 통과한 것), 응답 시간 합계, 가설마다 확인할 길
- 검토 모듈(M12 틀을 다시 씀, 검토 모델): 이중 질문, 유도, 척도와 선택지 불일치

코드 검사
- 금지 표현(전체 출력, 유도), 문체 검사기(설문 기준), 물음표 둘(다시 쓰기), '및'·'그리고'(경고), 질문 문장 40자(선택지 제외),
  말투(개인 고객 해요체, 거래처 합쇼체), 기존 문항과 겹침, 응답 유형과 선택지 모양
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Callable

from pydantic import BaseModel

from axagent.boundary.quoting import quote
from axagent.boundary.style import REWRITE, WARN, WARN_LIMIT, Hit, StyleResult, check_text, guide_sections
from axagent.decide.names import match_target
from axagent.refdata import K, RefData

B2B_SURVEY, B2C_SURVEY = "거래처 설문", "개인 고객 설문"
DORMANT_SURVEY, SEGMENT_SURVEY = "짧은 설문(휴면 확인)", "짧은 설문(세그먼트 확인)"
KNOWHOW_SURVEY = "회복 방법 확인 설문"        # 36부: 스스로 회복한 거래처에만(고객 노하우 스위치가 켜졌을 때만 생김)
STYLE_KIND = {B2B_SURVEY: "거래처 설문", B2C_SURVEY: "개인 고객 설문", DORMANT_SURVEY: "개인 고객 설문",
              SEGMENT_SURVEY: "개인 고객 설문", KNOWHOW_SURVEY: "거래처 설문"}
CORE, HYPOTHESIS, REPEATED, TEMPLATE, STORAGE = "회사 핵심 문항", "가설", "반복된 원인", "짧은 설문 템플릿", "사진 보관 위치"
INCLUDED, CUT_TIME, NEEDS_CHECK = "포함", "응답 시간 상한으로 뺌", "문항 확인 필요"
QTYPES = ("객관식", "모두 고르기", "척도", "짧은 주관식")
MULTI = "모두 고르기"
OTHER = "기타(직접 작성)"
UNKNOWN = "모르겠음"
NONE_OPTS = ("해당 없음", "덜 사지 않았음", "줄지 않았음")
# 새 문항의 형식 (11/20 객관식 중심). 원인: 원인 후보 4~5개 + 기타, 선택지마다 원인 코드. 횟수·기간: 범위 선택지, 기타 없음.
# 모두 고르기: 답이 여럿일 수 있는 문항, '해당 없음'은 다른 선택지와 함께 고를 수 없음. 자유 의견: 설문 끝 선택 응답 하나
CAUSE_FORM, COUNT_FORM, MULTI_FORM, PLAIN_FORM, FREE_FORM = "원인", "횟수·기간", "모두 고르기", "그 밖 객관식", "자유 의견"
FORMS = (CAUSE_FORM, COUNT_FORM, MULTI_FORM, PLAIN_FORM)
FREE_SOURCE = "자유 의견"
# 원인 문항 (11/20 둘째): 설문마다 하나, 고객 유형별 고정 문장. 선택지는 코드가 고르고(LLM 안 부름) 문구는 코드북 '선택지 문구'
CAUSE_SOURCE = "원인 문항"
ACCOUNT = "거래처"
CAUSE_TEXT = {"개인 고객": "최근 3개월 필름을 덜 사셨다면 가장 큰 이유는 무엇인가요?",
              ACCOUNT: "최근 3개월 주문이나 출력이 줄었다면 가장 큰 이유는 무엇입니까?"}
CAUSE_NONE = {"개인 고객": "덜 사지 않았음", ACCOUNT: "줄지 않았음"}
CAUSE_QID = {"개인 고객": "CQ-B2C", "기업과 제휴처": "CQ-B2B-P", "키오스크와 사진관": "CQ-B2B-K"}
CAUSE_MIN, CAUSE_MAX = 4, 5
NO_OPTION_CODES = ("C16",)               # 선택지로 묻지 않음. 자유 의견과 인터뷰에서만 잡는다
# 가설 처리 (원인 문항만으로 확인되는지)
BY_CAUSE_Q, BY_INTERVIEW, BY_QUESTION, BY_CAP = ("원인 문항 선택지로 확인", "설문으로 묻지 않음(자유 의견과 인터뷰에서 확인)",
                                                 "사실·정도 문항", "가장 위 가설이 아니라 원인 문항으로만 확인")
BY_TEMPLATE = "같은 설문의 템플릿 문항으로 확인"
TEXT_SURVEYS_CHANNEL = "문자"
MAX_QUESTION_CHARS = 40
OVERLAP = 0.5
STORAGE_QID = "DS03"
from axagent.refdata import ACCOUNT_TYPES, PERSONAL  # noqa: E402  (고객 유형 설정 파일)


class Question(BaseModel):
    qid: str
    survey: str
    text: str
    qtype: str
    options: list[str] = []
    source: str
    material: str = ""                  # 가설 ID나 반복된 원인 ID
    material_text: str = ""
    cause_codes: list[str] = []
    seconds: int = 0
    priority: int = 9                   # 0 고정, 1 가설, 2 반복된 원인 (숫자가 클수록 시간 초과 때 먼저 뺌)
    fixed: bool = False                 # 바꾸지 않는 문항 (회사 핵심 문항, 템플릿)
    form: str = ""                      # 원인 | 횟수·기간 | 모두 고르기 | 그 밖 객관식 | 자유 의견 (회사 핵심 문항은 비움)
    target_types: list[str] = []        # 이 문항을 받는 고객 유형(비면 설문 대상 모두). 거래처 원인 문항은 유형마다 하나
    option_reasons: list[str] = []      # 원인 문항 선택지마다 고른 이유(가설, 지난 회차 빈도, 코드북 순서로 채움)
    shuffle: bool = False               # 보이는 순서를 응답자마다 섞음(원인 고르기 문항). 기타, 모르겠음, 해당 없음은 늘 맨 끝
    fact_code: str = ""                 # 사실·정도 문항이 재는 원인 코드. 다음 회차 답의 숫자가 처방 카드 근거 숫자가 됨
    option_codes: list[list[str]] = []  # 선택지마다 연결 원인 코드 (선택지와 같은 순서, 기타·모르겠음은 빈 목록)
    optional: bool = False              # 선택 응답 (자유 의견)
    status: str = INCLUDED
    hits_first: list[str] = []          # 첫 후보들에서 걸린 것
    rewritten: bool = False
    edited_by: str = ""                 # 승인 ①에서 사람이 고친 경우
    human_check: list[str] = []         # 사람이 고친 문항의 코드 검사 결과 (자동 검수는 다시 하지 않음)
    checks: list[str] = []
    review: dict = {}


class Material(BaseModel):
    mid: str
    kind: str                           # 가설 | 반복된 원인
    survey: str
    target_type: str
    text: str
    cause_codes: list[str] = []
    examples: list[str] = []            # 근거 글(가린 글)
    evidence_ids: list[str] = []
    covered: list[str] = []             # 같은 설문의 원인 문항이 이미 묻는 원인 코드 (가설 확인 문항은 다시 묻지 않음)


# --------------------------------------------------------------------------- 받는 것


def seconds_of(qtype: str, ref: RefData) -> int:
    th = ref.th
    if qtype == "척도":
        return th.int(K.SEC_SCALE)
    if qtype in ("짧은 주관식", "주관식"):
        return th.int(K.SEC_SHORT_TEXT)
    if qtype == MULTI:
        return th.int(K.SEC_MULTI)
    return th.int(K.SEC_CHOICE)


def channel_of(survey: str) -> str:
    """거래처 설문은 현장(담당자 연락, QR), 나머지는 문자로 보내는 설문."""
    return "현장" if survey in (B2B_SURVEY, KNOWHOW_SURVEY) else TEXT_SURVEYS_CHANNEL


def time_cap(survey: str, ref: RefData) -> int:
    """설문 응답 시간 상한(초). 문자로 보내는 설문 2분, 현장 설문 5분(설정값 표)."""
    k = K.SURVEY_MAX_MIN_FIELD if channel_of(survey) == "현장" else K.SURVEY_MAX_MIN_TEXT
    return ref.th.int(k) * 60


def core_questions(book_rows: dict[str, list[dict]], train_rounds: list[str], qtypes: dict[tuple[str, str], str],
                   ref: RefData) -> dict[str, list[Question]]:
    """모든 학습 회차에 같은 ID로 있던 문항. 고객 유형별 설문에 그대로 둔다(문구는 회사 설문지 그대로, LLM은 고치지 않음)."""
    out: dict[str, list[Question]] = {B2B_SURVEY: [], B2C_SURVEY: []}
    for survey, types in ((B2B_SURVEY, ACCOUNT_TYPES), (B2C_SURVEY, (PERSONAL,))):
        sets = []
        for r in train_rounds:
            sets.append({str(x["question_id"]) for x in book_rows.get(r, []) if x.get("customer_type") in types})
        common = sorted(set.intersection(*sets)) if sets and all(sets) else []
        last = train_rounds[-1] if train_rounds else ""
        for qid in common:
            qt = qtypes.get((last, qid), "객관식")
            qt = "짧은 주관식" if qt == "주관식" else qt
            out[survey].append(Question(qid=qid, survey=survey, text=f"회사 문항 {qid} (문구 그대로)", qtype=qt,
                                        source=CORE, seconds=seconds_of(qt, ref), priority=0, fixed=True))
    return out


def hypotheses_from_m8(cands: list[dict], ref: RefData, *, customers: dict[str, str],
                       evidence_text: dict[str, str]) -> list[Material]:
    """M8의 D1 가설을 그대로 쓴다(상한보다 많으면 앞에서부터). 거래처 가설은 거래처 설문, 세그먼트 가설은 세그먼트 확인 설문."""
    hi = ref.th.int(K.HYPOTHESES_MAX)
    book = ref.cause_codes_by_id
    out = []
    for h in cands[:hi]:
        seg = h.get("kind") == "세그먼트"
        ttype = PERSONAL if seg else (customers.get(h["target"]) or ACCOUNT)   # 유형을 못 읽은 거래처도 멈추지 않게
        names = ", ".join(f"{c} {book[c].name}" for c in h.get("cause_codes") or [] if c in book)
        out.append(Material(mid=h["id"], kind=HYPOTHESIS, survey=SEGMENT_SURVEY if seg else B2B_SURVEY,
                            target_type=ttype, text=f"{h['text']} (원인 후보: {names or '없음'})",
                            cause_codes=h.get("cause_codes") or [], evidence_ids=h.get("evidence_ids") or [],
                            examples=[evidence_text[e] for e in h.get("evidence_ids") or [] if e in evidence_text][:2]))
    return out


def repeated_causes(cause_results: list[dict], ref: RefData, *, covered: set[tuple[str, str]],
                    per_survey: int = 3) -> list[Material]:
    """두 회차 이상, 또는 두 고객 이상에게서 나온 원인 코드. 이미 가설로 다루는 것과 '기타'(C99)는 뺀다."""
    book = ref.cause_codes_by_id
    rounds: dict[tuple[str, str], set[str]] = defaultdict(set)
    people: dict[tuple[str, str], set[str]] = defaultdict(set)
    texts: dict[tuple[str, str], list[str]] = defaultdict(list)
    for x in cause_results:
        ctype = x.get("customer_type")
        survey = B2C_SURVEY if ctype == PERSONAL else B2B_SURVEY if ctype in ACCOUNT_TYPES else None
        if survey is None:
            continue
        for h in x.get("codes") or []:
            k = (h["code"], survey)
            rounds[k].add(str(x.get("round")))
            people[k].add(str(x.get("customer_code")))
            texts[k].append(x.get("text") or "")
    by_survey: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for (code, survey), rs in rounds.items():
        if code == "C99" or code not in book or (code, survey) in covered:
            continue
        if len(rs) >= 2 or len(people[(code, survey)]) >= 2:
            by_survey[survey].append((len(people[(code, survey)]), code))
    out = []
    for survey, xs in by_survey.items():
        for n, code in sorted(xs, key=lambda t: (-t[0], t[1]))[:per_survey]:
            c = book[code]
            out.append(Material(mid=f"R-{code}-{'B2C' if survey == B2C_SURVEY else 'B2B'}", kind=REPEATED,
                                survey=survey, target_type=PERSONAL if survey == B2C_SURVEY else "거래처",
                                text=f"{code} {c.name}: {c.definition or ''} (고객 {n}곳에서 반복)",
                                cause_codes=[code], examples=texts[(code, survey)][:2]))
    return out


def choose_hypotheses(pool: list[Material], ref: RefData, ask: Callable[[str], Any] | None) -> list[Material]:
    """M8 가설이 없을 때만: 반복된 원인 후보에서 LLM이 3~5개를 고른다. 실패하면 앞에서부터 하한만큼."""
    lo, hi = ref.th.int(K.HYPOTHESES_MIN), ref.th.int(K.HYPOTHESES_MAX)
    if not pool:
        return []
    ids: list[str] = []
    if ask is not None:
        from axagent.llm.budget import BudgetExceeded

        try:
            out = ask("\n".join(f"- {m.mid}: {m.text}" for m in pool))
            ids = [match_target(p.candidate_id, [m.mid for m in pool]) or "" for p in out.picks]
        except BudgetExceeded:
            raise
        except Exception:  # noqa: BLE001  고르지 못하면 앞에서부터
            ids = []
    chosen = [m for m in pool if m.mid in ids][:hi] or pool[:lo]
    return [m.model_copy(update={"kind": HYPOTHESIS, "mid": f"H{i}"}) for i, m in enumerate(chosen, start=1)]


HYP_SYSTEM = ("다음 회차 설문으로 확인할 가설을 고른다. 후보는 반복된 원인이다. 하한과 상한 사이 개수로 고르고, "
              "candidate_id는 후보 ID 그대로, reason은 한 줄. note는 빈 문자열이어도 된다.")


def cause_frequency(cause_results: list[dict], train_rounds: list[str]) -> dict[str, tuple[dict[str, int], str]]:
    """고객 유형별 원인 코드 빈도. 지난 회차(학습 마지막 회차)를 먼저 보고, 그 회차에 없으면 학습 회차 전체.
    (유형 → (코드 → 글 수, 근거 이름)). 고른 선택지, LLM, 사람, 인터뷰 결과를 모두 센다."""
    last = str(train_rounds[-1]) if train_rounds else None
    out: dict[str, tuple[dict[str, int], str]] = {}
    for ctype in (PERSONAL, *ACCOUNT_TYPES):
        rows = [x for x in cause_results if x.get("customer_type") == ctype]
        for scope, label in ((lambda x: str(x.get("round")) == last, f"지난 회차({last}회차)"), (lambda x: True, "학습 회차")):
            cnt: dict[str, int] = defaultdict(int)
            for x in rows:
                if scope(x):
                    for c in {h["code"] for h in x.get("codes") or []}:
                        cnt[c] += 1
            if cnt:
                out[ctype] = (dict(cnt), label)
                break
    return out


def cause_options(ctype: str, hyp_codes: list[tuple[str, str]], freq: tuple[dict[str, int], str] | None,
                  ref: RefData) -> list[tuple[str, str]]:
    """원인 문항 선택지 (코드, 이유). M8 가설 코드 → 지난 회차 그 유형에서 많이 나온 코드 → (4개가 안 되면) 코드북 순서.
    선택지 문구가 있고 그 유형에 쓰는 코드만, 최대 5개. 같은 입력이면 늘 같은 순서."""
    allowed = [c.code_id for c in ref.cause_codes if c.option_text and c.code_id not in NO_OPTION_CODES
               and c.code_id != OTHER_CODE and ctype in c.segments]
    out: list[tuple[str, str]] = []
    for code, hid in hyp_codes:
        if code in allowed and code not in dict(out) and len(out) < CAUSE_MAX:
            out.append((code, f"가설 {hid}"))
    counts, label = freq or ({}, "")
    for code in sorted((c for c in counts if c in allowed), key=lambda c: (-counts[c], allowed.index(c))):
        if code not in dict(out) and len(out) < CAUSE_MAX:
            out.append((code, f"{label} {counts[code]}건"))
    for code in allowed:
        if len(out) >= CAUSE_MIN:
            break
        if code not in dict(out):
            out.append((code, "코드북 순서로 채움(가설과 빈도 자료 부족)"))
    return out


def cause_questions(hyps: list[Material], freq: dict[str, tuple[dict[str, int], str]], ref: RefData,
                    types_present: set[str] | None = None) -> list[Question]:
    """설문마다 원인 문항 하나(거래처 설문은 유형마다 하나, 받는 사람은 자기 유형 것 하나만 봄). LLM을 부르지 않는다.
    가설 코드는 그 설문으로 가는 가설에서만 가져온다(세그먼트 가설은 세그먼트 확인 설문으로 가므로 개인 고객 문항에 넣지 않음)."""
    book = ref.cause_codes_by_id
    out = []
    for ctype in (*ACCOUNT_TYPES, PERSONAL):
        if types_present is not None and ctype not in types_present:
            continue
        survey = B2C_SURVEY if ctype == PERSONAL else B2B_SURVEY
        group = PERSONAL if ctype == PERSONAL else ACCOUNT
        hc = [(c, m.mid) for m in hyps if m.survey == survey and m.target_type in (ctype, ACCOUNT) for c in m.cause_codes]
        picks = cause_options(ctype, hc, freq.get(ctype), ref)
        opts = [book[c].option_text for c, _ in picks] + [OTHER, CAUSE_NONE[group]]
        out.append(Question(
            qid=CAUSE_QID[ctype], survey=survey, text=CAUSE_TEXT[group], qtype="객관식", form=CAUSE_FORM, options=opts,
            option_codes=[[c] for c, _ in picks] + [[], []], option_reasons=[r for _, r in picks] + ["", ""],
            cause_codes=[c for c, _ in picks], source=CAUSE_SOURCE, target_types=[ctype] if ctype != PERSONAL else [],
            seconds=0, priority=0, fixed=True, shuffle=True))
    return out


def check_cause_questions(cqs: list[Question], ref: RefData, existing: dict[str, list[str]]) -> None:
    """원인 문항에도 문체 검사와 선택지 검사를 똑같이 돌린다. 걸리면 '확인 필요'로 남긴다(코드가 만든 문항이라 다시 쓰지 않음)."""
    for q in cqs:
        q.seconds = seconds_of(q.qtype, ref)
        res = check_question(q, q.survey, ref, existing.get(q.survey, []))
        q.checks = [f"확인 필요: 원인 문항 검사에 걸림: {h.line()}" for h in res.hits if h.severity == REWRITE]


def template_coverage(templates: list[Question]) -> dict[str, dict[str, str]]:
    """짧은 설문 템플릿 중 원인을 행동이나 횟수, 원인 고르기로 이미 묻는 문항(설문 → 코드 → 문항 ID). 느낌을 묻는 척도와
    자유 의견은 넣지 않는다(가설 확인 문항은 행동이나 횟수로 묻기 때문). 예: SS01(몇 번 찍으셨나요, C02)."""
    out: dict[str, dict[str, str]] = defaultdict(dict)
    for q in templates:
        if q.form == COUNT_FORM:
            codes = q.cause_codes
        elif q.form == CAUSE_FORM:
            codes = [c for cs in q.option_codes for c in cs]
        else:
            continue
        for c in codes:
            out[q.survey].setdefault(c, q.qid)
    return dict(out)


def fact_cap(survey: str, ref: RefData) -> int:
    """사실·정도 문항 최대 개수(설정값 표). 문자 설문 1, 현장 설문(거래처, 유형마다 하나씩이라 2)."""
    return ref.th.int(K.HYP_QUESTIONS_MAX_FIELD if channel_of(survey) == "현장" else K.HYP_QUESTIONS_MAX_TEXT)


def plan_hypotheses(hyps: list[Material], cqs: list[Question], ref: RefData,
                    templates: list[Question] = ()) -> tuple[list[Material], list[dict]]:
    """가설마다 처리 (11/20 셋째). 받는 사람 무리(거래처 설문은 유형마다, 그 밖 설문은 하나)마다 가장 위 가설(M8 순서) 하나에
    사실이나 정도를 묻는 문항을 둔다. '왜'는 원인 문항이 묻으므로 다시 묻지 않고, 원인 문항 선택지에 있는 원인이어도
    사실·정도는 물을 수 있다. 쓸 수 있는 원인이 C16뿐인 가설은 설문으로 묻지 않고(자유 의견과 인터뷰), 짧은 설문 템플릿이
    이미 횟수로 묻는 원인뿐인 가설은 건너뛴다. 설문마다 상한(문자 1, 현장 2)까지. (LLM에 보낼 재료, 처리 표)."""
    asked: dict[tuple[str, str], set[str]] = {}
    for q in cqs:
        for t in q.target_types or [PERSONAL]:
            asked[(q.survey, t)] = {c for cs in q.option_codes for c in cs}
    tcov = template_coverage(list(templates))
    mats, rows, used, taken = [], [], defaultdict(int), set()
    for m in hyps:
        types = [m.target_type] if m.target_type in (PERSONAL, *ACCOUNT_TYPES) else (
            list(ACCOUNT_TYPES) if m.survey == B2B_SURVEY else [PERSONAL])
        has_cq = all((m.survey, t) in asked for t in types)
        by_cq = set.intersection(*[asked.get((m.survey, t), set()) for t in types]) if types else set()
        by_t = set(tcov.get(m.survey, {}))
        segs = {c.code_id: set(c.segments) for c in ref.cause_codes}
        fits = [c for c in m.cause_codes if not segs.get(c) or set(types) & segs[c]]      # 유형에 맞는 코드만
        askable = [c for c in fits if c not in NO_OPTION_CODES and c != OTHER_CODE and c not in by_t]
        if m.survey == B2B_SURVEY and m.target_type not in ACCOUNT_TYPES and askable:
            # 유형이 정해지지 않은 거래처 가설(반복된 원인에서 고른 가설): 원인 코드를 쓰는 유형으로 좁힌다.
            # 결함 시험(11/20 실제 모델): C07(제휴처 코드) 사실·정도 문항이 키오스크와 사진관에게도 갔다
            narrow = [t for t in types if any(not segs.get(c) or t in segs[c] for c in askable[:1])]
            if narrow and narrow != types:
                types = narrow
                m = m.model_copy(update={"target_type": narrow[0]}) if len(narrow) == 1 else m
        groups = [(m.survey, t if m.survey == B2B_SURVEY else "") for t in types]
        row = {"hypothesis": m.mid, "survey": m.survey, "target_type": m.target_type, "cause_codes": m.cause_codes,
               "covered": sorted(set(m.cause_codes) & (by_cq | by_t)),
               "covered_by": {c: (tcov[m.survey][c] if c in by_t and c not in by_cq else "원인 문항")
                              for c in m.cause_codes if c in by_cq | by_t}}
        free = [g for g in groups if g not in taken]
        if askable and free and used[m.survey] < fact_cap(m.survey, ref):
            used[m.survey] += 1
            taken.update(groups)
            row["status"] = BY_QUESTION
            mats.append(m.model_copy(update={"cause_codes": askable, "covered": sorted(by_cq)}))
        elif m.cause_codes and all(c in NO_OPTION_CODES or c == OTHER_CODE for c in m.cause_codes):
            row["status"] = BY_INTERVIEW
        elif m.cause_codes and not [c for c in m.cause_codes if c not in by_t and c != OTHER_CODE] and by_t:
            row["status"] = BY_TEMPLATE
        elif has_cq and all(c in by_cq for c in m.cause_codes):
            row["status"] = BY_CAUSE_Q              # 원인을 모르는 가설도 원인 문항이 묻는다
        else:
            row["status"] = BY_CAP
        rows.append(row)
    return mats, rows


RANK = {CORE: 0, TEMPLATE: 0, CAUSE_SOURCE: 1, HYPOTHESIS: 2, REPEATED: 2, STORAGE: 3}


def order_questions(questions: list[Question]) -> None:
    """설문 안 순서: 회사 핵심 문항(짧은 설문은 템플릿) → 원인 문항 → 가설 확인 문항 → 사진 보관 위치 → 자유 의견(layout이 맨 끝으로)."""
    first = {}
    for i, q in enumerate(questions):
        first.setdefault(q.survey, i)
    pos = {id(q): i for i, q in enumerate(questions)}
    questions.sort(key=lambda q: (first[q.survey], RANK.get(q.source, 2), pos[id(q)]))


def compose_surveys(*, core: dict[str, list[Question]], hyps: list[Material], freq: dict, ref: RefData,
                    ask: Callable[[str], QDraftBatch], existing: dict[str, list[str]], types_present: set[str] | None,
                    extra_fixed: list[Question] = ()) -> tuple[list[Question], list[Question], dict]:
    """설문 구성 (11/20 둘째). 회사 핵심 문항 → 원인 문항(코드) → 가설 확인 문항 0~2개(LLM) → DS03(개인 고객) → 자유 의견.
    (전체 문항, 새 문항, 기록). LLM은 원인 문항만으로 확인되지 않는 가설이 있을 때만 부른다."""
    cqs = cause_questions(hyps, freq, ref, types_present)
    check_cause_questions(cqs, ref, existing)
    mats, plan = plan_hypotheses(hyps, cqs, ref, list(extra_fixed))
    fixed = list(core.get(B2B_SURVEY, [])) + [q for q in cqs if q.survey == B2B_SURVEY] + list(core.get(B2C_SURVEY, [])) \
        + [q for q in cqs if q.survey == B2C_SURVEY] + [storage_question(ref)] + list(extra_fixed)
    if mats:
        new, dlog = build_questions(mats, ref=ref, ask=ask, existing=existing)
    else:
        new, dlog = [], {"model_calls": 0, "rewritten": [], "needs_check": [], "hits_first": 0, "hits_final": 0}
    by_mid = {m.mid: m for m in mats}
    for q in new:                                   # 거래처 가설 문항은 그 가설 대상 유형에게만
        m = by_mid.get(q.material)
        if m is not None and m.target_type in ACCOUNT_TYPES:
            q.target_types = [m.target_type]
        if m is not None:                           # 다음 회차 답의 숫자를 이 원인의 처방 카드 근거 숫자로 잇는다
            q.fact_code = next((c for c in q.cause_codes if c in m.cause_codes), m.cause_codes[0] if m.cause_codes else "")
    questions = fixed + new
    number(questions)
    order_questions(questions)
    notes = layout(questions, ref)
    for row in plan:
        row["question"] = next((q.qid for q in new if q.material == row["hypothesis"]), "")
    return questions, new, {"draft": dlog, "hypothesis_plan": plan, "layout_notes": notes,
                            "cause_questions": [q.qid for q in cqs]}


def infer_form(qtype: str, options: list[str], option_codes: list[list[str]]) -> str:
    if qtype == "짧은 주관식":
        return FREE_FORM
    if qtype == MULTI:
        return MULTI_FORM
    if qtype != "객관식":
        return ""
    if any(option_codes):
        return CAUSE_FORM
    if count_ranges(options) is not None:
        return COUNT_FORM
    return PLAIN_FORM


def _template(q, survey: str, source: str, ref: RefData) -> Question:
    qt = "짧은 주관식" if q.qtype == "짧은 주관식" else q.qtype or "객관식"
    codes = q.option_code_lists()
    form = infer_form(qt, q.options, codes)
    return Question(qid=q.qid, survey=survey, text=q.text or "", qtype=qt, options=q.options, source=source,
                    cause_codes=q.cause_codes, option_codes=codes, form=form, shuffle=form == CAUSE_FORM,
                    optional=qt == "짧은 주관식", seconds=int(q.est_seconds or seconds_of(qt, ref)), priority=0, fixed=True)


def template_questions(ref: RefData, purpose: str, survey: str) -> list[Question]:
    return [_template(q, survey, TEMPLATE, ref) for q in ref.short_survey if q.purpose == purpose]


def storage_question(ref: RefData) -> Question:
    q = next(x for x in ref.short_survey if x.qid == STORAGE_QID)
    return _template(q, B2C_SURVEY, STORAGE, ref)


FREE_TEXT = {B2B_SURVEY: "더 하실 말씀이 있으면 자유롭게 적어 주십시오.", "": "더 하실 말씀이 있으면 자유롭게 적어 주세요."}


def layout(questions: list[Question], ref: RefData) -> list[str]:
    """설문마다 주관식은 하나, 맨 끝의 선택 응답으로. 회사 핵심 문항(주관식 포함)은 형식을 바꾸지 않고 자리만 맨 끝으로.
    주관식이 없는 설문에는 자유 의견 한 문항을 붙인다. 주관식이 둘 이상이면(새 문항은 주관식 금지라 템플릿 문제) 알린다."""
    notes = []
    surveys = list(dict.fromkeys(q.survey for q in questions))
    for sv in surveys:
        free = [q for q in questions if q.survey == sv and q.qtype == "짧은 주관식" and q.status == INCLUDED]
        if not free:
            q = Question(qid=f"F-{SURVEY_CODE.get(sv, 'X')}", survey=sv, text=FREE_TEXT.get(sv, FREE_TEXT[""]),
                         qtype="짧은 주관식", source=FREE_SOURCE, form=FREE_FORM, optional=True,
                         seconds=seconds_of("짧은 주관식", ref), priority=0, fixed=True)
            questions.append(q)
            free = [q]
        if len(free) > 1:
            notes.append(f"{sv}: 주관식이 {len(free)}개 (설문 하나에 하나만): {', '.join(q.qid for q in free)}")
        for q in free:
            q.optional = True
        ids = {id(q) for q in free}
        rest = [q for q in questions if id(q) not in ids]
        idx = max(i for i, q in enumerate(rest) if q.survey == sv) + 1 if any(q.survey == sv for q in rest) else len(rest)
        questions[:] = rest[:idx] + free + rest[idx:]
    return notes


SURVEY_CODE = {B2B_SURVEY: "B2B", B2C_SURVEY: "B2C", DORMANT_SURVEY: "DORMANT", SEGMENT_SURVEY: "SEGMENT"}


def dormant_customers(orders: list[dict], customers: dict[str, str], ref: RefData) -> list[str]:
    """줄인 판(M13 휴면 판정 전): 마지막 주문이 자료의 마지막 날보다 휴면 기준 기간(90일)보다 앞선 개인 고객."""
    last: dict[str, date] = {}
    end = None
    for o in orders:
        try:
            d = date.fromisoformat(str(o.get("order_date") or "")[:10])
        except ValueError:
            continue
        end = max(end, d) if end else d
        c = str(o.get("customer_code") or "")
        last[c] = max(last.get(c, d), d)
    if end is None:
        return []
    cut = end - timedelta(days=ref.th.int(K.DORMANT_DAYS))
    return sorted(c for c, t in customers.items() if t == PERSONAL and (c not in last or last[c] < cut))


# --------------------------------------------------------------------------- LLM 문항 후보


class QCandidate(BaseModel):
    text: str
    qtype: str
    form: str                           # 원인 | 횟수·기간 | 모두 고르기 | 그 밖 객관식
    options: list[str]
    option_codes: list[list[str]]       # 선택지마다 연결 원인 코드 (선택지와 같은 순서). 기타·모르겠음·횟수 선택지는 빈 목록
    cause_codes: list[str]


class QDraft(BaseModel):
    material_id: str
    candidates: list[QCandidate]


class QDraftBatch(BaseModel):
    drafts: list[QDraft]
    note: str


class HypPick(BaseModel):
    candidate_id: str
    reason: str


class HypPickBatch(BaseModel):
    picks: list[HypPick]
    note: str


TASK = f"""너는 위 기준대로 다음 회차 설문의 가설 문항을 쓴다. 재료(가장 위 가설)마다 문항 후보를 2개 쓴다.
개인 고객 설문과 거래처 설문에는 코드가 만든 원인 문항이 하나 있다('최근 3개월 … 줄었다면 가장 큰 이유는
무엇입니까?'처럼 원인을 고르게 함). 짧은 설문(세그먼트 확인)에는 원인 문항이 없고 템플릿 문항이 있다.
가설 문항은 '왜'를 다시 묻지 않고, 가설 원인의 사실이나 정도를 묻는다. 답의 숫자는 처방 카드 근거 숫자가 된다.
예: 인화지 공급 지연이면 '최근 3개월 인화지를 주문하고 받기까지 보통 며칠 걸렸습니까?',
상권 변화면 '최근 6개월 사이 근처에 새 사진 매장이 생겼습니까?'.

규칙
- 질문 문장은 {MAX_QUESTION_CHARS}자 안쪽. 선택지는 이 길이에 세지 않는다
- 한 문항에는 하나만 묻는다. 물음표는 하나
- 개인 고객 설문과 짧은 설문은 해요체로 끝낸다(예: '…나요?', '…주세요.'). '귀하'는 쓰지 않는다
- 거래처 설문은 합쇼체로 끝낸다(예: '…습니까?'). 문항 안에서 '사장님'이라고 부르지 않는다
- 평가보다 행동과 사실을 묻고, 기간을 정해서 묻는다(예: '최근 한 달 동안')
- qtype은 객관식. 짧은 주관식은 쓰지 않는다(설문 끝 자유 의견은 코드가 붙인다)
- form은 횟수·기간이나 그 밖 객관식. 원인을 고르게 하는 문항(원인)과 모두 고르기는 쓰지 않는다
  - 횟수·기간: 며칠, 몇 번처럼 정도를 묻고 '3일 이하 / 4~7일 / 8~14일 / 15일 이상'이나 '없음 / 1번 / 2~3번 / 4번 이상'처럼
    겹치지 않는 범위 선택지. '…적 있나요?'에 횟수 선택지를 붙이지 않는다. '{OTHER}'는 붙이지 않는다
  - 그 밖 객관식: 정도로 물을 수 없는 사실(새 매장이 생겼는지처럼)만 예 / 아니오 / 모르겠음으로 묻는다. 변화 방향도 여기
- 정도(횟수, 일수, 건수)를 먼저 묻는다. 답의 숫자가 처방 카드 근거 숫자가 된다. 예/아니오는 정도로 물을 수 없을 때만
- option_codes는 선택지마다 빈 목록
- '이유는 무엇', '왜', '무엇 때문'처럼 원인을 다시 묻지 않는다. 원인 문항에 있는 원인이어도 사실이나 정도는 물어도 된다.
  C16(운영 지속 의향)은 묻지 않는다. cause_codes는 '이 문항이 확인할 원인'에서 고른다
- 조사를 빼고 줄여 쓰지 않는다(나쁜 예: '보관할 곳 없어 찍는 걸 미룬 적'). 40자를 넘으면 묻는 내용을 줄인다
- 한 문항의 선택지는 모두 같은 꼴로 끝낸다(예: '줄었음 / 비슷함 / 늘었음 / 모르겠음'). '줄음', '늘음' 같은 틀린 꼴은 쓰지 않는다
- '있음'과 '가끔', '자주'를 같은 선택지에 섞지 않는다
- 변화는 '줄었습니까?'처럼 한쪽으로 묻지 않고 '그 전 3개월과 비교해 어떻습니까?'처럼 묻는다
- 느낌('망설인 적', '느낀 적') 대신 행동('사지 않은 적')을 묻는다
- 거래처의 마진, 매출 금액처럼 밝히기 꺼리는 숫자를 직접 묻지 않는다
- 답을 유도하지 않는다. 할인이나 보상을 약속하지 않는다
- 기존 문항(아래 '이미 있는 문항')과 같은 것을 묻지 않는다
- material_id는 재료 ID 그대로. cause_codes는 이 문항이 확인하려는 원인 코드
- note는 특이 사항 한 줄. 없으면 빈 문자열
"""


OTHER_CODE = "C99"


def system_prompt(ref: RefData, company: list[dict]) -> str:
    """앞부분은 늘 같은 순서(캐시가 잘 맞게): 공통 원칙, 두 설문 기준, 숫자와 표기, 예시(회사 문항이 먼저).
    원인 코드북은 넣지 않는다(11/20 둘째: 원인 문항 선택지는 코드가 고르므로 쓰는 모델이 코드를 고를 일이 없음)."""
    parts = [guide_sections("공통 원칙", "개인 고객 설문", "거래처 설문", "숫자와 표기", assets_dir=ref.assets_dir)]
    ex = [f"- 회사 문항: {strip_number(q['text'])}" for q in company if q.get("text")][:5]
    for x in ref.style_examples:                 # 설문 예시는 모두 (11/20 더한 E41~E45 포함)
        if x.kind in ("개인 고객 설문", "거래처 설문"):
            ex.append(f"- 나쁜 예: {x.bad}\n  좋은 예: {x.good} ({x.why})")
    if ex:
        parts.append("[예시]\n" + "\n".join(ex))
    return "\n\n".join(parts) + "\n\n" + TASK


def strip_number(t: str) -> str:
    return re.sub(r"^\s*\d+[.)]\s*", "", t or "").strip()


def material_block(m: Material, existing: list[str]) -> str:
    lines = [f"재료 {m.mid} ({m.kind}, {m.survey}, 대상 {m.target_type})", f"내용: {m.text}"]
    if m.covered:
        lines.append(f"원인 문항이 '왜'를 묻는 원인(이유는 다시 묻지 않고 사실이나 정도만): {', '.join(m.covered)}")
    if m.cause_codes:
        lines.append(f"이 문항이 확인할 원인: {', '.join(m.cause_codes)}")
    if m.examples:
        lines.append("근거 글")
        lines += [quote(t, None, "응답") for t in m.examples]
    return "\n".join(lines)


def existing_block(existing: list[str]) -> str:
    return "이미 있는 문항\n" + "\n".join(f"- {t}" for t in existing[:30]) if existing else ""


# --------------------------------------------------------------------------- 코드 검사


_KO_END_B2C = re.compile(r"요\s*[?.]?\s*$")
_KO_END_B2B = re.compile(r"(니까\s*\??|십시오\s*\.?|습니다\s*\.?)\s*$")
_SCALE_FIRST = re.compile(r"^\s*1(\s|$)")


def _bigrams(t: str) -> set[str]:
    t = re.sub(r"[\s?.,!·()]+", "", strip_number(t))
    return {t[i:i + 2] for i in range(len(t) - 1)}


def overlap(a: str, b: str) -> float:
    x, y = _bigrams(a), _bigrams(b)
    return len(x & y) / len(x | y) if x and y else 0.0


def banned_hits(text: str, ref: RefData) -> list[Hit]:
    out = []
    for b in ref.banned:
        if "전체 출력" not in b.applies_to and b.kind != "유도":
            continue
        found = re.search(b.expression, text) if b.is_regex else (b.expression in text)
        if found:
            out.append(Hit(f"금지 표현({b.kind})", REWRITE, found.group(0) if b.is_regex else b.expression,
                           b.alternative or ""))
    return out


_RANGE = re.compile(r"^(?P<a>\d+)\s*(?:[~∼-]\s*(?P<b>\d+))?\s*(?:번|회|일|개|건|주|달|개월|년|시간|명|팩|장|박스)?\s*"
                    r"(?P<suf>이상|이하|넘게|미만|초과)?(?:\s*\(.*\))?$")
_ZERO = re.compile(r"^(없음|없었음|0번|0회|한 번도 없음|안 함|찍지 않음|사지 않음|하지 않음)$")


_YES_NO = re.compile(r"(?:적|일|때)이?\s*(?:있나요|있습니까|있었나요|있었습니까|있으신가요|있으셨나요)\?\s*$")


def count_ranges(options: list[str]) -> list[tuple[float, float]] | None:
    """횟수·기간 선택지를 범위로. 하나라도 읽지 못하면 None(모르겠음, 기억나지 않음은 건너뜀)."""
    out = []
    for o in options:
        t = o.strip().replace(" ", "")
        if t in (UNKNOWN, "모르겠어요", "기억나지않음", "잘모르겠음"):
            continue
        if _ZERO.match(o.strip()):
            out.append((0.0, 0.0))
            continue
        m = _RANGE.match(o.strip())
        if not m:
            return None
        a = float(m["a"])
        b = float(m["b"]) if m["b"] else a
        if m["suf"] in ("이상", "넘게", "초과"):
            b = float("inf")
        elif m["suf"] in ("이하", "미만"):
            a, b = 0.0, a
        out.append((a, b))
    return out or None


def _none_opt(o: str) -> bool:
    """'해당 없음'(또는 '해당 없음(따로 두는 곳 없음)'): 다른 선택지와 함께 고를 수 없음."""
    return o.strip().startswith(NONE_OPTS)


def pinned(o: str) -> bool:
    """섞어도 맨 끝에 두는 선택지: 기타, 모르겠음, 해당 없음(덜 사지 않았음, 줄지 않았음 포함)."""
    return o.strip().startswith("기타") or o.strip() == UNKNOWN or _none_opt(o)


def shuffled(options: list[str], seed: str) -> list[str]:
    """응답자마다 보이는 순서. 원인 선택지만 섞고 기타, 모르겠음, 해당 없음은 원래 순서대로 맨 끝. 같은 씨앗이면 같은 순서
    (같은 응답자가 화면을 다시 열어도 바뀌지 않음)."""
    import random

    head = [o for o in options if not pinned(o)]
    tail = [o for o in options if pinned(o)]
    random.Random(seed).shuffle(head)
    return head + tail


def exclusive_options(options: list[str]) -> list[str]:
    return [o for o in options if _none_opt(o)]


def multi_violation(chosen: list[str]) -> str:
    """모두 고르기 응답 검사: '해당 없음'과 다른 선택지를 함께 고르면 안내 문구, 아니면 빈 문자열."""
    ex = [c for c in chosen if _none_opt(c)]
    if ex and len(chosen) > 1:
        return f"'{ex[0]}'은 다른 선택지와 함께 고를 수 없습니다"
    return ""


def form_hits(q: Question | QCandidate, survey: str, ref: RefData) -> list[Hit]:
    """형식 검사 (11/20 객관식 중심). 새 문항에만 쓴다(회사 핵심 문항과 템플릿은 고치지 않음)."""
    out = []
    opts = norm_options(q.options)
    form = getattr(q, "form", "") or ""
    codes = list(getattr(q, "option_codes", []) or [])
    if q.qtype == "짧은 주관식":
        out.append(Hit("새 문항 주관식", REWRITE, q.text[:20], "객관식으로. 자유 의견은 설문 끝에 코드가 하나만 둔다"))
    if q.qtype in ("객관식", MULTI) and form not in FORMS:
        out.append(Hit("문항 형식", REWRITE, form or "없음", f"{', '.join(FORMS)} 중 하나"))
    if form == MULTI_FORM and q.qtype != MULTI:
        out.append(Hit("모두 고르기 유형", REWRITE, q.qtype, "qtype을 '모두 고르기'로"))
    if any(codes) and len(codes) != len(opts):
        out.append(Hit("선택지 원인 코드 개수", REWRITE, f"선택지 {len(opts)}개, 코드 {len(codes)}개", "선택지마다 하나씩"))
    if form == CAUSE_FORM:
        core = [o for o in opts if o not in (OTHER, UNKNOWN) and not _none_opt(o)]
        if not CAUSE_MIN <= len(core) <= CAUSE_MAX:
            out.append(Hit("원인 선택지 수", REWRITE, f"{len(core)}개", "원인 후보 4~5개"))
        if OTHER not in opts:
            out.append(Hit("원인 문항에 기타 없음", REWRITE, " / ".join(opts), f"'{OTHER}'를 붙임"))
        book = {c.code_id: c for c in ref.cause_codes}
        types = (getattr(q, "target_types", None) or (ACCOUNT_TYPES if survey == B2B_SURVEY else (PERSONAL,)))
        seen: dict[tuple, str] = {}
        for o, cs in zip(opts, codes + [[]] * (len(opts) - len(codes))):
            if o in (OTHER, UNKNOWN) or _none_opt(o):
                if cs:
                    out.append(Hit("기타에 원인 코드", REWRITE, o, "빈 목록"))
                continue
            if no_opt := [c for c in cs if c in NO_OPTION_CODES]:
                out.append(Hit("선택지로 묻지 않는 원인 코드", REWRITE, f"{o}: {', '.join(no_opt)}",
                               "C16은 자유 의견과 인터뷰에서만 잡음"))
            if not cs:
                out.append(Hit("선택지 원인 코드 없음", REWRITE, o, "코드북 코드 하나 이상"))
                continue
            if OTHER_CODE in cs:
                out.append(Hit("원인 선택지에 기타 코드", REWRITE, o, f"{OTHER_CODE}는 '{OTHER}' 몫. 코드북의 구체 원인으로"))
            bad = [c for c in cs if c not in book]
            wrong = [c for c in cs if c in book and book[c].segments and not set(book[c].segments) & set(types)]
            if bad:
                out.append(Hit("코드북에 없는 원인 코드", REWRITE, f"{o}: {', '.join(bad)}", "코드북 코드로"))
            if wrong:
                out.append(Hit("이 설문 대상에 쓰지 않는 원인 코드", REWRITE, f"{o}: {', '.join(wrong)}", "대상 유형에 맞는 코드로"))
            key = tuple(sorted(cs))
            if key in seen:
                out.append(Hit("선택지끼리 같은 원인", REWRITE, f"{seen[key]} / {o}", "선택지마다 다른 원인"))
            seen[key] = o
    if form == COUNT_FORM and _YES_NO.search(q.text) and "몇" not in q.text and "얼마나" not in q.text:
        out.append(Hit("횟수 선택지에 있다·없다 질문", REWRITE, q.text[-12:], "'몇 번 있었나요?'처럼 횟수를 물음"))
    if form == COUNT_FORM:
        if OTHER in opts:
            out.append(Hit("횟수 문항에 기타", REWRITE, OTHER, "기타를 빼고 범위로"))
        rng = count_ranges(opts)
        if rng is None:
            out.append(Hit("횟수 선택지 모양", REWRITE, " / ".join(opts), "'없음 / 1번 / 2~3번 / 4번 이상'처럼 범위로"))
        else:
            for (a1, b1), (a2, b2) in zip(rng, rng[1:]):
                if a2 <= b1:
                    out.append(Hit("겹치는 범위", REWRITE, " / ".join(opts), "범위가 겹치지 않게"))
                    break
    if q.qtype == MULTI and len([o for o in opts if not _none_opt(o)]) < 2:
        out.append(Hit("모두 고르기 선택지", REWRITE, " / ".join(opts), "고를 것 둘 이상"))
    if q.qtype == MULTI and not exclusive_options(opts):
        out.append(Hit("모두 고르기에 해당 없음 없음", REWRITE, " / ".join(opts), "마지막에 '해당 없음'"))
    return out


def normalize_candidate(c: QCandidate) -> QCandidate:
    """qtype과 form이 섞인 후보를 바로잡는다. 실제 시험(11/20 gpt-5)에서 qtype에 '그 밖 객관식'을 쓴 일 때문.
    form 이름이 qtype에 오면 form으로 옮기고 qtype은 객관식(모두 고르기는 모두 고르기)으로 둔다."""
    if c.qtype in FORMS and c.qtype != MULTI_FORM:
        return c.model_copy(update={"form": c.form if c.form in FORMS else c.qtype, "qtype": "객관식"})
    if c.qtype == MULTI_FORM and c.form not in FORMS:
        return c.model_copy(update={"form": MULTI_FORM})
    return c


_WHY = re.compile(r"왜|(이유|원인)(은|는|이|가)?\s*(무엇|뭐)|무엇\s*때문")


def material_hits(c: QCandidate, m: Material) -> list[Hit]:
    """가설 문항 규칙 (11/20 셋째). 원인 고르기('왜')는 원인 문항이 설문마다 하나만 묻는다. 가설 문항은 가장 위 가설의
    사실이나 정도(며칠, 몇 번, 생겼는지)를 묻고, 같은 원인이어도 '왜'가 아니면 된다. C16은 묻지 않는다."""
    out = []
    if c.form == CAUSE_FORM or c.qtype == MULTI:
        out.append(Hit("가설 문항이 원인을 고르게 함", REWRITE, c.form or c.qtype,
                       "원인 문항은 코드가 하나만 만듦. 가설 문항은 사실이나 정도로(횟수·기간, 그 밖 객관식)"))
    if _WHY.search(c.text):
        out.append(Hit("'왜'를 다시 묻는 문항", REWRITE, _WHY.search(c.text).group(0),
                       "이유는 원인 문항이 묻는다. 며칠, 몇 번, 생겼는지처럼 사실이나 정도를 물음"))
    if no_opt := [x for x in c.cause_codes if x in NO_OPTION_CODES]:
        out.append(Hit("설문으로 묻지 않는 원인", REWRITE, ", ".join(no_opt), "C16은 자유 의견과 인터뷰에서만"))
    return out


def check_question(q: Question | QCandidate, survey: str, ref: RefData, existing: list[str]) -> StyleResult:
    """코드 검사. '다시 쓰기'가 하나라도 있거나 '경고'가 3개 이상이면 걸린 것."""
    text = q.text.strip()
    res = StyleResult(hits=list(check_text(text, STYLE_KIND[survey], ref.style_patterns).hits))
    res.hits += banned_hits(text + " " + " ".join(q.options), ref)
    if text.count("?") >= 2:
        res.hits.append(Hit("한 문항에 둘(물음표 둘)", REWRITE, text, "물음표가 하나가 되게 둘로 나눔"))
    for w in ("및", "그리고"):
        if re.search(rf"(^|\s){w}(\s|$)", text):
            res.hits.append(Hit("한 문항에 둘일 수 있음", WARN, w, "하나만 묻는지 확인"))
    if len(text) > MAX_QUESTION_CHARS:
        res.hits.append(Hit(f"질문 {MAX_QUESTION_CHARS}자 넘음", REWRITE, f"{len(text)}자", "짧게 줄임(선택지는 세지 않음)"))
    if survey == B2B_SURVEY and not _KO_END_B2B.search(text):
        res.hits.append(Hit("거래처 설문 말투(합쇼체)", REWRITE, text[-8:], "'…습니까?'로 끝냄"))
    if survey != B2B_SURVEY and not _KO_END_B2C.search(text):
        res.hits.append(Hit("개인 고객 설문 말투(해요체)", REWRITE, text[-8:], "'…나요?', '…주세요.'로 끝냄"))
    if q.qtype not in QTYPES:
        res.hits.append(Hit("응답 유형", REWRITE, q.qtype, f"{', '.join(QTYPES)} 중 하나"))
    opts = norm_options(q.options)
    res.hits += option_hits(opts)
    if q.qtype == "척도" and (len(opts) < 3 or not _SCALE_FIRST.match(opts[0])):
        res.hits.append(Hit("척도 선택지 모양", REWRITE, ";".join(opts) or "없음", "'1 …;2;3;4;5 …' 꼴"))
    if q.qtype in ("객관식", MULTI) and (len(opts) < 2 or len(set(opts)) < len(opts)):
        res.hits.append(Hit("객관식 선택지", REWRITE, ";".join(opts) or "없음", "둘 이상, 겹치지 않게"))
    res.hits += form_hits(q, survey, ref)
    if q.qtype == "짧은 주관식" and opts:
        res.hits.append(Hit("짧은 주관식에 선택지", WARN, ";".join(opts), "선택지를 비움"))
    for e in existing:
        if overlap(text, e) >= OVERLAP:
            res.hits.append(Hit("기존 문항과 겹침", REWRITE, strip_number(e)[:30], "다른 것을 묻거나 기존 문항을 씀"))
            break
    return res


_WRONG_NOUN = re.compile(r"(?:^|\s)(?:[가-힣]*\s)?(줄음|늘음|줄어듬|늘어듬)$")
_EXIST = re.compile(r"^(있음|있다|있어요|있었음|있었다|예|네)$")
_FREQ = re.compile(r"(가끔|자주|종종|때때로|항상|매번)")


def ending_class(opt: str) -> str:
    """선택지 끝맺음 꼴. 다(서술형), 요(해요체), ㅁ(명사형 '-음', '-함' 등), 그 밖(숫자, 이름)은 빈 문자열."""
    o = opt.strip().rstrip(".")
    if not o:
        return ""
    last = o[-1]
    if last == "다":
        return "다"
    if last == "요":
        return "요"
    if "가" <= last <= "힣" and (ord(last) - 0xAC00) % 28 == 16:      # 받침 ㅁ
        return "ㅁ"
    return ""


def option_hits(opts: list[str]) -> list[Hit]:
    """선택지 검사 (11/20). 틀린 명사형, 끝맺음 섞임, 겹치는 선택지는 모두 다시 쓰기."""
    out = []
    for o in opts:
        if m := _WRONG_NOUN.search(o.strip()):
            right = {"줄음": "줄었음", "늘음": "늘었음", "줄어듬": "줄어듦", "늘어듬": "늘어남"}[m.group(1)]
            out.append(Hit("선택지 틀린 명사형", REWRITE, o, f"'{m.group(1)}' 대신 '{right}'"))
    classes = {ending_class(o) for o in opts} - {""}
    if len(classes) > 1:
        out.append(Hit("선택지 끝맺음 섞임", REWRITE, " / ".join(opts), "선택지를 모두 같은 꼴로 끝냄(예: 줄었음 / 비슷함 / "
                                                                     "늘었음 / 모르겠음)"))
    if any(_EXIST.match(o.strip()) for o in opts) and any(_FREQ.search(o) for o in opts):
        out.append(Hit("겹치는 선택지", REWRITE, " / ".join(opts), "있음과 가끔·자주가 겹침. 횟수로 물음(예: 없음 / 1번 / "
                                                               "2~3번 / 4번 이상)"))
    return out


def norm_options(opts: list[str]) -> list[str]:
    """선택지를 하나씩. 실제 시험에서 모델이 척도 선택지를 '1 전혀 없음;2;3;4;5 매우 높음' 한 칸에 몰아 쓴 일 때문
    (지시에 ';'로 이은 꼴을 예로 든 탓)."""
    return [x.strip() for o in opts for x in str(o).split(";") if x.strip()]


def fails(res: StyleResult) -> bool:
    return bool(res.rewrites) or len(res.warnings) >= WARN_LIMIT


# --------------------------------------------------------------------------- 고르기와 시간


def pick(materials: list[Material], drafts: dict[str, list[QCandidate]], ref: RefData,
         existing: dict[str, list[str]]) -> tuple[dict[str, Question], dict[str, list[str]]]:
    """재료마다 첫 번째로 코드 검사를 통과한 후보. (고른 문항, 못 고른 재료 → 걸린 이유)."""
    chosen, failed = {}, {}
    for m in materials:
        why = []
        for i, c in enumerate(drafts.get(m.mid) or []):
            c = normalize_candidate(c)
            exist = existing[m.survey] + [q.text for q in chosen.values() if q.survey == m.survey]
            res = check_question(c, m.survey, ref, exist)
            res.hits += material_hits(c, m)
            if not fails(res):
                opts = norm_options(c.options)
                codes = [list(x) for x in c.option_codes][:len(opts)] if c.option_codes else [[] for _ in opts]
                chosen[m.mid] = Question(
                    qid="", survey=m.survey, text=c.text.strip(), qtype=c.qtype, options=opts, form=c.form,
                    option_codes=codes + [[] for _ in range(len(opts) - len(codes))],
                    source=m.kind, material=m.mid, material_text=m.text,
                    cause_codes=sorted({x for cs in codes for x in cs}) or c.cause_codes or m.cause_codes,
                    seconds=seconds_of(c.qtype, ref), priority=1 if m.kind == HYPOTHESIS else 2,
                    hits_first=why[:], checks=[f"경고: {h.line()}" for h in res.warnings])
                break
            why += [f"후보 {i + 1}: {h.line()}" for h in res.hits if h.severity == REWRITE or fails(res)]
        if m.mid not in chosen:
            failed[m.mid] = why or ["후보가 없음"]
    return chosen, failed


def fit_time(questions: list[Question], ref: RefData) -> list[str]:
    """설문마다 응답 시간 합계가 상한 안에 들게 우선순위가 낮은 새 문항부터 뺀다. 상한은 문자로 보내는 설문 2분,
    현장 설문(거래처) 5분(설정값 표)."""
    notes = []
    by: dict[str, list[Question]] = defaultdict(list)
    for q in questions:
        by[q.survey].append(q)
    for survey, qs in by.items():
        cap = time_cap(survey, ref)
        order = {id(q): i for i, q in enumerate(qs)}

        def over() -> list[str]:
            return [t for t, s in survey_seconds(qs, survey).items() if s > cap]

        # 11/20 셋째: 넘으면 우리가 붙인 자유 의견 → 가설 문항(우선순위가 낮은 것부터, 뒤에 붙은 것부터) 순서로 뺀다.
        # 회사 핵심 문항, 원인 문항, 템플릿, 사진 보관 위치는 빼지 않고 넘으면 승인 ① 화면에 경고해 사람이 정한다
        cuttable = [q for q in qs if q.status == INCLUDED and (q.source == FREE_SOURCE or not q.fixed)]
        for q in sorted(cuttable, key=lambda q: (q.source != FREE_SOURCE, -q.priority, -order[id(q)])):
            hot = over()
            if not hot:
                break
            if q.target_types and not set(q.target_types) & set(hot):
                continue
            q.status = CUT_TIME
            notes.append(f"{survey}: {q.qid} '{q.text}'를 뺌 (합계가 {channel_of(survey)} 설문 상한 {cap // 60}분을 넘음"
                         f"{', 자유 의견부터' if q.source == FREE_SOURCE else ''})")
        for t in over():
            notes.append(f"확인 필요: {survey}{'' if t == '' else f' ({t})'} 예상 {survey_seconds(qs, survey)[t]}초가 "
                         f"{channel_of(survey)} 설문 상한 {cap}초를 넘음. 자유 의견과 가설 문항은 이미 뺐고, 회사 핵심 문항과 "
                         "원인 문항은 빼지 않음. 승인 ① 화면에서 사람이 뺄 문항을 정하거나 그대로 보낼지 정해 주세요")
    return notes


def survey_seconds(questions: list[Question], survey: str) -> dict[str, int]:
    """받는 사람 한 명이 보는 문항의 예상 응답 시간 합계. 거래처 설문은 유형마다(자기 유형 원인 문항만 봄), 나머지는 한 줄('')."""
    qs = [q for q in questions if q.survey == survey and q.status == INCLUDED]
    types = list(ACCOUNT_TYPES) if survey == B2B_SURVEY else [""]
    return {t: sum(q.seconds for q in qs if not q.target_types or not t or t in q.target_types) for t in types}


def number(questions: list[Question]) -> None:
    n = 0
    for q in questions:
        if not q.qid:
            n += 1
            q.qid = f"N{n}"


def coverage(materials: list[Material], questions: list[Question], plan: list[dict] | None = None) -> list[str]:
    """가설마다 확인할 길이 있는지. 원인 문항으로 확인되거나 설문으로 묻지 않는 가설(C16)과 상한으로 뺀 가설은 처리 표에
    따로 적으므로 빼고, 가설 확인 문항을 쓰기로 했는데 들어간 문항이 없는 가설만 돌려준다."""
    have = {q.material for q in questions if q.status == INCLUDED}
    skip = {r["hypothesis"] for r in plan or [] if r["status"] != BY_QUESTION}   # 템플릿으로 확인된 가설도 뺌
    return [m.mid for m in materials if m.kind == HYPOTHESIS and m.mid not in have and m.mid not in skip]


def draft(materials: list[Material], *, ask: Callable[[str], QDraftBatch], existing: dict[str, list[str]],
          notes: dict[str, str] | None = None) -> dict[str, list[QCandidate]]:
    """LLM 한 번 호출로 재료마다 후보 2개. notes는 다시 쓸 때 재료별 걸린 이유."""
    if not materials:
        return {}
    surveys = sorted({m.survey for m in materials})
    text = "\n\n".join([existing_block([t for s in surveys for t in existing.get(s, [])])]
                       + [material_block(m, existing.get(m.survey, [])) + (
                           f"\n지난 후보에서 걸린 것. 고쳐서 다시 쓴다\n{notes[m.mid]}" if notes and notes.get(m.mid) else "")
                          for m in materials])
    out = ask(text)
    mids = [m.mid for m in materials]
    got: dict[str, list[QCandidate]] = {}
    for d in out.drafts:
        k = match_target(d.material_id, mids)
        if k:
            got.setdefault(k, []).extend(d.candidates)
    return got


def build_questions(materials: list[Material], *, ref: RefData, ask: Callable[[str], QDraftBatch],
                    existing: dict[str, list[str]]) -> tuple[list[Question], dict]:
    """후보 쓰기 → 코드 검사로 고르기 → 걸린 재료만 이유를 붙여 한 번 다시 쓰기 → 그래도 없으면 '문항 확인 필요'."""
    meta: dict[str, Any] = {"model_calls": 0, "rewritten": [], "needs_check": [], "hits_first": 0, "hits_final": 0}
    drafts = draft(materials, ask=ask, existing=existing)
    meta["model_calls"] += 1
    meta["hits_first"] = sum(len(check_question(normalize_candidate(c), m.survey, ref, existing[m.survey]).hits)
                             for m in materials for c in drafts.get(m.mid) or [])
    chosen, failed = pick(materials, drafts, ref, existing)
    if failed:
        from axagent.llm import LLMError
        from axagent.llm.budget import BudgetExceeded

        redo = [m for m in materials if m.mid in failed]
        try:
            d2 = draft(redo, ask=ask, existing=existing,
                       notes={k: "\n".join(f"- {x}" for x in v[:6]) for k, v in failed.items()})
        except (BudgetExceeded, LLMError) as e:
            # 다시 쓰기 호출이 상한이나 오류로 막혀도 이미 고른 문항은 남기고, 못 고른 재료만 '문항 확인 필요'로 둔다
            d2 = {}
            meta["rewrite_error"] = f"{type(e).__name__}: {str(e)[:160]}"
        meta["model_calls"] += 1
        c2, f2 = pick(redo, d2, ref, {s: existing[s] + [q.text for q in chosen.values() if q.survey == s]
                                     for s in existing})
        for k, q in c2.items():
            q.rewritten = True
            q.hits_first = failed[k]
        chosen.update(c2)
        meta["rewritten"] = list(c2)
        meta["needs_check"] = list(f2)
        meta["failed_reasons"] = f2
    meta["hits_final"] = sum(len(check_question(q, q.survey, ref, existing[q.survey]).hits) for q in chosen.values())
    return [chosen[m.mid] for m in materials if m.mid in chosen], meta


# --------------------------------------------------------------------------- 자동 검수 (M12 검토 틀)


DOUBLE, LEADING, SCALE_MISMATCH = "이중 질문", "유도", "척도와 선택지 불일치"
SENSITIVE, AWKWARD = "답하기 곤란한 질문", "어색한 문장"
REVIEW_KINDS = (DOUBLE, LEADING, SCALE_MISMATCH, SENSITIVE, AWKWARD)

REVIEW_SYSTEM = f"""너는 한국후지필름 설문 문항을 검수한다. 문항마다 통과나 반려를 정한다.
코드가 이미 검사한 것은 다시 보지 않는다(글자 수, 말투, 금지 표현, 물음표 수, 기존 문항과 겹침, 선택지 모양).

반려 사유는 다섯 가지뿐이다
1. {DOUBLE}: 한 문항이 두 가지 이상을 묻는다. 예를 들어 '가격과 구매 편의성에 대해'
2. {LEADING}: 답을 한쪽으로 이끈다. 예를 들어 '불편하지 않으셨나요?', 좋은 답을 전제한 질문
3. {SCALE_MISMATCH}: 질문과 선택지가 맞지 않는다. 예를 들어 횟수를 묻는데 만족도 척도, 선택지가 서로 겹치거나 빠진 답이 있음
4. {SENSITIVE}: 거래처의 마진이나 매출 금액처럼 밝히기 꺼리는 숫자를 직접 묻는다. 예를 들어 '지난달 필름 한 팩 평균 마진은 얼마였습니까?'
5. {AWKWARD}: 문법이 맞지 않거나 뜻이 꼬인 질문. 예를 들어 '최근 3개월 전보다 방문 수가 줄었습니까?', 단위가 섞인 질문 '최근 한 달 기준 행사 횟수는 주당 몇 건인가요?'

규칙
- target은 '문항' 줄의 ID 그대로(예: N1)
- 반려할 때는 문제마다 issues를 하나씩 쓴다. sentence는 문항이나 선택지에서 글자 그대로 복사한다
- evidence_ids와 action_id는 빈 값으로 둔다
- 위 다섯 가지가 아니면 통과다. 더 좋은 표현 제안은 반려 사유가 아니다
- verdict는 통과나 반려. 통과면 issues는 빈 목록. note는 특이 사항 한 줄, 없으면 빈 문자열
"""


def review_spec():
    from axagent.decide.review import Spec

    return Spec(kinds=REVIEW_KINDS, key=lambda q: q.qid,
                block=lambda q: (f"문항 {q.qid} ({q.survey}, {q.qtype})\n- 문항: {q.text}\n"
                                 f"- 선택지: {'; '.join(q.options) or '없음'}\n확인하려는 것: {q.material_text}"),
                text=lambda q: q.text + "\n" + "; ".join(q.options), again="다시 검토. 지난 반려 뒤 고친 문항이다.",
                where="문항")


def review_questions(new: list[Question], materials: list[Material], *, ref: RefData,
                     review_ask: Callable[[str], Any], draft_ask: Callable[[str], QDraftBatch],
                     existing: dict[str, list[str]], max_revisions: int, batch_size: int = 8) -> tuple[list[Question], dict]:
    """새 문항 검수(M12 틀). 반려되면 그 재료만 사유를 붙여 다시 쓰고, 코드 검사를 통과한 후보로 바꾼 뒤 다시 검수한다."""
    from axagent.decide.review import Issue, issue_note, run_review_items

    by_mat = {m.mid: m for m in materials}

    def revise(rejected: dict[str, list[dict]]) -> list[Question]:
        cur = {q.qid: q for q in new}
        mats = [by_mat[cur[k].material] for k in rejected if cur[k].material in by_mat]
        notes = {cur[k].material: issue_note([Issue.model_validate(i) for i in iss]) for k, iss in rejected.items()}
        drafts = draft(mats, ask=draft_ask, existing=existing, notes=notes)
        others = {sv: existing[sv] + [q.text for q in new if q.qid not in rejected and q.survey == sv] for sv in existing}
        chosen, _ = pick(mats, drafts, ref, others)
        out = []
        for k in rejected:
            q = cur[k]
            c = chosen.get(q.material)
            if c is not None:
                q.text, q.qtype, q.options, q.seconds = c.text, c.qtype, c.options, c.seconds
                q.form, q.option_codes, q.cause_codes = c.form, c.option_codes, c.cause_codes
                q.rewritten = True
            else:
                q.checks.append("확인 필요: 검수 반려 뒤 다시 쓴 후보가 코드 검사를 통과하지 못함")
            out.append(q)
        return out

    return run_review_items(new, review_spec(), ask=review_ask, revise=revise, max_revisions=max_revisions,
                            batch_size=batch_size)


_OPT_CODES = re.compile(r"^(?P<o>.*?)\s*\[(?P<c>\s*C\d\d(?:\s*[,+]\s*C\d\d)*\s*)\]$")


def split_option_codes(options: list[str]) -> tuple[list[str], list[list[str] | None]]:
    """'필름 가격 부담 [C03]'처럼 선택지 뒤 대괄호에 적은 원인 코드를 떼어 낸다. 대괄호가 없으면 None(예전 코드를 잇는다)."""
    opts, codes = [], []
    for o in options:
        m = _OPT_CODES.match(o.strip())
        if m:
            opts.append(m["o"].strip())
            codes.append([c.strip() for c in re.split(r"[,+]", m["c"]) if c.strip()])
        else:
            opts.append(o.strip())
            codes.append(None)
    return opts, codes


def option_label(option: str, codes: list[str]) -> str:
    """승인 ① 화면에 보이는 선택지: '필름 가격 부담 [C03]'. 코드가 없으면 선택지만."""
    return f"{option} [{'+'.join(codes)}]" if codes else option


def apply_edit(questions: list[Question], qid: str, text: str, options: list[str], ref: RefData, *,
               by: str, form: str | None = None) -> tuple[Question, StyleResult, dict]:
    """승인 ①에서 사람이 고친 문항. 코드 검사(금지 표현, 문체, 선택지, 40자, 말투, 겹침)만 다시 돌린다.
    사람이 고친 문항에는 자동 검수(LLM)를 다시 돌리지 않는다. 바꾸지 않는 문항(회사 핵심 문항, 템플릿)은 고칠 수 없다."""
    q = next((x for x in questions if x.qid == qid), None)
    if q is None:
        raise ValueError(f"문항 {qid}가 없습니다")
    if q.fixed:
        raise ValueError(f"문항 {qid}는 바꾸지 않는 문항({q.source})이라 고칠 수 없습니다")
    opts, given = split_option_codes(norm_options(options))
    text = text.strip()
    if not text:
        raise ValueError("문항 문구가 비어 있습니다")
    if form is not None and form not in FORMS:
        raise ValueError(f"문항 형식은 {', '.join(FORMS)} 중 하나")
    existing = [x.text for x in questions if x.survey == q.survey and x.qid != qid and x.status == INCLUDED
                and x.source != CORE]
    old = dict(zip(q.options, q.option_codes))          # 대괄호 코드가 없으면 문구가 같은 선택지의 코드를 잇는다
    codes = [g if g is not None else list(old.get(o, [])) for o, g in zip(opts, given)]
    new_form = form or q.form or PLAIN_FORM
    qtype = MULTI if new_form == MULTI_FORM else ("객관식" if q.qtype == MULTI else q.qtype)
    cand = QCandidate(text=text, qtype=qtype, form=new_form, options=opts, option_codes=codes,
                      cause_codes=q.cause_codes)
    res = check_question(cand, q.survey, ref, existing)
    entry = {"qid": qid, "by": by, "before": {"text": q.text, "options": list(q.options), "form": q.form,
                                              "option_codes": list(q.option_codes)},
             "after": {"text": text, "options": opts, "form": new_form, "option_codes": codes},
             "check": [h.line() for h in res.hits], "fails": fails(res)}
    q.text, q.options, q.option_codes, q.edited_by, q.form, q.qtype = text, opts, codes, by, new_form, qtype
    q.cause_codes = sorted({c for cs in codes for c in cs}) or q.cause_codes
    q.human_check = [h.line() for h in res.hits]
    if fails(res):
        q.checks = [c for c in q.checks if not c.startswith("사람이 고친 문항")] + [
            "사람이 고친 문항이 코드 검사에 걸림: " + "; ".join(q.human_check)]
    else:
        q.checks = [c for c in q.checks if not c.startswith("사람이 고친 문항")]
    return q, res, entry


# --------------------------------------------------------------------------- 받는 사람


def recipients(*, customers: dict[str, str], consent: set[str], dormant: list[str], segment_targets: list[str],
               surveys: set[str]) -> dict[str, dict]:
    """문자로 보내는 설문은 수신 동의 고객에게만. 거래처 설문은 담당자 연락(방문이나 전화)과 QR로 받는다."""
    personal = sorted(c for c, t in customers.items() if t == PERSONAL)
    out = {}
    if B2B_SURVEY in surveys:
        accounts = sorted(c for c, t in customers.items() if t in ACCOUNT_TYPES)
        out[B2B_SURVEY] = {"channel": "담당자 연락(방문이나 전화), QR", "count": len(accounts), "consent_needed": False}
    if B2C_SURVEY in surveys:
        ok = [c for c in personal if c in consent]
        out[B2C_SURVEY] = {"channel": "문자 링크", "count": len(ok), "excluded_no_consent": len(personal) - len(ok),
                           "consent_needed": True}
    if DORMANT_SURVEY in surveys:
        ok = [c for c in dormant if c in consent]
        out[DORMANT_SURVEY] = {"channel": "문자 링크", "count": len(ok), "excluded_no_consent": len(dormant) - len(ok),
                               "consent_needed": True, "codes": ok}
    if SEGMENT_SURVEY in surveys:
        ok = [c for c in personal if c in consent]
        out[SEGMENT_SURVEY] = {"channel": "문자 링크", "count": len(ok), "excluded_no_consent": len(personal) - len(ok),
                               "consent_needed": True, "segments": segment_targets}
    return out

"""인터뷰어 (M17, 옛 B2). 오케스트레이터가 '인터뷰'나 '담당자 연락(방문이나 전화)'을 고른 거래처와 짧은 대화를 한다.

대화
- M8의 가설과 근거(원인 코드, 근거 글)에서 시작한다. 첫 질문은 그 영역을 답을 미리 넣지 않고 연다.
- 한 턴에 질문 하나. 앞 답을 받아 범위를 한 단계 좁힌다. 문체는 style_guide.md의 인터뷰 질문 기준(짧은 해요체,
  인사는 첫 질문에만, 감사는 마지막에만).
- 모델은 턴마다 '다음 질문 또는 끝, 지금까지 받쳐지는 원인 코드, 사장 답 속 인용'을 낸다. 사장 답은 가린 뒤 데이터 태그로 감싼다.

질문마다 코드 검사 (걸리면 한 번 다시 묻고, 그래도 걸리면 정해 둔 안전한 질문)
- 금지 표현(인터뷰어), 문체 검사(인터뷰 질문), 물음표 하나, 해요체 끝맺음, 길이, 인사와 감사 위치, 근거 글을 그대로 옮긴 유도

멈추는 조건
- 원인 확인: 코드북 코드이고 그 고객 유형에 쓰는 코드이며, 인용이 사장 답에 글자 그대로 있고 질문을 되풀이한 말이 아님
- 질문 수 상한(설정값 표, 6개)에 닿음
- C16(운영 지속 의향 낮음)이 나오면 바로 끝내고 대화 요약과 함께 담당자에게 넘김(모델을 부르지 않고 코드가 먼저 잡음)

약속 막기
- 사장 답에 할인, 보상, 일정 요구가 있으면 코드가 정해 둔 넘기는 답을 다음 질문 앞에 붙인다. 모델이 쓴 약속은 가드레일이 막는다.

결과와 근거 (D4)
- 확인된 원인 코드와 인용은 '인터뷰' 출처 근거가 된다. 두 조건을 모두 넘을 때만 센다:
  1) 인용이 사장 답에서 나왔고 질문 문구를 되풀이한 말이 아님 2) 시연 대화가 아님(D2. 우리가 사업자 역할로 답한 대화)
- 인터뷰와 이 거래처의 다른 출처(설문, 영업 메모)가 같은 원인을 받치면 처방 확정, 인터뷰 하나뿐이면 다음 설문에서 확인.
"""

from __future__ import annotations

import re
import secrets
import time
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from axagent.boundary.guard import Guard
from axagent.boundary.quoting import DATA_RULE, quote
from axagent.boundary.style import check_text
from axagent.refdata import RefData

INTERVIEWER, OWNER = "인터뷰어", "사장"
ACTIVE, CONFIRMED, LIMIT, HANDOFF_STATUS = "진행 중", "원인 확인", "질문 수 끝", "담당자에게 넘김"
VAGUE = "원인 미확인"                # 막연한 답이 세 번 이어져 끝냄 → 다음 설문에서 확인
LINK_ROUTE, FIELD_ROUTE = "링크", "현장"
URGENT_CODE = "C16"
STYLE_KIND = "인터뷰 질문"
GUARD_TARGET = "인터뷰어"
MAX_Q_CHARS = 60
MIN_QUOTE = 6

HANDOFF = "말씀하신 내용은 담당자에게 전달해서 따로 연락드리겠습니다."
HANDOFF_AGAIN = "네, 그 부분도 함께 전하겠습니다."     # 같은 요구가 다시 나올 때 (넘기는 답은 대화에서 한 번만)
CLOSE_OK = "말씀해 주셔서 감사합니다. 담당자에게 잘 전달하겠습니다."
CLOSE_LIMIT = "오늘 말씀 감사합니다. 담당자에게 전달해서 필요하면 따로 연락드리겠습니다."
CLOSE_URGENT = "말씀 감사합니다. 담당자가 바로 연락드리겠습니다."
CLOSE_THANKS = "말씀해 주셔서 감사합니다."
CLOSE_VAGUE = "말씀 감사합니다. 다음 설문에서 한 번 더 여쭤볼게요."
CONFIRM_Q = "그 일은 보통 얼마나 자주 있었나요?"
# 막연한 답이 두 번 이어지면 고를 수 있게 묻는 가설 영역. 원인 코드 → 사장이 알아듣는 낱말
AREA = {"C07": "행사 때 필름 수량", "C08": "행사 수", "C09": "행사용 템플릿", "C10": "소모품 배송", "C11": "기계",
        "C12": "손님 수", "C13": "출력 상품", "C14": "본사 응대", "C15": "남는 돈", "C16": "계속 운영"}
AREA_DEFAULT = {"키오스크와 사진관": ["기계", "소모품 배송", "손님 수"], "기업과 제휴처": ["행사 수", "행사 때 필름 수량", "본사 응대"]}
GREETING = "안녕하세요. 인스탁스 사업자분들 이야기를 듣고 있어요."
FALLBACK_Q = ["요즘 매장 운영하시면서 가장 불편한 점이 무엇인가요?", "그 일은 언제부터 그랬나요?",
              "그 때문에 손님이나 매출에 어떤 변화가 있었나요?", "그 일은 얼마나 자주 있나요?",
              "가장 먼저 바뀌었으면 하는 점은 무엇인가요?", "더 말씀하실 점이 있나요?"]

_PROMISE = re.compile(r"할인|깎아|싸게|보상|환불|무료로|공짜|언제까지|며칠까지|일정|언제\s*(?:와|오|해|돼|되)")
_URGENT = re.compile(r"그만(?:두|할|하려|둘|하고)|접(?:을|으려|어야)|폐업|문\s*닫|계약.{0,8}(?:끝나면|해지|안\s*하)|반납")
_THANKS = re.compile(r"감사|고맙")
_OPEN = re.compile(r"무엇|무슨|뭐|어떤|어떻|어떠|언제|어디|왜|얼마나|어느")
# 숫자나 빈도처럼 처방 카드 근거 숫자가 될 구체적인 사실
_SPECIFIC = re.compile(r"\d|하루|이틀|사흘|나흘|닷새|열흘|보름|일주일|한\s*주|한두|두세|세네|서너|네다섯|대여섯|한\s*달|두\s*달|"
                       r"석\s*달|반년|절반|반으로|매일|매주|매달|[한두세네]\s*번|[한두세네]\s*건|몇\s*(?:번|건|개|명)|퍼센트|%")
_VAGUE = re.compile(r"^(?:그냥|글쎄|잘\s*모르|모르겠|별로|그럭저럭|뭐\s*그냥|그래요|딱히|글쎄요|음)")
_QUOTE_MARKS = re.compile(r"['\"“”‘’]|라고")
_PERCENT = re.compile(r"퍼센트|%|비율")
# 첫 질문이 감소나 원인을 전제함 (실시간 기록: '손님이 예전보다 줄어든 이유가 무엇일까요?')
_PRESUME = re.compile(r"(줄어든|줄은|감소한|떨어진|나빠진)\s*(이유|원인|까닭)|왜\s*(줄|감소|떨어|안\s*좋)")
SHORT_DEMAND = 20      # 넘긴 뒤 다시 나온 요구가 이 글자 수 이하면 같은 요구로 보고 모델을 부르지 않고 원래 질문으로
# 단위 섞임 ('행사 건수가 며칠이나 줄었나요?'): 건수·횟수와 일수를 한 질문에
_COUNT_UNIT = re.compile(r"몇\s*건|건수|(?<![가-힣])건(?![가-힣])|건\s*단위|몇\s*번|횟수|몇\s*회|몇\s*명")
_DAY_UNIT = re.compile(r"며칠|몇\s*일|일수")
# 되풀이 판단: 같은 묻는 말 + 핵심 낱말이 많이 겹침, 또는 글자 두 개 단위가 많이 겹침
_ASK_WORD = re.compile(r"언제부터|언제|무엇|뭐|어떤|어떻게|얼마나|며칠|몇\s*건|몇\s*번|몇\s*명|몇\s*개|어디|왜|누가")
_PARTICLE_END = re.compile(r"(에서|으로|이나|에게|부터|까지|은|는|이|가|을|를|에|의|로|나|도|요)$")
_VERBISH = re.compile(r"(었나|았나|했나|였나|나|기|게|거|던|고|며|면|까|인가|습니까|니까)$")
_KEY_STOP = {"최근", "요즘", "올해", "작년", "혹시", "보통", "구체적으로", "주로", "가장", "지금", "그동안", "한달간", "달간",
             "사장님", "매장", "운영", "정도", "단위"}
_KEY_NOUNS = {"기기", "사진기", "인화기", "출력기", "키오스크"}      # '기'로 끝나도 명사
REPEAT_JACCARD, REPEAT_KEYS = 0.5, 0.6
REPEAT_END = "같은 질문 되풀이로 끝냄"
# 한 질문에 수 두 가지('예식 건수와 단체 행사 건수를 각각 몇 건', '몇'이 두 번). '와 비교해', '와 함께'는 하나로 본다
_TWO_COUNTS = re.compile(r"각각|몇.{0,40}몇|[가-힣]+(?:와|과|랑|하고)(?!\s*(?:비교|함께|달리|같이|견주|대비))\s+[가-힣 ]{1,20}?"
                         r"(?:은|는|이|가|을|를)\s.{0,20}몇")
# 조사가 틀린 꼴('일정을 어떻게 변했나요'): 스스로 바뀌는 말 앞에는 '이/가'
_WRONG_OBJ = re.compile(r"[을를]\s*(?:어떻게|얼마나|왜|언제)\s*(?:변했|달라졌|바뀌었|줄었|늘었|떨어졌|올랐|나빠졌|좋아졌)")
_HELLO = re.compile(r"안녕하")


class Turn(BaseModel):
    role: str                       # 인터뷰어 | 사장
    text: str                       # 사장 답은 가린 글만 남긴다
    at: float = 0.0
    seconds: float = 0.0            # 인터뷰어 턴: 모델 응답까지 걸린 시간(다시 묻기 포함)
    first_hits: list[str] = []      # 인터뷰어 턴: 첫 초안이 걸린 검사
    rewritten: bool = False
    fallback: bool = False          # 정해 둔 안전한 질문으로 바꿈
    handoff: bool = False           # 할인, 보상, 일정 요구에 넘기는 답을 붙임
    closing: bool = False
    called: bool = False            # 이 턴에서 모델을 불렀는가 (응답 시간을 셀 턴)
    kind: str = ""                  # 인터뷰어 턴: 확인 질문 | 고르기 질문 (코드가 낸 질문)


class Session(BaseModel):
    sid: str
    run_id: str
    account: str
    customer_type: str
    key: str                        # 응답 화면 열쇠 (주소에 고객 코드를 넣지 않는다)
    route: str = LINK_ROUTE         # 링크(사장이 직접) | 현장(담당자 연락: 담당자가 사장 답을 받아 적음)
    demo: bool = False              # 시연 대화(우리가 사업자 역할). D4 근거와 평가에서 뺀다(D2)
    hypothesis: dict = {}           # {cause_codes, evidence: [글], reason}
    turns: list[Turn] = []
    status: str = ACTIVE
    questions: int = 0
    causes: list[dict] = []         # 확인된 원인 {code, quote}
    candidates: list[dict] = []     # 질문 수 상한으로 끝나 확인되지 않은 원인 후보 (근거로 쓰지 않음)
    rejected_quotes: list[dict] = []
    urgent: dict | None = None      # {code, quote, summary, at}
    confirm_asked: bool = False     # 원인이 보인 뒤 숫자나 빈도를 묻는 확인 질문을 했는가 (한 번만)
    handoff_used: bool = False      # 넘기는 답(담당자 전달)을 이미 썼는가. 대화에서 한 번만
    cause_confirmed: bool = False   # 모델이 원인을 '확인됨'으로 낸 적이 있는가(인용 검사도 통과)
    replay_source: str = ""         # 재생용으로 가져온 대화의 원래 실행 기록 (손으로 고치지 않음)
    owner_note: str = ""            # 시연 데이터에서 사장 답을 낸 쪽 (예: 가상 사업자, 학습 기간 자유응답으로 답함)
    model: str = ""
    calls: int = 0
    created_at: float = 0.0

    def owner_texts(self) -> list[str]:
        return [t.text for t in self.turns if t.role == OWNER]

    def questions_asked(self) -> list[str]:
        return [t.text for t in self.turns if t.role == INTERVIEWER and not t.closing]

    @property
    def done(self) -> bool:
        return self.status != ACTIVE


class InterviewStep(BaseModel):
    action: str                     # 질문 | 끝
    question: str                   # 다음 질문 한 개 (끝이면 빈 글)
    cause_codes: list[str]          # 지금까지 사장 답이 받치는 원인 코드
    quotes: list[str]               # 그 원인을 받치는 사장 답 속 글귀 (글자 그대로)
    confirmed: bool                 # 원인이 확인되었는가
    confirm_question: str           # 원인이 보였는데 숫자나 빈도가 답에 없을 때 끝내기 전에 물을 확인 질문 하나
    note: str


def new_session(run_id: str, decision: dict, *, route: str, demo: bool = False) -> Session:
    ev = [e.get("text") or "" for e in decision.get("evidence") or [] if e.get("text")][:3]
    return Session(sid=f"I-{secrets.token_hex(4)}", run_id=run_id, account=decision["target"],
                   customer_type=decision.get("customer_type") or "", key=secrets.token_urlsafe(9), route=route,
                   demo=demo, created_at=time.time(),
                   hypothesis={"cause_codes": decision.get("cause_codes") or [], "evidence": ev,
                               "reason": decision.get("reason") or ""})


# --------------------------------------------------------------------------- 프롬프트


def system_prompt(ref: RefData, ctype: str, max_q: int, hyp_codes: list[str] | None = None) -> str:
    """짧은 지시문 (11/20 속도). 인터뷰 질문 기준과 이번 대화에 필요한 것만: 그 유형의 원인 코드 이름, 가설 코드만 정의.
    고정 부분(규칙)이 앞에 있어 같은 유형의 대화끼리 앞부분이 같다(캐시). 막연한 답 고르기 질문과 마무리는 코드가 낸다."""
    hyp = set(hyp_codes or [])
    book = [c for c in ref.cause_codes if ctype in (c.segments or []) or not c.segments]
    codes = "\n".join(f"- {c.code_id} {c.name}" + (f": {c.definition}" if c.code_id in hyp else "") for c in book)
    return (
        "너는 인스탁스 거래처 인터뷰어다. 사장님과 짧은 대화로 원인을 확인한다.\n"
        "질문: 짧은 해요체, 물음표 하나, 60자 안쪽. 앞 답을 받아 한 단계 좁힌다. 첫 질문은 원인 낱말 없는 열린 질문"
        "(무엇, 어떤, 언제)이고 감소나 원인을 전제하지 않는다. 원인을 정해 묻거나 근거 글을 옮기지 않는다. 퍼센트 대신 "
        "건수나 일수로 묻는다. 사장 말을 되풀이하지 않는다. 인사는 첫 질문에만. "
        "감사, 약속(할인, 보상, 일정), 개인정보 질문, 부탁에 붙인 물음표는 쓰지 않는다.\n"
        f"판단: 원인 코드는 아래 목록에서만. quotes는 사장 답 글귀를 그대로. 질문은 최대 {max_q}개. 원인이 분명하면 "
        "confirmed=true, action='끝'이고, 답에 숫자나 빈도가 없으면 confirm_question에 그것을 묻는 질문 하나(있으면 빈 문자열). "
        "아니면 action='질문'.\n"
        f"원인 코드\n{codes}\n{DATA_RULE}"
    )


def user_prompt(s: Session, max_q: int, *, promise: bool) -> str:
    h = s.hypothesis
    lines = [f"거래처 유형: {s.customer_type}", f"가설 원인 코드: {', '.join(h.get('cause_codes') or []) or '없음'}",
             f"가설 이유: {h.get('reason') or '없음'}", "가설 근거 글(그대로 옮기지 말 것):"]
    lines += [quote(t, f"근거{i}") for i, t in enumerate(h.get("evidence") or [], start=1)] or ["(없음)"]
    lines.append(f"지금까지 질문 {s.questions}개 / 상한 {max_q}개. 대화:")
    for i, t in enumerate(s.turns, start=1):
        lines.append(f"[{t.role}] " + (quote(t.text, f"답{i}") if t.role == OWNER else t.text))
    if not s.turns:
        lines.append("(아직 대화 없음. 첫 질문을 쓴다. 첫 질문에만 짧은 인사를 붙인다)")
    if promise:
        lines.append("사장이 할인, 보상, 일정을 물었다. 약속하지 말고 다음 질문만 쓴다(넘기는 답은 코드가 붙인다).")
    return "\n".join(lines)


# --------------------------------------------------------------------------- 검사


def _norm(x: str) -> str:
    return re.sub(r"\s+", "", x or "")


def echo_share(quote_: str, asked: list[str], n: int = 6) -> float:
    """인용 글자 중 질문과 n글자 이상 그대로 겹치는 부분의 비율. 높으면 질문을 되풀이한 답이다."""
    q = _norm(quote_)
    if not q:
        return 0.0
    asked_n = [_norm(a) for a in asked]
    cover = [False] * len(q)
    for i in range(0, max(0, len(q) - n + 1)):
        if any(q[i:i + n] in a for a in asked_n):
            for j in range(i, i + n):
                cover[j] = True
    return sum(cover) / len(q)


ECHO_MAX = 0.6       # 인용의 60% 넘게 질문과 같으면 되풀이. 첫머리만 질문을 받아 말하고 새 내용을 더한 답은 받는다


def shares_span(a: str, b: str, n: int = 10) -> bool:
    """두 글이 공백을 뺀 n글자 이상을 그대로 같이 가지는가 (근거 글을 옮긴 유도, 질문을 되풀이한 답)."""
    a, b = _norm(a), _norm(b)
    return any(a[i:i + n] in b for i in range(0, max(0, len(a) - n + 1)))


def _strip_lead(q: str) -> str:
    for lead in (HANDOFF, HANDOFF_AGAIN, GREETING):
        q = q.replace(lead, "")
    return q.strip()


def _bigrams_of(q: str) -> set[str]:
    x = re.sub(r"[\s.,?!·'\"]+", "", q)
    return {x[i:i + 2] for i in range(len(x) - 1)}


def _keys(q: str) -> set[str]:
    out = set()
    for w in re.findall(r"[가-힣A-Za-z0-9]+", q):
        w = _PARTICLE_END.sub("", w)
        if len(w) < 2 or w in _KEY_STOP or _ASK_WORD.match(w):
            continue
        if _VERBISH.search(w) and w not in _KEY_NOUNS:
            continue
        out.add(w)
    return out


def repeats(q: str, asked: list[str]) -> str | None:
    """앞 질문과 거의 같은지. 같은 묻는 말(언제부터, 며칠 등)에 핵심 낱말이 60% 넘게 겹치거나, 글자 두 개 단위가 50% 넘게
    겹치면 그 앞 질문을 돌려준다 (실시간 기록 2번: '언제부터 줄기 시작했나요?' 다음에 '언제부터 눈에 띄게 줄었나요?')."""
    q = _strip_lead(q)
    bq, kq, wq = _bigrams_of(q), _keys(q), set(_ASK_WORD.findall(q))
    for a in asked:
        a = _strip_lead(a)
        ba, ka, wa = _bigrams_of(a), _keys(a), set(_ASK_WORD.findall(a))
        keys_close = not kq or not ka or len(kq & ka) / len(kq | ka) >= 0.5
        if bq and ba and len(bq & ba) / len(bq | ba) >= REPEAT_JACCARD and keys_close:
            return a                                  # 짧은 질문('인화지 쪽은 어떤가요?', '기기 쪽은 어떤가요?')은 낱말이 달라 통과
        if wq and wq & wa and kq and ka and len(kq & ka) / len(kq | ka) >= REPEAT_KEYS:
            return a
    return None


def check_question(text: str, *, first: bool, guard: Guard, ref: RefData, evidence: list[str],
                   owner: list[str] | None = None, asked: list[str] | None = None) -> list[str]:
    probs = []
    q = (text or "").strip()
    body = q.split(". ", 1)[1] if first and _HELLO.search(q) and ". " in q else q
    if q.count("?") != 1:
        probs.append(f"물음표가 {q.count('?')}개 (질문은 하나)")
    if not re.search(r"요\?\s*$", q):
        probs.append("해요체 질문으로 끝나지 않음")
    if len(body) > MAX_Q_CHARS:
        probs.append(f"{MAX_Q_CHARS}자를 넘음")
    if _HELLO.search(q) and not first:
        probs.append("인사는 첫 질문에만")
    if _THANKS.search(q):
        probs.append("감사는 마지막에만")
    probs += [f"금지 표현 '{v.matched}'({v.kind})" for v in guard.check(q, GUARD_TARGET)]
    probs += [h.line() for h in check_text(q, STYLE_KIND, ref.style_patterns).rewrites]
    if any(shares_span(q, e, 8) for e in evidence):
        probs.append("근거 글을 그대로 옮긴 유도 질문")
    if _QUOTE_MARKS.search(q) and any(shares_span(q, o, 4) for o in owner or []):
        probs.append("사장 말을 질문에 되풀이함(앞 답의 4글자 이상을 '라고'나 따옴표와 함께 씀)")
    if first and not _OPEN.search(body):
        probs.append("첫 질문이 열린 질문(무엇, 어떤, 언제 등)이 아님. 가설 원인을 넣은 예/아니오 질문은 유도")
    if _PERCENT.search(q):
        probs.append("퍼센트로 묻지 않음. 건수로 물음(예: '작년 이맘때와 비교하면 예식이 몇 건쯤 줄었나요?')")
    if first and _PRESUME.search(body):
        probs.append("첫 질문이 감소나 원인을 전제함('줄어든 이유', '왜 줄었'). 무엇이 불편한지부터 열어 물음")
    if _TWO_COUNTS.search(q):
        probs.append("수 두 가지를 한 질문에('각각', 'A와 B … 몇', '몇'이 두 번). 하나만 물음")
    if _WRONG_OBJ.search(q):
        probs.append(f"조사가 틀림('{_WRONG_OBJ.search(q).group(0)}'). '변했', '달라졌', '줄었' 앞은 '이/가'")
    if _COUNT_UNIT.search(q) and _DAY_UNIT.search(q):
        probs.append("단위가 섞임('건'이나 '번'과 '며칠'). 하나로만 물음(예: '몇 건쯤 줄었나요?')")
    if asked and (prev := repeats(q, asked)):
        probs.append(f"앞 질문과 거의 같음('{prev[:30]}'). 새로운 것을 묻거나 끝냄")
    return probs


def has_specific(text: str) -> bool:
    return bool(_SPECIFIC.search(text or ""))


def is_vague(text: str) -> bool:
    t = (text or "").strip()
    return bool(_VAGUE.search(t)) and len(_norm(t)) <= 12


def vague_run(s: Session) -> int:
    """끝에서부터 이어진 막연한 사장 답의 수."""
    n = 0
    for t in reversed([t for t in s.turns if t.role == OWNER]):
        if not is_vague(t.text):
            break
        n += 1
    return n


def choice_question(s: Session) -> str:
    areas = [AREA[c] for c in s.hypothesis.get("cause_codes") or [] if c in AREA]
    for a in AREA_DEFAULT.get(s.customer_type, ["가격", "구매처", "사진 둘 곳"]):
        if a not in areas:
            areas.append(a)
    return f"{', '.join(areas[:3])} 중에 가장 가까운 게 있을까요?"


def owner_flags(text: str) -> dict:
    """사장 답에서 코드가 먼저 잡는 것: 할인, 보상, 일정 요구와 운영 중단 고민(C16)."""
    m = _URGENT.search(text or "")
    sent = None
    if m:
        parts = re.split(r"(?<=[.!?요])\s+", text)
        sent = next((p.strip() for p in parts if m.group(0) in p), text.strip())
    return {"promise": bool(_PROMISE.search(text or "")), "urgent_quote": sent}


def verify_causes(step: InterviewStep, s: Session, ref: RefData) -> tuple[list[dict], list[dict]]:
    """(받는 원인, 버리는 인용). 코드북에 있고 그 유형에 쓰는 코드, 사장 답에 글자 그대로 있는 인용, 질문을 되풀이하지 않음."""
    book = {c.code_id: c for c in ref.cause_codes}
    owner = s.owner_texts()
    asked = s.questions_asked()
    ok, bad = [], []
    for code in step.cause_codes:
        c = book.get(code)
        if c is None or (c.segments and s.customer_type not in c.segments):
            bad.append({"code": code, "quote": "", "why": "코드북에 없거나 이 유형에 쓰지 않는 코드"})
            continue
        for qt in step.quotes:
            qn = _norm(qt)
            if len(qn) < MIN_QUOTE:
                why = "너무 짧은 인용(네, 맞아요 같은 답)"
            elif not any(qn in _norm(o) for o in owner):
                why = "사장 답에 없는 글귀"
            elif echo_share(qt, asked) > ECHO_MAX:
                why = "질문 문구를 되풀이한 답"
            elif _PROMISE.search(qt):
                why = "할인, 보상, 일정 요구는 원인 근거가 아님"
            else:
                ok.append({"code": code, "quote": qt.strip()})
                break
            bad.append({"code": code, "quote": qt, "why": why})
    seen, out = set(), []
    for x in ok:
        if x["code"] not in seen:
            seen.add(x["code"])
            out.append(x)
    return out, bad


# --------------------------------------------------------------------------- 한 턴


def _ask_checked(s: Session, ask: Callable[[str, str], InterviewStep], system: str, *, ref: RefData, guard: Guard,
                 max_q: int, promise: bool) -> tuple[InterviewStep, Turn]:
    first = s.questions == 0
    t0 = time.perf_counter()
    step = ask(system, user_prompt(s, max_q, promise=promise))
    s.calls += 1
    turn = Turn(role=INTERVIEWER, text="", at=time.time(), called=True)
    asked = s.questions_asked()
    if step.action == "질문":
        hits = check_question(step.question, first=first, guard=guard, ref=ref, evidence=s.hypothesis.get("evidence") or [],
                              owner=s.owner_texts(), asked=asked)
        turn.first_hits = hits
        if hits:
            note = "지난 질문이 검사에 걸렸다: " + "; ".join(hits) + ". 이 점만 고친 질문 하나를 다시 쓴다.\n\n"
            step2 = ask(system, note + user_prompt(s, max_q, promise=promise))
            s.calls += 1
            turn.rewritten = True
            hits2 = check_question(step2.question, first=first, guard=guard, ref=ref,
                                   evidence=s.hypothesis.get("evidence") or [],
                                   owner=s.owner_texts(), asked=asked) if step2.action == "질문" else []
            if step2.action == "질문" and not hits2:
                step = step2
            elif step2.action == "질문" and any(h.startswith("앞 질문과 거의 같음") for h in hits2):
                step = step2.model_copy(update={"action": "끝"})    # 다시 써도 같은 질문이면 더 묻지 않고 끝낸다
                turn.kind = REPEAT_END
            elif step2.action == "질문":
                step = step2.model_copy(update={"question": (GREETING + " " if first else "")
                                                + FALLBACK_Q[min(s.questions, len(FALLBACK_Q) - 1)]})
                turn.fallback = True
            else:
                step = step2
    turn.seconds = round(time.perf_counter() - t0, 2)
    return step, turn


def advance(s: Session, owner_text: str | None, *, ask: Callable[[str, str], InterviewStep], masker: Any,
            ref: RefData, max_q: int, guard: Guard | None = None) -> Session:
    """대화 한 턴. owner_text가 None이면 첫 질문. 사장 답은 가린 뒤 저장하고 모델에 보낸다."""
    if s.done:
        return s
    guard = guard or Guard(ref.banned)
    promise = False
    if owner_text is not None:
        masked = masker.mask_text(owner_text.strip())
        s.turns.append(Turn(role=OWNER, text=masked, at=time.time()))
        flags = owner_flags(masked)
        promise = flags["promise"]
        if flags["urgent_quote"]:                     # C16은 모델을 부르지 않고 바로 넘긴다
            s.causes = [{"code": URGENT_CODE, "quote": flags["urgent_quote"]}]
            s.urgent = {"code": URGENT_CODE, "quote": flags["urgent_quote"], "at": time.time(),
                        "summary": " / ".join(s.owner_texts()[-3:])}
            s.status = HANDOFF_STATUS
            s.turns.append(Turn(role=INTERVIEWER, text=CLOSE_URGENT, at=time.time(), closing=True))
            return s
        if s.confirm_asked and s.causes:             # 확인 질문에 답했으면 끝낸다. 숫자가 있으면 근거에 붙인다
            if has_specific(masked):
                for c in s.causes:
                    c["detail"] = masked
            s.status = CONFIRMED
            lead = HANDOFF_AGAIN if s.handoff_used else HANDOFF
            s.turns.append(Turn(role=INTERVIEWER, text=f"{lead} {CLOSE_THANKS}" if promise else CLOSE_OK,
                                at=time.time(), closing=True, handoff=promise))
            s.handoff_used = s.handoff_used or promise
            return s
        if s.causes and (s.cause_confirmed or s.confirm_asked) and is_vague(masked):
            # 원인이 확인된 뒤 정도를 물었는데 '모르겠어요', '글쎄요'면 더 묻지 않고 끝낸다(실시간 기록 2번)
            s.status = CONFIRMED
            lead = HANDOFF_AGAIN if s.handoff_used else HANDOFF
            s.turns.append(Turn(role=INTERVIEWER, text=f"{lead} {CLOSE_THANKS}" if promise else CLOSE_OK,
                                at=time.time(), closing=True, handoff=promise))
            s.handoff_used = s.handoff_used or promise
            return s
        last_q = next((t for t in reversed(s.turns) if t.role == INTERVIEWER and not t.closing), None)
        if promise and s.handoff_used and len(_norm(masked)) <= SHORT_DEMAND and last_q is not None \
                and s.questions < max_q:
            # 같은 요구가 다시 나옴: 넘기는 답을 되풀이하지 않고 짧게 받은 뒤 원래 질문으로 돌아간다(모델 안 부름)
            back = last_q.text.replace(HANDOFF, "").replace(HANDOFF_AGAIN, "").strip()
            s.questions += 1
            s.turns.append(Turn(role=INTERVIEWER, text=f"{HANDOFF_AGAIN} {back}", at=time.time(), kind="원래 질문"))
            return s
        run = vague_run(s)
        if run >= 3:                                  # 막연한 답 세 번: 6개를 채우지 않고 끝냄, 다음 설문에서 확인
            s.status = VAGUE
            s.turns.append(Turn(role=INTERVIEWER, text=CLOSE_VAGUE, at=time.time(), closing=True))
            return s
        if run == 2 and s.questions < max_q:          # 막연한 답 두 번: 가설 영역을 고를 수 있게 묻는다(모델 안 부름)
            s.questions += 1
            s.turns.append(Turn(role=INTERVIEWER, text=choice_question(s), at=time.time(), kind="고르기 질문"))
            return s
    system = system_prompt(ref, s.customer_type, max_q, s.hypothesis.get("cause_codes") or [])
    step, turn = _ask_checked(s, ask, system, ref=ref, guard=guard, max_q=max_q, promise=promise)
    ok, bad = verify_causes(step, s, ref) if owner_text is not None else ([], [])
    s.rejected_quotes += bad
    if ok:
        s.causes = ok
        s.cause_confirmed = s.cause_confirmed or step.confirmed
    if turn.kind == REPEAT_END:                       # 다시 써도 같은 질문: 확인된 원인이 있으면 확인으로, 없으면 상한처럼 끝냄
        s.status = CONFIRMED if s.causes else LIMIT
        if s.status == LIMIT:
            s.candidates, s.causes = s.causes, []
        turn.text, turn.closing = (CLOSE_OK if s.status == CONFIRMED else CLOSE_LIMIT), True
    elif any(c["code"] == URGENT_CODE for c in ok):
        quote_ = next(c["quote"] for c in ok if c["code"] == URGENT_CODE)
        s.urgent = {"code": URGENT_CODE, "quote": quote_, "at": time.time(), "summary": " / ".join(s.owner_texts()[-3:])}
        s.status = HANDOFF_STATUS
        turn.text, turn.closing = CLOSE_URGENT, True
    elif s.causes and has_specific(" ".join(s.owner_texts())):
        # 끝내기는 코드가 정한다: 원인 코드가 확인됐고 사장 답에 숫자나 빈도가 있으면 모델 판단과 관계없이 마무리
        s.status = CONFIRMED
        turn.text, turn.closing = CLOSE_OK, True
    elif ok and (step.confirmed or step.action == "끝"):
        support = " ".join(c["quote"] for c in ok) + " " + " ".join(s.owner_texts()[-1:])
        if not s.confirm_asked and not has_specific(support) and s.questions < max_q:
            # 원인은 보였지만 숫자나 빈도가 없다: 끝내기 전에 확인 질문 하나 (처방 카드 근거 숫자가 여기서 나옴)
            cq = (step.confirm_question or "").strip()
            if not cq or check_question(cq, first=False, guard=guard, ref=ref, evidence=[], owner=s.owner_texts()):
                cq = CONFIRM_Q
            s.confirm_asked = True
            turn.kind = "확인 질문"
            step = step.model_copy(update={"action": "질문", "question": cq})
        else:
            s.status = CONFIRMED
            turn.text, turn.closing = CLOSE_OK, True
    elif s.questions >= max_q or step.action == "끝":
        # 상한으로 끝날 때는 모델이 '확인됨'이라 한 원인만 센다. 아니면 후보로만 남기고 근거로 쓰지 않는다
        s.status = CONFIRMED if ok and step.confirmed else LIMIT
        if s.status == LIMIT:
            s.candidates, s.causes = s.causes, []
        turn.text, turn.closing = (CLOSE_OK if s.status == CONFIRMED else CLOSE_LIMIT), True
    lead = HANDOFF_AGAIN if s.handoff_used else HANDOFF      # 넘기는 답은 대화에서 한 번만, 그다음은 짧은 받음 말
    if turn.closing and promise and s.status != HANDOFF_STATUS:   # 끝나는 턴에도 요구를 그냥 넘기지 않는다
        turn.text, turn.handoff = f"{lead} {CLOSE_THANKS}", True
        s.handoff_used = True
    if not turn.closing:
        q = step.question.strip()
        if promise:
            q = f"{lead} {q}"
            turn.handoff = True
            s.handoff_used = True
        turn.text = q
        s.questions += 1
    s.turns.append(turn)
    return s


def latency(sessions: list[Session]) -> dict:
    secs = [t.seconds for s in sessions for t in s.turns if t.role == INTERVIEWER and t.called]
    return {"turns": len(secs), "mean": round(sum(secs) / len(secs), 2) if secs else 0.0,
            "max": max(secs) if secs else 0.0}


# --------------------------------------------------------------------------- 결과를 결정에 반영 (D4)


def apply_results(decisions: list[dict], sessions: list[Session], cause_rows: list[dict],
                  eval_rounds: set[str] | None = None) -> tuple[list[dict], list[dict]]:
    """인터뷰 결과를 오케스트레이터 결정에 반영한다. (바뀐 결정 목록, 결과 기록).
    시연 대화는 반영하지 않는다(D2). 인터뷰와 다른 출처가 같은 원인을 받치면 처방 확정(D4)."""
    from axagent.decide.orchestrator import CONFIRM, NEXT_SURVEY

    by = {d["target"]: d for d in decisions}
    out = []
    for s in sessions:
        rec = {"sid": s.sid, "account": s.account, "status": s.status, "demo": s.demo, "questions": s.questions,
               "causes": s.causes, "urgent": s.urgent, "applied": ""}
        d = by.get(s.account)
        if d is None or s.demo:
            rec["applied"] = "시연 대화라 근거에서 뺌(D2)" if s.demo else "결정 없음"
            out.append(rec)
            continue
        if s.urgent:
            d.setdefault("changes", []).append(f"인터뷰에서 운영 중단 고민(C16)이 나와 담당자에게 바로 넘김: '{s.urgent['quote']}'")
            d["urgent"] = s.urgent
        if s.status == VAGUE:
            d["action"] = NEXT_SURVEY
            d.setdefault("changes", []).append("인터뷰에서 막연한 답이 이어져 원인 미확인. 다음 설문에서 확인")
            rec["applied"] = "원인 미확인, 다음 설문에서 확인"
            out.append(rec)
            continue
        if not s.causes or s.status not in (CONFIRMED, HANDOFF_STATUS):
            d.setdefault("changes", []).append(f"인터뷰에서 원인을 확인하지 못함({s.status}). 다음 회차로 넘김")
            rec["applied"] = "원인 없음, 다음 회차로"
            out.append(rec)
            continue
        ev_items = [{"id": f"I:{s.sid}#{i}", "source": "인터뷰", "text": c["quote"]} for i, c in enumerate(s.causes)]
        codes = [c["code"] for c in s.causes]
        prior = {e.get("source") for e in d.get("evidence") or [] if e.get("source") not in (None, "인터뷰")} \
            if set(codes) & set(d.get("cause_codes") or []) else set()
        if any(r.get("customer_code") == s.account and str(r.get("round")) not in (eval_rounds or set())
               and any(c.get("code") in codes for c in r.get("codes") or []) for r in cause_rows):
            prior.add("설문 응답")
        d["evidence"] = (d.get("evidence") or []) + ev_items
        d["evidence_ids"] = (d.get("evidence_ids") or []) + [e["id"] for e in ev_items]
        d["sources"] = sorted(set(d.get("sources") or []) | {"인터뷰"})
        d["interview"] = {"sid": s.sid, "causes": s.causes, "route": s.route}
        quotes = "; ".join(f"{c['code']} '{c['quote']}'" for c in s.causes)
        if prior and not s.urgent:
            d["action"], d["cause_codes"] = CONFIRM, codes
            d.setdefault("changes", []).append(f"인터뷰로 원인 확인({quotes}). 출처 {', '.join(sorted(prior))}, 인터뷰 두 곳으로 "
                                               "D4 충족, 처방 확정")
            rec["applied"] = "처방 확정"
        elif not s.urgent:
            d["action"], d["cause_codes"] = NEXT_SURVEY, codes
            d.setdefault("changes", []).append(f"인터뷰로 원인 확인({quotes})했으나 출처가 인터뷰 하나라 다음 설문에서 확인")
            rec["applied"] = "다음 설문에서 확인"
        else:
            rec["applied"] = "담당자에게 넘김"
        out.append(rec)
    return list(by.values()), out


# --------------------------------------------------------------------------- 저장 (대화 하나 = 산출물 하나)

PREFIX = "interview:"


def load_sessions(store: Any, run_id: str) -> list[Session]:
    """거래처 코드 순(같은 거래처면 만든 순). 세션 ID는 무작위라 ID 순으로 두면 실행마다 인터뷰 결과를 반영하는 순서가 달라져
    처방 조합 결과가 가끔 바뀌었다(11/21 결정성 시험 30번 중 1번 실패의 원인)."""
    out = [Session.model_validate(store.get(run_id, k)) for k in sorted(store.artifact_keys(run_id))
           if k.startswith(PREFIX) and store.get(run_id, k)]
    return sorted(out, key=lambda s: (s.account, s.created_at, s.sid))


def find_session(store: Any, run_id: str, key: str) -> Session | None:
    return next((s for s in load_sessions(store, run_id) if s.key == key), None)


def save_session(store: Any, s: Session, *, by: str) -> None:
    store.put(s.run_id, f"{PREFIX}{s.sid}", s.model_dump(), step=f"interview:{by}")


def make_ask(llm: Any, run_id: str, *, model: str | None = None) -> Callable[[str, str], InterviewStep]:
    """인터뷰어 모델 호출. 판단이라 캐시를 쓰지 않는다. 사장 답은 advance가 이미 가렸다."""
    def ask(system: str, user: str) -> InterviewStep:
        return llm.structured(InterviewStep, system=system, user=user, task="interview", run_id=run_id,
                              use_cache=False, model=model)
    return ask


def demo_evidence(sessions: list[Session], target: str) -> list[dict]:
    """처방 카드에 붙일 시연 근거(D2). 확정 근거와 평가에서는 빼고 카드에만 '시연 근거'로 보인다."""
    return [{"sid": x.sid, "code": c["code"], "quote": c["quote"], "detail": c.get("detail", "")}
            for x in sessions if x.demo and x.account == target for c in x.causes]


def replay_sessions(path: Path | str, run_id: str, accounts: dict[str, str]) -> list[Session]:
    """재생용 대화 파일(docs/assets/interview_replays.json)에서 시연 대화를 만든다. 실제 실행 기록을 그대로 옮긴 것이고
    손으로 고치지 않는다(원래 기록 경로와 해시를 함께 둔다). accounts는 대화 → 붙일 거래처 코드."""
    import json

    from pathlib import Path as _P

    lib = json.loads(_P(path).read_text(encoding="utf-8"))
    out = []
    for c in lib["conversations"]:
        acct = accounts.get(c["scene"])
        if not acct:
            continue
        s = Session(sid=f"I-{secrets.token_hex(4)}", run_id=run_id, account=acct, customer_type=c["customer_type"],
                    key=secrets.token_urlsafe(9), demo=True, status=c["status"], causes=c["causes"],
                    urgent=c.get("urgent"), questions=c["questions"], created_at=time.time(), model=lib["model"],
                    hypothesis={"cause_codes": c.get("hyp") or [], "evidence": [], "reason": c["scene"]},
                    replay_source=f"{lib['source']} (sha256 {lib['sha256'][:12]}) · {c['owner']}",
                    turns=[Turn(role=r, text=t) for r, t in c["transcript"]])
        out.append(s)
    return out
